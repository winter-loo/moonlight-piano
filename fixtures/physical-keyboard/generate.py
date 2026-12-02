"""Generate the independent A0–C8 development scale. SI units throughout."""
import json
import math
from pathlib import Path


def interpolate(note, anchors):
    for (left, a), (right, b) in zip(anchors, anchors[1:]):
        if note <= right:
            fraction = (note-left) / (right-left)
            return a * (b/a)**fraction
    return anchors[-1][1]


def row(name, *values):
    return name + "=" + ",".join(f"{v:.12g}" if isinstance(v, float) else str(v) for v in values)


def stretch_and_pitch(note):
    cents = 2.0 * ((note-69)/48)**3
    return cents, 440 * 2**((note-69+cents/100)/12)


def hammer_mass(note):
    return 0.011 * (0.0038/0.011)**((note-21)/87)


def smooth_ratio(note, low_note, high_note, low_ratio, high_ratio):
    position = min(1.0, max(0.0, (note-low_note)/(high_note-low_note)))
    blend = position**2 * (3-2*position)
    return low_ratio * (high_ratio/low_ratio)**blend


def model():
    calibration = json.loads(Path(__file__).with_name("elastic-calibration.json").read_bytes())
    unloaded_tuning = calibration["unloadedTuningCents"]
    if len(unloaded_tuning) != 88 or not all(math.isfinite(value) for value in unloaded_tuning):
        raise ValueError("expected 88 finite unloaded tuning values in MIDI order")
    lines = ["MOONLIGHT_PHYSICAL_KEYBOARD_V1", "instrument_id=development-88-v1",
             "output_gain=0.022", "unison_width=1", "damper_clearance_lift=0.75"]
    for n in range(1, 17):
        lines.append(row("partial", 6.0 / n**0.52, 1.0 / n**1.2))
    lengths = [(21, 1.95), (33, 1.80), (45, 1.50), (57, 1.05),
               (69, 0.65), (81, 0.35), (93, 0.18), (108, 0.065)]
    board_ports = []
    unison_ports = []
    _, c6_pitch = stretch_and_pitch(84)
    c6_stiffness = 5e10 * (c6_pitch/261.6256)**1.25
    for note in range(21, 109):
        count = 1 if note <= 32 else 2 if note <= 51 else 3
        x = (note-21)/87
        length = interpolate(note, lengths)
        # Total core area varies smoothly across a change of string count.
        core_diameter = 0.00120 * (0.00077/0.00120)**x * math.sqrt((1+2*x)/count)
        winding = max(0.0, (50-note)/29)**1.8
        steel_density = 7850.0
        core_area = math.pi * core_diameter**2 / 4
        linear_mass = steel_density * core_area * (1 + 5.7*winding)
        bending_rigidity = 2e11 * math.pi * core_diameter**4 / 64
        stretch_cents, pitch = stretch_and_pitch(note)
        tension = (2*pitch*length)**2 * linear_mass - math.pi**2*bending_rigidity/length**2
        dispersion = math.pi**2 * bending_rigidity / (tension * length**2)
        if tension <= 0 or not 0 < dispersion < 0.1:
            raise ValueError(f"Invalid scale at {note}")
        modal_mass = linear_mass * length / 2
        mass = hammer_mass(note)
        # A0 and C4 held-note measurements anchor the passive decay controls.
        intrinsic_ratio = (smooth_ratio(note, 21, 60, 3, 2) if note <= 60
                           else smooth_ratio(note, 60, 96, 2, 1))
        nominal_decay = 1.60 * 0.28**x
        lines.append(row("string", note, stretch_cents, dispersion, nominal_decay*intrinsic_ratio,
                         0.145-0.045*x, mass, 4.2-0.6*x))
        stiffness = 5e10 * (pitch/261.6256)**1.25
        if note > 84:
            # A cubic spring at fixed hammer speed has contact time proportional to (m/K)**0.25.
            # Above F#6 the target therefore holds ideal contact duration fixed in string periods.
            target = c6_stiffness * (mass/hammer_mass(84)) * (pitch/c6_pitch)**4
            u = min((note-84)/6, 1)
            blend = u*u*(3-2*u)
            stiffness *= (target/stiffness)**blend
        lines.append(row("felt", note, stiffness, 1.2e7*(pitch/261.6256)**0.65))
        rest_strength = (smooth_ratio(note, 36, 60, 0.30, 0.55) if note <= 60
                         else smooth_ratio(note, 60, 86, 0.55, 1))
        # The release fit used the serialized twelve-digit damper strengths as its input.
        nominal_strength = float(f"{rest_strength * min(1.0, max(0.0, (90-note)/4)):.12g}")
        c4_ratio = calibration["c4DamperStrength"] / 0.55
        correction = (smooth_ratio(note, 36, 60, 1, c4_ratio) if note <= 60
                      else smooth_ratio(note, 60, 86, c4_ratio, 1))
        lines.append(row("damper", note, nominal_strength * correction))
        # Share the fundamental damping budget across the reciprocal ports.
        # Projection scales by 1/count on each course at its common bridge.
        port_ratio = smooth_ratio(note, 21, 60, 1/3, 1)
        modal_drag = port_ratio * 2 * math.log(1000) * modal_mass / (6.0 * nominal_decay)
        unison_ports.append(0.35 * count * modal_drag)
        board_ports.append(0.25 * count * modal_drag)
        for string in range(count):
            unison = (string - (count-1)/2) * (0.85 + 0.65*x)
            lines.append(row("course", note, unison, 1.0+0.018*string, modal_mass,
                             0.18+0.05*string, 1.3, 5.0+string, 16.0+1.5*string))

    coordinates = [(n-21)/87 for n in range(21, 109)]
    lines.append(row("board_ports", *board_ports))
    lines.append(row("unison_ports", *unison_ports))
    lines.append("board_output_gain=1.2")
    for k, freq in enumerate([52, 89, 148, 205, 259, 327, 392, 489, 523, 657, 812, 1081, 1377, 1910]):
        shape = [math.sin(math.pi*((k+1)*0.26+0.8)*(0.08+0.84*x)) for x in coordinates]
        left = math.cos((k+1)*0.61)*0.8
        right = math.cos((k+1)*0.84)*0.77
        lines.append(row("board_mode", freq, 1.7/(1+0.12*k), 0.5/(1+0.13*k), left, right, *shape))
    lines.append(row("board_port_stiffness_n_per_m", calibration["boardPortStiffnessNPerM"]))
    lines.append(row("unloaded_tuning_cents", *unloaded_tuning))
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    Path(__file__).with_name("full-keyboard.mlpiano").write_bytes(model().encode("ascii"))
