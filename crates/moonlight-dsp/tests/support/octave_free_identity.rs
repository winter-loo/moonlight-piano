use super::{
    PianoEvent, PianoEventKind, RealtimeState, RenderInstrument, HAMMER_SUBSTEPS, MODE_CAPACITY,
};
use crate::{OctaveEngine, OctaveState};
use moonlight_model::{parse_rigid_octave, RigidOctave};

const MODEL: &str = include_str!("../../../../fixtures/physical-octave/middle-octave.mlpiano");

fn rigid_keyboard(pack: &RigidOctave, rate: u32) -> Box<super::KeyboardState> {
    let OctaveState::Rigid(bank) = OctaveEngine::new(pack, rate, 17).unwrap().realtime else {
        panic!("rigid fixture selected the unison route");
    };
    bank
}

// Visit every mode at each substep, independently of the mode-first production loop.
fn scalar_frame(key: &mut RealtimeState, ordered: bool) -> f64 {
    key.move_damper();
    let m = &mut key.modes;
    let d = &mut key.action.diagnostics;
    let h = key.action.step_seconds;
    for _ in 0..HAMMER_SUBSTEPS {
        let mut energy = 0.0;
        let mut subtotal = 0.0;
        for i in 0..key.mode_count {
            let mid = m.velocity_scale[i] * m.velocity[i] + m.position_scale[i] * m.position[i];
            m.position[i] += h * mid;
            m.velocity[i] = 2.0 * mid - m.velocity[i];
            energy += 0.5
                * (key.action.hammer_parameters.modal_mass_kg * m.velocity[i] * m.velocity[i]
                    + m.stiffness[i] * m.position[i] * m.position[i]);
            let loss = h * m.damping[i] * mid * mid;
            if ordered {
                d.dissipated_energy_joules += loss;
            } else {
                subtotal += loss;
            }
        }
        if !ordered {
            d.dissipated_energy_joules += subtotal;
        }
        d.string_energy_joules = energy;
        d.total_energy_joules = energy;
        let error = energy + d.dissipated_energy_joules - d.input_energy_joules;
        d.max_energy_error_joules = d.max_energy_error_joules.max(error.abs());
    }
    key.action.hammer_position = 0.0;
    let mut output = 0.0;
    for i in 0..key.mode_count {
        key.action.hammer_position += m.strike_weight[i] * m.position[i];
        output += m.output_weight[i] * m.velocity[i];
    }
    output * key.output_gain
}

fn check_state(actual: &RealtimeState, expected: &RealtimeState) {
    let bits = |key: &RealtimeState| {
        let d = key.action.diagnostics;
        [
            key.action.hammer_position,
            key.action.damper_lift,
            key.compliance,
            d.force_newtons,
            d.peak_force_newtons,
            d.compression_meters,
            d.peak_compression_meters,
            d.initial_velocity_mps,
            d.hammer_velocity_mps,
            d.contact_seconds,
            d.hammer_energy_joules,
            d.input_energy_joules,
            d.tuning_work_joules,
            d.string_energy_joules,
            d.total_energy_joules,
            d.dissipated_energy_joules,
            d.max_energy_error_joules,
        ]
        .map(f64::to_bits)
    };
    assert_eq!(actual.action.diagnostics, expected.action.diagnostics);
    assert_eq!(bits(actual), bits(expected), "note {}", actual.action.note);
    assert_eq!(actual.action.hammer_active, expected.action.hammer_active);
    let a = &actual.modes;
    let b = &expected.modes;
    for (x, y) in [
        (&a.position, &b.position),
        (&a.velocity, &b.velocity),
        (&a.midpoint_velocity, &b.midpoint_velocity),
        (&a.damping, &b.damping),
        (&a.velocity_scale, &b.velocity_scale),
        (&a.position_scale, &b.position_scale),
        (&a.force_scale, &b.force_scale),
    ] {
        assert_eq!(
            x.map(f64::to_bits),
            y.map(f64::to_bits),
            "note {}",
            actual.action.note
        );
    }
}

