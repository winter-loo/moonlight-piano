"""Build a keyboard trial with a revised strike line and light-contact felt spring."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent


def blend(note, lo, hi):
    t = min(1., max(0., (note - lo) / (hi - lo)))
    return t*t*(3 - 2*t)


def strike_ratio(note, original):
    # The old strike line crosses a node of the seventh partial in the middle
    # register. Keep the new line moving across keys to avoid a fixed null.
    weight = blend(note, 36, 44) * (1 - blend(note, 61, 78))
    proposed = 1 / (8.23 + .010*(note - 60))
    return original*(1 - weight) + proposed*weight


def stiffness(note, cents, mass):
    # At small compression, a hammer against a rigid support has a half-period
    # of pi*sqrt(m/k). Approach one string period by MIDI 78.
    pitch = 440 * 2**((note - 69 + cents*.01)/12)
    weight = blend(note, 60, 78) * (1 + .25*blend(note, 90, 106))
    return mass*(math.pi * pitch)**2 * weight


def build(*, midpoint=False):
    base = runpy.run_path(str(HERE / "attack_trial.py"))["build"]("balanced")
    tuning = json.loads((HERE / "touch-tuning.json").read_bytes())
    if sha256(base).hexdigest() != tuning["basePackSha256"]:
        raise ValueError("unloaded tuning belongs to a different instrument")
    output = []
    springs = []
    for line in base.decode("ascii").splitlines():
        field, _, value = line.partition("=")
        cells = value.split(",")
        if field == "instrument_id":
            line = "instrument_id=development-88-touch-v1" + ("-midpoint" if midpoint else "")
        elif field == "string":
            n = int(cells[0])
            if 36 < n < 78:
                cells[4] = f"{strike_ratio(n, float(cells[4])):.12g}"
                line = field + "=" + ",".join(cells)
            k = stiffness(n, float(cells[1]), float(cells[5]))
            if k:
                springs.append(f"felt_linear_n_per_m={n},{k:.12g}")
        elif field == "damper":
            n = int(cells[0])
            weight = blend(n, 44, 55) * (1 - blend(n, 65, 72))
            if weight:
                strength = float(cells[1]) * (.650/.668)**weight
                line = f"damper={n},{strength:.12g}"
        elif field == "unloaded_tuning_cents":
            for key, delta in tuning["offsetCentsByMidiNote"].items():
                n = int(key)
                if str(n) != key or not 21 <= n <= 108 or not math.isfinite(delta):
                    raise ValueError("invalid tuning offset")
                corrected = float(cells[n-21]) + delta
                if not -100 <= corrected <= 100:
                    raise ValueError("unloaded tuning out of range")
                cells[n-21] = f"{corrected:.12g}"
            line = field + "=" + ",".join(cells)
        output.append(line)
    if midpoint:
        output.append("board_pickup=midpoint-velocity-v1")
    return ("\n".join(output + springs) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--midpoint", action="store_true",
                        help="observe board velocity at the midpoint of the free step")
    args = parser.parse_args()
    data = build(midpoint=args.midpoint)
    with args.output.open("xb") as output:
        output.write(data)
