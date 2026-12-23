"""Predict bridge force transfer on the fixed 48 kHz development keyboard.

This small-signal diagnostic freezes hammer forcing and damper positions.
Only the native time-domain probe measures actual energy after release.
"""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import runpy

import numpy as np


FRAME = 1/48000
SUBSTEP = FRAME/4
FIXTURE = Path(__file__).resolve().parents[2]/"fixtures/physical-keyboard/bridge_profile_trial.py"
PRIMARY = ((48, 60), (60, 72), (55, 74))
OTHER = ((43, 55), (52, 64), (55, 67), (57, 69), (62, 74), (64, 76),
         (43, 62), (48, 67), (52, 71), (57, 76))
# Fraction of the separation to the driver partial, and an offset in Hz.
OFFSETS = ((0., -1.1), (0., 0.), (.5, .55), (1., .7), (1., -1.2))


def poles(frequency, life, dt):
    radius = 10.**(-3.*dt/life)
    angle = 2.*np.pi*dt*frequency
    denominator = dt*((1. - radius)**2 + 4.*radius*np.cos(angle/2.)**2)
    loss = 2.*(1. - radius**2)/denominator
    omega = 4.*radius*np.sin(angle)/denominator
    return loss**2 + omega**2, 2.*loss


def fields(blob):
    result = defaultdict(list)
    for row in blob.decode("ascii").splitlines():
        name, _, value = row.partition("=")
        if name in {"string", "course", "partial", "damper", "partial_counts", "unison_ports",
                    "board_ports", "unloaded_tuning_cents", "board_port_stiffness_profile_n_per_m",
                    "low_order_loss_db_per_s", "board_mode", "board_slope_limit", "unison_width"}:
            result[name].append([float(x) for x in value.split(",")])
    return result


@dataclass
class Strings:
    stiffness: np.ndarray
    loss: np.ndarray
    bridge: np.ndarray
    strike: np.ndarray
    damping: np.ndarray
    notes: np.ndarray
    starts: np.ndarray
    slope: np.ndarray
    unison: np.ndarray

    @classmethod
    def from_fields(cls, data):
        # The two board variants use exactly the same string map. Order sums
        # include both polarizations of every string before the unison loss.
        if data["unison_width"] != [[1.]]:
            raise ValueError("requires unit unison width")
        courses = defaultdict(list)
        for note, *course in data["course"]:
            courses[note].append(course)
        axes, notes, starts, slopes = [], [], [], []
        limit = data["board_slope_limit"][0][0]
        for key, (note, cents, dispersion, decay, strike, *_) in enumerate(data["string"]):
            if note != key+21 or data["damper"][key][0] != note:
                raise ValueError("unexpected order of the strings or dampers")
            starts.append(len(notes))
            target = 440.*2.**((note-69+cents/100.)/12.)
            bare = 440.*2.**((note-69+data["unloaded_tuning_cents"][0][key]/100.)/12.)
            group = courses[note]
            width = 2.**(max(0., max(x[0]+x[3] for x in group))/600.)
            for j in range(int(data["partial_counts"][0][key])):
                order = j+1
                slope = order/math.sqrt(1.+(order**2-1.)/limit**2)
                adjusted = target*order*math.sqrt((1.+dispersion*order**2)/(1.+dispersion))
                frequency = math.sqrt(adjusted**2 + (bare**2-target**2)*slope**2)
                if max(frequency, adjusted)*width >= .49/FRAME:
                    break
                time = data["partial"][j][0]*decay
                time /= 1.+time*data["low_order_loss_db_per_s"][0][key]/(60.*(1.+j**4))
                damper = data["damper"][key][1]*48.*math.sqrt(frequency/bare)
                force = math.sin(math.pi*order*strike)
                row = []
                for offset, duration, mass, split, ratio, phi, theta in group:
                    for secondary, axis in ((False, math.cos), (True, math.sin)):
                        bridge = axis(math.radians(theta))/len(group)
                        drive = force*axis(math.radians(phi))/len(group)
                        pitch = frequency*2.**((offset+split*secondary)/1200.)
                        life = time*duration*(ratio if secondary else 1.)
                        row.append((pitch, life, bridge**2/mass, bridge*drive/mass, damper))
                # Inactive axes have no bridge or hammer projection.
                axes.append(row + [(100., 1., 0., 0., 0.)]*(6-len(row)))
                slopes.append(-slope if j % 2 else slope)
                notes.append(key)
        f, t, bridge, drive, damping = np.moveaxis(np.array(axes), 2, 0)
        stiffness, loss = poles(f, t, SUBSTEP)
        return cls(stiffness, loss, bridge, drive, damping, np.array(notes),
                   np.array(starts), np.array(slopes), np.array(data["unison_ports"][0])[notes])

    def response(self, omega, driver, receiver):
        damped = (self.notes != driver) & (self.notes != receiver)
        loss = self.loss + self.damping*damped[:, None]
        motion = np.zeros(len(self.notes), dtype=complex)
        # Four substeps per board frame. A port impulse sees all four
        # phase branches. The harmonic drive uses only the base frequency.
        for branch in range(4):
            a = np.tanh((omega*SUBSTEP + 1j*branch*np.pi/2)/2)
            s = 2.*a/SUBSTEP
            free = 1./(s+loss+self.stiffness/s)
            pickup = (self.bridge*free).sum(axis=1)
            shared = 1./(1.+self.unison*pickup)
            motion += (1.-a*a)*pickup*shared + .5*SUBSTEP*a*self.bridge.sum(axis=1)
            if branch == 0:
                drive = (1.-a)*(self.strike*free).sum(axis=1)*shared
        return (np.add.reduceat(self.slope**2*motion, self.starts),
                np.add.reduceat(self.slope*drive, self.starts)[driver])


