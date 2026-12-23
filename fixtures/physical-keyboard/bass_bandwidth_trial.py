"""Raise the low-string modal cutoff with an optional smooth hammer profile."""
import argparse
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
PARENT = runpy.run_path(str(HERE / "resistive_decay_trial.py"))
WEIGHT = runpy.run_path(str(HERE / "attack_trial.py"))["order_weight"]
# Interpolate counts linearly, keeping every order in the original pack.
ORDERS = ((21, 96), (24, 72), (30, 57), (36, 48), (42, 38),
          (48, 30), (54, 21), (60, 16))

# MIDI, cubic stiffness and damping ratios, linear stiffness in N/m,
# strike-position ratio. A zero linear term leaves cubic-only contact.
FELT = (
    (28, 1., 1., 0., 1.),
    (34, 1.9, 1.15, 0., 1.04),
    (42, 1.6, 1.1, 12500., 1.),
    (48, 1.9, 1.14, 18000., .985),
    (54, 1.05, 1., 0., 1.),
    (60, 1., 1., 0., 1.),
)


def extend(parent):
    result = []
    partials = 0
    for line in parent.decode("ascii").splitlines():
        name, _, data = line.partition("=")
        if name == "instrument_id":
            line = "instrument_id=development-88-register-v31"
        elif name == "partial":
            partials += 1
        elif name == "partial_counts":
            counts = list(map(int, data.split(",")))
            if len(counts) != 88 or partials != 32:
                raise ValueError("expected the 32-order parent with 88 counts")
            for (a, lo), (b, hi) in zip(ORDERS, ORDERS[1:]):
                for note in range(a, b + 1):
                    count = round(lo + (hi - lo) * (note - a) / (b - a))
                    counts[note - 21] = max(counts[note - 21], count)
            for order in range(partials + 1, max(counts) + 1):
                result.append(f"partial={6. / order**.52:.12g},{WEIGHT(order):.12g}")
            line = "partial_counts=" + ",".join(map(str, counts))
        result.append(line)
    return ("\n".join(result) + "\n").encode("ascii")


def hammer(parent, blend=None):
    result = []
    linear = {}
    for line in parent.decode("ascii").splitlines():
        name, _, data = line.partition("=")
        if name == "instrument_id":
            line = "instrument_id=development-88-register-v32"
        elif name in ("string", "felt", "felt_linear_n_per_m"):
            values = data.split(",")
            note = int(values[0])
            if FELT[0][0] < note < FELT[-1][0]:
                stiff, damp, spring, position = PARENT["profile"](note, FELT)
                if blend is not None:
                    fraction, = PARENT["profile"](note, blend)
                    stiff = 1. + (stiff - 1.) * fraction
                    damp = 1. + (damp - 1.) * fraction
                    spring *= fraction
                    position = 1. + (position - 1.) * fraction
                if name == "felt_linear_n_per_m":
                    raise ValueError("unexpected linear contact in the bass register")
                if name == "felt":
                    values[1] = f"{float(values[1]) * stiff:.12g}"
                    values[2] = f"{float(values[2]) * damp:.12g}"
                    if spring:
                        linear[note] = spring
                else:
                    values[4] = f"{float(values[4]) * position:.12g}"
                line = name + "=" + ",".join(values)
        result.append(line)
    for note, spring in sorted(linear.items()):
        result.append(f"felt_linear_n_per_m={note},{spring:.12g}")
    return ("\n".join(result) + "\n").encode("ascii")


def build(variant="orders"):
    body = extend(PARENT["build"]("concert"))
    if variant == "orders":
        return body
    if variant == "contact":
        return hammer(body)
    raise ValueError("unknown bandwidth condition")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=("orders", "contact"), default="orders")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("xb") as handle:
        handle.write(build(args.variant))
