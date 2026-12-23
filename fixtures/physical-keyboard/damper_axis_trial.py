"""Generate a matched pair for testing damper loss on the second string axis."""
import argparse
import math
from pathlib import Path
import runpy

PARENT = runpy.run_path(str(Path(__file__).with_name("bridge_profile_trial.py")))


def shoulder(lo, hi, key):
    x = min(1., max(0., (key - lo) / (hi - lo)))
    return x * x * (3. - 2. * x)


def build(trial):
    rows = []
    for line in PARENT["build"]().decode("ascii").splitlines():
        field, _, value = line.partition("=")
        if field == "instrument_id":
            name = "axis-v45" if trial else "felt-j44"
            line = "instrument_id=development-88-" + name
        elif field == "felt":
            n, stiffness, loss = map(float, value.split(","))
            weight = shoulder(32, 48, n) * (1. - shoulder(68, 85, n))
            if weight > 0:
                scale = math.exp(math.log(.125) * weight)
                line = f"felt={int(n)},{stiffness*scale:.12g},{loss*scale**.75:.12g}"
        rows.append(line)
        if trial and field == "damper":
            key, strength = value.split(",")
            if float(strength) > 0:
                rows.append(f"secondary_damper_ratio={key},0.35")
    return ("\n".join(rows) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--trial", type=Path, required=True)
    args = parser.parse_args()
    for path, trial in [(args.control, False), (args.trial, True)]:
        with path.open("xb") as handle:
            handle.write(build(trial))
