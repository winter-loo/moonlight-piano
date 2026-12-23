/// String and hammer integration steps per output frame.
pub const HAMMER_SUBSTEPS: usize = 4;

/// Upper bound on radiating and contact-only partials sharing one hammer solve.
pub const MAX_COUPLED_PARTIALS: usize = 96;

#[derive(Clone, Copy, Default)]
pub(super) struct HotAxis {
    pub(super) mass: f64,
    pub(super) stiffness: f64,
    pub(super) resistance: f64,
    pub(super) hammer: f64,
}

#[derive(Clone, Copy, Default)]
pub(super) struct ColdAxis {
    pub(super) stiffness_anchors: [f64; 3],
    pub(super) free_resistance: f64,
    pub(super) normal_hammer: f64,
    pub(super) impulse_velocity_scale: f64,
}

/// Two coordinates per string, in string order. The shared bridge resistance
/// loads the projected velocity sum b·v and exerts reciprocal force -b R (b·v).
/// Hot free-frame arrays are packed together so free-tail stepping avoids cold cache lines.
pub struct UnisonPartial<const N: usize> {
    pub(super) position: [f64; N],
    pub(super) velocity: [f64; N],
    pub(super) frame_inverse: [f64; N],
    pub(super) frame_position_scale: [f64; N],
    pub(super) frame_bridge_scale: [f64; N],
    pub(super) bridge: [f64; N],
    pub(super) hot: [HotAxis; N],
    pub(super) h_frame: f64,
    pub(super) bridge_resistance: f64,
    pub(super) frame_bridge_factor: f64,
    pub(super) cold: [ColdAxis; N],
    pub(super) inverse: [f64; N],
    pub(super) position_scale: [f64; N],
    pub(super) bridge_scale: [f64; N],
    pub(super) force_scale: [f64; N],
    pub(super) h: f64,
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

#[derive(Clone, Copy, Debug)]
pub struct FreeLaneSnapshot<const N: usize> {
    pub q: [f64; N],
    pub v: [f64; N],
    pub frame_inv: [f64; N],
    pub frame_pos_scale: [f64; N],
    pub frame_br_scale: [f64; N],
    pub bridge: [f64; N],
    pub hf_res: [f64; N],
    pub imp_scale: [f64; N],
    pub frame_br_factor: f64,
    pub hf_br_res: f64,
    pub hf: f64,
    pub mass: [f64; N],
    pub stiffness: [f64; N],
    pub hammer: [f64; N],
    pub free_res: [f64; N],
    pub br_res: f64,
    pub sec_ratio: f64,
}

impl<const N: usize> UnisonPartial<N> {
    /// Shift the contact patch laterally, conserving its total weight across the remaining strings.
    pub fn set_grand_shift(&mut self, position: f64) {
        if N == 2 || !(0.0..=1.0).contains(&position) {
            return;
        }
        let edge = position * position * (3.0 - 2.0 * position);
        let strings = (N / 2) as f64;
        for (i, (hot, cold)) in self.hot.iter_mut().zip(&self.cold).enumerate() {
            let overlap = if i < 2 { 1.0 - edge } else { 1.0 };
            hot.hammer = cold.normal_hammer * (strings * overlap / (strings - edge));
        }
        self.set_damper_rate(self.damper_rate);
    }

