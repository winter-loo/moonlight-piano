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

    /// The force is affine while the other four coordinates are fixed.
    /// Solve for midpoint velocity, then use it for displacement and drag work.
    fn advance(&mut self, h: f64, decay: f64, strain: f64, slope: f64, axial_omega2: f64) -> f64 {
        let cross = axial_omega2 * slope;
        let gradient = self.omega2 * self.x + cross * strain;
        let curvature = self.omega2 + cross * slope;
        let mid = (self.v - 0.5 * h * gradient) / (1.0 + h * decay + 0.25 * h * h * curvature);
        self.x += h * mid;
        self.v = 2.0 * mid - self.v;
        mid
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
            step_s: 1.0 / (f64::from(rate_hz) * Self::SUBSTEPS as f64),
        })
    }

    fn strain_coordinate(&self) -> f64 {
        let [low, high] = &self.transverse;
        self.axial.x + self.coupling_per_m * (low[0].x * high[0].x + low[1].x * high[1].x)
    }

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

    fn half_transverse(&mut self, order: usize, axis: usize, balance: &mut StepBalance) {
        let h = self.step_s * 0.5;
        let e = self.strain_coordinate();
        let slope = self.coupling_per_m * self.transverse[1 - order][axis].x;
        let mid = self.transverse[order][axis].advance(
            h,
            self.transverse_loss,
            e,
            slope,
            self.axial_omega2,
        );
        let de = slope * h * mid;
        balance.transfer_to_strain_j += self.mass_kg * self.axial_omega2 * de * (e + 0.5 * de);
        balance.transverse_loss_j += 2.0 * self.mass_kg * self.transverse_loss * h * mid * mid;
    }

    /// A symmetric split visits both polarizations in each direction. Each
    /// visit includes the same strain spring, including its reaction force.
    pub fn step(&mut self) -> StepBalance {
        let mut balance = StepBalance::default();
        let visits = [(0, 0), (0, 1), (1, 0), (1, 1)];
        for _ in 0..Self::SUBSTEPS {
            for (order, axis) in visits {
                self.half_transverse(order, axis, &mut balance);
            }
            let e = self.strain_coordinate();
            let mid = self
                .axial
                .advance(self.step_s, self.axial_loss, e, 1.0, self.axial_omega2);
            balance.axial_loss_j += 2.0 * self.mass_kg * self.axial_loss * self.step_s * mid * mid;
            for (order, axis) in visits.into_iter().rev() {
                self.half_transverse(order, axis, &mut balance);
            }
        }
        balance
    }
}
