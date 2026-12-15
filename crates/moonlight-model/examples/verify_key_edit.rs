//! Check the compiled scope of a single-key V1 edit at both host rates.
use moonlight_model::{
    parse_physical_keyboard, ModeSpec, OctaveKey, PhysicalKeyboard, StringCourse, KEYBOARD_FIRST,
    KEYBOARD_MAGIC, KEYBOARD_PACK_MAX_BYTES, KEYBOARD_PORTS,
};
use std::{
    env,
    error::Error,
    ffi::OsStr,
    fs::File,
    io::{Read, Write},
};

type Result<T> = std::result::Result<T, Box<dyn Error>>;
type Keyboard = PhysicalKeyboard<KEYBOARD_PORTS>;

fn read_pack(path: &OsStr) -> Result<String> {
    let mut text = String::new();
    File::open(path)?
        .take(KEYBOARD_PACK_MAX_BYTES as u64 + 1)
        .read_to_string(&mut text)?;
    if text.len() > KEYBOARD_PACK_MAX_BYTES {
        return Err("keyboard exceeds 1 MiB".into());
    }
    Ok(text)
}

fn same_globals(a: &Keyboard, b: &Keyboard) -> bool {
    let (Some(x), Some(y)) = (&a.board, &b.board) else {
        return false;
    };
    a.instrument_id() == b.instrument_id()
        && a.contact_static_compliance == b.contact_static_compliance
        && a.bridge_resistance == b.bridge_resistance
        && a.unison_ports == b.unison_ports
        && a.unison_width == b.unison_width
        && a.damper_clearance_lift == b.damper_clearance_lift
        && x.port_resistance == y.port_resistance
        && x.port_stiffness_n_per_m == y.port_stiffness_n_per_m
        && x.output_gain == y.output_gain
        && x.modes.len() == y.modes.len()
        && x.modes.iter().zip(&y.modes).all(|(m, n)| {
            m.mass_kg == n.mass_kg
                && m.frequency_hz == n.frequency_hz
                && m.t60_seconds == n.t60_seconds
                && m.bridge_shapes == n.bridge_shapes
                && m.pickups == n.pickups
        })
}

fn course_values(c: &StringCourse) -> [f64; 7] {
    [
        c.detune_cents,
        c.decay_ratio,
        c.modal_mass_kg,
        c.polarization_cents,
        c.secondary_decay_ratio,
        c.hammer_angle_degrees,
        c.bridge_angle_degrees,
    ]
}

fn same_action(a: &OctaveKey, b: &OctaveKey) -> bool {
    a.strike_position_ratio == b.strike_position_ratio
        && a.hammer_mass_kg == b.hammer_mass_kg
        && a.loudest_velocity_mps == b.loudest_velocity_mps
        && a.damper_strength == b.damper_strength
        && a.felt_coefficients == b.felt_coefficients
        && a.felt_linear_stiffness_n_per_m == b.felt_linear_stiffness_n_per_m
}

fn changed_modes(a: &[ModeSpec], b: &[ModeSpec]) -> usize {
    a.len().abs_diff(b.len()) + a.iter().zip(b).filter(|(x, y)| x != y).count()
}

