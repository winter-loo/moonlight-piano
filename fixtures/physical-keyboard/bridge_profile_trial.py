"""Redistribute the driving-point mobility using two smooth modal mass profiles."""
import argparse
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
PARENT = runpy.run_path(str(HERE / "upper_mobility_trial.py"))
blend = PARENT["blend"]
KNOTS_HZ = (105, 170, 245, 330, 430, 525, 620, 710, 840, 985)
# Relative change of inverse modal mass at the eight interior knots.
PROFILES = (
    (.1189, .2044, .3697, .2701, .1487, .1753, .0895, -.0260),
    (.1036, .3784, .3229, .3927, .4644, -.0073, .4281, .3537),
)


def scale(frequency, profile):
    weights = [blend(lo, mid, frequency) * (1. - blend(mid, hi, frequency))
               for lo, mid, hi in zip(KNOTS_HZ, KNOTS_HZ[1:], KNOTS_HZ[2:])]
    return 1. + sum(c*w for c, w in zip(profile, weights, strict=True))


def build():
    rows = []
    count = 0
    for line in PARENT["build"]().decode("ascii").splitlines():
        key, _, value = line.partition("=")
        if key == "instrument_id":
            line = "instrument_id=development-88-mobile-v40"
        elif key == "board_mode":
            parts = value.split(",")
            factor = scale(float(parts[0]), PROFILES[int(count >= 14)])
            if factor != 1.:
                parts[2:5] = [f"{float(x)/factor:.12g}" for x in parts[2:5]]
                line = key + "=" + ",".join(parts)
            count += 1
        elif key == "unloaded_tuning_cents":
            values = value.split(",")
            values[40-21] = f"{float(values[40-21])+1.247:.12g}"
            line = key + "=" + ",".join(values)
        rows.append(line)
    if count != 212:
        raise ValueError("expected two mode families of 14 and 198")
    return ("\n".join(rows) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("xb") as handle:
        handle.write(build())