    pub fn set_width_and_damper(&mut self, width: f64, damper_rate: f64) -> f64 {
        if !(0.0..=2.0).contains(&width) || !damper_rate.is_finite() {
            return 0.0;
        }
        let mut tuning_work = 0.0;
        for ((hot, cold), position) in self.hot.iter_mut().zip(&self.cold).zip(self.position) {
            let [zero, normal, wide] = cold.stiffness_anchors;
            let stiffness = if width < 1.0 {
                zero + width * (normal - zero)
            } else {
                normal + (width - 1.0) * (wide - normal)
            };
            tuning_work += 0.5 * (stiffness - hot.stiffness) * position * position;
            hot.stiffness = stiffness;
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
        let hf = self.h_frame;
        let mut bridge_admittance = 0.0;
        let mut frame_bridge_admittance = 0.0;
        let mut hammer_response = 0.0;
        for (i, (a, cold)) in self.hot.iter_mut().zip(&self.cold).enumerate() {
            let loss = if i % 2 == 0 {
                rate
            } else {
                rate * self.secondary_damper_ratio
            };
            a.resistance = cold.free_resistance + a.mass * loss.clamp(0.0, 1.0e5);
            let inverse_mass = 1.0 / (a.mass + 0.5 * h * a.resistance + 0.25 * h * h * a.stiffness);
            self.inverse[i] = a.mass * inverse_mass;
            self.position_scale[i] = -0.5 * h * a.stiffness * inverse_mass;
            self.bridge_scale[i] = 0.5 * h * self.bridge[i] * inverse_mass;
            self.force_scale[i] = 0.5 * h * a.hammer * inverse_mass;
            bridge_admittance += self.bridge[i] * self.bridge_scale[i];
            hammer_response += self.bridge[i] * self.force_scale[i];

            let frame_inv_mass =
                1.0 / (a.mass + 0.5 * hf * a.resistance + 0.25 * hf * hf * a.stiffness);
            self.frame_inverse[i] = a.mass * frame_inv_mass;
            self.frame_position_scale[i] = -0.5 * hf * a.stiffness * frame_inv_mass;
            self.frame_bridge_scale[i] = 0.5 * hf * self.bridge[i] * frame_inv_mass;
            frame_bridge_admittance += self.bridge[i] * self.frame_bridge_scale[i];
        }
        self.bridge_factor =
            self.bridge_resistance / (1.0 + self.bridge_resistance * bridge_admittance);
        self.frame_bridge_factor =
            self.bridge_resistance / (1.0 + self.bridge_resistance * frame_bridge_admittance);
        self.contact_compliance = 0.0;
        for (i, a) in self.hot.iter().enumerate() {
            self.force_scale[i] -= self.bridge_scale[i] * self.bridge_factor * hammer_response;
            self.contact_compliance += h * a.hammer * self.force_scale[i];
        }
    }

    /// Single-pass free-frame step fusing midpoint integration, energy/loss accounting,
    /// contact position, bridge velocity, and sub-threshold flushing without extra scans.
    #[inline]
    pub fn free_frame_step_fused(&mut self, flush_threshold_j: f64) -> (f64, f64, f64, f64, bool) {
        let hf = self.h_frame;
        let mut midpoint = [0.0; N];
        let mut projected = 0.0;
        for (i, slot) in midpoint.iter_mut().enumerate() {
            let m = self.frame_inverse[i] * self.velocity[i]
                + self.frame_position_scale[i] * self.position[i];
            *slot = m;
            projected += self.bridge[i] * m;
        }
        let force = self.frame_bridge_factor * projected;
        let mut bridge_velocity = 0.0;
        let mut end_bridge_velocity = 0.0;
        let mut contact_position = 0.0;
        let mut energy = 0.0;
        let mut loss = 0.0;
        let mut any_nonzero = false;
        for (i, free) in midpoint.into_iter().enumerate() {
            let a = &self.hot[i];
            let v = free - self.frame_bridge_scale[i] * force;
            let q = self.position[i] + hf * v;
            let u = 2.0 * v - self.velocity[i];
            self.position[i] = q;
            self.velocity[i] = u;
            any_nonzero |= q != 0.0 || u != 0.0;
            contact_position += a.hammer * q;
            energy += 0.5 * (a.mass * u * u + a.stiffness * q * q);
            loss += hf * a.resistance * v * v;
            bridge_velocity += self.bridge[i] * v;
            end_bridge_velocity += self.bridge[i] * u;
        }
        loss += hf * self.bridge_resistance * bridge_velocity * bridge_velocity;
        if energy > 0.0 && energy < flush_threshold_j {
            self.position = [0.0; N];
            self.velocity = [0.0; N];
            return (0.0, loss + energy, 0.0, 0.0, true);
        }
        (
            energy,
            loss,
            contact_position,
            end_bridge_velocity,
            !any_nonzero,
        )
    }

    /// Advance one full audio frame using the exact same Hamiltonian and
    /// implicit-midpoint rule as the substep solver, avoiding 4x free-tail cost.
    pub fn free_frame_step(&mut self) -> (f64, f64) {
        let (energy, loss, _, _, _) = self.free_frame_step_fused(0.0);
        (energy, loss)
    }

    /// Advance four independent partials in parallel across one audio frame.
    pub fn free_quad_frame_step(partials: [&mut Self; 4]) -> ([f64; 4], [f64; 4]) {
        let [p0, p1, p2, p3] = partials;
        let (e0, l0) = p0.free_frame_step();
        let (e1, l1) = p1.free_frame_step();
        let (e2, l2) = p2.free_frame_step();
        let (e3, l3) = p3.free_frame_step();
        ([e0, e1, e2, e3], [l0, l1, l2, l3])
    }

    /// Zero a decaying partial below the audibility threshold and return its exact
    /// remaining energy so the caller can account for it as dissipated work.
    pub fn flush_if_below(&mut self, threshold_j: f64) -> Option<f64> {
        let energy = self.total_energy_j();
        if energy > 0.0 && energy < threshold_j {
            self.position.fill(0.0);
            self.velocity.fill(0.0);
            return Some(energy);
        }
        None
    }

    pub fn is_silent(&self) -> bool {
        self.position
            .iter()
            .chain(&self.velocity)
            .all(|&x| x == 0.0)
    }

    pub fn primary_position_m(&self) -> f64 {
        self.position[0]
    }

    pub fn total_energy_j(&self) -> f64 {
        let mut energy = 0.0;
        for (i, a) in self.hot.iter().enumerate() {
            let v = self.velocity[i];
            let q = self.position[i];
            energy += 0.5 * (a.mass * v * v + a.stiffness * q * q);
        }
        energy
    }

    /// Exact energy-conserving rational Cayley rotation between two partials of
    /// identical modal mass, modeling tension-modulation blooming under large strain.
    pub fn couple_blooming_pair(&mut self, upper: &mut Self, coupling_g: f64) {
        let g = coupling_g.clamp(-0.22, 0.22);
        if g == 0.0 {
            return;
        }
        let g2 = g * g;
        let denom = 1.0 + g2;
        let c = (1.0 - g2) / denom;
        let s = (2.0 * g) / denom;
        for i in 0..N {
            let m_low = self.hot[i].mass;
            let m_high = upper.hot[i].mass;
            let diff = m_low - m_high;
            let abs_diff = if diff < 0.0 { -diff } else { diff };
            if abs_diff <= 1e-15 * m_low {
                let vl = self.velocity[i];
                let vu = upper.velocity[i];
                self.velocity[i] = c * vl - s * vu;
                upper.velocity[i] = s * vl + c * vu;
            }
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
            let a = &self.hot[i];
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
                    let a = &p.hot[i];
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
        self.cold
            .iter()
            .zip(self.bridge)
            .map(|(cold, weight)| weight * cold.impulse_velocity_scale)
            .sum()
    }

    pub fn apply_bridge_impulse(&mut self, impulse_ns: f64) {
        for (cold, v) in self.cold.iter().zip(&mut self.velocity) {
            *v += impulse_ns * cold.impulse_velocity_scale;
        }
    }

    pub fn contact_position_m(&self) -> f64 {
        self.hot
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
            let a = &self.hot[i];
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
            let a = &self.hot[i];
            0.5 * (a.mass * self.velocity[i] * self.velocity[i]
                + a.stiffness * self.position[i] * self.position[i])
        })
    }