fn check_rate(base: &str, edited: &str, midi: u8, rate: u32) -> Result<String> {
    let before = parse_physical_keyboard(base, rate)?;
    let after = parse_physical_keyboard(edited, rate)?;
    if !same_globals(&before, &after) {
        return Err("shared board or global settings changed".into());
    }
    let mut report = None;
    for (a, b) in before.keys().iter().zip(after.keys()) {
        let (x, y) = (&a.model, &b.model);
        if x.note != y.note
            || x.instrument_id != y.instrument_id
            || x.schema_version != y.schema_version
            || x.output_gain != y.output_gain
        {
            return Err("key identity or output gain changed".into());
        }
        let courses = !a
            .courses
            .iter()
            .map(course_values)
            .eq(b.courses.iter().map(course_values));
        let action = !same_action(a, b);
        if x.note != midi {
            if x != y
                || a.contact_only_modes != b.contact_only_modes
                || courses
                || action
                || a.tuning_cents != b.tuning_cents
                || a.inharmonicity != b.inharmonicity
            {
                return Err(format!("unexpected edit at MIDI {}", x.note).into());
            }
            continue;
        }
        let modes = changed_modes(&x.modes[..x.mode_count], &y.modes[..y.mode_count])
            + changed_modes(&a.contact_only_modes, &b.contact_only_modes);
        let target = b.tuning_cents - a.tuning_cents;
        let modal = 1200.0 * (y.modes[0].frequency_hz / x.modes[0].frequency_hz).log2();
        // The bridge-loaded target and unloaded fundamental may differ in absolute pitch.
        // Compare their shifts, allowing only rounding of the V1 decimal representation.
        if (target == 0.0 && modal.abs() > 1e-9)
            || (target != 0.0 && (target * modal <= 0.0 || (target - modal).abs() > 1e-8))
        {
            return Err("target and unloaded tuning shifts disagree".into());
        }
        if modes == 0 && !courses && !action {
            return Err("no compiled physical change at the requested key".into());
        }
        report = Some(format!(
            concat!(
                r#"{{"rateHz":{},"targetDeltaCents":{},"modalDeltaCents":{},"#,
                r#""changedModes":{},"coursesChanged":{},"actionChanged":{}}}"#
            ),
            rate, target, modal, modes, courses, action
        ));
    }
    report.ok_or_else(|| "MIDI note outside the 88-key keyboard".into())
}

fn verify(base: &str, edited: &str, midi: u8) -> Result<String> {
    for text in [base, edited] {
        let header = text
            .lines()
            .map(str::trim)
            .find(|l| !l.is_empty() && !l.starts_with('#'));
        if header != Some(KEYBOARD_MAGIC) {
            return Err("expected a V1 physical keyboard".into());
        }
    }
    let low = check_rate(base, edited, midi, 44_100)?;
    let high = check_rate(base, edited, midi, 48_000)?;
    Ok(format!(
        r#"{{"midi":{midi},"unchangedKeys":{},"ratesHz":[44100,48000],"checks":[{low},{high}]}}"#,
        KEYBOARD_PORTS - 1
    ))
}

