//! A reduced soundboard with reciprocal string ports and two velocity pickups.
use crate::unison::UnisonPartial;

/// Mode shape at each bridge attachment and pickup, with a common normalization.
#[derive(Debug, Clone, Copy)]
pub struct BoardMode<const PORTS: usize> {
    pub mass_kg: f64,
    pub frequency_hz: f64,
    pub t60_seconds: f64,
    pub bridge_shapes: [f64; PORTS],
    pub pickups: [f64; 2],
}

#[derive(Debug, PartialEq, Eq)]
pub enum BoardError {
    InvalidStep,
    EmptyBoard,
    InvalidMode,
    InvalidResistance,
}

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
    /// Positive when a string port receives work from the board.
    pub string_work_j: f64,
    pub board_work_j: f64,
    pub loss_j: f64,
}

struct Mode<const P: usize> {
    mass: f64,
    stiffness: f64,
    resistance: f64,
    velocity_factor: f64,
    position_factor: f64,
    shape: [f64; P],
    acceleration_shape: [f64; P],
    pickups: [f64; 2],
    position: f64,
    velocity: f64,
}

pub struct Soundboard<const P: usize> {
    modes: Box<[Mode<P>]>,
    inverse_masses: [f64; P],
    resistance_step: [f64; P],
    step_seconds: f64,
}

impl<const P: usize> Soundboard<P> {
    pub fn new(
        modes: &[BoardMode<P>],
        step_seconds: f64,
        resistance_ns_per_m: [f64; P],
    ) -> Result<Self, BoardError> {
        if !(1e-7..=0.001).contains(&step_seconds) {
            return Err(BoardError::InvalidStep);
        }
        if modes.is_empty() || P == 0 {
            return Err(BoardError::EmptyBoard);
        }
        if !resistance_ns_per_m.iter().all(|r| (0.0..=1e5).contains(r)) {
            return Err(BoardError::InvalidResistance);
        }
        let h = step_seconds;
        let mut compiled = Vec::with_capacity(modes.len());
        let mut inverse_masses = [0.0; P];
        for m in modes {
            if !(1e-5..=1e4).contains(&m.mass_kg)
                || !(0.1..0.5 / h).contains(&m.frequency_hz)
                || !(0.001..=1000.0).contains(&m.t60_seconds)
                || !m
                    .bridge_shapes
                    .iter()
                    .chain(&m.pickups)
                    .all(|v| (-1.0..=1.0).contains(v))
            {
                return Err(BoardError::InvalidMode);
            }
            let (stiffness, resistance) =
                crate::midpoint_modal_coefficients(m.mass_kg, m.frequency_hz, m.t60_seconds, h);
            let inverse = 1.0 / (m.mass_kg + 0.5 * h * resistance + 0.25 * h * h * stiffness);
            let acceleration_shape = m.bridge_shapes.map(|b| b / m.mass_kg);
            for ((total, b), a) in inverse_masses
                .iter_mut()
                .zip(m.bridge_shapes)
                .zip(acceleration_shape)
            {
                *total += b * a;
            }
            compiled.push(Mode {
                mass: m.mass_kg,
                stiffness,
                resistance,
                velocity_factor: m.mass_kg * inverse,
                position_factor: -0.5 * h * stiffness * inverse,
                shape: m.bridge_shapes,
                acceleration_shape,
                pickups: m.pickups,
                position: 0.0,
                velocity: 0.0,
            });
        }
        Ok(Self {
            modes: compiled.into_boxed_slice(),
            inverse_masses,
            resistance_step: resistance_ns_per_m.map(|r| r * h),
            step_seconds: h,
        })
    }

    /// Implicit midpoint coupling of a string port with the local board velocity.
    /// Equal and opposite impulses dissipate R * dt * midpoint_slip².
    pub fn couple(&mut self, port: usize, strings: &mut impl BridgePort) -> Option<Exchange> {
        let &rh = self.resistance_step.get(port)?;
        if rh == 0.0 {
            return Some(Exchange::default());
        }
        let board_velocity: f64 = self.modes.iter().map(|m| m.shape[port] * m.velocity).sum();
        let board_inverse_mass = self.inverse_masses[port];
        let string_velocity = strings.velocity_mps();
        let string_inverse_mass = strings.inverse_mass_per_kg();
        let slip = (string_velocity - board_velocity)
            / (1.0 + 0.5 * rh * (board_inverse_mass + string_inverse_mass));
        let impulse = rh * slip;
        strings.apply_impulse(-impulse);
        for mode in &mut self.modes {
            mode.velocity += mode.acceleration_shape[port] * impulse;
        }
        Some(Exchange {
            string_work_j: -impulse * (string_velocity - 0.5 * impulse * string_inverse_mass),
            board_work_j: impulse * (board_velocity + 0.5 * impulse * board_inverse_mass),
            loss_j: impulse * slip,
        })
    }

    /// Advance the free, damped board once and return internal damping loss.
    pub fn step(&mut self) -> f64 {
        let mut loss = 0.0;
        for mode in &mut self.modes {
            let mid = mode.velocity_factor * mode.velocity + mode.position_factor * mode.position;
            mode.position += self.step_seconds * mid;
            mode.velocity = 2.0 * mid - mode.velocity;
            loss += self.step_seconds * mode.resistance * mid * mid;
        }
        loss
    }

    pub fn stereo_velocity_mps(&self) -> [f64; 2] {
        let mut output = [0.0; 2];
        for mode in &self.modes {
            for (sample, weight) in output.iter_mut().zip(mode.pickups) {
                *sample += weight * mode.velocity;
            }
        }
        output
    }

    pub fn mode_energies_j(&self) -> impl ExactSizeIterator<Item = f64> + '_ {
        self.modes.iter().map(|m| {
            0.5 * (m.mass * m.velocity * m.velocity + m.stiffness * m.position * m.position)
        })
    }

    pub fn reset(&mut self) {
        for mode in &mut self.modes {
            mode.position = 0.0;
            mode.velocity = 0.0;
        }
    }
}
