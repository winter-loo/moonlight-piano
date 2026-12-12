use super::{HammerParameters, RealtimeState};
use crate::PianoEngine;
use moonlight_model::parse_model_pack;

fn serial_force(state: &RealtimeState, before: f64, free: f64) -> f64 {
    let mut low = 0.0;
    let mut high = state.contact_force(before, free).max(0.0);
    for _ in 0..32 {
        let middle = 0.5 * (low + high);
        let after = free - state.compliance * middle;
        let candidate = state.contact_force(before, after).max(0.0);
        if middle < candidate {
            low = middle;
        } else {
            high = middle;
        }
    }
    0.5 * (low + high)
}

#[test]
fn paired_contact_matches_every_bit_of_the_serial_bisection() {
    let input = include_str!("../../../../fixtures/physical-c4/minimal-c4.mlpiano");
    for rate in [8000, 44_100, 48_000, 96_000, 384_000] {
        let model = parse_model_pack(input, rate).unwrap();
        for (stiffness, damping) in [(1e8, 0.0), (1e11, 3e6), (1e14, 1e9)] {
            let hammer = HammerParameters {
                stiffness_newtons_per_cubic_meter: stiffness,
                damping_newton_seconds_per_cubic_meter: damping,
                ..HammerParameters::default()
            };
            let mut state = PianoEngine::new_with_hammer(&model, rate, 17, hammer)
                .unwrap()
                .realtime;
            for lift in [0.0, 0.5, 1.0] {
                state.set_damper_lift(lift);
                for before in [-1e-6, -0.0, 0.0, 1e-9, 1e-6, 5e-5, 1e-4, 5e-4, 1e-3, 1e-2] {
                    for speed in -128..=128 {
                        let free = before + (f64::from(speed) / 16.0) * state.step_seconds;
                        let expected = serial_force(&state, before, free).to_bits();
                        let actual = state.solve_contact(before, free).to_bits();
                        assert_eq!(
                        actual, expected,
                        "rate={rate} k={stiffness} c={damping} lift={lift} before={before} free={free}"
                    );
                    }
                }
            }
        }
    }
}
