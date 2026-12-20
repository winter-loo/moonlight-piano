"""Generate opt-in end-slope and register-dependent bridge loading trials."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
NOTES = range(21, 109)
LIMIT = 4
SPRING = 50
PITCH = ((21, 1.3), (32, 1.7), (33, .3), (40, 1.35), (48, 1.3), (60, .86),
         (72, 1.), (84, .45), (96, .2), (108, 0.))
PICKUP_DB = ((50, 12), (85, 12), (140, 11), (260, 8), (460, 4), (700, 2.6),
             (1250, 1.8), (3000, 1), (5500, 0))
VARIANTS = {"initial": "w0", "damped": "w35", "tuned": "w1"}


def curve(x, knots):
    if x <= knots[0][0]:
        return knots[0][1]
    for (a, y), (b, z) in zip(knots, knots[1:]):
        if x <= b:
            return y + (z - y)*(x - a)/(b - a)
    return knots[-1][1]


def load_terms(rows):
    mass = {n: 0. for n in NOTES}
    hz = {}
    for line in rows:
        field, _, value = line.partition("=")
        cells = value.split(",")
        if field == "course":
            mass[int(cells[0])] += float(cells[3])
        elif field == "string":
            n = int(cells[0])
            hz[n] = 440 * 2**((n - 69 + float(cells[1])/100) / 12)
    if set(hz) != set(NOTES) or min(mass.values()) <= 0:
        raise ValueError("incomplete string scale")
    stiffness = {}
    shifts = {}
    for n in NOTES:
        # Approximate the fundamental load using total course mass. Keep the
        # extra port stiffness below 1.2% of this scale even in the bass.
        k = mass[n]*(2*math.pi*hz[n])**2
        stiffness[n] = min(400., SPRING + .012*k)
        shifts[n] = 600 * math.log2(1 - (stiffness[n]-SPRING)/k)
    return stiffness, shifts


def rounded(x):
    return float(f"{x:.12g}")


def build(variant="tuned"):
    base = runpy.run_path(str(HERE / "voicing_trial.py"))["build"]()
    blend = runpy.run_path(str(HERE / "touch_trial.py"))["blend"]
    rows = base.decode("ascii").splitlines()
    stiffness, shifts = load_terms(rows)
    offsets = {}
    if variant == "tuned":
        tuning = json.loads((HERE / "bridge-tuning.json").read_bytes())
        if sha256(build("damped")).hexdigest() != tuning["basePackSha256"]:
            raise ValueError("incompatible bridge calibration")
        offsets = tuning["offsetCentsByMidiNote"]
        if not set(offsets) <= set(map(str, NOTES)) or any(not math.isfinite(v) for v in offsets.values()):
            raise ValueError("invalid bridge offset")
    trim = SPRING/stiffness[60]/LIMIT**.65
    curve_hz = [(math.log(f), db) for f, db in PICKUP_DB]
    out = []
    for line in rows:
        field, _, value = line.partition("=")
        cells = value.split(",")
        if field == "instrument_id":
            line = "instrument_id=development-88-port-" + VARIANTS[variant]
        elif field == "board_port_stiffness_n_per_m":
            if float(value) != SPRING:
                raise ValueError("unexpected reference stiffness")
            out.append("board_port_stiffness_profile_n_per_m=" + ",".join(f"{stiffness[n]:.12g}" for n in NOTES))
            line = f"board_slope_limit={LIMIT}"
        elif field == "board_mode":
            hz = float(cells[0])
            gain = 10**(curve(math.log(hz), curve_hz)/20) / math.sqrt(1 + (hz/1920)**2)
            for i in (3, 4):
                cells[i] = f"{rounded(float(cells[i])*trim)*gain:.12g}"
                if not -1 <= float(cells[i]) <= 1:
                    raise ValueError("out-of-range pickup")
            line = field + "=" + ",".join(cells)
        elif field == "unloaded_tuning_cents":
            if len(cells) != len(NOTES):
                raise ValueError("incomplete unloaded tuning")
            for i, n in enumerate(NOTES):
                # Preserve each development stage's serialized precision.
                x = rounded(float(cells[i])+shifts[n])
                y = rounded(x+curve(n, PITCH)) + offsets.get(str(n), 0.)
                if not -100 <= y <= 100:
                    raise ValueError("unloaded pitch out of range")
                cells[i] = f"{y:.12g}"
            line = field + "=" + ",".join(cells)
        elif field == "damper" and variant != "initial":
            n = int(cells[0])
            weight = blend(n, 41, 55)*(1-blend(n, 65, 74))
            line = f"damper={n},{float(cells[1])*1.35**weight:.12g}"
        out.append(line)
    return ("\n".join(out) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, default="tuned")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    data = build(args.variant)
    with args.output.open("xb") as stream:
        stream.write(data)