fn retune(base: &str, midi: u8, cents: f64) -> Result<String> {
    if !cents.is_finite() || cents == 0.0 {
        return Err("expected a finite nonzero tuning interval".into());
    }
    let mut edited = String::with_capacity(base.len());
    let mut changed = [false; 2];
    for line in base.split_inclusive('\n') {
        let Some((name, values)) = line.split_once('=') else {
            edited.push_str(line);
            continue;
        };
        let (which, index) = match name.trim() {
            "string"
                if values
                    .split_once(',')
                    .is_some_and(|(key, _)| key.trim().parse::<u8>() == Ok(midi)) =>
            {
                (0, 1)
            }
            "unloaded_tuning_cents" => (1, usize::from(midi - KEYBOARD_FIRST)),
            _ => {
                edited.push_str(line);
                continue;
            }
        };
        let mut fields = values.split(',').collect::<Vec<_>>();
        let value = fields.get_mut(index).ok_or("missing tuning value")?;
        let cell = value.trim();
        let old = cell.parse::<f64>()?;
        let new = old + cents;
        if !(-100.0..=100.0).contains(&new) || new == old || changed[which] {
            return Err("invalid or duplicate tuning edit".into());
        }
        changed[which] = true;
        let replacement = value.replacen(cell, &new.to_string(), 1);
        *value = &replacement;
        edited.push_str(name);
        edited.push('=');
        edited.push_str(&fields.join(","));
    }
    if changed != [true; 2] {
        return Err("expected explicit target and unloaded tuning".into());
    }
    Ok(edited)
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let (base, edited, midi, interval) = match args.as_slice() {
        [base, edited, midi] => (base, edited, midi, None),
        [base, edited, midi, cents] => (base, edited, midi, Some(cents)),
        _ => return Err("usage: verify_key_edit BASE EDITED MIDI [DELTA_CENTS]".into()),
    };
    let midi: u8 = midi.to_str().ok_or("invalid MIDI number")?.parse()?;
    if !(KEYBOARD_FIRST..KEYBOARD_FIRST + KEYBOARD_PORTS as u8).contains(&midi) {
        return Err("MIDI note outside the 88-key keyboard".into());
    }
    let base = read_pack(base)?;
    let report = if let Some(interval) = interval {
        let candidate = retune(
            &base,
            midi,
            interval.to_str().ok_or("invalid interval")?.parse()?,
        )?;
        let report = verify(&base, &candidate, midi)?;
        File::create_new(edited)?.write_all(candidate.as_bytes())?;
        report
    } else {
        verify(&base, &read_pack(edited)?, midi)?
    };
    println!("{report}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    const BASE: &str = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");

    #[test]
    fn every_key_can_be_retuned_in_isolation() {
        let before = parse_physical_keyboard(BASE, 48000).unwrap();
        for note in KEYBOARD_FIRST..KEYBOARD_FIRST + KEYBOARD_PORTS as u8 {
            let delta = if note % 2 == 0 { 1.25 } else { -1.25 };
            let edited = retune(BASE, note, delta).unwrap();
            verify(BASE, &edited, note).unwrap();
            let after = parse_physical_keyboard(&edited, 48000).unwrap();
            let i = usize::from(note - KEYBOARD_FIRST);
            assert!(
                (after.keys()[i].tuning_cents - before.keys()[i].tuning_cents - delta).abs() < 1e-9
            );
        }
    }

    #[test]
    fn rejects_invalid_or_one_sided_tuning_edits() {
        for delta in [0.0, f64::NAN, f64::INFINITY, 201.0, -201.0] {
            assert!(retune(BASE, 60, delta).is_err());
        }
        let bare = shift(
            BASE,
            "unloaded_tuning_cents=",
            usize::from(60 - KEYBOARD_FIRST),
            3.0,
        );
        assert!(verify(BASE, &bare, 60).is_err());
    }

    fn shift(text: &str, prefix: &str, index: usize, delta: f64) -> String {
        let row = text.lines().find(|l| l.starts_with(prefix)).unwrap();
        let mut fields: Vec<_> = row
            .strip_prefix(prefix)
            .unwrap()
            .split(',')
            .map(str::to_owned)
            .collect();
        fields[index] = (fields[index].parse::<f64>().unwrap() + delta).to_string();
        text.replacen(row, &format!("{prefix}{}", fields.join(",")), 1)
    }

    #[test]
    fn tuning_must_move_the_actual_fundamental_by_the_requested_interval() {
        let target = shift(BASE, "string=60,", 0, 3.0);
        let unload = |delta| {
            shift(
                &target,
                "unloaded_tuning_cents=",
                usize::from(60 - KEYBOARD_FIRST),
                delta,
            )
        };
        for wrong in [&target, &unload(2.0)] {
            assert_eq!(
                verify(BASE, wrong, 60).unwrap_err().to_string(),
                "target and unloaded tuning shifts disagree"
            );
        }
        let report = verify(BASE, &unload(3.0), 60).unwrap();
        assert_eq!(report.matches(r#""targetDeltaCents":3"#).count(), 2);
        assert!(report.contains(r#""rateHz":44100"#) && report.contains(r#""rateHz":48000"#));
    }

    #[test]
    fn reports_changes_to_course_and_damper_without_retuning() {
        let course = shift(BASE, "course=60,", 1, 0.01);
        let edited = shift(&course, "damper=60,", 0, 0.01);
        let report = verify(BASE, &edited, 60).unwrap();
        assert_eq!(
            report
                .matches(r#""changedModes":0,"coursesChanged":true,"actionChanged":true"#)
                .count(),
            2
        );
    }

    #[test]
    fn rejects_collateral_edits_and_no_effect() {
        let decay = shift(BASE, "string=60,", 2, 0.1);
        verify(BASE, &decay, 60).unwrap();
        for (prefix, reason) in [
            ("damper=61,", "unexpected edit at MIDI 61"),
            ("course=61,", "unexpected edit at MIDI 61"),
            ("unison_width=", "shared board or global settings changed"),
            (
                "board_output_gain=",
                "shared board or global settings changed",
            ),
        ] {
            let extra = shift(&decay, prefix, 0, 0.01);
            assert_eq!(verify(BASE, &extra, 60).unwrap_err().to_string(), reason);
        }
        assert!(verify(BASE, &format!("# comment\n{BASE}"), 60).is_err());
        assert!(verify(BASE, &decay, 61).is_err());
    }
}
