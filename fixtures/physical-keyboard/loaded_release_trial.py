"""Compare middle-register loading, damper return and a separate low-register refinement."""
import argparse
import math
from pathlib import Path
import runpy


HERE = Path(__file__).resolve().parent
BASS = runpy.run_path(str(HERE / "bass_bandwidth_trial.py"))
profile = BASS["PARENT"]["profile"]

# MIDI, common loss (dB/s), unison width, duration, polarization split,
# low-order loss shift (dB/s), stiffness, hammer & bridge rotation (degrees),
# unloaded tuning correction (cents).
LOADING = (
    (55, 0., 1., 1., 1., 0., 1., 0., 0., 0.),
    (60, 6.3, 1.73, 1.43, 1.25, 0., 1.38, -8., 0., .57),
    (66, 13., 1.78, 1.55, 2., -10., 1., 0., 0., -.18),
    (72, 1.05, 1.97, 1.72, 2.34, -1.9, 1., 0., 2., -.55),
    (78, 13., 1.78, 1.55, 2., -10., 1., 0., 0., -.38),
    (84, 10., 1.45, 1.62, 2.35, -6., 1., 0., 0., -.08),
    (91, 0., 1., 1., 1., 0., 1., 0., 0., 0.),
)
RETURN = ((49, 1.), (60, .84), (71, 1.))

# Fraction of the contact change from the original high-order strings.
BASS_CONTACT = ((28, 0.), (32, 0.), (36, .27), (42, .55),
                (48, .47), (54, .85), (60, 1.))
# Duration multiplier and added low-order loss in dB/s.
BASS_HOLD = ((36, 1., 0.), (42, 3., 3.9), (48, 2.55, 3.65), (54, 1., 0.))
VARIANTS = {"loading": "transverse-v33", "return": "return-v34", "hold": "hold-v35"}


def project(name, value, settings, mass):
    common, _, _, _, shift, stiffness, _, _, correction = settings
    if name == "unison_ports":
        return value + mass * math.log(10.) / 10. * common
    if name == "low_order_loss_db_per_s":
        return max(0., min(60., value + shift))
    if name == "board_port_stiffness_profile_n_per_m":
        return value * stiffness
    if name == "unloaded_tuning_cents":
        # The squared frequency increment scales with the spring constant.
        return 600. * math.log2(1. + stiffness * (2.**(value / 600.) - 1.)) + correction
    raise ValueError("unexpected bridge profile")


def build(variant="return"):
    if variant not in VARIANTS:
        raise ValueError("unknown loaded register condition")
    blend = BASS_CONTACT if variant == "hold" else None
    lines = BASS["hammer"](BASS["build"]("orders"), blend).decode("ascii").splitlines()
    changes = {n: profile(n, LOADING) for n in range(LOADING[0][0]+1, LOADING[-1][0])}
    if variant == "hold":
        for note in range(BASS_HOLD[0][0]+1, BASS_HOLD[-1][0]):
            duration, shift = profile(note, BASS_HOLD)
            changes[note] = (0., 1., duration, 1., shift, 1., 0., 0., 0.)
    mass = dict.fromkeys(changes, 0.)
    for line in lines:
        if line.startswith("course="):
            note, _, _, value, *_ = line[7:].split(",")
            if int(note) in mass:
                mass[int(note)] += float(value)
    if min(mass.values()) <= 0.:
        raise ValueError("missing unison mass")
    output = []
    for line in lines:
        name, _, payload = line.partition("=")
        values = payload.split(",")
        if name == "instrument_id":
            line = "instrument_id=development-88-" + VARIANTS[variant]
        elif name in ("course", "string") and int(values[0]) in changes:
            _, width, duration, split, _, _, hammer, bridge, _ = changes[int(values[0])]
            if name == "course":
                values[1] = f"{float(values[1])*width:.12g}"
                values[4] = f"{min(9.9, max(-9.9, float(values[4])*split)):.12g}"
                values[6] = f"{float(values[6])+hammer:.12g}"
                values[7] = f"{float(values[7])+bridge:.12g}"
            else:
                values[3] = f"{min(10., float(values[3])*duration):.12g}"
            line = name + "=" + ",".join(values)
        elif name in ("unison_ports", "low_order_loss_db_per_s",
                      "board_port_stiffness_profile_n_per_m", "unloaded_tuning_cents"):
            if len(values) != 88:
                raise ValueError("incomplete bridge profile")
            for note, settings in changes.items():
                original = float(values[note-21])
                values[note-21] = f"{project(name, original, settings, mass[note]):.12g}"
            line = name + "=" + ",".join(values)
        elif name == "damper" and variant in ("return", "hold"):
            note = int(values[0])
            if RETURN[0][0] < note < RETURN[-1][0]:
                scale, = profile(note, RETURN)
                line = f"damper={note},{float(values[1])*scale:.12g}"
        output.append(line)
    return ("\n".join(output) + "\n").encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=tuple(VARIANTS), default="return")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("xb") as handle:
        handle.write(build(args.variant))
