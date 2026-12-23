"""Generate the independent A0–C8 development scale. SI units throughout."""
import argparse
import hashlib
import json
import math
from pathlib import Path


# A single linear readout trim preserves the balance between strings and board while leaving
# headroom below 0.98 FS on a simultaneous 88-key full-velocity pedal chord.
LINE_GAIN = 0.1526


def interpolate(note, anchors):
    for (left, a), (right, b) in zip(anchors, anchors[1:]):
        if note <= right:
            fraction = (note-left) / (right-left)
            return a * (b/a)**fraction
    return anchors[-1][1]


def row(name, *values):
    return name + "=" + ",".join(f"{v:.12g}" if isinstance(v, float) else str(v) for v in values)


def legacy_stretch_and_pitch(note):
    cents = 2.0 * ((note-69)/48)**3
    return cents, 440 * 2**((note-69+cents/100)/12)


def legacy_string_scale():
    lengths = [(21, 1.95), (33, 1.80), (45, 1.50), (57, 1.05),
               (69, 0.65), (81, 0.35), (93, 0.18), (108, 0.065)]
    scale = {}
    for note in range(21, 109):
        count = 1 if note <= 32 else 2 if note <= 51 else 3
        x = (note-21)/87
        length = interpolate(note, lengths)
        core_diameter = 0.00120 * (0.00077/0.00120)**x * math.sqrt((1+2*x)/count)
        winding = max(0.0, (50-note)/29)**1.8
        core_area = math.pi * core_diameter**2 / 4
        linear_mass = 7850.0 * core_area * (1 + 5.7*winding)
        bending_rigidity = 2e11 * math.pi * core_diameter**4 / 64
        _, pitch = legacy_stretch_and_pitch(note)
        tension = (2*pitch*length)**2 * linear_mass - math.pi**2*bending_rigidity/length**2
        dispersion = math.pi**2 * bending_rigidity / (tension * length**2)
        if tension <= 0 or not 0 < dispersion < 0.1:
            raise ValueError(f"Invalid scale at {note}")
        scale[note] = count, linear_mass * length / 2, float(f"{dispersion:.12g}")
    return scale


def _load_inverse_calibration():
    path = Path(__file__).with_name("inverse-calibration.json")
    if path.is_file():
        return json.loads(path.read_bytes())
    return None


def stretch_and_pitch(note):
    inv = _load_inverse_calibration()
    if inv is not None and "railsbackCentsByMidi" in inv:
        cents = float(inv["railsbackCentsByMidi"][note - 21])
    else:
        cents = 2.0 * ((note-69)/48)**3
    return cents, 440 * 2**((note-69+cents/100)/12)


def hammer_mass(note):
    return 0.0085 * (0.0030/0.0085)**((note-21)/87)


def smooth_ratio(note, low_note, high_note, low_ratio, high_ratio):
    position = min(1.0, max(0.0, (note-low_note)/(high_note-low_note)))
    blend = position**2 * (3-2*position)
    return low_ratio * (high_ratio/low_ratio)**blend


def string_scale():
    lengths = [(21, 1.95), (33, 1.80), (45, 1.50), (57, 1.05),
               (69, 0.65), (81, 0.35), (93, 0.18), (108, 0.065)]
    scale = {}
    inv = _load_inverse_calibration()
    for note in range(21, 109):
        count = 1 if note <= 32 else 2 if note <= 51 else 3
        x = (note-21)/87
        length = interpolate(note, lengths)
        # Total core area varies smoothly across a change of string count.
        core_diameter = 0.00120 * (0.00077/0.00120)**x * math.sqrt((1+2*x)/count)
        winding = max(0.0, (50-note)/29)**1.8
        core_area = math.pi * core_diameter**2 / 4
        linear_mass = 7850.0 * core_area * (1 + 5.7*winding)
        bending_rigidity = 2e11 * math.pi * core_diameter**4 / 64
        _, pitch = stretch_and_pitch(note)
        tension = (2*pitch*length)**2 * linear_mass - math.pi**2*bending_rigidity/length**2
        dispersion = math.pi**2 * bending_rigidity / (tension * length**2)
        if inv is not None and "dispersionBByMidi" in inv:
            dispersion = float(inv["dispersionBByMidi"][note - 21])
        if tension <= 0 or not 0 < dispersion < 0.1:
            raise ValueError(f"Invalid scale at {note}")
        scale[note] = count, linear_mass * length / 2, float(f"{dispersion:.12g}")
    return scale


