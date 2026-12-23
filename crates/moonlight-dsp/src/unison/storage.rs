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

pub const FREE_LANES: usize = 4;
pub const BRIDGE_ZONES: usize = 6;
pub const SPATIAL_RAYS: usize = 16;
pub const HARP_LANES: usize = 8;
pub const HARP_KEYS: usize = 88;
pub const HARP_MODES_PER_KEY: usize = 4;
pub const HARP_CHUNKS: usize = (HARP_KEYS * HARP_MODES_PER_KEY) / HARP_LANES; // 44 chunks x 8 lanes = 352 modes
pub const IMPACT_MODES: usize = 6;

// Two-stage non-uniform zero-latency partitioned FFT convolution:
//   head   : 0..64          (64-tap direct FIR, zero latency)
//   stage1 : 64..512        (7 partitions x 64 samples, 128-pt FFT)
//   stage2 : 512..16384     (31 partitions x 512 samples, 1024-pt FFT, 341.3 ms @ 48 kHz)
pub const CONV_BLOCK: usize = 64;
pub const CONV_FFT1: usize = 128;
pub const CONV_BINS1: usize = 65;
pub const CONV_PARTS1: usize = 7;
pub const CONV_BLOCK2: usize = 512;
pub const CONV_FFT2: usize = 1024;
pub const CONV_BINS2: usize = 513;
pub const CONV_PARTS2: usize = 31;
pub const CONV_IR_LEN: usize = CONV_BLOCK2 * (CONV_PARTS2 + 1);
pub const TAIL_FDN_LINES: usize = 8;

/// Hot Structure-of-Arrays chunk packing 4 radiating partials per lane vector so
/// free-tail stepping auto-vectorizes cleanly in `#![no_std]` with zero `unsafe`.
#[repr(C, align(32))]
#[derive(Clone, Copy)]
pub struct FreeChunk<const N: usize> {
    pub q: [[f64; FREE_LANES]; N],
    pub v: [[f64; FREE_LANES]; N],
    pub frame_inv: [[f64; FREE_LANES]; N],
    pub frame_pos_scale: [[f64; FREE_LANES]; N],
    pub frame_br_scale: [[f64; FREE_LANES]; N],
    pub bridge: [[f64; FREE_LANES]; N],
    pub hf_res: [[f64; FREE_LANES]; N],
    pub imp_scale: [[f64; FREE_LANES]; N],
    pub frame_br_factor: [f64; FREE_LANES],
    pub hf_inv_br_res: [f64; FREE_LANES],
    pub radiation: [f64; FREE_LANES],
    pub bridge_shape: [f64; FREE_LANES],
    pub hf: f64,
}

/// Cold per-chunk parameters used only by periodic energy scans, blooming, and retuning.
#[repr(C, align(32))]
#[derive(Clone, Copy)]
pub struct FreeColdChunk<const N: usize> {
    pub mass: [[f64; FREE_LANES]; N],
    pub stiffness: [[f64; FREE_LANES]; N],
    pub hammer: [[f64; FREE_LANES]; N],
    pub omega: [[f64; FREE_LANES]; N],
    pub inv_omega: [[f64; FREE_LANES]; N],
    pub free_res: [[f64; FREE_LANES]; N],
    pub damper_rate: [f64; FREE_LANES],
    pub sec_ratio: [f64; FREE_LANES],
    pub br_res: [f64; FREE_LANES],
}

#[derive(Clone, Copy, Default)]
pub struct LongitudinalMode {
    pub c1: f32,
    pub c2: f32,
    pub gain: f32,
    pub y1: f32,
    pub y2: f32,
    pub prev_in: f32,
}

/// Anti-aliased cross-product transverse-to-longitudinal coupling pair (k = m +/- n).
#[derive(Clone, Copy, Default)]
pub struct LongitudinalPair {
    pub m_idx: u8,
    pub n_idx: u8,
    pub k_mode: u8,
    pub weight: f32,
}

