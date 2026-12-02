pub(super) struct Axes<const N: usize> {
    pub(super) stiffness_anchors: [[f64; 3]; N],
    pub(super) free_resistance: [f64; N],
    pub(super) mass: [f64; N],
    pub(super) stiffness: [f64; N],
    pub(super) resistance: [f64; N],
    pub(super) hammer: [f64; N],
    pub(super) bridge: [f64; N],
    pub(super) impulse_velocity_scale: [f64; N],
    pub(super) inverse: [f64; N],
    pub(super) position_scale: [f64; N],
    pub(super) bridge_scale: [f64; N],
    pub(super) force_scale: [f64; N],
}

/// Two coordinates per string, in string order. The shared bridge resistance
/// loads the projected velocity sum b·v and exerts reciprocal force -b R (b·v).
pub struct UnisonPartial<const N: usize> {
    pub(super) axes: Axes<N>,
    pub(super) position: [f64; N],
    pub(super) velocity: [f64; N],
    pub(super) h: f64,
    pub(super) bridge_resistance: f64,
    pub(super) bridge_factor: f64,
    pub(super) contact_compliance: f64,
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
    pub fn set_width_and_damper(&mut self, width: f64, damper_rate: f64) -> f64 {
        if !(0.0..=2.0).contains(&width) || !damper_rate.is_finite() {
            return 0.0;
        }
        let mut tuning_work = 0.0;
        for (i, position) in self.position.iter().copied().enumerate() {
            let [zero, normal, wide] = self.axes.stiffness_anchors[i];
            let stiffness = if width < 1.0 {
                zero + width * (normal - zero)
            } else {
                normal + (width - 1.0) * (wide - normal)
            };
            tuning_work += 0.5 * (stiffness - self.axes.stiffness[i]) * position * position;
            self.axes.stiffness[i] = stiffness;
        }
        self.set_damper_rate(damper_rate);
        tuning_work
    }

    pub fn set_damper_rate(&mut self, rate: f64) {
        if !rate.is_finite() {
            return;
        }
        let h = self.h;
        let mut bridge_admittance = 0.0;
        let mut hammer_response = 0.0;
        for i in 0..N {
            self.axes.resistance[i] =
                self.axes.free_resistance[i] + self.axes.mass[i] * rate.clamp(0.0, 1.0e5);
            let inverse_mass = 1.0
                / (self.axes.mass[i]
                    + 0.5 * h * self.axes.resistance[i]
                    + 0.25 * h * h * self.axes.stiffness[i]);
            self.axes.inverse[i] = self.axes.mass[i] * inverse_mass;
            self.axes.position_scale[i] = -0.5 * h * self.axes.stiffness[i] * inverse_mass;
            self.axes.bridge_scale[i] = 0.5 * h * self.axes.bridge[i] * inverse_mass;
            self.axes.force_scale[i] = 0.5 * h * self.axes.hammer[i] * inverse_mass;
            bridge_admittance += self.axes.bridge[i] * self.axes.bridge_scale[i];
            hammer_response += self.axes.bridge[i] * self.axes.force_scale[i];
        }
        self.bridge_factor =
            self.bridge_resistance / (1.0 + self.bridge_resistance * bridge_admittance);
        self.contact_compliance = 0.0;
        for i in 0..N {
            self.axes.force_scale[i] -=
                self.axes.bridge_scale[i] * self.bridge_factor * hammer_response;
            self.contact_compliance += h * self.axes.hammer[i] * self.axes.force_scale[i];
        }
    }

    /// The released hammer applies zero force. Partials can advance independently
    /// across the frame while each substep retains its own loss and energy.
    pub fn free_step(&mut self) -> (f64, f64) {
        self.free_steps::<1>()[0]
    }

