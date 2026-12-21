"""Build paired projections with the same contact readout and different spring compensation."""

import argparse
import math
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
SUSTAIN = runpy.run_path(str(HERE / "sustain_trial.py"))
fmt = SUSTAIN["fmt"]
curve = SUSTAIN["curve"]
PROJECTIONS = {"register": "r3", "body": "p12"}
VARIANTS = ("uniform", "loaded", *PROJECTIONS)
COUPLING = ((21, .20), (33, .27), (48, .69), (56, 1.), (70, 1.),
            (80, .64), (92, .32), (108, .24))


def contact_modes():
    # Additional poles observe the reaction force. They neither feed the
    # bridge nor inject another note-on when the hammer leaves the strings.
    for i in range(24):
        hz = round(103.*(5320./103.)**((i + .29*math.sin(2.408*i))/23), 1)
        t60 = .405*(hz/300.)**(-.23)*(1. + .23*math.cos(1.609*i + .76))
        wave = math.pi*math.sqrt(hz/245.)
        projection = [
            (.93 - .22*max(0, (50-n)/29))*math.sin(.6 + i*2.2681 + wave*(n-60)/87)
            * curve(n, COUPLING)
            for n in SUSTAIN["NOTES"]
        ]
        yield "hammer_radiation_mode=" + ",".join(map(fmt, (hz, t60, 0., 0., *projection)))


def build(variant="loaded"):
    if variant not in VARIANTS:
        raise ValueError("unknown loading trial")
    modes = ("\n".join(contact_modes()) + "\n").encode("ascii")
    if variant in PROJECTIONS:
        base = SUSTAIN["build"]("compensated") + modes
        return SUSTAIN["apply_pickups"](base, HERE / f"{variant}-pickups.csv",
                                        f"development-88-voicing-{PROJECTIONS[variant]}",
                                        contact_modes=64)
    base = SUSTAIN["build"]("selective") + modes
    uniform = SUSTAIN["apply_pickups"](base, HERE / "loaded-pickups.csv",
                                       "development-88-voicing-z13", contact_modes=64)
    if variant == "uniform":
        return uniform
    return SUSTAIN["compensate"](uniform, "development-88-loaded-r1")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, default="loaded")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = build(args.variant)
    with args.output.open("xb") as stream:
        stream.write(data)
