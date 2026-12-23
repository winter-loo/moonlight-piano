use crate::unison::UnisonPartial;

/// The same projection maps string velocities to a bridge port and an impulse
/// back to the strings. Mobility is the change in projected velocity per N·s.
pub trait BridgePort {
    fn velocity_mps(&self) -> f64;
    fn inverse_mass_per_kg(&self) -> f64;
    fn apply_impulse(&mut self, impulse_ns: f64);
}

impl<const N: usize> BridgePort for UnisonPartial<N> {
    fn velocity_mps(&self) -> f64 {
        self.bridge_velocity_mps()
    }
    fn inverse_mass_per_kg(&self) -> f64 {
        self.bridge_inverse_mass_per_kg()
    }
    fn apply_impulse(&mut self, impulse_ns: f64) {
        self.apply_bridge_impulse(impulse_ns);
    }
}

#[derive(Debug, Default)]
pub struct Exchange {
    pub impulse_ns: f64,
    /// Positive when a string port receives work from the board.
    pub string_work_j: f64,
    pub board_work_j: f64,
    pub loss_j: f64,
}

/// Relative displacement stored by one elastic string-to-board attachment.
#[derive(Debug, Clone, Copy)]
pub struct BridgeSpring {
    stiffness: f64,
    displacement: f64,
}

impl BridgeSpring {
    pub const MIN_STIFFNESS: f64 = 1e-5;
    pub const MAX_STIFFNESS: f64 = 1e7;

    pub fn new(stiffness: f64) -> Option<Self> {
        (Self::MIN_STIFFNESS..=Self::MAX_STIFFNESS)
            .contains(&stiffness)
            .then_some(Self {
                stiffness,
                displacement: 0.0,
            })
    }
    pub fn energy_j(&self) -> f64 {
        0.5 * self.stiffness * self.displacement * self.displacement
    }
    pub fn reset(&mut self) {
        self.displacement = 0.0;
    }
}

pub struct Mode<const P: usize> {
    pub(super) mass: f64,
    pub(super) stiffness: f64,
    pub(super) resistance: f64,
    pub(super) velocity_factor: f64,
    pub(super) position_factor: f64,
    pub(super) pickups: [f64; 2],
    pub(super) position: f64,
}

/// Modal positions and velocities are mutable during a step. Both
/// port-major projection matrices are shared by every borrow of the board.
pub trait BoardStorage<const P: usize>: AsRef<[Mode<P>]> + AsMut<[Mode<P>]> {
    type Velocities: AsRef<[f64]> + AsMut<[f64]>;
    type Projection: AsRef<[f64]>;
}

impl<'a, const P: usize> BoardStorage<P> for &'a mut [Mode<P>] {
    type Velocities = &'a mut [f64];
    type Projection = &'a [f64];
}

pub struct BoardState<const P: usize, M: BoardStorage<P>> {
    pub(super) modes: M,
    pub(super) velocities: M::Velocities,
    pub(super) shapes: M::Projection,
    pub(super) accelerations: M::Projection,
    pub(super) inverse_masses: [f64; P],
    pub(super) resistance_step: [f64; P],
    pub(super) step_seconds: f64,
}

impl<const P: usize, M: BoardStorage<P>> BoardState<P, M> {
    pub fn borrow_mut(&mut self) -> BoardState<P, &mut [Mode<P>]> {
        BoardState {
            modes: self.modes.as_mut(),
            velocities: self.velocities.as_mut(),
            shapes: self.shapes.as_ref(),
            accelerations: self.accelerations.as_ref(),
            inverse_masses: self.inverse_masses,
            resistance_step: self.resistance_step,
            step_seconds: self.step_seconds,
        }
    }

    pub fn mode_storage_bytes(&self) -> usize {
        core::mem::size_of_val(self.modes.as_ref())
            + core::mem::size_of_val(self.velocities.as_ref())
            + core::mem::size_of_val(self.shapes.as_ref())
            + core::mem::size_of_val(self.accelerations.as_ref())
    }

    /// Implicit midpoint coupling of a string port with the local board velocity.
    /// Equal and opposite impulses dissipate R * dt * midpoint_slip².
    pub fn couple(&mut self, port: usize, strings: &mut impl BridgePort) -> Option<Exchange> {
        self.couple_scaled(port, strings, 1.0)
    }

    pub fn couple_scaled(
        &mut self,
        port: usize,
        strings: &mut impl BridgePort,
        amount: f64,
    ) -> Option<Exchange> {
        self.couple_joint(port, strings, amount, None)
    }

