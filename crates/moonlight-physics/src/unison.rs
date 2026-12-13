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
use state::Axis;
pub use state::{FreeMotion, StepWork, UnisonPartial};

impl<const N: usize> UnisonPartial<N> {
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
        for ((axis, low), high) in group.axes.iter_mut().zip(zero.axes).zip(wide.axes) {
            axis.stiffness_anchors = [low.stiffness, axis.stiffness, high.stiffness];
        }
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
        let mut axes = [Axis::default(); N];
        for (axis, spec) in axes.iter_mut().zip(strings) {
            if !(1e-5..=10.0).contains(&spec.mass_kg)
                || !(0.1..0.5 / h).contains(&spec.frequency_hz)
                || !(0.001..=1000.0).contains(&spec.t60_seconds)
                || !(-1.0..=1.0).contains(&spec.hammer_weight)
                || !(-1.0..=1.0).contains(&spec.bridge_weight)
            {
                return Err(UnisonError::InvalidCoordinate);
            }
            // Invert the midpoint pole map so a free coordinate has the
            // prescribed damped frequency and amplitude decay at this step size.
            let radius = 10_f64.powf(-3.0 * h / spec.t60_seconds);
            let phase = std::f64::consts::TAU * spec.frequency_hz * h;
            let denominator = (1.0 - radius).powi(2) + 4.0 * radius * (phase * 0.5).cos().powi(2);
            let sigma = 2.0 * (1.0 - radius * radius) / (h * denominator);
            let omega = 4.0 * radius * phase.sin() / (h * denominator);
            let mass = spec.mass_kg;
            let stiffness = mass * (sigma * sigma + omega * omega);
            let resistance = 2.0 * mass * sigma;

            *axis = Axis {
                mass,
                stiffness,
                resistance,
                hammer: spec.hammer_weight,
                bridge: spec.bridge_weight,
                stiffness_anchors: [stiffness; 3],
                free_resistance: resistance,
                ..Axis::default()
            };
        }
        let mut result = Self {
            axes,
            h,
            bridge_factor: 0.0,
            contact_compliance: 0.0,
            bridge_resistance: bridge_resistance_ns_per_m,
            position: [0.0; N],
            velocity: [0.0; N],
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
}