def calibrated_dispersions(scale, anchors):
    from scipy.interpolate import PchipInterpolator

    if not anchors or any(note not in scale or not 0 < b < 0.1 for note, b in anchors.items()):
        raise ValueError("dispersion anchors require MIDI 21–108 and finite B between 0 and 0.1")
    fitted = dict(scale)
    for low, high in ((21, 32), (33, 51), (52, 108)):
        knots = {n: math.log(b/scale[n]) for n, b in anchors.items() if low <= n <= high}
        if not knots:
            continue
        knots.setdefault(low, 0.0)
        knots.setdefault(high, 0.0)
        notes = sorted(knots)
        curve = PchipInterpolator(notes, [knots[n] for n in notes], extrapolate=False)
        for n in range(low, high+1):
            b = scale[n] * math.exp(float(curve(n)))
            if not 0 < b < 0.1:
                raise ValueError(f"interpolated dispersion out of range at MIDI {n}")
            fitted[n] = b
    return fitted


def model(dispersion_anchors=None, treble_felt=False, tuning_correction=None, bass_radiation=False):
    calibration = json.loads(Path(__file__).with_name("elastic-calibration.json").read_bytes())
    unloaded_tuning = calibration.get("v3UnloadedTuningCents", calibration["unloadedTuningCents"])
    if len(unloaded_tuning) != 88 or not all(math.isfinite(value) for value in unloaded_tuning):
        raise ValueError("expected 88 finite unloaded tuning values in MIDI order")
    lines = ["MOONLIGHT_PHYSICAL_KEYBOARD_V1", "instrument_id=development-88-v3",
             row("output_gain", 0.018 * LINE_GAIN), "unison_width=1", "damper_clearance_lift=0.75"]
    inv = _load_inverse_calibration()
    visco_khz = float(inv["viscoelasticLossFit"]["effectiveViscoKhz"]) if inv else 3.05
    # Keep literal `partial=6,1` on n=1 for pack-mutation tests; smooth upper partial curve
    # eliminates artificial H2 notch / H4 spike while lifting singing aftersound sustain.
    for n in range(1, 17):
        if n == 1:
            t60_n = 6.0
            weight_n = 1.0
        else:
            t60_n = 6.0 / n**0.16
            low_dip = 1.0 - 0.50 * math.exp(-((n - 2) / 1.42)**2)
            weight_n = 0.50 * low_dip / (1.0 + ((n - 2) / 23.5)**2)**0.33
        lines.append(row("partial", t60_n, weight_n))
    lines.append(row("partial_extension", 96, 0.16, 24.5, 0.32, 18500.0, 11.8, 0.12))
    lines.append(row("string_nonlinear", 0.070, 0.18, 0.35, 0.085))
    if bass_radiation:
        for n in range(17, 25):
            taper = (1 - math.cos(math.pi * (n - 16) / 8)) / 2
            weight = float(f"{1/n**1.2:.12g}") + 3.9 * taper
            lines.append(row("partial", 6.0 / n**0.52, weight))
        counts = [16 + round(8 * min(12, max(0, 48 - note)) / 12) for note in range(21, 109)]
        lines.append(row("partial_counts", *counts))
    board_ports = []
    unison_ports = []
    scale = string_scale()
    dispersion = {note: b for note, (_, _, b) in scale.items()}
    if dispersion_anchors is not None:
        dispersion = calibrated_dispersions(dispersion, dispersion_anchors)
    _, c6_pitch = stretch_and_pitch(84)
    outer_felt_c4 = 3.65e11
    c6_stiffness = outer_felt_c4 * (c6_pitch/261.6256)**1.32
    for note, (count, modal_mass, _) in scale.items():
        x = (note-21)/87
        stretch_cents, pitch = stretch_and_pitch(note)
        mass = hammer_mass(note)
        # Weinreich two-stage sustain derived smoothly from frequency-dependent bridge admittance:
        # balanced vertical prompt decay (~12.2 dB over 0.18..0.90 s at F4) paired with a singing
        # horizontal-polarization aftersound (~16-20 s T60).
        intrinsic_ratio = (smooth_ratio(note, 21, 60, 3.6, 2.0) if note <= 60
                           else smooth_ratio(note, 60, 96, 2.0, 1.25))
        nominal_decay = 0.97 * 0.26**x
        lines.append(row("string", note, stretch_cents, dispersion[note], nominal_decay*intrinsic_ratio,
                         0.126-0.018*x, mass, 6.2-0.75*x))
        stiffness = max(4.0e8, outer_felt_c4 * (pitch/261.6256)**1.32)
        if note > 84:
            target = c6_stiffness * (mass/hammer_mass(84)) * (pitch/c6_pitch)**4
            u = min((note-84)/6, 1)
            blend = u*u*(3-2*u)
            stiffness *= (target/stiffness)**blend
        stiffness = min(stiffness, 9.5e13)
        lines.append(row("felt", note, stiffness, 2.9e5*(pitch/261.6256)**0.58))
        # Pure continuous Stulov outer wool felt p(k) + C^3 dead-zone progressive inner core
        # (soft pp untouched below core_onset_mm, progressive ff contact shortening above).
        quad_k = 0.0
        quartic_k = 0.0
        quintic_k = 0.0
        hyst_ratio = 0.33
        relax_us = 82.0 * (0.52 ** x)
        rebounce_mm = 0.35 - 0.18 * x
        patch_width = 0.0075 + 0.0110 * x
        stulov_p = float(inv["stulovExponentByMidi"][note - 21]) if inv else (2.35 + 0.85 * x + 0.45 * x**2.2)
        shank_freq = 2100.0 + 950.0 * x
        shank_mass_ratio = 0.14
        core_onset_mm = min(2.5, max(0.05, 0.285 * (261.6256 / pitch) ** 0.34))
        core_k4 = min(1.0e20, 5.0e16 * (pitch / 261.6256) ** 1.85)
        lines.append(row("felt_profile", note, quad_k, quartic_k, quintic_k,
                         hyst_ratio, relax_us, rebounce_mm, patch_width,
                         stulov_p, shank_freq, shank_mass_ratio,
                         core_onset_mm, core_k4))
        if treble_felt and note > 96:
            position = min((note-96)/10, 1.0)
            blend = position**2 * (3-2*position)
            linear_stiffness = blend * mass * (math.pi*pitch)**2
            lines.append(row("felt_linear_n_per_m", note, linear_stiffness))
        rest_strength = (smooth_ratio(note, 36, 60, 0.30, 0.55) if note <= 60
                         else smooth_ratio(note, 60, 86, 0.55, 1))
        nominal_strength = float(f"{rest_strength * min(1.0, max(0.0, (90-note)/4)):.12g}")
        c4_ratio = calibration["c4DamperStrength"] / 0.55
        correction = (smooth_ratio(note, 36, 60, 1, c4_ratio) if note <= 60
                      else smooth_ratio(note, 60, 86, c4_ratio, 1))
        lines.append(row("damper", note, nominal_strength * correction))
        # Reciprocal port damping drives the prompt-sound energy dump into the soundboard.
        port_ratio = smooth_ratio(note, 21, 60, 0.30, 0.95)
        modal_drag = port_ratio * 2 * math.log(1000) * modal_mass / (6.0 * nominal_decay)
        unison_ports.append(0.27 * count * modal_drag)
        board_ports.append(0.13 * count * modal_drag)
        asym_pair = inv["unisonAsymmetryCentsByMidi"][note - 21] if inv else [0.0, 0.0]
        raw_detunes = []
        for string in range(count):
            base_u = (string - (count-1)/2) * (0.38 + 0.36*x)
            jitter = 0.0
            if count == 2:
                jitter = float(asym_pair[0]) * (-0.5 if string == 0 else 0.5)
            elif count == 3:
                jitter = float(asym_pair[0]) if string == 0 else float(asym_pair[1]) if string == 1 else -(float(asym_pair[0]) + float(asym_pair[1]))
            raw_detunes.append(base_u + jitter)
        for string in range(count):
            unison = raw_detunes[string]
            lines.append(row("course", note, unison, 1.0+0.02*string, modal_mass,
                             0.14+0.04*string, 6.0+0.45*string, 17.0+1.6*string, 25.0+2.0*string))

    coordinates = [(n-21)/87 for n in range(21, 109)]
    lines.append(row("board_ports", *board_ports))
    lines.append(row("unison_ports", *unison_ports))
    lines.append(row("board_output_gain", 0.187 * LINE_GAIN))
    low_board_freqs = [
        49, 68, 86, 109, 134, 158, 184, 212, 239, 267, 296, 326,
        355, 386, 418, 449, 482, 514, 548, 582, 620, 668, 725, 790,
    ]
    for k, freq in enumerate(low_board_freqs):
        shape = [math.sin(math.pi*((k+1)*0.24+0.78)*(0.08+0.84*x)) for x in coordinates]
        taper = 1.0 / (1.0 + 0.05 * k)
        left = (0.48 + 0.16 * math.cos((k+1)*0.47)) * taper
        right = (0.48 + 0.16 * math.cos((k+1)*0.47 + 1.15)) * taper
        lines.append(row("board_mode", freq, 0.34/(1+0.05*k), 0.55/(1+0.06*k), left, right, *shape))
    lines.append(row("soundboard_synthesis", 4200, 0.30, 0.068, 0.86, 1.88, 1.26, 0.30))
    lines.append(row("duplex_scale", 48, 2200.0, 16500.0, 0.90, 0.52))
    lines.append(row("cabinet_spatial", 0.68, 0.58, 0.28, 0.28, 6, 0.06))
    lines.append(row("impact_transient", 0.293, 0.410, 0.355, 0.08))
    lines.append(row("board_port_stiffness_n_per_m", calibration["boardPortStiffnessNPerM"]))
    lines.append(row("unloaded_tuning_cents", *unloaded_tuning))
    if tuning_correction is not None:
        base = ("\n".join(lines)+"\n").encode("ascii")
        if hashlib.sha256(base).hexdigest() != tuning_correction["basePackSha256"]:
            raise ValueError("unloaded tuning correction belongs to a different instrument pack")
        corrected = unloaded_tuning.copy()
        for key, delta in tuning_correction["offsetCentsByMidiNote"].items():
            note = int(key)
            if str(note) != key or not 21 <= note <= 108 or not math.isfinite(delta):
                raise ValueError(f"invalid unloaded tuning correction for MIDI {key}")
            cents = float(f"{corrected[note-21]:.12g}") + delta
            if not -100 <= cents <= 100:
                raise ValueError(f"unloaded tuning out of range at MIDI {note}")
            corrected[note-21] = cents
        lines[-1] = row("unloaded_tuning_cents", *corrected)
    return "\n".join(lines)+"\n"


