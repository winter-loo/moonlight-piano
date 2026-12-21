"""Add measured dispersion to the R3 development pack within each string register."""

import argparse
import json
from pathlib import Path
import runpy

import numpy as np
from scipy.interpolate import PchipInterpolator


HERE = Path(__file__).resolve().parent
LOADED = runpy.run_path(str(HERE / "loaded_trial.py"))
REGISTERS = (((24, 28, 32), 24, 32), ((36, 40, 44, 48), 33, 51), ((52, 56, 64), 52, 55))


def interpolate(anchors):
    curve = {}
    for keys, first, last in REGISTERS:
        b = np.asarray([anchors[n] for n in keys])
        if not np.all(np.isfinite(b)) or np.any(b <= 0.):
            raise ValueError("need finite positive stiffness")
        spline = PchipInterpolator(keys, np.log(b))
        for note in range(first, last+1):
            curve[note] = float(np.exp(spline(min(max(note, min(keys)), max(keys)))))
    return curve


def build():
    initial = json.loads((HERE / "disklavier-dispersion.json").read_bytes())
    measured = json.loads((HERE / "register-dispersion.json").read_bytes())
    if (initial["measurementSha256"] != measured["previousSha256"] or
            set(map(int, measured["anchors"])) != {28, 36, 40, 44, 48, 52}):
        raise ValueError("unexpected register anchors")
    anchors = {int(k): v for k, v in (initial["anchors"] | measured["anchors"]).items()}
    fitted = interpolate(anchors)
    rows = LOADED["build"]("register").decode("ascii").splitlines()
    for i, row in enumerate(rows):
        if row.startswith("instrument_id="):
            rows[i] = "instrument_id=development-88-register-b17"
        if row.startswith("string="):
            fields = row[7:].split(",")
            note = int(fields[0])
            if note in fitted:
                fields[2] = f"{fitted[note]:.12g}"
                rows[i] = "string=" + ",".join(fields)
    return ("\n".join(rows)+"\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = build()
    with args.output.open("xb") as stream:
        stream.write(data)
