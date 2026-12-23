/// One transverse polarization of one physical string at a given partial.
#[derive(Clone, Copy, Debug)]
pub struct Polarization {
    pub mass_kg: f64,
    pub frequency_hz: f64,
    pub t60_seconds: f64,
    pub hammer_weight: f64,
    pub bridge_weight: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum UnisonError {
    InvalidTopology,
    InvalidCoordinate,
    InvalidBridge,
    InvalidStep,
}

mod state;
use state::{ColdAxis, HotAxis};
pub use state::{
    FreeLaneSnapshot, FreeMotion, StepWork, UnisonPartial, HAMMER_SUBSTEPS, MAX_COUPLED_PARTIALS,
};

impl<const N: usize> UnisonPartial<N> {
    /// Apply the same lift to both axes but allow less loss transverse to
    /// the main damper motion. Intrinsic decay and bridge loading are unchanged.
    pub fn with_secondary_damper_ratio(mut self, ratio: f64) -> Result<Self, UnisonError> {
        if !(0.1..=1.0).contains(&ratio) {
            return Err(UnisonError::InvalidCoordinate);
        }
        self.secondary_damper_ratio = ratio;
        if self.damper_rate != 0.0 {
            self.set_damper_rate(self.damper_rate);
        }
        Ok(self)
    }

    /// Match the normal-width static deflection under a held force as well as
    /// the free discrete poles. These coordinates have no acoustic pickup.
    pub fn with_contact_static_compliance(
        normal: [Polarization; N],
        center_hz: f64,
        h: f64,
        resistance: f64,
    ) -> Result<Self, UnisonError> {
        let mut group = Self::with_width_range(normal, center_hz, h, resistance)?;
        for ((hot, cold), spec) in group.hot.iter_mut().zip(&mut group.cold).zip(normal) {
            let decay = 3.0 * std::f64::consts::LN_10 / spec.t60_seconds;
            let omega = std::f64::consts::TAU * spec.frequency_hz;
            let scale = spec.mass_kg * (omega * omega + decay * decay) / hot.stiffness;
            hot.mass *= scale;
            hot.stiffness *= scale;
            cold.stiffness_anchors = cold.stiffness_anchors.map(|k| k * scale);
            cold.free_resistance *= scale;
            cold.impulse_velocity_scale /= scale;
        }
        group.set_damper_rate(0.0);
        Ok(group)
    }

    pub fn with_width_range(
        normal: [Polarization; N],
        center_hz: f64,
        h: f64,
        resistance: f64,
    ) -> Result<Self, UnisonError> {
        let mut group = Self::new(normal, h, resistance)?;
        let zero = Self::new(
            normal.map(|axis| Polarization {
                frequency_hz: center_hz,
                ..axis
            }),
            h,
            resistance,
        )?;
        let wide = Self::new(
            normal.map(|axis| Polarization {
                frequency_hz: axis.frequency_hz * axis.frequency_hz / center_hz,
                ..axis
            }),
            h,
            resistance,
        )?;
        for (((cold, hot), low), high) in group
            .cold
            .iter_mut()
            .zip(&group.hot)
            .zip(zero.hot)
            .zip(wide.hot)
        {
            cold.stiffness_anchors = [low.stiffness, hot.stiffness, high.stiffness];
        }
        Ok(group)
    }

    /// Build a multi-rate partial whose free-vibration poles can be pre-warped
    /// exactly at the output frame step `h_frame` while retaining substep `h_sub`
    /// coefficients for nonlinear hammer contact.
    pub fn with_multirate_width_range(
        normal: [Polarization; N],
        center_hz: f64,
        h_sub: f64,
        h_frame: f64,
        resistance: f64,
        prewarp_at_frame_rate: bool,
    ) -> Result<Self, UnisonError> {
        let mut group = Self::with_width_range(normal, center_hz, h_sub, resistance)?;
        if !h_frame.is_finite() || !(h_sub..=0.001).contains(&h_frame) {
            return Err(UnisonError::InvalidStep);
        }
        if prewarp_at_frame_rate {
            let zero = Self::new(
                normal.map(|axis| Polarization {
                    frequency_hz: center_hz,
                    ..axis
                }),
                h_frame,
                resistance,
            )?;
            let mid = Self::new(normal, h_frame, resistance)?;
            let wide = Self::new(
                normal.map(|axis| Polarization {
                    frequency_hz: axis.frequency_hz * axis.frequency_hz / center_hz,
                    ..axis
                }),
                h_frame,
                resistance,
            )?;
            for ((((hot, cold), low), m), high) in group
                .hot
                .iter_mut()
                .zip(&mut group.cold)
                .zip(zero.hot)
                .zip(mid.hot)
                .zip(wide.hot)
            {
                hot.stiffness = m.stiffness;
                cold.free_resistance = m.resistance;
                cold.stiffness_anchors = [low.stiffness, m.stiffness, high.stiffness];
            }
        }
        group.h_frame = h_frame;
        group.set_damper_rate(0.0);
        Ok(group)
    }