    pub fn free_steps<const STEPS: usize>(&mut self) -> [(f64, f64); STEPS] {
        let mut positions = self.position;
        let mut velocities = self.velocity;
        let mut steps = [(0.0, 0.0); STEPS];
        for work in &mut steps {
            let mut midpoint = [0.0; N];
            let mut projected = 0.0;
            for (i, v) in midpoint.iter_mut().enumerate() {
                *v = self.axes.inverse[i] * velocities[i]
                    + self.axes.position_scale[i] * positions[i];
                projected += self.axes.bridge[i] * *v;
            }
            let force = self.bridge_factor * projected;
            let mut bridge_velocity = 0.0;
            let mut energy = 0.0;
            let mut loss = 0.0;
            for (i, free) in midpoint.into_iter().enumerate() {
                let v = free - self.axes.bridge_scale[i] * force;
                positions[i] += self.h * v;
                velocities[i] = 2.0 * v - velocities[i];
                energy += 0.5
                    * (self.axes.mass[i] * velocities[i] * velocities[i]
                        + self.axes.stiffness[i] * positions[i] * positions[i]);
                loss += self.h * self.axes.resistance[i] * v * v;
                bridge_velocity += self.axes.bridge[i] * v;
            }
            *work = (
                energy,
                loss + self.h * self.bridge_resistance * bridge_velocity * bridge_velocity,
            );
        }
        self.position = positions;
        self.velocity = velocities;
        steps
    }

    pub fn reset(&mut self) {
        self.position.fill(0.0);
        self.velocity.fill(0.0);
    }

    pub fn bridge_velocity_mps(&self) -> f64 {
        self.axes
            .bridge
            .iter()
            .zip(self.velocity)
            .map(|(weight, v)| weight * v)
            .sum()
    }

    pub fn bridge_inverse_mass_per_kg(&self) -> f64 {
        self.axes
            .bridge
            .iter()
            .zip(self.axes.impulse_velocity_scale)
            .map(|(weight, scale)| weight * scale)
            .sum()
    }

    pub fn apply_bridge_impulse(&mut self, impulse_ns: f64) {
        for (scale, v) in self
            .axes
            .impulse_velocity_scale
            .iter()
            .zip(&mut self.velocity)
        {
            *v += impulse_ns * scale;
        }
    }

    pub fn contact_position_m(&self) -> f64 {
        self.axes
            .hammer
            .iter()
            .zip(self.position)
            .map(|(weight, q)| weight * q)
            .sum()
    }

    pub fn free_motion(&mut self) -> FreeMotion<'_, N> {
        let mut midpoint = [0.0; N];
        let mut bridge_velocity = 0.0;
        for (i, v) in midpoint.iter_mut().enumerate() {
            *v = self.axes.inverse[i] * self.velocity[i]
                + self.axes.position_scale[i] * self.position[i];
            bridge_velocity += self.axes.bridge[i] * *v;
        }
        let bridge_force = self.bridge_factor * bridge_velocity;
        let mut before = 0.0;
        let mut after = 0.0;
        for (i, v) in midpoint.iter_mut().enumerate() {
            *v -= self.axes.bridge_scale[i] * bridge_force;
            before += self.axes.hammer[i] * self.position[i];
            after += self.axes.hammer[i] * (self.position[i] + self.h * *v);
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
            0.5 * (self.axes.mass[i] * self.velocity[i] * self.velocity[i]
                + self.axes.stiffness[i] * self.position[i] * self.position[i])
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
            let midpoint = free_v + self.partial.axes.force_scale[i] * hammer_force_n;
            self.partial.position[i] += self.partial.h * midpoint;
            self.partial.velocity[i] = 2.0 * midpoint - self.partial.velocity[i];
            work.contact_position_m += self.partial.axes.hammer[i] * self.partial.position[i];
            work.stored_joules += 0.5
                * (self.partial.axes.mass[i] * self.partial.velocity[i] * self.partial.velocity[i]
                    + self.partial.axes.stiffness[i]
                        * self.partial.position[i]
                        * self.partial.position[i]);
            work.applied_joules +=
                self.partial.h * self.partial.axes.hammer[i] * hammer_force_n * midpoint;
            work.string_loss_joules +=
                self.partial.h * self.partial.axes.resistance[i] * midpoint * midpoint;
            bridge_velocity += self.partial.axes.bridge[i] * midpoint;
        }
        work.bridge_loss_joules =
            self.partial.h * self.partial.bridge_resistance * bridge_velocity * bridge_velocity;
        work
    }
}
