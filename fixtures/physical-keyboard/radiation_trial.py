"""Build the opt-in felt and radiation trial from the original 88-key calibration."""
import argparse
import hashlib
import math
from pathlib import Path


BASE = Path(__file__).with_name("full-keyboard.mlpiano")
BASE_HASH = "0cd33ef751af44e8f0954131af1089b8a98c2608f001ae266ebe2c6d0b0484e9"


def felt_ratio(note):
    # Smoothly return to the existing high-register contact law between C4 and C6.
    u = min(1.0, max(0.0, (84 - note) / 24))
    return 16 ** (u*u*(3 - 2*u))


def radiation(order):
    # Approximate acceleration weighting at low orders and roll off above order 7.
    return 0.8 * order / math.sqrt(1 + (order/7)**4)


def space_triplet(value, skew, span):
    fields = value.split(",")
    note, cents = int(fields[0]), float(fields[1])
    if note < 52:
        return value
    # In the pinned scale each triplet is centered at zero with outer offsets ±d.
    d = 0.85 + 0.65 * (note - 21) / 87
    adjustment = skew if cents else -2 * skew
    fields[1] = f"{(cents + d * adjustment) * span:.12g}"
    return ",".join(fields)


def resonance_blend(note):
    # Keep the string changes out of the deep bass and undamped treble.
    x = max(0.0, min(1.0, (note - 36) / 16, (90 - note) / 18))
    return x*x*(3 - 2*x)


def resonance_row(field, value):
    if field == "instrument_id":
        return "development-88-resonance-v2"
    fields = value.split(",")
    if field == "course":
        amount = resonance_blend(int(fields[0]))
        if amount:
            # Split the two polarizations, retain the secondary motion longer
            # and project more of it at the reciprocal bridge port.
            fields[4] = f"{float(fields[4]) * (1 + 2*amount):.12g}"
            fields[5] = f"{float(fields[5]) * (1 + amount):.12g}"
            fields[7] = f"{float(fields[7]) + 15*amount:.12g}"
    elif field == "unison_ports":
        for i, resistance in enumerate(fields):
            amount = resonance_blend(i + 21)
            if amount:
                fields[i] = f"{float(resistance) * (1 - 0.5*amount):.12g}"
    elif field == "board_mode":
        # A lighter modal mass increases the response to an impulse. The
        # shorter free decay keeps it from dominating after damper contact.
        fields[1] = f"{float(fields[1]) * 0.65:.12g}"
        fields[2] = f"{float(fields[2]) / 2:.12g}"
    else:
        return value
    return ",".join(fields)


def build(*, unison=False, bridge_pickup=False, resonance=False):
    text = BASE.read_text(encoding="ascii")
    if hashlib.sha256(text.encode("ascii")).hexdigest() != BASE_HASH:
        import runpy
        text = runpy.run_path(str(Path(__file__).with_name("generate.py")))["legacy_v2_model"]()
    if hashlib.sha256(text.encode("ascii")).hexdigest() != BASE_HASH:
        raise ValueError("expected the original development-88-v2 pack")
    if resonance:
        bridge_pickup = unison = True
    if bridge_pickup and not unison:
        raise ValueError("the bridge pickup trial requires the unison trial")
    header, *lines = text.splitlines()
    rows = [header]
    order = 0
    for line in lines:
        field, value = line.split("=", 1)
        if field == "instrument_id":
            value = "development-88-unison-v1" if unison else "development-88-radiation-v1"
            if bridge_pickup:
                value = "development-88-bridge-v1"
        elif field == "course" and unison:
            value = space_triplet(value, skew=0.12, span=0.62)
        elif field == "output_gain":
            value = "0.001375"
        elif field == "board_output_gain":
            value = "0.34"
        elif field == "partial":
            order += 1
            decay, _ = value.split(",")
            value = f"{decay},{radiation(order)}"
        elif field == "felt":
            note, stiffness, damping = value.split(",")
            ratio = felt_ratio(int(note))
            if ratio != 1:
                value = f"{note},{float(stiffness)*ratio},{float(damping)*ratio**0.75}"
        if resonance:
            value = resonance_row(field, value)
        rows.append(f"{field}={value}")
        if field == "instrument_id" and bridge_pickup:
            rows.append("direct_pickup=bridge-slope-v1")
    return ("\n".join(rows) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--unison", action="store_true", help="use the asymmetric three-string tuning trial")
    parser.add_argument("--bridge-pickup", action="store_true", help="also apply bridge-end polarity to the direct pickup")
    parser.add_argument("--resonance", action="store_true", help="test polarization and board mobility on the bridge pickup")
    args = parser.parse_args()
    data = build(unison=args.unison or args.bridge_pickup, bridge_pickup=args.bridge_pickup,
                 resonance=args.resonance)
    with args.output.open("xb") as output:
        output.write(data)