pub struct StringGroup<const N: usize> {
    pub partials: Box<[Partial<N>]>,
    pub free_chunks: Box<[FreeChunk<N>]>,
    pub free_cold: Box<[FreeColdChunk<N>]>,
    pub prefix_bridge_inv_mass: Box<[f64]>,
    pub radiating_partials: usize,
    pub sympathetic_partials: usize,
    pub active_partials: usize,
    pub contact_active_end: usize,
    pub dormant: bool,
    pub in_hammer_contact: bool,
    pub damper_open: bool,
    pub partials_damping_dirty: bool,
    pub energy_scan_countdown: u8,
    pub synced_free_chunks: usize,
    pub damping_scale: f64,
    pub bridge_zone: usize,
    pub zone_blend: f32,
    pub spatial_ray: usize,
    pub spatial_blend: f32,
    pub blooming_coeff: f64,
    pub tension_pitch_coeff: f64,
    pub prev_strain: f32,
    pub pending_bridge_loss_j: f64,
    pub cached_energy_j: f64,
    pub longitudinal: Box<[LongitudinalMode]>,
    pub long_pairs: Box<[LongitudinalPair]>,
    pub inverse_damper_clearance: Option<f64>,
    pub damper_contact: Option<DamperContact>,
    pub bridge_inverse_mass: f64,
    pub bridge_velocity: f64,
}

pub struct SoundboardConvolver {
    // Head direct FIR (0..64)
    pub head_ir_l: Box<[f32]>,
    pub head_ir_r: Box<[f32]>,
    pub head_ring: [f32; BRIDGE_ZONES * CONV_BLOCK],
    pub head_pos: usize,

    // Stage 1: 7 partitions x 64 samples, 128-pt FFT (64..512)
    pub bitrev1: [u16; CONV_FFT1],
    pub tw_cos1: [f32; CONV_FFT1 / 2],
    pub tw_sin1: [f32; CONV_FFT1 / 2],
    pub ir_spec1_l: Box<[f32]>,
    pub ir_spec1_r: Box<[f32]>,
    pub x_spec1_ring: Box<[f32]>,
    pub input1: [f32; BRIDGE_ZONES * CONV_BLOCK],
    pub overlap1_l: [f32; CONV_BLOCK],
    pub overlap1_r: [f32; CONV_BLOCK],
    pub ready1_l: [f32; CONV_BLOCK],
    pub ready1_r: [f32; CONV_BLOCK],
    pub fft1_re: [f32; CONV_FFT1],
    pub fft1_im: [f32; CONV_FFT1],
    pub acc1_l_re: [f32; CONV_BINS1],
    pub acc1_l_im: [f32; CONV_BINS1],
    pub acc1_r_re: [f32; CONV_BINS1],
    pub acc1_r_im: [f32; CONV_BINS1],
    pub pos1: usize,
    pub part1: usize,

    // Stage 2: 31 partitions x 512 samples, 1024-pt FFT (512..16384)
    pub bitrev2: Box<[u16]>,
    pub tw_cos2: Box<[f32]>,
    pub tw_sin2: Box<[f32]>,
    pub ir_spec2_l: Box<[f32]>,
    pub ir_spec2_r: Box<[f32]>,
    pub x_spec2_ring: Box<[f32]>,
    pub input2: Box<[f32]>,
    pub overlap2_l: Box<[f32]>,
    pub overlap2_r: Box<[f32]>,
    pub ready2_l: Box<[f32]>,
    pub ready2_r: Box<[f32]>,
    pub fft2_re: Box<[f32]>,
    pub fft2_im: Box<[f32]>,
    pub acc2_l_re: Box<[f32]>,
    pub acc2_l_im: Box<[f32]>,
    pub acc2_r_re: Box<[f32]>,
    pub acc2_r_im: Box<[f32]>,
    pub pos2: usize,
    pub part2: usize,

    pub prev_capture_zones: [f64; BRIDGE_ZONES],
    pub zone_idle: [u8; BRIDGE_ZONES],
    pub idle_frames_left: u32,
    pub gain: f32,
}

pub struct DuplexBank {
    pub a1_base: Box<[f32]>,
    pub a2_base: Box<[f32]>,
    pub a1_pedal: Box<[f32]>,
    pub a2_pedal: Box<[f32]>,
    pub b0_l: Box<[f32]>,
    pub b0_r: Box<[f32]>,
    pub zone_index: Box<[u8]>,
    pub y1: Box<[f32]>,
    pub y2: Box<[f32]>,
    pub idle_frames_left: u32,
    pub gain: f32,
}

pub struct SoundboardTailFdn {
    pub buffer: Box<[f32]>,
    pub mask: usize,
    pub cursor: usize,
    pub delays: [usize; TAIL_FDN_LINES],
    pub g_low: [f32; TAIL_FDN_LINES],
    pub g_high: [f32; TAIL_FDN_LINES],
    pub lp_coeff: f32,
    pub lp_state: [f32; TAIL_FDN_LINES],
    pub hp_coeff: f32,
    pub hp_x1: [f32; 2],
    pub hp_y1: [f32; 2],
    pub hp_x2: [f32; 2],
    pub hp_y2: [f32; 2],
    pub idle_frames_left: u32,
    pub gain: f32,
}

