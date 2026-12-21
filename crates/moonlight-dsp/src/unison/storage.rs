extern crate alloc;

use self::alloc::boxed::Box;
use moonlight_physics::unison::UnisonPartial;

pub struct Partial<const N: usize> {
    pub model: UnisonPartial<N>,
    pub radiation: f64,
    pub bridge_shape: f64,
    pub damper_rate: f64,
}

pub struct DamperContact {
    pub gap_ratio: f64,
    pub coverage: f64,
    pub interval: u16,
    pub remaining: u16,
    pub initial_energy: f64,
    pub factor: f64,
}

pub struct StringGroup<const N: usize> {
    pub partials: Box<[Partial<N>]>,
    pub inverse_damper_clearance: Option<f64>,
    pub damper_contact: Option<DamperContact>,
    pub bridge_inverse_mass: f64,
    pub bridge_velocity: f64,
}

pub enum Courses {
    Single(StringGroup<2>),
    Double(StringGroup<4>),
    Triple(StringGroup<6>),
}

pub const CAPTURE_COLUMNS: usize = 22;
pub const CAPTURE_ROWS: usize = 4;

#[derive(Clone, Copy, Default)]
pub struct Ray {
    pub delay: f64,
    pub gain: f64,
}

pub struct CaptureColumn {
    pub history: Box<[f64]>,
    pub rays: [[Ray; 2]; CAPTURE_ROWS],
    pub targets: [[Ray; 2]; CAPTURE_ROWS],
    pub increments: [[Ray; 2]; CAPTURE_ROWS],
}

pub struct CaptureMode {
    pub previous_velocity: f64,
    pub shapes: [f64; CAPTURE_COLUMNS],
}

pub struct DryCapture {
    pub modes: Box<[CaptureMode]>,
    pub columns: Box<[CaptureColumn]>,
    pub mask: usize,
    pub cursor: usize,
    pub remaining: u32,
    pub rate: u32,
    pub directional: bool,
}
