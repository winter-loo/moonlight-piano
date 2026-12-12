use super::{RealtimeState, HAMMER_SUBSTEPS, MODE_CAPACITY};
use crate::PianoEngine;
use moonlight_model::parse_model_pack;

fn reference(state: &mut RealtimeState) -> f64 {
    let h = state.step_seconds;
    for _ in 0..HAMMER_SUBSTEPS {
        let mut energy = 0.;
        for mode in state.modes.iter_mut().take(state.mode_count) {
            let midpoint = mode.free_midpoint();
            energy += mode.advance(h, midpoint);
            state.diagnostics.dissipated_energy_joules += h * mode.damping * midpoint * midpoint;
        }
        state.record_energy(energy);
    }
    state.hammer_position = state.string_position();
    let mut sum = 0.;
    for mode in state.modes.iter().take(state.mode_count) {
        sum += mode.velocity * mode.output_weight;
    }
    sum
}

#[test]
fn paired_modes_match_serial_free_motion_including_signed_zero() {
    let text = include_str!("../../../../fixtures/physical-c4/minimal-c4.mlpiano");
    for rate in [8000, 44100, 48000, 96000, 384000] {
        let model = parse_model_pack(text, rate).unwrap();
        for lift in [0.0, 0.5, 1.0] {
            for count in 1..=MODE_CAPACITY {
                let mut a = PianoEngine::new(&model, rate, 17).unwrap().realtime;
                let mut b = PianoEngine::new(&model, rate, 17).unwrap().realtime;
                for state in [&mut a, &mut b] {
                    for i in state.mode_count..count {
                        state.modes[i] = state.modes[i % state.mode_count];
                    }
                    state.mode_count = count;
                    state.set_damper_lift(lift);
                }
                for frame in 0..130 {
                    if frame == 1 || frame == 2 {
                        for state in [&mut a, &mut b] {
                            for (k, m) in state.modes.iter_mut().take(count).enumerate() {
                                let sign = if k % 2 == 0 { -1. } else { 1. };
                                let size = if frame == 1 {
                                    0.
                                } else {
                                    1e-6 * (k + 1) as f64
                                };
                                m.velocity = -sign * size;
                                m.position = sign * size;
                            }
                        }
                    }
                    let expected = reference(&mut a);
                    b.free_frame();
                    let mut actual = 0.0_f64;
                    for mode in b.modes.iter().take(b.mode_count) {
                        actual += mode.velocity * mode.output_weight;
                    }
                    assert_eq!(actual.to_bits(), expected.to_bits());
                    assert_eq!(b.hammer_position.to_bits(), a.hammer_position.to_bits());
                    assert_eq!(a.diagnostics, b.diagnostics);
                    let energy_bits = |state: &RealtimeState| {
                        let d = state.diagnostics;
                        [
                            d.hammer_velocity_mps,
                            d.hammer_energy_joules,
                            d.string_energy_joules,
                            d.total_energy_joules,
                            d.dissipated_energy_joules,
                            d.max_energy_error_joules,
                        ]
                        .map(f64::to_bits)
                    };
                    assert_eq!(energy_bits(&a), energy_bits(&b));
                    for (x, y) in a.modes.iter().zip(&b.modes) {
                        assert_eq!(x.position.to_bits(), y.position.to_bits());
                        assert_eq!(x.velocity.to_bits(), y.velocity.to_bits());
                        assert_eq!(x.midpoint_velocity.to_bits(), y.midpoint_velocity.to_bits());
                    }
                }
            }
        }
    }
}
