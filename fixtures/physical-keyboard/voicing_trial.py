"""Apply a shared stereo radiation map to the midpoint touch trial."""

import argparse
import csv
import math
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
PICKUPS = HERE / "voicing-pickups.csv"


def project(row, observer, pickup):
    modes = [float(cell) for cell in row.split(",")]
    if len(pickup) != 4 or pickup[0] != observer or float(pickup[1]) != modes[0]:
        raise ValueError("pickup does not match oscillator")
    left, right = map(float, pickup[2:])
    if not (math.isfinite(left) and math.isfinite(right)):
        raise ValueError("invalid pickup")
    if observer == "board":
        # q' = scale*q. Divide both the force and observation projections by
        # scale and the modal mass by scale² to preserve the port response.
        scale = max(1., abs(left)/.965, abs(right)/.965)
        modes[2] /= scale**2
        modes[3:5] = left, right
        modes[3:] = [x/scale for x in modes[3:]]
        if modes[2] < 1e-5:
            raise ValueError("normalized mass below the board limit")
    elif observer == "hammer" and max(abs(left), abs(right)) <= .001:
        modes[2:4] = left, right
    else:
        raise ValueError("invalid contact pickup")
    return ",".join(f"{v:.12g}" for v in modes)


def apply_pickups(base, path, instrument_id, *, contact_modes=40):
    with path.open(encoding="ascii", newline="") as source:
        reader = csv.reader(source)
        if next(reader, None) != ["observer", "frequencyHz", "left", "right"]:
            raise ValueError("invalid pickup header")
        pickups = list(reader)
    if len(pickups) != 198 + contact_modes:
        raise ValueError(f"expected 198 board and {contact_modes} contact pickups")
    rows = []
    board = hammer = 0
    for line in base.decode("ascii").splitlines():
        field, _, value = line.partition("=")
        if field == "instrument_id":
            line = "instrument_id=" + instrument_id
        elif field == "board_mode":
            if board >= 14:
                line = field + "=" + project(value, "board", pickups[board-14])
            board += 1
        elif field == "hammer_radiation_mode":
            line = field + "=" + project(value, "hammer", pickups[198+hammer])
            hammer += 1
        rows.append(line)
    if (board, hammer) != (212, contact_modes):
        raise ValueError("unexpected oscillator counts in voicing trial")
    return ("\n".join(rows) + "\n").encode("ascii")


def build():
    base = runpy.run_path(str(HERE / "touch_trial.py"))["build"](midpoint=True)
    return apply_pickups(base, PICKUPS, "development-88-listening-k2")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = build()
    with args.output.open("xb") as stream:
        stream.write(data)
