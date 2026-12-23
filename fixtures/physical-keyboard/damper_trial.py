"""Add an opt-in damper return profile to a full keyboard development pack."""

import argparse
from pathlib import Path


VARIANTS = ("constant", "register", "tapered")


def profile(note, variant):
    if variant == "constant":
        return .060, 1.
    if variant not in VARIANTS:
        raise ValueError("unknown return profile")

    def ramp(a, b):
        t = min(1., max(0., (note-a)/(b-a)))
        return t*t*(3.-2.*t)

    if variant == "tapered":
        coverage = (.21+.65*ramp(37, 45)-.28*ramp(47, 56)
                    +.22*ramp(56, 69)-.38*ramp(73, 82)+.26*ramp(83, 91))
        gap = .07-.016*ramp(55, 61)+.04*ramp(64, 72)
        return gap, coverage
    middle = ramp(56, 64)*(1.-ramp(76, 84))
    return .060-.017*middle, .26+.61*ramp(39, 47)+.21*ramp(56, 62)-.57*ramp(76, 84)


def apply_contact(base, variant="register", instrument_id=None):
    rows = base.decode("ascii").splitlines()
    if rows[0] != "MOONLIGHT_PHYSICAL_KEYBOARD_V1":
        raise ValueError("expected a full keyboard")
    if any(row.startswith("damper_return=") for row in rows):
        raise ValueError("pack already has a return profile")
    if not any(row.startswith("damper_clearance_lift=") for row in rows):
        raise ValueError("missing clearance")
    strength = {}
    for i, row in enumerate(rows):
        if row.startswith("instrument_id=") and instrument_id is not None:
            if not instrument_id or not instrument_id.replace("-", "").isalnum():
                raise ValueError("invalid instrument id")
            rows[i] = "instrument_id=" + instrument_id
        if row.startswith("damper="):
            key, value = row.split("=")[1].split(",")
            strength[int(key)] = float(value)
    for note in range(21, 109):
        if strength.get(note, 1.) > 0.:
            gap, coverage = profile(note, variant)
            rows.append(f"damper_return={note},{gap:.17g},{coverage:.17g}")
    return ("\n".join(rows) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, default="register")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--instrument-id", required=True)
    args = parser.parse_args()
    data = apply_contact(args.input.read_bytes(), args.variant, args.instrument_id)
    with args.output.open("xb") as stream:
        stream.write(data)