fn exercise(reference: &mut RealtimeState, trial: &mut RealtimeState, ordered: bool, lift: f64) {
    for key in [&mut *reference, &mut *trial] {
        key.reset();
        key.set_damper_lift(lift);
    }
    let targets = [lift, lift, lift, lift, 0.0, 1.0, 1.0, 0.0];
    for (frame, target) in targets.into_iter().enumerate() {
        for key in [&mut *reference, &mut *trial] {
            key.action.pedal_lift = target;
            if frame == 1 || frame == 2 {
                for i in 0..MODE_CAPACITY {
                    let sign = if i % 2 == 0 { -1.0 } else { 1.0 };
                    let size = if frame == 1 {
                        0.0
                    } else {
                        1e-7 * (i + 1) as f64
                    };
                    key.modes.position[i] = sign * size;
                    key.modes.velocity[i] = -sign * size;
                }
            }
        }
        let expected = scalar_frame(reference, ordered);
        let actual = if ordered {
            trial.render_frame()
        } else {
            trial.free_frame::<false>()
        };
        assert_eq!(
            actual.to_bits(),
            expected.to_bits(),
            "note {} frame {frame}",
            trial.action.note
        );
        check_state(trial, reference);
    }
}

#[test]
fn octave_free_frames_preserve_both_loss_orders_and_moving_dampers() {
    // Extra test partials exercise the full bank without bypassing the Nyquist guard.
    let extended = format!("{MODEL}\n{}", "partial=1.8,0.025\n".repeat(8));
    for rate in [8_000, 44_100, 48_000, 96_000, 384_000] {
        let pack = parse_rigid_octave(&extended, rate).unwrap();
        let keys = || rigid_keyboard(&pack, rate).keys;
        for (mut a, mut b) in keys().into_iter().zip(keys()) {
            let available = a.mode_count;
            if rate >= 44_100 {
                assert_eq!(available, MODE_CAPACITY);
            }
            for count in 1..=available {
                a.mode_count = count;
                b.mode_count = count;
                for lift in [0.0, 0.5, 1.0] {
                    exercise(&mut a, &mut b, true, lift);
                    exercise(&mut a, &mut b, false, lift);
                }
            }
        }
    }
}

#[test]
fn pedal_before_first_chord_preserves_the_octave_sum_and_key_states() {
    for rate in [44_100, 48_000] {
        let pack = parse_rigid_octave(MODEL, rate).unwrap();
        let mut keyboard = rigid_keyboard(&pack, rate);
        let mut keys = rigid_keyboard(&pack, rate).keys;
        keyboard.apply_event(PianoEvent {
            frame: 0,
            kind: PianoEventKind::Sustain { position: 0.5 },
        });
        for key in &mut keys {
            key.action.pedal_lift = 0.5;
        }
        for frame in 0..512 {
            let mut sum = 0.0_f64;
            for key in &mut keys {
                if frame < 32 {
                    key.move_damper();
                    continue;
                }
                if frame == 32 {
                    let event = PianoEvent {
                        frame,
                        kind: PianoEventKind::NoteOn {
                            note: key.action.note,
                            velocity: 0.7,
                        },
                    };
                    key.apply_event(event);
                    keyboard.apply_event(event);
                }
                sum += if key.action.hammer_active {
                    key.step_string()
                } else {
                    scalar_frame(key, false)
                };
            }
            assert_eq!(
                keyboard.render_frame().to_bits(),
                sum.to_bits(),
                "rate {rate} frame {frame}"
            );
            for (actual, expected) in keyboard.keys.iter().zip(&keys) {
                check_state(actual, expected);
            }
        }
        assert!(keys
            .iter()
            .all(|key| !key.action.hammer_active && key.action.diagnostics.contact_count > 0));
    }
}
