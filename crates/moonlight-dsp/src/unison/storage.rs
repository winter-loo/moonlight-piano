extern crate alloc;

use self::alloc::boxed::Box;
use moonlight_physics::unison::UnisonPartial;

pub struct Partial<const N: usize> {
    pub model: UnisonPartial<N>,
    pub radiation: f64,
    pub bridge_shape: f64,
    pub damper_rate: f64,
}

pub struct StringGroup<const N: usize> {
    pub partials: Box<[Partial<N>]>,
    pub inverse_damper_clearance: Option<f64>,
    pub bridge_inverse_mass: f64,
    pub bridge_velocity: f64,
}

pub enum Courses {
    Single(StringGroup<2>),
    Double(StringGroup<4>),
    Triple(StringGroup<6>),
}

pub struct CaptureMode {
    pub previous_velocity: f64,
    pub history: Box<[f64]>,
    pub taps: Box<[[f64; 2]]>,
}

pub struct DryCapture {
    pub modes: Box<[CaptureMode]>,
    pub period: usize,
    pub cursor: usize,
}
