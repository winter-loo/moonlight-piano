"""Generate controlled variations of the low hammer radiation and polarization split."""

import argparse
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
NAMES = ("body", "pressure", "polarization")


def ramp(a, b, x):
    u = max(0., min(1., (x-a)/(b-a)))
    return u*u*(3.-2.*u)


def pressure(line):
    frequency, t60, left, right, *drive = map(float, line.split("=")[1].split(","))
    if len(drive) != 88:
        raise ValueError("expected a pressure weight per key")
    low = 1.-ramp(.9*230, 1.1*230, frequency)
    if low == 0.:
        return line
    late = ramp(.19, .37, t60)
    middle = (1.-late)*.28 + late*.80
    treble = (1.-late)*.79 + late*1.92

    def gain(n):
        m = ramp(40., 58., n)*(1.-ramp(72., 85., n))
        h = ramp(76., 100., n)
        return 1.+low*((middle-1.)*m+(treble-1.)*h)

    gains = [gain(n) for n in range(21, 109)]
    # Keep each force weight bounded by transferring common gain to the pickup.
    scale = max(1., max(gains))
    duration = t60*(1.+low*((1.-late)+late*1.15-1.))
    weights = [x*g/scale for x, g in zip(drive, gains)]
    values = [frequency, duration, left*scale, right*scale, *weights]
    return "hammer_radiation_mode="+",".join(f"{v:.12g}" for v in values)


def narrow_split(line):
    fields = line.split(",")
    note = int(fields[0].split("=")[1])
    fraction = ramp(44., 57., note)*(1.-ramp(65., 78., note))
    if fraction:
        fields[4] = f"{float(fields[4])*(1.-.8*fraction):.12g}"
    return ",".join(fields)


def build(variant):
    if variant not in NAMES:
        raise ValueError("unknown pressure variant")
    body = runpy.run_path(str(HERE / "loaded_trial.py"))["build"]("body")
    apply = runpy.run_path(str(HERE / "damper_trial.py"))["apply_contact"]
    data = apply(body, "register", "development-88-damper-f12")
    if variant == "body":
        return data
    rows = []
    for line in data.decode("ascii").splitlines():
        if line.startswith("instrument_id="):
            tag = "lp5" if variant == "pressure" else "lp6"
            line = "instrument_id=development-88-pressure-"+tag
        elif line.startswith("hammer_radiation_mode="):
            line = pressure(line)
        elif line.startswith("course=") and variant == "polarization":
            line = narrow_split(line)
        rows.append(line)
    return ("\n".join(rows)+"\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=NAMES, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build(args.variant)
    with args.output.open("xb") as stream:
        stream.write(result)