    pub fn new(
        strings: [Polarization; N],
        step_seconds: f64,
        bridge_resistance_ns_per_m: f64,
    ) -> Result<Self, UnisonError> {
        if !matches!(N, 2 | 4 | 6) {
            return Err(UnisonError::InvalidTopology);
        }
        if !step_seconds.is_finite() || !(1e-7..=0.001).contains(&step_seconds) {
            return Err(UnisonError::InvalidStep);
        }
        if !(0.0..=1e5).contains(&bridge_resistance_ns_per_m) {
            return Err(UnisonError::InvalidBridge);
        }
        let h = step_seconds;
        let mut hot = [HotAxis::default(); N];
        let mut cold = [ColdAxis::default(); N];
        for ((h_axis, c_axis), spec) in hot.iter_mut().zip(&mut cold).zip(strings) {
            if !(1e-5..=10.0).contains(&spec.mass_kg)
                || !(0.1..0.5 / h).contains(&spec.frequency_hz)
                || !(0.001..=1000.0).contains(&spec.t60_seconds)
                || !(-1.0..=1.0).contains(&spec.hammer_weight)
                || !(-1.0..=1.0).contains(&spec.bridge_weight)
            {
                return Err(UnisonError::InvalidCoordinate);
            }
            let mass = spec.mass_kg;
            let (stiffness, resistance) =
                crate::midpoint_modal_coefficients(mass, spec.frequency_hz, spec.t60_seconds, h);

            *h_axis = HotAxis {
                mass,
                stiffness,
                resistance,
                hammer: spec.hammer_weight,
            };
            *c_axis = ColdAxis {
                stiffness_anchors: [stiffness; 3],
                free_resistance: resistance,
                normal_hammer: spec.hammer_weight,
                impulse_velocity_scale: spec.bridge_weight / mass,
            };
        }
        let mut result = Self {
            position: [0.0; N],
            velocity: [0.0; N],
            frame_inverse: [0.0; N],
            frame_position_scale: [0.0; N],
            frame_bridge_scale: [0.0; N],
            bridge: strings.map(|axis| axis.bridge_weight),
            hot,
            h_frame: h * HAMMER_SUBSTEPS as f64,
            bridge_resistance: bridge_resistance_ns_per_m,
            frame_bridge_factor: 0.0,
            cold,
            inverse: [0.0; N],
            position_scale: [0.0; N],
            bridge_scale: [0.0; N],
            force_scale: [0.0; N],
            h,
            bridge_factor: 0.0,
            contact_compliance: 0.0,
            damper_rate: 0.0,
            secondary_damper_ratio: 1.0,
        };
        result.set_damper_rate(0.0);
        Ok(result)
    }
}
#[cfg(test)]
mod tests {
    use super::*;

    const H: f64 = 1.0 / 48000.0;
    fn string_pair() -> [Polarization; 4] {
        std::array::from_fn(|i| Polarization {
            mass_kg: 0.016 + 0.002 * i as f64,
            frequency_hz: [440.0, 440.7, 441.5, 441.9][i],
            t60_seconds: 4.0 + i as f64,
            hammer_weight: if i == 0 { 1.0 } else { 0.0 },
            bridge_weight: [1.0, 0.14, -0.92, 0.18][i],
        })
    }

