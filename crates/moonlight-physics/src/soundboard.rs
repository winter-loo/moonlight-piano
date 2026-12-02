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
    InvalidStiffness,
}

mod state;
pub use state::{BoardState, BridgePort, Exchange, Mode, Port};
pub type Soundboard<const P: usize> = BoardState<P, Box<[Mode<P>]>, [Port; P]>;

impl<const P: usize> Soundboard<P> {
    pub fn new(
        modes: &[BoardMode<P>],
        step_seconds: f64,
        resistance_ns_per_m: [f64; P],
    ) -> Result<Self, BoardError> {
        Self::with_elastic_ports(modes, step_seconds, resistance_ns_per_m, [0.0; P])
    }

    pub fn with_elastic_ports(
        modes: &[BoardMode<P>],
        step_seconds: f64,
        resistance_ns_per_m: [f64; P],
        stiffness_n_per_m: [f64; P],
    ) -> Result<Self, BoardError> {
        if !stiffness_n_per_m.iter().all(|k| (0.0..=1e8).contains(k)) {
            return Err(BoardError::InvalidStiffness);
        }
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
            ports: core::array::from_fn(|p| Port {
                inverse_mass: inverse_masses[p],
                resistance_step: resistance_ns_per_m[p] * h,
                stiffness: stiffness_n_per_m[p],
                extension: 0.0,
            }),
            step_seconds: h,
        })
    }
}
