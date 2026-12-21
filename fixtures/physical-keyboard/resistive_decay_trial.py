"""Rebalance string decay and common losses on the loaded 88-key development pack."""
import argparse
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
MOBILITY = runpy.run_path(str(HERE / "mobility_trial.py"))
PICKUPS = {"balanced": ("balanced-decay", "v21")}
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


def profile(note):
    for (a, *left), (b, *right) in zip(SUPPORT, SUPPORT[1:]):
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


def build(variant="decay"):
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
    parser.add_argument("--variant", choices=("decay", *PICKUPS), default="decay")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("xb") as handle:
        handle.write(build(args.variant))
