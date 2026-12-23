"""Lift the upper bridge mobility while preserving the pickup per unit mass."""
import argparse
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
PARENT = runpy.run_path(str(HERE / "board_loading_trial.py"))
blend = PARENT["blend"]


def build():
    before = PARENT["PARENT"]["build"]().decode("ascii").splitlines()
    current = PARENT["build"]().decode("ascii").splitlines()
    result = []
    for original, line in zip(before, current, strict=True):
        if line.startswith("instrument_id="):
            line = "instrument_id=development-88-mobility-v39"
        elif line.startswith("board_mode="):
            fields = line[11:].split(",")
            frequency, _, mass, left, right = map(float, fields[:5])
            prior = original[11:].split(",")
            if not original.startswith("board_mode=") or float(prior[0]) != frequency:
                raise ValueError("board modes differ between parents")
            band = blend(720., 1120., frequency) * (1. - blend(2450., 3900., frequency))
            if band > 0.:
                # Use the unmodified mass as the anchor so the two transitions
                # overlap without multiplying both reductions in the same band.
                target = .10 * float(prior[2])
                scale = 1. + band * (min(target / mass, 1.) - 1.)
                fields[2:5] = [f"{z*scale:.12g}" for z in (mass, left, right)]
                line = "board_mode=" + ",".join(fields)
        result.append(line)
    return ("\n".join(result) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("xb") as handle:
        handle.write(build())
