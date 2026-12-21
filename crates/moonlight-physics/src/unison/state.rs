/// String and hammer integration steps per output frame.
pub const HAMMER_SUBSTEPS: usize = 4;

/// Upper bound on radiating and contact-only partials sharing one hammer solve.
pub const MAX_COUPLED_PARTIALS: usize = 96;

#[derive(Clone, Copy, Default)]
pub(super) struct Axis {
    pub(super) stiffness_anchors: [f64; 3],
    pub(super) free_resistance: f64,
    pub(super) mass: f64,
    pub(super) stiffness: f64,
    pub(super) resistance: f64,
    pub(super) hammer: f64,
    pub(super) normal_hammer: f64,
    pub(super) impulse_velocity_scale: f64,
}

/// Two coordinates per string, in string order. The shared bridge resistance
/// loads the projected velocity sum b·v and exerts reciprocal force -b R (b·v).
pub struct UnisonPartial<const N: usize> {
    pub(super) axes: [Axis; N],
    pub(super) bridge: [f64; N],
    pub(super) inverse: [f64; N],
    pub(super) position_scale: [f64; N],
    pub(super) bridge_scale: [f64; N],
    pub(super) force_scale: [f64; N],
    pub(super) position: [f64; N],
    pub(super) velocity: [f64; N],
    pub(super) h: f64,
    pub(super) bridge_resistance: f64,
    pub(super) bridge_factor: f64,
    pub(super) contact_compliance: f64,
    pub(super) damper_rate: f64,
    pub(super) secondary_damper_ratio: f64,
}

/// Affine endpoint relation for a single external hammer acting on this group.
pub struct FreeMotion<'a, const N: usize> {
    partial: &'a mut UnisonPartial<N>,
    midpoint: [f64; N],
    pub contact_position_before_m: f64,
    pub contact_position_after_m: f64,
    pub contact_compliance_m_per_n: f64,
}

#[derive(Default, Debug)]
pub struct StepWork {
    pub stored_joules: f64,
    pub contact_position_m: f64,
    pub applied_joules: f64,
    pub string_loss_joules: f64,
    pub bridge_loss_joules: f64,
}

impl<const N: usize> UnisonPartial<N> {
    /// Shift the contact patch laterally, conserving its total weight across the remaining strings.
    pub fn set_grand_shift(&mut self, position: f64) {
        if N == 2 || !(0.0..=1.0).contains(&position) {
            return;
        }
        let edge = position * position * (3.0 - 2.0 * position);
        let strings = (N / 2) as f64;
        for (i, axis) in self.axes.iter_mut().enumerate() {
            let overlap = if i < 2 { 1.0 - edge } else { 1.0 };
            axis.hammer = axis.normal_hammer * (strings * overlap / (strings - edge));
        }
        self.set_damper_rate(self.damper_rate);
    }

    pub fn set_width_and_damper(&mut self, width: f64, damper_rate: f64) -> f64 {
        if !(0.0..=2.0).contains(&width) || !damper_rate.is_finite() {
            return 0.0;
        }
        let mut tuning_work = 0.0;
        for (axis, position) in self.axes.iter_mut().zip(self.position) {
            let [zero, normal, wide] = axis.stiffness_anchors;
            let stiffness = if width < 1.0 {
                zero + width * (normal - zero)
            } else {
                normal + (width - 1.0) * (wide - normal)
            };
            tuning_work += 0.5 * (stiffness - axis.stiffness) * position * position;
            axis.stiffness = stiffness;
        }
        self.set_damper_rate(damper_rate);
        tuning_work
    }

    pub fn set_damper_rate(&mut self, rate: f64) {
        if !rate.is_finite() {
            return;
        }
        self.damper_rate = rate;
        let h = self.h;
        let mut bridge_admittance = 0.0;
        let mut hammer_response = 0.0;
        for (i, a) in self.axes.iter_mut().enumerate() {
            let loss = if i % 2 == 0 {
                rate
            } else {
                rate * self.secondary_damper_ratio
            };
            a.resistance = a.free_resistance + a.mass * loss.clamp(0.0, 1.0e5);
            let inverse_mass = 1.0 / (a.mass + 0.5 * h * a.resistance + 0.25 * h * h * a.stiffness);
            self.inverse[i] = a.mass * inverse_mass;
            self.position_scale[i] = -0.5 * h * a.stiffness * inverse_mass;
            self.bridge_scale[i] = 0.5 * h * self.bridge[i] * inverse_mass;
            self.force_scale[i] = 0.5 * h * a.hammer * inverse_mass;
            bridge_admittance += self.bridge[i] * self.bridge_scale[i];
            hammer_response += self.bridge[i] * self.force_scale[i];
        }
        self.bridge_factor =
            self.bridge_resistance / (1.0 + self.bridge_resistance * bridge_admittance);
        self.contact_compliance = 0.0;
        for (i, a) in self.axes.iter_mut().enumerate() {
            self.force_scale[i] -= self.bridge_scale[i] * self.bridge_factor * hammer_response;
            self.contact_compliance += h * a.hammer * self.force_scale[i];
        }
    }

    /// The released hammer applies zero force. Partials can advance independently
    /// across the frame while each substep retains its own loss and energy.
    pub fn free_step(&mut self) -> (f64, f64) {
        let mut midpoint = [0.0; N];
        let mut projected = 0.0;
        for (i, v) in midpoint.iter_mut().enumerate() {
            *v = self.inverse[i] * self.velocity[i] + self.position_scale[i] * self.position[i];
            projected += self.bridge[i] * *v;
        }
        let force = self.bridge_factor * projected;
        let mut bridge_velocity = 0.0;
        let mut energy = 0.0;
        let mut loss = 0.0;
        for (i, free) in midpoint.into_iter().enumerate() {
            let a = &self.axes[i];
            let v = free - self.bridge_scale[i] * force;
            self.position[i] += self.h * v;
            self.velocity[i] = 2.0 * v - self.velocity[i];
            energy += 0.5
                * (a.mass * self.velocity[i] * self.velocity[i]
                    + a.stiffness * self.position[i] * self.position[i]);
            loss += self.h * a.resistance * v * v;
            bridge_velocity += self.bridge[i] * v;
        }
        (
            energy,
            loss + self.h * self.bridge_resistance * bridge_velocity * bridge_velocity,
        )
    }

