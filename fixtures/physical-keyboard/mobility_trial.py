"""Compare passive board loading, pickup balance and unloaded string tuning."""

import argparse
from dataclasses import dataclass
import math
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Trial:
    identifier: str
    mass: float
    resistance: float
    pickup: float
    frequency: float = 1.
    decay: float = 1.
    span: float = 1.


TRIALS = {
    "lighter": Trial("duet-u43", .44, .40, .41),
    "loaded": Trial("mobility-u46", .34, .50, .34*.94, .997, .94, .91),
}
VARIANTS = (*TRIALS, "balanced", "bass-correction", "touch")


def smooth(lo, hi, x):
    t = max(0., min(1., (x-lo)/(hi-lo)))
    return t*t*(3.-2.*t)


def band(x, a, b, c, d):
    return smooth(a, b, x)*(1.-smooth(c, d, x))


def mix(factor, strength):
    return 1.+strength*(factor-1.)


def projection(shapes, index, span):
    # Narrow the span about C4 without changing the order of bridge ports.
    position = 60.+span*(index+21-60.)
    lower = min(math.floor(position), 107)
    a, b = shapes[lower-21], shapes[lower-20]
    return a+(b-a)*(position-lower)


def mode(values, trial):
    hz, t60, mass, left, right, *shapes = map(float, values)
    if len(shapes) != 88:
        raise ValueError("incomplete board projection")
    strength = band(hz, 115., 230., 755., 1120.)
    if strength == 0.:
        return values
    gain = mix(trial.pickup, strength)
    fields = [hz*mix(trial.frequency, strength), t60*mix(trial.decay, strength),
              mass*mix(trial.mass, strength), left*gain, right*gain]
    for j, v in enumerate(shapes):
        fields.append(v+strength*(projection(shapes, j, trial.span)-v))
    return [f"{v:.12g}" for v in fields]


def rebalance(body):
    rows = []
    for line in body.decode("ascii").splitlines():
        if line.startswith("board_mode="):
            values = line.split("=", 1)[1].split(",")
            hz = float(values[0])
            # Two shared transitions on the loaded board. Only the stereo
            # observation changes, preserving all 88 reciprocal projections.
            gain = .90+.26*smooth(115., 230., hz)-.08*smooth(280., 465., hz)
            for i in (3, 4):
                values[i] = f"{float(values[i])*gain:.12g}"
            line = "board_mode="+",".join(values)
        elif line.startswith("instrument_id="):
            line = "instrument_id=development-88-mobility-u47"
        rows.append(line)
    return ("\n".join(rows)+"\n").encode("ascii")


def tune(body, offsets, identifier):
    rows = []
    for line in body.decode("ascii").splitlines():
        name, _, value = line.partition("=")
        if name == "unloaded_tuning_cents":
            values = value.split(",")
            if len(values) != 88:
                raise ValueError("incomplete unloaded tuning")
            for note, cents in offsets.items():
                if note not in range(21, 109):
                    raise ValueError("invalid tuning key")
                corrected = float(values[note-21])+cents
                if not -100. <= corrected <= 100.:
                    raise ValueError("invalid unloaded pitch")
                values[note-21] = f"{corrected:.12g}"
            line = name+"="+",".join(values)
        elif name == "instrument_id":
            line = name+"="+identifier
        rows.append(line)
    return ("\n".join(rows)+"\n").encode("ascii")


def touch(body):
    rows = body.decode("ascii").splitlines()
    for i, row in enumerate(rows):
        if row.startswith("instrument_id="):
            rows[i] = "instrument_id=development-88-touch-v8"
    for note in range(21, 109):
        soft = 8.*(1.-smooth(72, 80, note))
        rows.append(f"hammer_velocity_lift={note},{soft:.12g},8")
    return ("\n".join(rows)+"\n").encode("ascii")


def build(variant):
    if variant == "touch":
        return touch(build("balanced"))
    if variant == "bass-correction":
        return tune(build("balanced"), {34: 1.145}, "development-88-mobile-u48")
    if variant == "balanced":
        return rebalance(build("loaded"))
    trial = TRIALS[variant]
    body = runpy.run_path(str(HERE / "pressure_trial.py"))["build"]("body")
    header, *fields = body.decode("ascii").splitlines()
    rows = [header]
    for row in fields:
        name, _, text = row.partition("=")
        values = text.split(",")
        if name == "instrument_id":
            values = ["development-88-"+trial.identifier]
        elif name == "board_mode":
            values = mode(values, trial)
        elif name in ("board_ports", "low_order_loss_db_per_s"):
            if len(values) != 88:
                raise ValueError("incomplete register profile")
            for j, raw in enumerate(values):
                if name == "board_ports":
                    scale = mix(trial.resistance, band(j+21, 36., 47., 76., 89.))
                else:
                    scale = mix(.55, band(j+21, 60., 70., 76., 89.))
                if scale != 1.:
                    values[j] = f"{float(raw)*scale:.12g}"
        rows.append(name+"="+",".join(values))
    return ("\n".join(rows)+"\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    data = build(args.variant)
    with args.output.open("xb") as stream:
        stream.write(data)
