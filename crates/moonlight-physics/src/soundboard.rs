//! A reduced soundboard with reciprocal string ports and two velocity pickups.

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

mod state;
pub use state::{BoardState, BoardStorage, BridgePort, BridgeSpring, Exchange, Mode};
pub type Soundboard<const P: usize> = BoardState<P, Box<[Mode<P>]>>;

impl<const P: usize> BoardStorage<P> for Box<[Mode<P>]> {
    type Velocities = Box<[f64]>;
    type Projection = Box<[f64]>;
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
        let mut shapes = vec![0.0; P * modes.len()];
        let mut accelerations = vec![0.0; P * modes.len()];
        let mut inverse_masses = [0.0; P];
        for (i, m) in modes.iter().enumerate() {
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
            // Each port visits every mode twice before the next port can read its velocity.
            for (port, (total, b)) in inverse_masses.iter_mut().zip(m.bridge_shapes).enumerate() {
                let index = port * modes.len() + i;
                shapes[index] = b;
                accelerations[index] = b / m.mass_kg;
                *total += b * accelerations[index];
            }
            compiled.push(Mode {
                mass: m.mass_kg,
                stiffness,
                resistance,
                velocity_factor: m.mass_kg * inverse,
                position_factor: -0.5 * h * stiffness * inverse,
                pickups: m.pickups,
                position: 0.0,
            });
        }
        Ok(Self {
            modes: compiled.into_boxed_slice(),
            velocities: vec![0.0; modes.len()].into_boxed_slice(),
            shapes: shapes.into_boxed_slice(),
            accelerations: accelerations.into_boxed_slice(),
            inverse_masses,
            resistance_step: resistance_ns_per_m.map(|r| r * h),
            step_seconds: h,
        })
    }
}