    /// Connect a port for one board step. The optional spring (N/m) and the
    /// existing resistance (N·s/m) share the midpoint relative velocity.
    /// Include the spring's energy when summing work on the two endpoints.
    pub fn couple_joint(
        &mut self,
        port: usize,
        strings: &mut impl BridgePort,
        amount: f64,
        spring: Option<&mut BridgeSpring>,
    ) -> Option<Exchange> {
        if !(0.0..=1.0).contains(&amount) {
            return None;
        }
        let rh = self.resistance_step.get(port)? * amount;
        if amount == 0.0 || (rh == 0.0 && spring.is_none()) {
            return Some(Exchange::default());
        }
        let row = self.port_row(port)?;
        let board_velocity = self.project(self.shapes.as_ref().get(row.clone())?);
        let accelerations = self.accelerations.as_ref().get(row)?;
        let board_inverse_mass = self.inverse_masses[port];
        let string_velocity = strings.velocity_mps();
        let string_inverse_mass = strings.inverse_mass_per_kg();
        let mobility = board_inverse_mass + string_inverse_mass;
        let relative = string_velocity - board_velocity;
        let (impulse, loss) = if let Some(spring) = spring {
            // q' = amount * slip and F = amount * k * q use the same
            // transformer ratio, so sweeping coupling does no external work.
            let h = self.step_seconds * amount;
            let load = rh + 0.5 * h * h * spring.stiffness;
            let impulse = (h * spring.stiffness * spring.displacement + load * relative)
                / (1.0 + 0.5 * load * mobility);
            let slip = relative - 0.5 * mobility * impulse;
            spring.displacement += h * slip;
            (impulse, rh * slip * slip)
        } else {
            let slip = relative / (1.0 + 0.5 * rh * mobility);
            let impulse = rh * slip;
            (impulse, impulse * slip)
        };
        if impulse != 0.0 {
            strings.apply_impulse(-impulse);
            let mut v_chunks = self.velocities.as_mut().chunks_exact_mut(4);
            let mut a_chunks = accelerations.chunks_exact(4);
            for (vc, ac) in (&mut v_chunks).zip(&mut a_chunks) {
                vc[0] += ac[0] * impulse;
                vc[1] += ac[1] * impulse;
                vc[2] += ac[2] * impulse;
                vc[3] += ac[3] * impulse;
            }
            for (velocity, a) in v_chunks
                .into_remainder()
                .iter_mut()
                .zip(a_chunks.remainder())
            {
                *velocity += a * impulse;
            }
        }
        Some(Exchange {
            impulse_ns: impulse,
            string_work_j: -impulse * (string_velocity - 0.5 * impulse * string_inverse_mass),
            board_work_j: impulse * (board_velocity + 0.5 * impulse * board_inverse_mass),
            loss_j: loss,
        })
    }

    /// Advance the free, damped board once and return internal damping loss.
    pub fn step(&mut self) -> f64 {
        self.advance(|_, _| {})
    }

    /// Sample the actual displacement change per second during the free step.
    /// At equilibrium the endpoint velocities can bracket zero after a bridge
    /// impulse, even when the panel's displacement has stopped changing.
    pub fn step_with_midpoint_pickup(&mut self) -> (f64, [f64; 2]) {
        let mut stereo = [0.0; 2];
        let loss = self.advance(|pickups, mid| {
            for (out, weight) in stereo.iter_mut().zip(pickups) {
                *out += weight * mid;
            }
        });
        (loss, stereo)
    }

    fn advance(&mut self, mut observe: impl FnMut([f64; 2], f64)) -> f64 {
        let mut loss = 0.0;
        for (mode, velocity) in self.modes.as_mut().iter_mut().zip(self.velocities.as_mut()) {
            let mid = mode.velocity_factor * *velocity + mode.position_factor * mode.position;
            observe(mode.pickups, mid);
            mode.position += self.step_seconds * mid;
            *velocity = 2.0 * mid - *velocity;
            loss += self.step_seconds * mode.resistance * mid * mid;
        }
        loss
    }

    fn port_row(&self, port: usize) -> Option<core::ops::Range<usize>> {
        if port >= P {
            return None;
        }
        let n = self.velocities.as_ref().len();
        Some(port * n..(port + 1) * n)
    }

    fn project(&self, shapes: &[f64]) -> f64 {
        let mut sum = 0.0_f64;
        let mut b_chunks = shapes.chunks_exact(4);
        let mut v_chunks = self.velocities.as_ref().chunks_exact(4);
        for (bc, vc) in (&mut b_chunks).zip(&mut v_chunks) {
            sum += bc[0] * vc[0];
            sum += bc[1] * vc[1];
            sum += bc[2] * vc[2];
            sum += bc[3] * vc[3];
        }
        for (b, v) in b_chunks.remainder().iter().zip(v_chunks.remainder()) {
            sum += b * v;
        }
        sum
    }

    /// Board velocity at the bridge attachment used for reciprocal coupling.
    pub fn port_velocity_mps(&self, port: usize) -> Option<f64> {
        Some(self.project(self.shapes.as_ref().get(self.port_row(port)?)?))
    }

    pub fn stereo_velocity_mps(&self) -> [f64; 2] {
        let mut output = [0.0; 2];
        for (mode, velocity) in self.modes.as_ref().iter().zip(self.velocities.as_ref()) {
            for (sample, weight) in output.iter_mut().zip(mode.pickups) {
                *sample += weight * velocity;
            }
        }
        output
    }

    pub fn mode_velocities_mps(&self) -> impl ExactSizeIterator<Item = f64> + '_ {
        self.velocities.as_ref().iter().copied()
    }

    pub fn mode_energies_j(&self) -> impl ExactSizeIterator<Item = f64> + '_ {
        self.modes
            .as_ref()
            .iter()
            .zip(self.velocities.as_ref())
            .map(|(m, v)| 0.5 * (m.mass * v * v + m.stiffness * m.position * m.position))
    }

    pub fn is_silent(&self) -> bool {
        self.modes
            .as_ref()
            .iter()
            .zip(self.velocities.as_ref())
            .all(|(m, &v)| m.position == 0.0 && v == 0.0)
    }

    pub fn reset(&mut self) {
        self.velocities.as_mut().fill(0.0);
        for mode in self.modes.as_mut() {
            mode.position = 0.0;
        }
    }
}
