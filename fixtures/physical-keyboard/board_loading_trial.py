"""Redistribute the loaded board response across two broad frequency bands."""
import argparse
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
PARENT = runpy.run_path(str(HERE / "loaded_release_trial.py"))
# Each row is (mode count, low mass ratio, upper mass ratio, upper T60 ratio).
FAMILIES = ((14, .68, 1.22, .95), (198, .62, .48, 1.08))


def blend(start, end, frequency):
    t = min(1., max(0., (frequency - start) / (end - start)))
    return t*t*(3. - 2.*t)


def mode(line, index):
    fields = line.removeprefix("board_mode=").split(",")
    if len(fields) != 93:
        raise ValueError("expected a mode with 88 bridge positions")
    frequency, duration, mass, left, right, *shape = map(float, fields)
    original = index < FAMILIES[0][0]
    _, low, high, tail = FAMILIES[0 if original else 1]
    band = blend(105., 212., frequency) * (1. - blend(780., 1180., frequency))
    if band == 0.:
        return line
    upper = blend(295., 460., frequency)
    inertia = 1. + band * (low + upper*(high - low) - 1.)
    timing = 1. + band * ((1. + upper*(tail - 1.)) - 1.)
    if timing != 1.:
        fields[1] = f"{duration*timing:.12g}"
    # Scale the pressure pickup with the mass so left/mass and right/mass
    # remain constant. String feedback still uses the new board motion.
    if inertia != 1.:
        fields[2:5] = [f"{x*inertia:.12g}" for x in (mass, left, right)]
    if not original and upper > 0.:
        # Contract the sampled coordinate around C4. Force and velocity use
        # the same interpolated shape at every string termination.
        for i, value in enumerate(shape):
            point = 39. + .98*(i - 39.)
            j = int(point)
            sample = shape[j] + (point-j)*(shape[j+1] - shape[j])
            fields[i+5] = f"{value + upper*band*(sample-value):.12g}"
    return "board_mode=" + ",".join(fields)


def build():
    output = []
    index = 0
    for line in PARENT["build"]().decode("ascii").splitlines():
        if line.startswith("instrument_id="):
            line = "instrument_id=development-88-shelf-v36"
        elif line.startswith("board_mode="):
            line = mode(line, index)
            index += 1
        output.append(line)
    if index != sum(row[0] for row in FAMILIES):
        raise ValueError("unexpected board basis")
    return ("\n".join(output) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("xb") as handle:
        handle.write(build())
