"""Build the opt-in contact and soundboard experiment from the resonance control."""

import argparse
import csv
import math
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
KEYS = range(21, 109)
VARIANTS = ("combined", "felt", "board", "without-contact-radiation", "balanced")
BOARD_GAIN = 90.0
TRIM = 9.0

# Ratios against the polarized sustain pack. Positive mechanical quantities
# interpolate in log space so that adjacent semitones change by a fixed ratio.
STIFFNESS = [(21, 3.2), (36, 2.15), (44, .95), (52, .33), (60, .50), (68, .238),
             (76, .51), (84, .88), (88, 1.)]
LOSS = [(21, .38), (36, .54), (44, .77), (52, .98), (60, 1.06), (68, .92), (76, .96), (84, 1.)]
POSITION = [(21, .78), (36, .82), (44, 1.06), (52, 1.12), (60, 1.115), (68, 1.17), (78, 1.)]
DECAY = [(60, 1.), (68, .76), (76, .55), (84, .78), (90, 1.)]
PORTS = [(21, .4), (36, .6), (44, .68), (52, .83), (60, 1.), (68, 1.3),
         (76, 1.7), (84, 2.5), (96, 3.4), (108, 4.)]
CONTACT = [(21, .69), (36, .87), (44, .93), (52, 1.), (60, 1.), (68, .90),
           (76, .70), (84, .52), (96, .135), (108, .006)]
CONTACT_HZ = (65, 83, 119, 149, 168, 204, 239, 289, 351, 414, 513, 638, 713, 847, 936, 1072,
              1286, 1419, 1595, 1735, 1907, 2129, 2383, 2602, 2826, 3034, 3297, 3598, 3912,
              4326, 4687, 5095, 5567, 6092, 6511, 7140, 7713, 8395, 9132, 9972)


def curve(note, anchors, *, linear=False):
    if note <= anchors[0][0]:
        return anchors[0][1]
    for (lo, x), (hi, y) in zip(anchors, anchors[1:]):
        if note <= hi:
            t = (note - lo) / (hi - lo)
            return x + t*(y-x) if linear else x*(y/x)**t
    return anchors[-1][1]


def row(field, *values):
    return field + "=" + ",".join(f"{v:.12g}" if isinstance(v, float) else str(v) for v in values)


def order_weight(n):
    return .22*n / math.sqrt(1 + (n/20)**4)


def panel_modes(balanced):
    # Aperiodic spacings above the original 14-mode board. The spatial wave
    # number follows bending-wave dispersion. Every shape drives both ways.
    with (HERE / "attack-pickups.csv").open(encoding="ascii", newline="") as source:
        table = csv.DictReader(source)
        pair = ("balancedLeft", "balancedRight") if balanced else ("left", "right")
        pickups = [(float(row["frequencyHz"]), float(row[pair[0]]), float(row[pair[1]]))
                   for row in table]
    if len(pickups) != 198:
        raise ValueError("expected one stereo pickup for each of 198 additional board modes")
    hz = 58.
    ports = [curve(note, PORTS, linear=True)**.05 for note in KEYS]
    for j, (frequency, left, right) in enumerate(pickups):
        if not math.isclose(hz, frequency, rel_tol=1e-10):
            raise ValueError("pickup does not match panel frequency")
        if not (math.isfinite(left) and math.isfinite(right)):
            raise ValueError("non-finite panel pickup")
        eta = .026*(1 + .17*math.cos(j*math.sqrt(2)*math.tau))
        t60 = min(.55, math.log(1000)/(math.pi*hz*eta))
        k = math.tau*math.sqrt(hz/64)*.67
        theta = ((j+693)*math.sqrt(3) % 1)*math.pi + 2.61
        phase = math.tau*((j+99)*math.sqrt(2) % 1)
        shapes = []
        for i, aperture in enumerate(ports):
            x = (i/87 - .5)*1.30
            y = .055 + .32*x*x - .035*x
            shapes.append(aperture*math.sin(k*math.cos(theta)*x + k*math.sin(theta)*y + phase))
        # Coordinate normalization preserves shape_i * shape_j / mass and
        # pickup * shape_i / mass, including at the virtual microphone.
        scale = max(1., abs(left)/.94, abs(right)/.94, *map(abs, shapes))
        yield row("board_mode", hz, t60, .30/scale**2, left/scale, right/scale,
                  *(x/scale for x in shapes))
        phi = math.tau*((j+99)*((math.sqrt(5)-1)/2) % 1)
        hz += 17.56*max(1., hz/1080)**.54*(1 + .27*math.cos(phi))


