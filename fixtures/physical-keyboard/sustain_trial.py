"""DEPRECATED historical experiment fixture (do NOT use for default pack generation).

Injects single-stage `low_order_loss_db_per_s` loss that caused premature F4 sustain collapse.
Retained solely because `tests/acoustics/test_sustain_evidence.py` imports it as a historical control.
The active default pack generator is `fixtures/physical-keyboard/generate.py`.

Original docstring:
Build the whole-string control, selective loss and its spring compensation control.
"""

import argparse
import json
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
NOTES = range(21, 109)
BRIDGE = runpy.run_path(str(HERE / "bridge_trial.py"))
curve = BRIDGE["curve"]
blend = runpy.run_path(str(HERE / "touch_trial.py"))["blend"]
apply_pickups = runpy.run_path(str(HERE / "voicing_trial.py"))["apply_pickups"]

# The control shortens every partial on each string. It loses upper harmonics too quickly.
COMMON_LOSS = (
    (21, 0.), (36, 0.), (40, .093), (44, .137), (48, .023), (52, .092),
    (56, .038), (59, 0.), (61, 0.), (64, .152), (68, .34), (72, .315),
    (76, .495), (80, .451), (84, .471), (88, .396), (92, .487),
    (96, .469), (100, .317), (104, .24), (108, .21),
)

# MIDI key, decay multiplier of the common partial table, additional loss at order 1 in dB/s.
LOSS_PROFILE = (
    (48, 2.04791355775, 0.), (52, 1.22, 12.77), (56, 1.42, 10.91),
    (60, 2.80321214704, 0.), (64, 1.344, 32.81), (68, 1.255, 32.9),
    (72, 2.436, 33.01), (76, 3.411, 36.65), (80, .678, 12.22),
    (84, .967, 18.54), (88, .74, 16.), (92, .56, 19.),
    (96, .53, 22.), (100, .49, 12.), (104, .48, 10.), (108, .35, 8.),
)


def fmt(x):
    return f"{x:.12g}"


def control():
    base = BRIDGE["build"]("tuned")
    rows = []

    def middle(n):
        return blend(n, 43, 54)*(1 - blend(n, 61, 71))

    for row in base.decode("ascii").splitlines():
        field, _, value = row.partition("=")
        cells = value.split(",")
        if field in ("course", "string", "damper"):
            n = int(cells[0])
            if field == "course":
                cells[4] = fmt(float(cells[4])*1.15**middle(n))
                cells[7] = fmt(float(cells[7])+16*middle(n))
            elif field == "string":
                t = float(fmt(float(cells[3])*1.55**middle(n)))
                cells[3] = fmt(t/(1+6*t*curve(n, COMMON_LOSS)))
            else:
                weight = blend(n, 47, 58)*(1-blend(n, 63, 72))
                cells[1] = fmt(float(cells[1])*1.215**weight)
        elif field in ("board_ports", "unison_ports"):
            factor = .82 if field == "board_ports" else .5
            cells = [fmt(float(x)*factor**middle(n)) for n, x in zip(NOTES, cells, strict=True)]
        rows.append(field + "=" + ",".join(cells) if "=" in row else row)
    data = ("\n".join(rows) + "\n").encode("ascii")
    return apply_pickups(data, HERE / "sustain-pickups.csv", "development-88-voicing-x42")


def selective(base):
    rows = base.decode("ascii").splitlines()
    scale = {int(c[0]): float(c[2]) for c in
             (r[7:].split(",") for r in rows if r.startswith("string="))}
    source = json.loads((HERE / "disklavier-dispersion.json").read_bytes())
    anchors = {int(n): v for n, v in source["anchors"].items()}
    fitted = runpy.run_path(str(HERE / "generate.py"))["calibrated_dispersions"](scale, anchors)
    weight = runpy.run_path(str(HERE / "attack_trial.py"))["order_weight"]
    times = [(n, t) for n, t, _ in LOSS_PROFILE]
    losses = [(n, a) for n, _, a in LOSS_PROFILE]
    out = []
    for row in rows:
        field, sep, value = row.partition("=")
        cells = value.split(",")
        if field == "instrument_id":
            cells = ["development-88-frequency-loss-y0"]
        elif field in ("string", "felt"):
            n = int(cells[0])
            bass = 1.-blend(n, 27, 34)
            if field == "string":
                cells[2] = fmt(fitted[n])
                if n >= times[0][0]:
                    cells[3] = fmt(curve(n, times))
                cells[4] = fmt(float(cells[4])*.89**bass)
            else:
                cells[1] = fmt(float(cells[1])*2.3**bass)
                cells[2] = fmt(float(cells[2])*1.4**bass)
        elif field == "partial_counts":
            for order in range(25, 33):
                out.append(f"partial={fmt(6/order**.52)},{fmt(min(3.95, weight(order)))}")
            for n in range(21, 38):
                cells[n-21] = str(round(24 + 8*(1-blend(n, 27, 38))))
        elif field in ("board_ports", "unison_ports"):
            factor = .4 if field == "board_ports" else .7
            for i, n in enumerate(NOTES):
                mix = (blend(n, 43, 52)*(1-blend(n, 56, 60))
                       + blend(n, 60, 64)*(1-blend(n, 84, 96)))
                cells[i] = fmt(float(cells[i])*factor**mix)
        out.append(field + sep + ",".join(cells))
    out.append("low_order_loss_db_per_s=" + ",".join(fmt(curve(n, losses)) for n in NOTES))
    return ("\n".join(out) + "\n").encode("ascii")


def compensate(base, instrument_id):
    rows = base.decode("ascii").splitlines()
    if any(row.startswith("bridge_compensation=") for row in rows):
        raise ValueError("bridge compensation already specified")
    rows = ["instrument_id=" + instrument_id if row.startswith("instrument_id=") else row
            for row in rows]
    rows.append("bridge_compensation=partial-stiffness-v1")
    return ("\n".join(rows) + "\n").encode("ascii")


VARIANTS = ("control", "selective", "compensated")


def build(variant="selective"):
    if variant == "control":
        return control()
    if variant == "selective":
        return selective(control())
    if variant == "compensated":
        return compensate(selective(control()), "development-88-loaded-r0")
    raise ValueError("unknown sustain trial")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, default="selective")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = build(args.variant)
    with args.output.open("xb") as output:
        output.write(data)