    /// Each lane advances one independent partial. Within each lane all polarizations
    /// stay in scalar solve order, including their bridge and work reductions.
    #[cfg(target_arch = "x86_64")]
    pub fn free_pair_frame(&mut self, other: &mut Self) -> [([f64; 2], [f64; 2]); HAMMER_SUBSTEPS] {
        let partials = [&*self, &*other];
        let mut position: [[f64; 2]; N] =
            core::array::from_fn(|i| [self.position[i], other.position[i]]);
        let mut velocity: [[f64; 2]; N] =
            core::array::from_fn(|i| [self.velocity[i], other.velocity[i]]);
        let mut steps = [([0.0; 2], [0.0; 2]); HAMMER_SUBSTEPS];
        for (energy, loss) in &mut steps {
            let mut midpoint = [[0.0; 2]; N];
            let mut force = [0.0; 2];
            for (i, free) in midpoint.iter_mut().enumerate() {
                for (lane, p) in partials.iter().enumerate() {
                    free[lane] =
                        p.inverse[i] * velocity[i][lane] + p.position_scale[i] * position[i][lane];
                    force[lane] += p.bridge[i] * free[lane];
                }
            }
            for (lane, p) in partials.iter().enumerate() {
                force[lane] *= p.bridge_factor;
            }
            let mut bridge_velocity = [0.0; 2];
            for (i, free) in midpoint.into_iter().enumerate() {
                for (lane, p) in partials.iter().enumerate() {
                    let a = &p.axes[i];
                    let v = free[lane] - p.bridge_scale[i] * force[lane];
                    let q = position[i][lane] + p.h * v;
                    let u = 2.0 * v - velocity[i][lane];
                    position[i][lane] = q;
                    velocity[i][lane] = u;
                    energy[lane] += 0.5 * (a.mass * u * u + a.stiffness * q * q);
                    loss[lane] += p.h * a.resistance * v * v;
                    bridge_velocity[lane] += p.bridge[i] * v;
                }
            }
            for (lane, p) in partials.iter().enumerate() {
                loss[lane] +=
                    p.h * p.bridge_resistance * bridge_velocity[lane] * bridge_velocity[lane];
            }
        }
        for (i, [q0, q1]) in position.into_iter().enumerate() {
            self.position[i] = q0;
            other.position[i] = q1;
            self.velocity[i] = velocity[i][0];
            other.velocity[i] = velocity[i][1];
        }
        steps
    }

    pub fn reset(&mut self) {
        self.position.fill(0.0);
        self.velocity.fill(0.0);
    }

    pub fn bridge_velocity_mps(&self) -> f64 {
        self.bridge
            .iter()
            .zip(self.velocity)
            .map(|(weight, v)| weight * v)
            .sum()
    }

    pub fn bridge_inverse_mass_per_kg(&self) -> f64 {
        self.axes
            .iter()
            .zip(self.bridge)
            .map(|(axis, weight)| weight * axis.impulse_velocity_scale)
            .sum()
    }

    pub fn apply_bridge_impulse(&mut self, impulse_ns: f64) {
        for (axis, v) in self.axes.iter().zip(&mut self.velocity) {
            *v += impulse_ns * axis.impulse_velocity_scale;
        }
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
            *v = self.inverse[i] * self.velocity[i] + self.position_scale[i] * self.position[i];
            bridge_velocity += self.bridge[i] * *v;
        }
        let bridge_force = self.bridge_factor * bridge_velocity;
        let mut before = 0.0;
        let mut after = 0.0;
        for (i, v) in midpoint.iter_mut().enumerate() {
            let a = &self.axes[i];
            *v -= self.bridge_scale[i] * bridge_force;
            before += a.hammer * self.position[i];
            after += a.hammer * (self.position[i] + self.h * *v);
        }
        FreeMotion {
            midpoint,
            contact_position_before_m: before,
            contact_position_after_m: after,
            contact_compliance_m_per_n: self.contact_compliance,
            partial: self,
        }
    }

    pub fn coordinate_energies_j(&self) -> [f64; N] {
        core::array::from_fn(|i| {
            let a = &self.axes[i];
            0.5 * (a.mass * self.velocity[i] * self.velocity[i]
                + a.stiffness * self.position[i] * self.position[i])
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
            let midpoint = free_v + self.partial.force_scale[i] * hammer_force_n;
            self.partial.position[i] += self.partial.h * midpoint;
            self.partial.velocity[i] = 2.0 * midpoint - self.partial.velocity[i];
            work.contact_position_m += a.hammer * self.partial.position[i];
            work.stored_joules += 0.5
                * (a.mass * self.partial.velocity[i] * self.partial.velocity[i]
                    + a.stiffness * self.partial.position[i] * self.partial.position[i]);
            work.applied_joules += self.partial.h * a.hammer * hammer_force_n * midpoint;
            work.string_loss_joules += self.partial.h * a.resistance * midpoint * midpoint;
            bridge_velocity += self.partial.bridge[i] * midpoint;
        }
        work.bridge_loss_joules =
            self.partial.h * self.partial.bridge_resistance * bridge_velocity * bridge_velocity;
        work
    }
}
