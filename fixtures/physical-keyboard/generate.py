"""Generate the independent A0–C8 development scale. SI units throughout."""
import argparse
import hashlib
import json
import math
from pathlib import Path


# A single linear readout trim preserves the balance between strings and board.
LINE_GAIN = 0.5


BASE_PACK = Path(__file__).with_name("full-keyboard.mlpiano")
ELASTIC_CALIBRATION = Path(__file__).with_name("elastic-calibration.json")
MIDI_KEYS = {str(n): n for n in range(21, 109)}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _finite_float(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number: {token}")
    return value


def read_calibration(path):
    data = json.loads(path.read_bytes(), object_pairs_hook=_unique_object,
                      parse_float=_finite_float, parse_constant=_finite_float)
    if not isinstance(data, dict):
        raise ValueError(f"expected a calibration object in {path}")
    return data


def _midi_values(data, field):
    values = data.get(field)
    if not isinstance(values, dict):
        raise ValueError(f"expected a MIDI map in {field}")
    for key, value in values.items():
        if key not in MIDI_KEYS or type(value) not in (int, float):
            raise ValueError(f"invalid {field} entry for MIDI {key}")
        yield MIDI_KEYS[key], value


def _bounded(value, low, high):
    return type(value) in (int, float) and low <= value <= high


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


def string_scale():
    lengths = [(21, 1.95), (33, 1.80), (45, 1.50), (57, 1.05),
               (69, 0.65), (81, 0.35), (93, 0.18), (108, 0.065)]
    scale = {}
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
        if tension <= 0 or not 0 < dispersion < 0.1:
            raise ValueError(f"Invalid scale at {note}")
        scale[note] = count, linear_mass * length / 2, float(f"{dispersion:.12g}")
    return scale


def calibrated_dispersions(scale, anchors):
    if not isinstance(anchors, dict) or not anchors or any(
            type(note) is not int or note not in scale or type(b) not in (int, float)
            or not 0 < b < 0.1 for note, b in anchors.items()):
        raise ValueError("dispersion anchors require MIDI 21–108 and finite B between 0 and 0.1")
    from scipy.interpolate import PchipInterpolator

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
    calibration = read_calibration(ELASTIC_CALIBRATION)
    unloaded_tuning = calibration.get("unloadedTuningCents")
    if (not isinstance(unloaded_tuning, list) or len(unloaded_tuning) != 88
            or not all(_bounded(value, -100, 100) for value in unloaded_tuning)):
        raise ValueError("expected 88 unloaded tuning values within ±100 cents in MIDI order")
    if not _bounded(calibration.get("boardPortStiffnessNPerM"), 1e-5, 1e7):
        raise ValueError("invalid board port stiffness")
    damper = calibration.get("c4DamperStrength")
    if not _bounded(damper, 0, 4) or damper == 0:
        raise ValueError("the C4 damper interpolation requires a strength above zero and at most 4")
    lines = ["MOONLIGHT_PHYSICAL_KEYBOARD_V1", "instrument_id=development-88-v2",
             row("output_gain", 0.022 * LINE_GAIN), "unison_width=1", "damper_clearance_lift=0.75"]
    for n in range(1, 17):
        lines.append(row("partial", 6.0 / n**0.52, 1.0 / n**1.2))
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
    c6_stiffness = 5e10 * (c6_pitch/261.6256)**1.25
    for note, (count, modal_mass, _) in scale.items():
        x = (note-21)/87
        stretch_cents, pitch = stretch_and_pitch(note)
        mass = hammer_mass(note)
        # A0 and C4 held-note measurements anchor the passive decay controls.
        intrinsic_ratio = (smooth_ratio(note, 21, 60, 3, 2) if note <= 60
                           else smooth_ratio(note, 60, 96, 2, 1))
        nominal_decay = 1.60 * 0.28**x
        lines.append(row("string", note, stretch_cents, dispersion[note], nominal_decay*intrinsic_ratio,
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
        if treble_felt and note > 96:
            position = min((note-96)/10, 1.0)
            blend = position**2 * (3-2*position)
            # A small-compression half-cycle on a rigid support lasts one string period.
            linear_stiffness = blend * mass * (math.pi*pitch)**2
            lines.append(row("felt_linear_n_per_m", note, linear_stiffness))
        rest_strength = (smooth_ratio(note, 36, 60, 0.30, 0.55) if note <= 60
                         else smooth_ratio(note, 60, 86, 0.55, 1))
        # The release fit used the serialized twelve-digit damper strengths as its input.
        nominal_strength = float(f"{rest_strength * min(1.0, max(0.0, (90-note)/4)):.12g}")
        c4_ratio = damper / 0.55
        correction = (smooth_ratio(note, 36, 60, 1, c4_ratio) if note <= 60
                      else smooth_ratio(note, 60, 86, c4_ratio, 1))
        strength = nominal_strength * correction
        if not 0 <= strength <= 4:
            raise ValueError(f"invalid interpolated damper strength at MIDI {note}")
        lines.append(row("damper", note, strength))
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
    lines.append(row("board_output_gain", 1.2 * LINE_GAIN))
    for k, freq in enumerate([52, 89, 148, 205, 259, 327, 392, 489, 523, 657, 812, 1081, 1377, 1910]):
        shape = [math.sin(math.pi*((k+1)*0.26+0.8)*(0.08+0.84*x)) for x in coordinates]
        left = math.cos((k+1)*0.61)*0.8
        right = math.cos((k+1)*0.84)*0.77
        lines.append(row("board_mode", freq, 1.7/(1+0.12*k), 0.5/(1+0.13*k), left, right, *shape))
    lines.append(row("board_port_stiffness_n_per_m", calibration["boardPortStiffnessNPerM"]))
    lines.append(row("unloaded_tuning_cents", *unloaded_tuning))
    if tuning_correction is not None:
        base = ("\n".join(lines)+"\n").encode("ascii")
        if hashlib.sha256(base).hexdigest() != tuning_correction.get("basePackSha256"):
            raise ValueError("unloaded tuning correction belongs to a different instrument pack")
        corrected = unloaded_tuning.copy()
        for note, delta in _midi_values(tuning_correction, "offsetCentsByMidiNote"):
            if not -200 <= delta <= 200:
                raise ValueError(f"invalid unloaded tuning correction for MIDI {note}")
            cents = float(f"{corrected[note-21]:.12g}") + delta
            if not -100 <= cents <= 100:
                raise ValueError(f"unloaded tuning out of range at MIDI {note}")
            corrected[note-21] = cents
        lines[-1] = row("unloaded_tuning_cents", *corrected)
    return "\n".join(lines)+"\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dispersion-calibration", type=Path, help="JSON with equivalent string B anchors by MIDI note")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--treble-felt", action="store_true", help="use the measured-response trial with parallel linear felt above MIDI 96")
    parser.add_argument("--bass-radiation", action="store_true", help="add measured upper-bass radiation weights on up to eight additional transverse orders")
    parser.add_argument("--unloaded-tuning-correction", type=Path, help="apply measured bare-string pitch offsets for this exact base pack")
    args = parser.parse_args(argv)
    anchors = None
    alternate = args.treble_felt or args.dispersion_calibration or args.unloaded_tuning_correction or args.bass_radiation
    if alternate and args.output is None:
        parser.error("select an --output pack path for an alternate calibration")
    output = args.output or BASE_PACK
    protected = [ELASTIC_CALIBRATION, args.dispersion_calibration, args.unloaded_tuning_correction, Path(__file__)]
    if alternate:
        protected.append(BASE_PACK)
    for path in protected:
        if path and (output.resolve() == path.resolve() or
                     (output.exists() and path.exists() and output.samefile(path))):
            parser.error(f"output would overwrite the baseline or a generator input: {path}")
    if args.dispersion_calibration:
        data = read_calibration(args.dispersion_calibration)
        if "velocity" in data and (type(data["velocity"]) is not int or not 1 <= data["velocity"] <= 127):
            raise ValueError("invalid calibration velocity")
        anchors = dict(_midi_values(data, "anchors"))
    correction = read_calibration(args.unloaded_tuning_correction) if args.unloaded_tuning_correction else None
    output.write_bytes(model(anchors, args.treble_felt, correction, args.bass_radiation).encode("ascii"))


if __name__ == "__main__":
    main()