    #[test]
    fn secondary_loss_only_changes_the_damped_transverse_axis_and_remains_passive() {
        let axes = string_pair();
        let make = || UnisonPartial::with_width_range(axes, 440., H, 0.).unwrap();
        for invalid in [f64::NAN, f64::INFINITY, 0., -1., 1.01] {
            assert!(make().with_secondary_damper_ratio(invalid).is_err());
        }
        let mut control = make();
        let mut trial = make().with_secondary_damper_ratio(0.35).unwrap();
        for group in [&mut control, &mut trial] {
            group.apply_bridge_impulse(0.002);
            for _ in 0..160 {
                group.free_step();
            }
        }
        assert_eq!(
            control.coordinate_energies_j(),
            trial.coordinate_energies_j()
        );
        for group in [&mut control, &mut trial] {
            group.set_width_and_damper(1.25, 42.);
            group.set_grand_shift(0.4);
            let before: f64 = group.coordinate_energies_j().iter().sum();
            let mut loss = 0.;
            for _ in 0..4096 {
                let (_, dissipated) = group.free_step();
                assert!(dissipated >= 0.);
                loss += dissipated;
            }
            let after: f64 = group.coordinate_energies_j().iter().sum();
            assert!(after < before);
            assert!((before - after - loss).abs() < 1e-10 * before);
        }
        let old = control.coordinate_energies_j();
        let new = trial.coordinate_energies_j();
        for key in [0, 2] {
            assert_eq!(old[key], new[key]);
            assert!(new[key + 1] > old[key + 1]);
        }
    }

    #[test]
    fn contact_only_step_preserves_static_stiffness_and_resolves_held_force_displacement() {
        let h = 1.0 / 176_400.0;
        for fraction in [0.05, 0.21, 0.4] {
            let spec = Polarization {
                mass_kg: 1e-5,
                frequency_hz: fraction / h,
                t60_seconds: 1000.0,
                hammer_weight: 1.0,
                bridge_weight: 0.0,
            };
            let axes = [
                spec,
                Polarization {
                    hammer_weight: 0.0,
                    ..spec
                },
            ];
            let mut group =
                UnisonPartial::with_contact_static_compliance(axes, spec.frequency_hz, h, 0.0)
                    .unwrap();
            let omega = std::f64::consts::TAU * spec.frequency_hz;
            let decay = 3.0 * std::f64::consts::LN_10 / spec.t60_seconds;
            let k = spec.mass_kg * (omega * omega + decay * decay);
            assert!((group.hot[0].stiffness / k - 1.0).abs() < 1e-14);
            let mut work = 0.0;
            for step in 1..=40 {
                let result = group.free_motion().advance(1.0);
                work +=
                    result.applied_joules - result.string_loss_joules - result.bridge_loss_joules;
                let t = f64::from(step) * h;
                let phase = omega * t;
                let expected =
                    1.0 - (-decay * t).exp() * (phase.cos() + decay / omega * phase.sin());
                assert!((group.contact_position_m() * k - expected).abs() < 1e-6);
                assert!(((result.stored_joules - work) * k).abs() < 1e-12);
            }
        }
    }

    #[cfg(target_arch = "x86_64")]
    #[test]
    fn paired_motion_matches_every_scalar_substep_and_state() {
        fn compare<const N: usize>(rate: f64) {
            let make = |index: usize| {
                let center = if index == 0 { 428.0 } else { 1637.0 };
                let h = 1.0 / (rate * HAMMER_SUBSTEPS as f64);
                let axes = core::array::from_fn(|i| Polarization {
                    mass_kg: 0.004 + 0.001 * (index + i) as f64,
                    frequency_hz: center + 0.5 * i as f64,
                    t60_seconds: 2.0 + 0.3 * (index + i) as f64,
                    hammer_weight: 0.8 / (i + 1) as f64,
                    bridge_weight: 0.3 - 0.12 * i as f64,
                });
                if index == 0 {
                    UnisonPartial::<N>::with_width_range(axes, center, h, 0.013).unwrap()
                } else {
                    UnisonPartial::<N>::with_contact_static_compliance(axes, center, h, 0.8)
                        .unwrap()
                }
            };
            let mut paired = [make(0), make(1)];
            let mut scalar = [make(0), make(1)];
            for frame in 0..512 {
                for states in [&mut paired, &mut scalar] {
                    for (lane, p) in states.iter_mut().enumerate() {
                        if frame == 1 || frame == 400 {
                            p.set_grand_shift(0.25 * (lane + 1) as f64);
                            p.free_motion().advance(9.1 - lane as f64);
                        }
                        let width = (frame % 65) as f64 / 32.0;
                        let damper = if frame % 15 < 8 { 0.0 } else { 25.5 };
                        p.set_width_and_damper(width, damper);
                        if frame % 31 == 3 {
                            p.apply_bridge_impulse(1e-5 * (1.0 - 2.0 * lane as f64));
                        }
                    }
                }
                let [a, b] = &mut paired;
                for (energy, loss) in a.free_pair_frame(b) {
                    for (lane, p) in scalar.iter_mut().enumerate() {
                        let (expected_energy, expected_loss) = p.free_step();
                        assert_eq!(energy[lane].to_bits(), expected_energy.to_bits());
                        assert_eq!(loss[lane].to_bits(), expected_loss.to_bits());
                    }
                }
                for (a, b) in paired.iter().zip(&scalar) {
                    assert_eq!(a.position.map(f64::to_bits), b.position.map(f64::to_bits));
                    assert_eq!(a.velocity.map(f64::to_bits), b.velocity.map(f64::to_bits));
                }
            }
        }

        for rate in [44100.0, 48000.0] {
            compare::<2>(rate);
            compare::<4>(rate);
            compare::<6>(rate);
        }
    }