def contact_modes(balanced):
    # Effective pressure from the reaction at the hammer. Two broad radiation
    # regions share the actual force, including its velocity-dependent duration.
    bass, treble, exponent, cutoff = ((.73, 1.07, 1.35, 4650) if balanced
                                     else (1.2, 1.15, 1.9, 5600))
    for j, hz in enumerate(CONTACT_HZ):
        t60 = .156*(hz/100)**(-.45)*(1 + .16*math.sin(j*1.43+2))
        angle = math.pi*math.sqrt(3)*j + 2
        mid = math.cos(angle)
        side = math.sin(angle)*min(.52, .25*(hz/320)**.36)
        lower = bass/math.sqrt(1 + (hz/235)**4)
        upper = treble*(hz/1400)**exponent/math.sqrt((1 + (900/hz)**4)*(1 + (hz/cutoff)**6))
        gain = TRIM*.0022*(lower+upper)/(math.tau*150)
        k = 1.45*math.cos(math.sqrt(5)*j)*.5*math.pi*math.sqrt(hz/350)
        projection = [curve(note, CONTACT, linear=True)*math.cos(k*(note-60)/87) for note in KEYS]
        yield row("hammer_radiation_mode", hz, t60, (mid+side)*gain, (mid-side)*gain, *projection)


def build(variant="combined"):
    if variant not in VARIANTS:
        raise ValueError(f"unknown trial {variant}")
    control = runpy.run_path(str(HERE / "radiation_trial.py"))["build"](resonance=True)
    header, *lines = control.decode("ascii").splitlines()
    panel = variant != "felt"
    felt = variant != "board"
    combined = panel and felt
    balanced = variant == "balanced"
    pad = .668 if balanced else .746
    damper = [(40, 1.), (52, pad), (68, pad), (76, 1.)]
    rows = [header]
    order = 0
    for line in lines:
        field, value = line.split("=", 1)
        cells = value.split(",")
        if field == "instrument_id":
            line = "instrument_id=development-88-attack-v1" + ("" if variant == "combined" else "-"+variant)
        elif field == "felt" and felt:
            note, stiffness, loss = cells
            n = int(note)
            ratio = curve(n, STIFFNESS)
            line = row(field, n, float(stiffness)*ratio, float(loss)*ratio**.75*curve(n, LOSS))
        elif field == "string" and felt:
            n = int(cells[0])
            cells[4] = float(cells[4])*curve(n, POSITION)
            if combined:
                cells[3] = float(cells[3])*curve(n, DECAY)
            line = row(field, *cells)
        elif field == "damper" and combined:
            line = row(field, cells[0], float(cells[1])*curve(int(cells[0]), damper))
        elif field == "output_gain" and panel:
            line = row(field, float(value)*TRIM*.084*(.79 if balanced else 1.))
        elif field == "partial" and panel:
            order += 1
            line = row(field, cells[0], order_weight(order))
            if combined and order == 16:
                rows.append(line)
                for n in range(17, 25):
                    rows.append(row(field, 6/n**.52, order_weight(n)))
                counts = [round(curve(n, [(44, 24), (50, 20), (54, 16)], linear=True)) for n in KEYS]
                line = row("partial_counts", *counts)
        elif field == "board_output_gain" and panel:
            line = row(field, BOARD_GAIN)
        elif field == "board_mode" and panel:
            for j in (3, 4):
                cells[j] = float(cells[j])*.34*.093*TRIM/BOARD_GAIN
            line = row(field, *cells)
        rows.append(line)
    if panel:
        rows.extend(panel_modes(balanced))
    if variant in ("combined", "balanced"):
        rows.extend(contact_modes(balanced))
    return ("\n".join(rows) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, default="combined")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    payload = build(args.variant)
    with args.output.open("xb") as output:
        output.write(payload)