/// Always-resident unpruned secondary-polarization sympathetic resonator bank (N2)
/// implemented as 44 aligned 8-wide Rader-Gold Coupled-Form (Normal-Form) `f32` chunks
/// so ultra-low modes (A0 = 27.5 Hz) remain free of z -> +1 pole quantization error.
#[repr(C, align(32))]
pub struct SympatheticHarpBank {
    pub u: [[f32; HARP_LANES]; HARP_CHUNKS],
    pub v: [[f32; HARP_LANES]; HARP_CHUNKS],
    pub c_open: [[f32; HARP_LANES]; HARP_CHUNKS],
    pub s_open: [[f32; HARP_LANES]; HARP_CHUNKS],
    pub c_damped: [[f32; HARP_LANES]; HARP_CHUNKS],
    pub s_damped: [[f32; HARP_LANES]; HARP_CHUNKS],
    pub b_in: [[f32; HARP_LANES]; HARP_CHUNKS],
    pub out_l: [[f32; HARP_LANES]; HARP_CHUNKS],
    pub out_r: [[f32; HARP_LANES]; HARP_CHUNKS],
    pub key_zone: [[u8; HARP_LANES]; HARP_CHUNKS],
    pub key_idx: [[u8; HARP_LANES]; HARP_CHUNKS],
    pub key_lift: [f32; HARP_KEYS],
    pub chunk_active: [u8; HARP_CHUNKS],
    pub gain: f32,
}

/// Broadband non-periodic attack transient b(p, t): keybed/bridge woody thump,
/// spruce shell knock, treble hardened-felt/shank micro-impact, and Hammer Tone tilt.
#[repr(C)]
pub struct ImpactTransientBank {
    pub c: [f32; IMPACT_MODES],
    pub s: [f32; IMPACT_MODES],
    pub u_l: [f32; IMPACT_MODES],
    pub v_l: [f32; IMPACT_MODES],
    pub u_r: [f32; IMPACT_MODES],
    pub v_r: [f32; IMPACT_MODES],
    pub mode_gain: [f32; IMPACT_MODES],
    pub prev_force: [f32; HARP_KEYS],
    pub click_rem: [u8; HARP_KEYS],
    pub click_amp: [f32; HARP_KEYS],
    pub click_pan_l: [f32; HARP_KEYS],
    pub click_pan_r: [f32; HARP_KEYS],
    pub active_clicks: u8,
    pub rng: u32,
    pub low_thump: f32,
    pub shell_knock: f32,
    pub treble_click: f32,
    pub hammer_tone: f32,
    pub idle_frames_left: u32,
}

pub struct CabinetSpatializer {
    pub ring: Box<[f32]>,
    pub mask: usize,
    pub cursor: usize,
    pub bridge_lp_state: [f32; SPATIAL_RAYS],
    pub bridge_lp_coeff: f32,
    pub bridge_shelf: f32,
    pub ray_idle: [u16; SPATIAL_RAYS],
    pub idle_frames_left: u32,
    pub direct_delay: [[f32; 2]; SPATIAL_RAYS],
    pub direct_gain: [[f32; 2]; SPATIAL_RAYS],
    pub lid_delay: [[f32; 2]; SPATIAL_RAYS],
    pub lid_gain: [[f32; 2]; SPATIAL_RAYS],
    pub lid_lp_state: [[f32; 2]; SPATIAL_RAYS],
    pub lid_lp_coeff: f32,
    pub baffle_lp_state: [[f32; 2]; SPATIAL_RAYS],
    pub baffle_lp_coeff: f32,
    pub baffle_shelf: [[f32; 2]; SPATIAL_RAYS],
    pub room_ring_l: Box<[f32]>,
    pub room_ring_r: Box<[f32]>,
    pub room_mask: usize,
    pub room_cursor: usize,
    pub room_d1: usize,
    pub room_d2: usize,
    pub room_g1: f32,
    pub room_g2: f32,
    pub room_lp_l: f32,
    pub room_lp_r: f32,
    pub room_lp_coeff: f32,
    pub binaural_blend: f32,
    pub binaural_x_l: f32,
    pub binaural_x_r: f32,
    pub binaural_lp_coeff: f32,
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
    pub zone_shapes: [[f64; CAPTURE_COLUMNS]; BRIDGE_ZONES],
    pub prev_zones: [f64; BRIDGE_ZONES],
    pub mask: usize,
    pub cursor: usize,
    pub remaining: u32,
    pub rate: u32,
    pub directional: bool,
}