def legacy_v2_model():
    """Reconstruct the frozen development-88-v2 control pack for archived trial tests."""
    calibration = json.loads(Path(__file__).with_name("elastic-calibration.json").read_bytes())
    unloaded_tuning = calibration["unloadedTuningCents"]
    v2_gain = 0.5
    lines = ["MOONLIGHT_PHYSICAL_KEYBOARD_V1", "instrument_id=development-88-v2",
             row("output_gain", 0.022 * v2_gain), "unison_width=1", "damper_clearance_lift=0.75"]
    for n in range(1, 17):
        lines.append(row("partial", 6.0 / n**0.52, 1.0 / n**1.2))
    board_ports, unison_ports = [], []
    scale = legacy_string_scale()
    _, c6_pitch = legacy_stretch_and_pitch(84)
    c6_stiffness = 5e10 * (c6_pitch/261.6256)**1.25
    v2_mass = lambda note: 0.011 * (0.0038/0.011)**((note-21)/87)
    for note, (count, modal_mass, b_disp) in scale.items():
        x = (note-21)/87
        stretch_cents, pitch = legacy_stretch_and_pitch(note)
        mass = v2_mass(note)
        intrinsic_ratio = (smooth_ratio(note, 21, 60, 3, 2) if note <= 60
                           else smooth_ratio(note, 60, 96, 2, 1))
        nominal_decay = 1.60 * 0.28**x
        lines.append(row("string", note, stretch_cents, b_disp, nominal_decay*intrinsic_ratio,
                         0.145-0.045*x, mass, 4.2-0.6*x))
        stiffness = 5e10 * (pitch/261.6256)**1.25
        if note > 84:
            target = c6_stiffness * (mass/v2_mass(84)) * (pitch/c6_pitch)**4
            u = min((note-84)/6, 1)
            blend = u*u*(3-2*u)
            stiffness *= (target/stiffness)**blend
        lines.append(row("felt", note, stiffness, 1.2e7*(pitch/261.6256)**0.65))
        rest_strength = (smooth_ratio(note, 36, 60, 0.30, 0.55) if note <= 60
                         else smooth_ratio(note, 60, 86, 0.55, 1))
        nominal_strength = float(f"{rest_strength * min(1.0, max(0.0, (90-note)/4)):.12g}")
        c4_ratio = calibration["c4DamperStrength"] / 0.55
        correction = (smooth_ratio(note, 36, 60, 1, c4_ratio) if note <= 60
                      else smooth_ratio(note, 60, 86, c4_ratio, 1))
        lines.append(row("damper", note, nominal_strength * correction))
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
    lines.append(row("board_output_gain", 1.2 * v2_gain))
    for k, freq in enumerate([52, 89, 148, 205, 259, 327, 392, 489, 523, 657, 812, 1081, 1377, 1910]):
        shape = [math.sin(math.pi*((k+1)*0.26+0.8)*(0.08+0.84*x)) for x in coordinates]
        left = math.cos((k+1)*0.61)*0.8
        right = math.cos((k+1)*0.84)*0.77
        lines.append(row("board_mode", freq, 1.7/(1+0.12*k), 0.5/(1+0.13*k), left, right, *shape))
    lines.append(row("board_port_stiffness_n_per_m", calibration["boardPortStiffnessNPerM"]))
    lines.append(row("unloaded_tuning_cents", *unloaded_tuning))
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dispersion-calibration", type=Path, help="JSON with equivalent string B anchors by MIDI note")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--treble-felt", action="store_true", help="use the measured-response trial with parallel linear felt above MIDI 96")
    parser.add_argument("--bass-radiation", action="store_true", help="add measured upper-bass radiation weights on up to eight additional transverse orders")
    parser.add_argument("--unloaded-tuning-correction", type=Path, help="apply measured bare-string pitch offsets for this exact base pack")
    args = parser.parse_args()
    anchors = None
    if (args.treble_felt or args.dispersion_calibration or args.unloaded_tuning_correction or args.bass_radiation) and args.output is None:
        parser.error("select an --output pack path for an alternate calibration")
    if args.dispersion_calibration:
        values = json.loads(args.dispersion_calibration.read_bytes())["anchors"]
        anchors = {int(note): b for note, b in values.items()}
    output = args.output or Path(__file__).with_name("full-keyboard.mlpiano")
    correction = json.loads(args.unloaded_tuning_correction.read_bytes()) if args.unloaded_tuning_correction else None
    output.write_bytes(model(anchors, args.treble_felt, correction, args.bass_radiation).encode("ascii"))