    #[test]
    fn passive_frame_matches_the_loaded_solve_through_damping_and_retuning() {
        let mut fast = UnisonPartial::with_width_range(string_pair(), 440.0, H, 0.8).unwrap();
        let mut reference = UnisonPartial::with_width_range(string_pair(), 440.0, H, 0.8).unwrap();
        for state in [&mut fast, &mut reference] {
            state.free_motion().advance(2.0);
        }
        let mut applied = 0.0;
        for step in 0..4000 {
            let width = 2.0 * f64::from(step) / 4000.0;
            let damper = if step < 850 { 0.0 } else { 40.0 };
            let before = fast.coordinate_energies_j().iter().sum::<f64>();
            let work = fast.set_width_and_damper(width, damper);
            applied += work.abs();
            reference.set_width_and_damper(width, damper);
            let (energy, loss) = fast.free_step();
            let exact = reference.free_motion().advance(0.0);
            assert_eq!(fast.velocities_mps(), reference.velocities_mps());
            assert!((before + work - energy - loss).abs() < 1e-17);
            assert!((loss - exact.string_loss_joules - exact.bridge_loss_joules).abs() < 1e-17);
        }
        assert!(applied > 0.0);
    }

    #[test]
    fn unstruck_string_receives_energy_only_through_reciprocal_bridge() {
        for resistance in [0.0, 1.8] {
            let mut p = UnisonPartial::new(string_pair(), H, resistance).unwrap();
            let mut input = 0.0;
            let mut loss = 0.0;
            let mut bridge_loss = 0.0;
            let mut peak_unstruck: f64 = 0.0;
            for n in 0..24_000 {
                let force = if n < 30 { 5.0 } else { 0.0 };
                let free = p.free_motion();
                let expected =
                    free.contact_position_after_m + free.contact_compliance_m_per_n * force;
                let w = free.advance(force);
                assert!((p.contact_position_m() - expected).abs() < 1e-16);
                input += w.applied_joules;
                loss += w.string_loss_joules;
                bridge_loss += w.bridge_loss_joules;
                let energies = p.coordinate_energies_j();
                assert!((energies.iter().sum::<f64>() + loss + bridge_loss - input).abs() < 1e-13);
                peak_unstruck = peak_unstruck.max(energies[2] + energies[3]);
            }
            eprintln!(
                "bridge={resistance:.2} Ns/m input={input:.9e} J peak undriven string={peak_unstruck:.9e} J bridge loss={bridge_loss:.9e} J"
            );
            if resistance == 0.0 {
                assert_eq!(peak_unstruck, 0.0);
                assert_eq!(bridge_loss, 0.0);
            } else {
                assert!(peak_unstruck > input * 0.03);
                assert!(bridge_loss > input * 0.1);
            }
        }
    }

    #[test]
    fn validates_topology_nyquist_and_passive_coefficients() {
        let axis = string_pair()[0];
        let unsupported = UnisonPartial::new([axis; 3], H, 1.0);
        assert!(matches!(unsupported, Err(UnisonError::InvalidTopology)));
        for bad in [f64::NAN, -1.0] {
            assert!(matches!(
                UnisonPartial::new([axis; 2], H, bad),
                Err(UnisonError::InvalidBridge)
            ));
        }
        let nyquist = Polarization {
            frequency_hz: 0.5 / H,
            ..axis
        };
        assert!(matches!(
            UnisonPartial::new([nyquist; 2], H, 1.0),
            Err(UnisonError::InvalidCoordinate)
        ));
        let mut single = UnisonPartial::new([axis; 2], H, 1.0).unwrap();
        single.free_motion().advance(0.0);
        assert_eq!(single.coordinate_energies_j(), [0.0; 2]);
    }

