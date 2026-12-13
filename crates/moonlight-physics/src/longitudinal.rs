//! Offline reduction of one wound string to adjacent transverse orders and
//! the first axial sine mode. This module has no connection to an audio host.

use std::f64::consts::{PI, TAU};

#[derive(Clone, Copy, Debug)]
pub struct StringPair {
    pub length_m: f64,
    pub linear_mass_kg_per_m: f64,
    pub axial_rigidity_n: f64,
    pub lower_order: u8,
    /// [lower, upper] by [vertical, horizontal] in Hz.
    pub transverse_hz: [[f64; 2]; 2],
    /// Amplitude decay rates. Zero selects lossless motion.
    pub transverse_loss_per_s: f64,
    pub axial_loss_per_s: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PairError {
    Geometry,
    Frequency,
    Decay,
    InitialVelocity,
    SampleRate,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct StepBalance {
    pub transverse_loss_j: f64,
    pub axial_loss_j: f64,
    /// Positive when the transverse pair does work on the strain spring.
    pub transfer_to_strain_j: f64,
}

#[derive(Clone, Copy, Debug, Default)]
struct Coordinate {
    x: f64,
    v: f64,
    omega2: f64,
}

impl Coordinate {
    fn energy_per_mass(&self) -> f64 {
        0.5 * (self.v * self.v + self.omega2 * self.x * self.x)
    }

    fn advance(&mut self, h: f64, mid: f64) {
        self.x += h * mid;
        self.v = 2.0 * mid - self.v;
    }
}

#[derive(Clone, Debug)]
pub struct AxialPair {
    transverse: [[Coordinate; 2]; 2],
    axial: Coordinate,
    axial_omega2: f64,
    coupling_per_m: f64,
    mass_kg: f64,
    transverse_loss: f64,
    axial_loss: f64,
    step_s: f64,
    axial_step_s: f64,
}

impl AxialPair {
    pub const SUBSTEPS: usize = 4;

    /// Start with zero displacement. The initial velocities describe a freely
    /// vibrating string, without a hammer or a bridge load.
    pub fn new(
        string: StringPair,
        rate_hz: u32,
        coupled: bool,
        velocity_mps: [[f64; 2]; 2],
    ) -> Result<Self, PairError> {
        if !(8_000..=384_000).contains(&rate_hz) {
            return Err(PairError::SampleRate);
        }
        let length = string.length_m;
        let mu = string.linear_mass_kg_per_m;
        let ea = string.axial_rigidity_n;
        if !(0.05..=5.0).contains(&length)
            || !(1e-5..=1.0).contains(&mu)
            || !(1.0..=1e8).contains(&ea)
            || !(1..24).contains(&string.lower_order)
        {
            return Err(PairError::Geometry);
        }
        let axial_hz = (ea / mu).sqrt() / (2.0 * length);
        let band = 0.49 * f64::from(rate_hz);
        if axial_hz >= band
            || (0..2).any(|axis| {
                let [low, high] = string.transverse_hz.map(|f| f[axis]);
                low >= high || low + high >= band
            })
            || string
                .transverse_hz
                .iter()
                .flatten()
                .any(|&f| !(1.0..band).contains(&f))
        {
            return Err(PairError::Frequency);
        }
        if [string.transverse_loss_per_s, string.axial_loss_per_s]
            .iter()
            .any(|x| !(0.0..=10_000.0).contains(x))
        {
            return Err(PairError::Decay);
        }
        if velocity_mps
            .iter()
            .flatten()
            .any(|v| !(-100.0..=100.0).contains(v))
        {
            return Err(PairError::InitialVelocity);
        }
        let n = f64::from(string.lower_order);
        let transverse = std::array::from_fn(|order| {
            std::array::from_fn(|axis| Coordinate {
                x: 0.0,
                v: velocity_mps[order][axis],
                omega2: (TAU * string.transverse_hz[order][axis]).powi(2),
            })
        });
        let step_s = 1.0 / (f64::from(rate_hz) * Self::SUBSTEPS as f64);
        // Match the undamped midpoint angle 2 atan(ωτ/2) to ωh without
        // changing the spring used by either energy account.
        let axial_step_s = (PI * axial_hz * step_s).tan() / (PI * axial_hz);
        Ok(Self {
            transverse,
            // The axial spring lives entirely in the shared strain potential.
            axial: Coordinate::default(),
            axial_omega2: (TAU * axial_hz).powi(2),
            coupling_per_m: if coupled {
                PI * n * (n + 1.0) / (2.0 * length)
            } else {
                0.0
            },
            mass_kg: 0.5 * mu * length,
            transverse_loss: string.transverse_loss_per_s,
            axial_loss: string.axial_loss_per_s,
            step_s,
            axial_step_s,
        })
    }

    fn strain_coordinate(&self) -> f64 {
        let [low, high] = &self.transverse;
        self.axial.x + self.coupling_per_m * (low[0].x * high[0].x + low[1].x * high[1].x)
    }

    /// Geometric, undamped frequency before time discretization.
    pub fn axial_frequency_hz(&self) -> f64 {
        self.axial_omega2.sqrt() / TAU
    }

    pub fn axial_velocity_mps(&self) -> f64 {
        self.axial.v
    }

    pub fn energy_j(&self) -> f64 {
        self.axial_and_strain_energy_j()
            + self.mass_kg
                * self
                    .transverse
                    .iter()
                    .flatten()
                    .map(Coordinate::energy_per_mass)
                    .sum::<f64>()
    }

    pub fn axial_and_strain_energy_j(&self) -> f64 {
        let e = self.strain_coordinate();
        0.5 * self.mass_kg * (self.axial.v * self.axial.v + self.axial_omega2 * e * e)
    }

    fn half_transverse(&mut self, order: usize, balance: &mut StepBalance) {
        let h = self.step_s * 0.5;
        let e = self.strain_coordinate();
        let b = self.transverse[1 - order].map(|q| self.coupling_per_m * q.x);
        let pair = &mut self.transverse[order];
        let k = self.axial_omega2;
        // The midpoint matrix is diagonal plus (h² k/4) b bᵀ. One scalar
        // correction couples both polarizations without picking an axis first.
        let a = 0.25 * h * h * k;
        let inv = pair.map(|q| (1.0 + h * self.transverse_loss + 0.25 * h * h * q.omega2).recip());
        let r: [f64; 2] = std::array::from_fn(|i| {
            let q = pair[i];
            inv[i] * (q.v - 0.5 * h * (q.omega2 * q.x + k * b[i] * e))
        });
        let projected =
            (b[0] * r[0] + b[1] * r[1]) / (1.0 + a * (b[0] * b[0] * inv[0] + b[1] * b[1] * inv[1]));
        let mid: [f64; 2] = std::array::from_fn(|i| r[i] - a * inv[i] * b[i] * projected);
        for (q, v) in pair.iter_mut().zip(mid) {
            q.advance(h, v);
        }
        let de = h * (b[0] * mid[0] + b[1] * mid[1]);
        balance.transfer_to_strain_j += self.mass_kg * self.axial_omega2 * de * (e + 0.5 * de);
        balance.transverse_loss_j +=
            2.0 * self.mass_kg * self.transverse_loss * h * (mid[0] * mid[0] + mid[1] * mid[1]);
    }

    fn advance_axial(&mut self, balance: &mut StepBalance) {
        let e = self.strain_coordinate();
        let h = self.axial_step_s;
        let mid = (self.axial.v - 0.5 * h * self.axial_omega2 * e)
            / (1.0 + h * self.axial_loss + 0.25 * h * h * self.axial_omega2);
        self.axial.advance(h, mid);
        balance.axial_loss_j += 2.0 * self.mass_kg * self.axial_loss * h * mid * mid;
    }

    pub fn step(&mut self) -> StepBalance {
        self.step_with_taps().0
    }

    /// Axial velocities at the four internal step ends, before decimation.
    pub fn step_with_taps(&mut self) -> (StepBalance, [f64; Self::SUBSTEPS]) {
        let mut balance = StepBalance::default();
        let mut taps = [0.; Self::SUBSTEPS];
        for tap in &mut taps {
            self.half_transverse(0, &mut balance);
            self.half_transverse(1, &mut balance);
            self.advance_axial(&mut balance);
            self.half_transverse(1, &mut balance);
            self.half_transverse(0, &mut balance);
            *tap = self.axial.v;
        }
        (balance, taps)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lossless_axial_subflow_matches_the_exact_rotation() {
        let string = StringPair {
            length_m: 1.0,
            linear_mass_kg_per_m: 0.025,
            axial_rigidity_n: 400_000.,
            lower_order: 3,
            transverse_hz: [[300.; 2], [400.; 2]],
            transverse_loss_per_s: 0.,
            axial_loss_per_s: 0.,
        };
        for rate in [8000, 44100, 48000, 192000] {
            let mut pair = AxialPair::new(string, rate, true, [[0.; 2]; 2]).unwrap();
            pair.axial.v = 1.;
            let omega = TAU * 2000.;
            let (sin, cos) = (omega * pair.step_s).sin_cos();
            let mut balance = StepBalance::default();
            pair.advance_axial(&mut balance);
            assert!((omega * pair.axial.x - sin).abs() < 1e-14);
            assert!((pair.axial.v - cos).abs() < 1e-14);
            assert_eq!(balance.axial_loss_j, 0.);
        }
    }
}
