"""Rebalance string decay and common losses on the loaded 88-key development pack."""
import argparse
import math
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
MOBILITY = runpy.run_path(str(HERE / "mobility_trial.py"))
PICKUPS = {
    "balanced": ("balanced-decay", "v21"),
    "projection": ("smooth-decay", "v25"),
    "concert": ("concert-decay", "v28"),
}
# MIDI note, absolute string decay multiplier, bridge resistance ratio,
# low-order loss correction (dB/s), unison resistance ratio.
SUPPORT = (
    (21, 6.8, .83, 0., 1.),
    (24, 9.3, .53, 0., .92),
    (30, 9.9, .35, 0., .71),
    (36, 9.1, .40, 0., 1.),
    (39, 5.4, .43, 0., .94),
    (42, 3.0, .48, 0., .77),
    (45, 2.38, .74, .5, .90),
    (48, 2.05, 1., 1.6, 1.04),
    (51, 2.14, 1., 0., 1.),
    (54, 2.30, .97, -1., 1.),
    (57, 2.61, 1., 0., 1.12),
    (60, 3.03, 1., 1.1, 1.74),
    (63, 2.36, .98, 0., 1.10),
    (66, 1.98, 1., 0., 1.),
    (69, 2.42, .91, 0., 1.),
    (72, 3.70, .88, -.5, 1.),
    (75, 4.05, .96, -.5, 1.),
    (78, 2.95, 1., 0., 1.),
    (81, 1.54, 1., -1.5, 1.),
    (84, 1.82, .94, -3.0, 1.),
    (87, 1.20, 1., -2.3, 1.),
    (90, .90, 1., -1.66, 1.),
    (93, .60, 1., -.75, 1.),
    (96, .53, 1., 0., 1.),
)


def profile(note, knots=SUPPORT):
    for (a, *left), (b, *right) in zip(knots, knots[1:]):
        if a <= note <= b:
            t = MOBILITY["smooth"](a, b, note)
            return tuple(x+(y-x)*t for x, y in zip(left, right, strict=True))
    raise ValueError("outside the calibration range")


def register(body):
    columns = {"board_ports": 1, "low_order_loss_db_per_s": 2, "unison_ports": 3}
    rows = []
    for row in body.decode("ascii").splitlines():
        field, _, payload = row.partition("=")
        values = payload.split(",")
        if field == "string":
            note = int(values[0])
            if note <= SUPPORT[-1][0]:
                values[3] = f"{profile(note)[0]:.12g}"
                row = field+"="+",".join(values)
        if field in columns:
            if len(values) != 88:
                raise ValueError("incomplete loss profile")
            for note in range(SUPPORT[0][0], SUPPORT[-1][0]+1):
                value = float(values[note-21])
                delta = profile(note)[columns[field]]
                adjusted = value+delta if field == "low_order_loss_db_per_s" else value*delta
                if adjusted < 0.:
                    raise ValueError("negative resistance or damping")
                if adjusted != value:
                    values[note-21] = f"{adjusted:.12g}"
            row = field+"="+",".join(values)
        rows.append(row)
    return ("\n".join(rows)+"\n").encode("ascii")


# MIDI, added common loss (dB/s), width, lifetime, polarization split,
# and adjustment to the fundamental's excess loss (dB/s).
TRANSVERSE = (
    (55, 0., 1., 1., 1., 0.),
    (60, 7.5, 1.83, 1.37, 1.08, 0.),
    (66, 13., 1.82, 1.53, 2.1, -10.),
    (72, 13.5, 1.82, 1.52, 2.1, -10.5),
    (78, 13., 1.78, 1.55, 2., -10.),
    (84, 10., 1.45, 1.62, 2.35, -6.),
    (91, 0., 1., 1., 1., 0.),
)


def transverse(body):
    changes = {n: profile(n, TRANSVERSE)
               for n in range(TRANSVERSE[0][0]+1, TRANSVERSE[-1][0])}
    mass = dict.fromkeys(changes, 0.)
    lines = body.decode("ascii").splitlines()
    for line in lines:
        if line.startswith("course="):
            note, _, _, value, *_ = line[7:].split(",")
            if int(note) in mass:
                mass[int(note)] += float(value)
    result = []
    for line in lines:
        name, _, payload = line.partition("=")
        if name == "instrument_id":
            line = "instrument_id=development-88-transverse-v30"
        elif name in ("course", "string"):
            values = payload.split(",")
            note = int(values[0])
            if note in changes:
                _, width, duration, split, _ = changes[note]
                if name == "course":
                    values[1] = f"{float(values[1])*width:.12g}"
                    values[4] = f"{float(values[4])*split:.12g}"
                else:
                    values[3] = f"{float(values[3])*duration:.12g}"
                line = name+"="+",".join(values)
        elif name in ("unison_ports", "low_order_loss_db_per_s"):
            values = payload.split(",")
            if len(values) != 88:
                raise ValueError("incomplete resistance profile")
            for note, (rate, _, _, _, correction) in changes.items():
                # The rate is a nominal common-velocity loss. Actual modes
                # decay at different rates once the polarizations interact.
                delta = mass[note]*math.log(10.)/10.*rate if name == "unison_ports" else correction
                values[note-21] = f"{max(0., float(values[note-21])+delta):.12g}"
            line = name+"="+",".join(values)
        result.append(line)
    return ("\n".join(result)+"\n").encode("ascii")


def build(variant="decay"):
    if variant == "transverse":
        return transverse(build("concert"))
    tuned = MOBILITY["tune"](MOBILITY["build"]("touch"), {34: 1.03}, "development-88-decay-v20")
    base = register(tuned)
    if variant == "decay":
        return base
    name, version = PICKUPS[variant]
    project = runpy.run_path(str(HERE / "voicing_trial.py"))["apply_pickups"]
    return project(base, HERE / f"{name}-pickups.csv",
                   "development-88-projection-"+version, contact_modes=64)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=("decay", *PICKUPS, "transverse"), default="decay")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("xb") as handle:
        handle.write(build(args.variant))