    #[test]
    fn three_strings_retain_split_free_frequencies_and_phase_on_restrike() {
        let axes = std::array::from_fn::<_, 6, _>(|i| Polarization {
            frequency_hz: 260.0 + 0.75 * i as f64,
            t60_seconds: 4.0 + i as f64,
            hammer_weight: (1.0 + i as f64) / 6.0,
            ..string_pair()[0]
        });
        let mut p = UnisonPartial::new(axes, H, 0.0).unwrap();
        let mut crossings = [0_u32; 6];
        let mut first = [0.0; 6];
        let mut last = [0.0; 6];
        for n in 0..48_000 {
            let prev = *p.velocities_mps();
            p.free_motion().advance(if n == 0 { 1.0 } else { 0.0 });
            for (i, &v) in p.velocities_mps().iter().enumerate() {
                if prev[i] < 0.0 && v >= 0.0 {
                    let t = (n as f64 - v / (v - prev[i])) * H;
                    if crossings[i] == 0 {
                        first[i] = t;
                    }
                    last[i] = t;
                    crossings[i] += 1;
                }
            }
        }
        for (i, a) in axes.iter().enumerate() {
            let hz = f64::from(crossings[i] - 1) / (last[i] - first[i]);
            assert!((hz - a.frequency_hz).abs() < 1e-4);
        }
        let mut fresh = UnisonPartial::new(axes, H, 0.0).unwrap();
        fresh.free_motion().advance(1.0);
        p.free_motion().advance(1.0);
        for (old, new) in p.velocities_mps().iter().zip(fresh.velocities_mps()) {
            assert!((old - new).abs() > 1e-9);
        }
    }

    #[test]
    fn free_frame_step_fused_matches_free_step_and_flushes_conservatively() {
        let axes = string_pair();
        let hf = 4.0 * H;
        let mut fused =
            UnisonPartial::with_multirate_width_range(axes, 440.0, H, hf, 0.45, true).unwrap();
        let mut plain =
            UnisonPartial::with_multirate_width_range(axes, 440.0, H, hf, 0.45, true).unwrap();
        for p in [&mut fused, &mut plain] {
            p.apply_bridge_impulse(1.0e-5);
        }
        for _ in 0..256 {
            let (e_f, l_f, pos_f, vel_f, silent_f) = fused.free_frame_step_fused(0.0);
            let (e_p, l_p) = plain.free_frame_step();
            assert!(!silent_f);
            assert_eq!(e_f.to_bits(), e_p.to_bits());
            assert_eq!(l_f.to_bits(), l_p.to_bits());
            assert_eq!(pos_f.to_bits(), plain.contact_position_m().to_bits());
            assert_eq!(vel_f.to_bits(), plain.bridge_velocity_mps().to_bits());
        }
        let before = fused.total_energy_j();
        assert!(before > 0.0);
        let (e_after, l_after, pos_after, vel_after, silent) =
            fused.free_frame_step_fused(before * 10.0);
        assert!(silent);
        assert_eq!((e_after, pos_after, vel_after), (0.0, 0.0, 0.0));
        assert!(l_after > before * 0.99);
        assert!(fused.is_silent());
    }

    #[test]
    fn couple_blooming_pair_conserves_energy_to_machine_precision() {
        let axes = string_pair();
        let mut low = UnisonPartial::new(axes, H, 0.0).unwrap();
        let mut high = UnisonPartial::new(
            axes.map(|a| Polarization {
                frequency_hz: a.frequency_hz * 2.0,
                ..a
            }),
            H,
            0.0,
        )
        .unwrap();
        low.apply_bridge_impulse(0.015);
        high.apply_bridge_impulse(0.004);
        let initial = low.total_energy_j() + high.total_energy_j();
        let mut kinetic_before = 0.0;
        let mut kinetic_after = 0.0;
        for i in 0..4 {
            let m = low.hot[i].mass;
            kinetic_before += 0.5 * m * (low.velocity[i].powi(2) + high.velocity[i].powi(2));
        }
        low.couple_blooming_pair(&mut high, 0.14);
        for i in 0..4 {
            let m = low.hot[i].mass;
            kinetic_after += 0.5 * m * (low.velocity[i].powi(2) + high.velocity[i].powi(2));
        }
        assert!((kinetic_after - kinetic_before).abs() < 1e-14);
        assert!((low.total_energy_j() + high.total_energy_j() - initial).abs() < 1e-14);
    }
}