@dataclass
class Board:
    shape: np.ndarray
    inverse_mass: np.ndarray
    stiffness: np.ndarray
    loss: np.ndarray
    springs: np.ndarray
    dampers: np.ndarray

    @classmethod
    def from_fields(cls, data):
        modes = np.array(data["board_mode"])
        if modes.shape != (212, 93):
            raise ValueError("expected 212 shared modes and 88 ports")
        stiffness, loss = poles(modes[:, 0], modes[:, 1], FRAME)
        return cls(modes[:, 5:], 1./modes[:, 2], stiffness, loss,
                   np.array(data["board_port_stiffness_profile_n_per_m"][0]),
                   np.array(data["board_ports"][0]))

    def mobility_matrix(self, omega, string_motion):
        a = np.tanh(.5*FRAME*omega)
        s = 2.*a/FRAME
        mobility = (1.-a*a)/(s+self.loss+self.stiffness/s) + .5*FRAME*a
        weights = self.shape.T*self.inverse_mass
        jump = weights@self.shape
        # The port impulses are applied in ascending key order in the solver.
        ordered = .5*FRAME*(np.tril(jump, -1)-np.triu(jump, 1))
        compliance = 1./(self.dampers+self.springs/s)
        return (weights*mobility)@self.shape + ordered + np.diag(compliance+string_motion)


def estimate(network, boards, dispersion, driver, receiver, order):
    if not 21 <= driver < receiver <= 108 or receiver-driver not in (12, 19) or order not in (1, 2):
        raise ValueError("expected a keyboard octave or twelfth and order one or two")

    def frequency(note, number):
        b = dispersion[note-21]
        return 440.*2.**((note-69)/12.)*number*math.sqrt((1.+b*number**2)/(1.+b))

    start = frequency(receiver, order)
    end = frequency(driver, order*(2 if receiver-driver == 12 else 3))
    i, j = driver-21, receiver-21
    power = np.zeros(2)
    for mix, offset in OFFSETS:
        omega = 3.+2j*np.pi*((1.-mix)*start+mix*end+offset)
        motion, excitation = network.response(omega, i, j)
        force = np.zeros(88, dtype=complex)
        force[i] = excitation
        for index, board in enumerate(boards):
            response = np.linalg.solve(board.mobility_matrix(omega, motion), force)
            power[index] += abs(response[j])**2
    if not np.isfinite(power).all() or min(power) <= 0:
        raise ValueError("no finite force response")
    return 10.*math.log10(power[1]/power[0])


def compare(intervals=PRIMARY+OTHER):
    trial = runpy.run_path(str(FIXTURE))
    original = trial["PARENT"]["PARENT"]["build"]()
    adjusted = trial["build"]()
    reference = fields(original)
    strings = Strings.from_fields(reference)
    boards = (Board.from_fields(reference), Board.from_fields(fields(adjusted)))
    dispersion = [row[2] for row in reference["string"]]
    # As in the design study, the E2 compensation happens after this
    # comparison. Both matrices use the original V36 tuning.
    pairs = [dict(driver=n, receiver=r, gainDb=[
        estimate(strings, boards, dispersion, n, r, order) for order in (1, 2)
    ]) for n, r in intervals]
    return dict(referenceSha256=sha256(original).hexdigest(), profileSha256=sha256(adjusted).hexdigest(),
                rateHz=48000, offsets=OFFSETS, intervals=pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = compare()
    with args.output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