    pub fn velocities_mps(&self) -> &[f64; N] {
        &self.velocity
    }

    pub fn free_lane_snapshot(&self) -> FreeLaneSnapshot<N> {
        FreeLaneSnapshot {
            q: self.position,
            v: self.velocity,
            frame_inv: self.frame_inverse,
            frame_pos_scale: self.frame_position_scale,
            frame_br_scale: self.frame_bridge_scale,
            bridge: self.bridge,
            hf_res: core::array::from_fn(|i| self.h_frame * self.hot[i].resistance),
            imp_scale: core::array::from_fn(|i| self.cold[i].impulse_velocity_scale),
            frame_br_factor: self.frame_bridge_factor,
            hf_br_res: self.h_frame * self.bridge_resistance,
            hf: self.h_frame,
            mass: core::array::from_fn(|i| self.hot[i].mass),
            stiffness: core::array::from_fn(|i| self.hot[i].stiffness),
            hammer: core::array::from_fn(|i| self.hot[i].hammer),
            free_res: core::array::from_fn(|i| self.cold[i].free_resistance),
            br_res: self.bridge_resistance,
            sec_ratio: self.secondary_damper_ratio,
        }
    }

    pub fn set_state(&mut self, position: [f64; N], velocity: [f64; N]) {
        self.position = position;
        self.velocity = velocity;
    }

    pub fn position_and_velocity(&self) -> ([f64; N], [f64; N]) {
        (self.position, self.velocity)
    }
}

impl<const N: usize> FreeMotion<'_, N> {
    pub fn advance(self, hammer_force_n: f64) -> StepWork {
        let mut work = StepWork::default();
        let mut bridge_velocity = 0.0;
        for (i, free_v) in self.midpoint.into_iter().enumerate() {
            let a = &self.partial.hot[i];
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
