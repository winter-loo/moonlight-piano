use crate::unison::UnisonPartial;
use core::borrow::BorrowMut;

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

pub struct Mode<const P: usize> {
    pub(super) mass: f64,
    pub(super) stiffness: f64,
    pub(super) resistance: f64,
    pub(super) velocity_factor: f64,
    pub(super) position_factor: f64,
    pub(super) shape: [f64; P],
    pub(super) acceleration_shape: [f64; P],
    pub(super) pickups: [f64; 2],
    pub(super) position: f64,
    pub(super) velocity: f64,
}

pub struct Port {
    pub(super) inverse_mass: f64,
    pub(super) resistance_step: f64,
    pub(super) stiffness: f64,
    pub(super) extension: f64,
}

pub struct BoardState<const P: usize, M, S> {
    pub(super) modes: M,
    pub(super) ports: S,
    pub(super) step_seconds: f64,
}

impl<const P: usize, M: AsRef<[Mode<P>]> + AsMut<[Mode<P>]>, S: BorrowMut<[Port; P]>>
    BoardState<P, M, S>
{
    pub fn borrow_mut(&mut self) -> BoardState<P, &mut [Mode<P>], &mut [Port; P]> {
        BoardState {
            modes: self.modes.as_mut(),
            ports: self.ports.borrow_mut(),
            step_seconds: self.step_seconds,
        }
    }

    pub fn mode_storage_bytes(&self) -> usize {
        core::mem::size_of_val(self.modes.as_ref())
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
        if !(0.0..=1.0).contains(&amount) {
            return None;
        }
        let state = self.ports.borrow_mut().get_mut(port)?;
        let rh = state.resistance_step * amount;
        if amount == 0.0 || (rh == 0.0 && state.stiffness == 0.0) {
            return Some(Exchange::default());
        }
        let board_velocity: f64 = self
            .modes
            .as_ref()
            .iter()
            .map(|m| m.shape[port] * m.velocity)
            .sum();
        let board_inverse_mass = state.inverse_mass;
        let string_velocity = strings.velocity_mps();
        let string_inverse_mass = strings.inverse_mass_per_kg();
        let mobility = board_inverse_mass + string_inverse_mass;
        let relative_velocity = string_velocity - board_velocity;
        let (impulse, loss) = if state.stiffness == 0.0 {
            let slip = relative_velocity / (1.0 + 0.5 * rh * mobility);
            let impulse = rh * slip;
            (impulse, impulse * slip)
        } else {
            // The control scales both extension rate and spring force. At zero
            // coupling the spring retains its energy through disconnect/reconnect.
            let h = self.step_seconds * amount;
            let preload = h * state.stiffness * state.extension;
            let impedance = rh + 0.5 * h * h * state.stiffness;
            let slip =
                (relative_velocity - 0.5 * mobility * preload) / (1.0 + 0.5 * mobility * impedance);
            state.extension += h * slip;
            (preload + impedance * slip, rh * slip * slip)
        };
        strings.apply_impulse(-impulse);
        for mode in self.modes.as_mut() {
            mode.velocity += mode.acceleration_shape[port] * impulse;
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
        let mut loss = 0.0;
        for mode in self.modes.as_mut() {
            let mid = mode.velocity_factor * mode.velocity + mode.position_factor * mode.position;
            mode.position += self.step_seconds * mid;
            mode.velocity = 2.0 * mid - mode.velocity;
            loss += self.step_seconds * mode.resistance * mid * mid;
        }
        loss
    }

    pub fn stereo_velocity_mps(&self) -> [f64; 2] {
        let mut output = [0.0; 2];
        for mode in self.modes.as_ref() {
            for (sample, weight) in output.iter_mut().zip(mode.pickups) {
                *sample += weight * mode.velocity;
            }
        }
        output
    }

    pub fn mode_energies_j(&self) -> impl ExactSizeIterator<Item = f64> + '_ {
        self.modes.as_ref().iter().map(|m| {
            0.5 * (m.mass * m.velocity * m.velocity + m.stiffness * m.position * m.position)
        })
    }

    pub fn port_energy_j(&self) -> f64 {
        self.ports
            .borrow()
            .iter()
            .map(|p| 0.5 * p.stiffness * p.extension * p.extension)
            .sum()
    }

    pub fn reset(&mut self) {
        for port in self.ports.borrow_mut() {
            port.extension = 0.0;
        }
        for mode in self.modes.as_mut() {
            mode.position = 0.0;
            mode.velocity = 0.0;
        }
    }
}
