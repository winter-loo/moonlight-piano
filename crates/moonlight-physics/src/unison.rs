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

#[derive(Clone, Copy, Default)]
struct Axis {
    mass: f64,
    stiffness: f64,
    resistance: f64,
    hammer: f64,
    bridge: f64,
    inverse: f64,
    position_scale: f64,
    bridge_scale: f64,
    force_scale: f64,
}

/// Two coordinates per string, in string order. The shared bridge resistance
/// loads the projected velocity sum b·v and exerts reciprocal force -b R (b·v).
pub struct UnisonPartial<const N: usize> {
    axes: [Axis; N],
    position: [f64; N],
    velocity: [f64; N],
    h: f64,
    bridge_resistance: f64,
    bridge_factor: f64,
    contact_compliance: f64,
}

/// Affine endpoint relation for a single external hammer acting on this group.
pub struct FreeMotion<'a, const N: usize> {
    partial: &'a mut UnisonPartial<N>,
    midpoint: [f64; N],
    pub contact_position_after_m: f64,
    pub contact_compliance_m_per_n: f64,
}

#[derive(Default, Debug)]
pub struct StepWork {
    pub applied_joules: f64,
    pub string_loss_joules: f64,
    pub bridge_loss_joules: f64,
}

impl<const N: usize> UnisonPartial<N> {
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
        let mut bridge_admittance = 0.0;
        let mut bridge_response_to_hammer = 0.0;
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
            let inverse_mass = 1.0 / (mass + 0.5 * h * resistance + 0.25 * h * h * stiffness);
            *axis = Axis {
                mass,
                stiffness,
                resistance,
                hammer: spec.hammer_weight,
                bridge: spec.bridge_weight,
                inverse: mass * inverse_mass,
                position_scale: -0.5 * h * stiffness * inverse_mass,
                bridge_scale: 0.5 * h * spec.bridge_weight * inverse_mass,
                force_scale: 0.5 * h * spec.hammer_weight * inverse_mass,
            };
            bridge_admittance += axis.bridge * axis.bridge_scale;
            bridge_response_to_hammer += axis.bridge * axis.force_scale;
        }
        // Rank-one midpoint solve for the bridge force at unit hammer load.
        let bridge_factor =
            bridge_resistance_ns_per_m / (1.0 + bridge_resistance_ns_per_m * bridge_admittance);
        let mut contact_compliance = 0.0;
        for axis in &mut axes {
            axis.force_scale -= axis.bridge_scale * bridge_factor * bridge_response_to_hammer;
            contact_compliance += h * axis.hammer * axis.force_scale;
        }
        Ok(Self {
            axes,
            h,
            bridge_factor,
            contact_compliance,
            bridge_resistance: bridge_resistance_ns_per_m,
            position: [0.0; N],
            velocity: [0.0; N],
        })
    }

    pub fn contact_position_m(&self) -> f64 {
        self.axes
            .iter()
            .zip(self.position)
            .map(|(a, q)| a.hammer * q)
            .sum()
    }

    pub fn free_motion(&mut self) -> FreeMotion<'_, N> {
        let mut midpoint = [0.0; N];
        let mut bridge_velocity = 0.0;
        for (i, v) in midpoint.iter_mut().enumerate() {
            let a = &self.axes[i];
            *v = a.inverse * self.velocity[i] + a.position_scale * self.position[i];
            bridge_velocity += a.bridge * *v;
        }
        let bridge_force = self.bridge_factor * bridge_velocity;
        let mut after = 0.0;
        for (i, v) in midpoint.iter_mut().enumerate() {
            let a = &self.axes[i];
            *v -= a.bridge_scale * bridge_force;
            after += a.hammer * (self.position[i] + self.h * *v);
        }
        FreeMotion {
            midpoint,
            contact_position_after_m: after,
            contact_compliance_m_per_n: self.contact_compliance,
            partial: self,
        }
    }

    pub fn coordinate_energies_j(&self) -> [f64; N] {
        std::array::from_fn(|i| {
            let a = &self.axes[i];
            0.5 * (a.mass * self.velocity[i].powi(2) + a.stiffness * self.position[i].powi(2))
        })
    }

    pub fn velocities_mps(&self) -> &[f64; N] {
        &self.velocity
    }
}

impl<const N: usize> FreeMotion<'_, N> {
    pub fn advance(self, hammer_force_n: f64) -> StepWork {
        let mut work = StepWork::default();
        let mut bridge_velocity = 0.0;
        for (i, free_v) in self.midpoint.into_iter().enumerate() {
            let a = &self.partial.axes[i];
            let midpoint = free_v + a.force_scale * hammer_force_n;
            self.partial.position[i] += self.partial.h * midpoint;
            self.partial.velocity[i] = 2.0 * midpoint - self.partial.velocity[i];
            work.applied_joules += self.partial.h * a.hammer * hammer_force_n * midpoint;
            work.string_loss_joules += self.partial.h * a.resistance * midpoint * midpoint;
            bridge_velocity += a.bridge * midpoint;
        }
        work.bridge_loss_joules =
            self.partial.h * self.partial.bridge_resistance * bridge_velocity * bridge_velocity;
        work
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
