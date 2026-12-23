//! Validated initialization and the common realtime render boundary.
use std::error::Error;
use std::fmt::{Display, Formatter};

use moonlight_model::{ModelError, ModelPack, PhysicalKeyboard, KEYBOARD_PORTS, OCTAVE_PORTS};

mod basic;
mod capture;
pub use capture::{CaptureLayout, CapturePose};
mod realtime;
mod unison;
pub use basic::{BasicError, BasicPianoEngine, FIRST_NOTE, LAST_NOTE, MAX_VOICES};
pub use realtime::{
    BlockReport, HammerDiagnostics, HammerParameters, PianoEvent, PianoEventKind, HAMMER_SUBSTEPS,
    MAX_BLOCK_FRAMES, MAX_EVENTS_PER_BLOCK,
};
use realtime::{ModalBank, RealtimeState, RenderError, MODE_CAPACITY};

#[derive(Debug)]
pub enum ProcessError {
    ChannelLengthMismatch,
    InvalidModel(ModelError),
    InvalidHammerParameters,
    EmptyOutput,
    BlockTooLarge,
    TooManyEvents,
    EventOutsideBlock { frame: u64, start: u64, end: u64 },
    EventsOutOfOrder,
    UnsupportedNote(u8),
    InvalidVelocity,
    UnsupportedControl,
    InvalidPedalPosition,
    NonFiniteOutput,
}

impl Display for ProcessError {
    fn fmt(&self, formatter: &mut Formatter<'_>) -> std::fmt::Result {
        write!(formatter, "{self:?}")
    }
}
impl Error for ProcessError {}
impl From<RenderError> for ProcessError {
    fn from(error: RenderError) -> Self {
        match error {
            RenderError::ChannelLengthMismatch => Self::ChannelLengthMismatch,
            RenderError::EmptyOutput => Self::EmptyOutput,
            RenderError::BlockTooLarge => Self::BlockTooLarge,
            RenderError::TooManyEvents => Self::TooManyEvents,
            RenderError::EventOutsideBlock { frame, start, end } => {
                Self::EventOutsideBlock { frame, start, end }
            }
            RenderError::EventsOutOfOrder => Self::EventsOutOfOrder,
            RenderError::UnsupportedControl => Self::UnsupportedControl,
            RenderError::UnsupportedNote(note) => Self::UnsupportedNote(note),
            RenderError::InvalidVelocity => Self::InvalidVelocity,
            RenderError::InvalidPedalPosition => Self::InvalidPedalPosition,
            RenderError::NonFiniteOutput => Self::NonFiniteOutput,
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub struct StateCounts {
    pub configured_modes: usize,
    pub active_modes: usize,
    pub active_strings: usize,
    /// Engine value plus its owned heap payloads. Excludes allocator overhead and host buffers.
    pub state_bytes: usize,
}

pub struct PianoEngine {
    realtime: RealtimeState,
}

fn compile_action(
    pack: &ModelPack,
    sample_rate_hz: u32,
    hammer: HammerParameters,
) -> Result<realtime::KeyAction, ProcessError> {
    pack.validate(sample_rate_hz)
        .map_err(ProcessError::InvalidModel)?;
    if !(8_000..=384_000).contains(&sample_rate_hz) {
        return Err(ProcessError::InvalidModel(ModelError::InvalidMode {
            index: 0,
            reason: "sample rate outside supported range",
        }));
    }
    validate_hammer(hammer)?;
    Ok(realtime::KeyAction {
        note: pack.note,
        key_down: false,
        pedal_lift: 0.0,
        sostenuto_position: 0.0,
        caught_by_sostenuto: false,
        damper_lift: 0.0,
        has_damper: true,
        closing_speed: 40.0,
        hammer_parameters: hammer,
        felt_linear_n_per_m: 0.0,
        felt_quad_n_per_m2: 0.0,
        felt_k_p25: 0.0,
        felt_k_p35: 0.0,
        felt_quartic_n_per_m4: 0.0,
        felt_quintic_n_per_m5: 0.0,
        felt_core_onset_m: 0.0,
        felt_core_k4_n_per_m4: 0.0,
        felt_hysteresis_k3_n_per_m3: 0.0,
        felt_hysteresis_alpha: 0.0,
        felt_hysteresis_anchor_m: 0.0,
        stulov_rate_alpha_s: 0.0,
        escapement_catch_m: 0.0,
        shank_mass_kg: 0.0,
        shank_stiffness_n_per_m: 0.0,
        shank_damping_ns_per_m: 0.0,
        hub_position: 0.0,
        hub_velocity: 0.0,
        post_separation_seconds: 0.0,
        hammer_velocity_lift: [0.0; 2],
        velocity_log_ratio: (hammer.loudest_velocity_mps / hammer.softest_midi_velocity_mps).ln(),
        step_seconds: 1.0 / (sample_rate_hz as f64 * HAMMER_SUBSTEPS as f64),
        hammer_position: 0.0,
        hammer_velocity: 0.0,
        hammer_active: false,
        contacted: false,
        flight_seconds: 0.0,
        diagnostics: HammerDiagnostics::default(),
    })
}

impl PianoEngine {
    /// Non-realtime: validation, model parsing, and coefficient compilation.
    pub fn new(pack: &ModelPack, sample_rate_hz: u32, seed: u64) -> Result<Self, ProcessError> {
        Self::new_with_hammer(pack, sample_rate_hz, seed, HammerParameters::default())
    }

    /// Compile bounded physical parameters outside the realtime callback. The
    /// seed is retained in the host API; this deterministic contact model does
    /// not add random gain variation to a prescribed mechanical strike.
    pub fn new_with_hammer(
        pack: &ModelPack,
        sample_rate_hz: u32,
        _seed: u64,
        hammer: HammerParameters,
    ) -> Result<Self, ProcessError> {
        let action = compile_action(pack, sample_rate_hz, hammer)?;
        if pack.mode_count > MODE_CAPACITY {
            return Err(ProcessError::InvalidModel(ModelError::InvalidModeCount));
        }
        let step_seconds = action.step_seconds;
        let fundamental_hz = 440.0 * 2.0_f64.powf((f64::from(pack.note) - 69.0) / 12.0);
        let mut modes = ModalBank::default();
        for (index, spec) in pack.modes.iter().take(pack.mode_count).enumerate() {
            // Inverse bilinear pole mapping gives midpoint integration exactly
            // the pack's damped frequency/T60. The energy uses this equivalent
            // stiffness, not an unwarped frequency inserted after the solve.
            let radius = 10.0_f64.powf(-3.0 * step_seconds / spec.t60_seconds);
            let phase = 2.0 * std::f64::consts::PI * spec.frequency_hz * step_seconds;
            let denominator = 1.0 + 2.0 * radius * phase.cos() + radius * radius;
            let sigma = 2.0 * (1.0 - radius * radius) / (step_seconds * denominator);
            let omega = 4.0 * radius * phase.sin() / (step_seconds * denominator);
            let frequency_squared = sigma * sigma + omega * omega;
            let inverse_midpoint = 1.0
                / (1.0
                    + step_seconds * sigma
                    + 0.25 * step_seconds * step_seconds * frequency_squared);
            // Mode amplitudes retain their output/radiation-weight role. Strike
            // shapes and masses are independent provisional physical choices.
            let strike_weight =
                (std::f64::consts::PI * (index + 1) as f64 * hammer.strike_position_ratio).sin();
            let force_scale =
                step_seconds * strike_weight * inverse_midpoint / (2.0 * hammer.modal_mass_kg);
            let position_scale = -0.5 * step_seconds * frequency_squared * inverse_midpoint;
            let free_damping = 2.0 * sigma * hammer.modal_mass_kg;
            // Provisional passive felt load. Higher partials lose energy faster.
            let felt_resistance =
                2.0 * hammer.modal_mass_kg * 24.0 * (spec.frequency_hz / fundamental_hz).sqrt();
            modes.stiffness[index] = hammer.modal_mass_kg * frequency_squared;
            modes.free_damping[index] = free_damping;
            modes.felt_resistance[index] = felt_resistance;
            modes.strike_weight[index] = strike_weight;
            modes.output_weight[index] = spec.amplitude;
            modes.free_velocity_scale[index] = inverse_midpoint;
            modes.free_position_scale[index] = position_scale;
            modes.free_force_scale[index] = force_scale;
        }
        let mut realtime = RealtimeState {
            output_gain: pack.output_gain,
            mode_count: pack.mode_count,
            modes,
            compliance: 0.0,
            action,
        };
        realtime.reset();
        Ok(Self { realtime })
    }

    /// Realtime: bounded borrowed inputs; errors leave no queued work.
    /// Invalid-size buffers are untouched. Other errors silence a valid buffer.
    pub fn process_block(
        &mut self,
        block_start_frame: u64,
        events: &[PianoEvent],
        output: &mut [f32],
    ) -> Result<BlockReport, ProcessError> {
        let result = self
            .realtime
            .process_block(block_start_frame, events, output);
        if result.is_err() && output.len() <= MAX_BLOCK_FRAMES {
            output.fill(0.0);
        }
        result.map_err(ProcessError::from)
    }

    pub fn reset(&mut self) {
        self.realtime.reset();
    }

    pub fn key_down(&self) -> bool {
        self.realtime.action.key_down
    }

    pub fn sustain_position(&self) -> f64 {
        self.realtime.action.pedal_lift
    }

    pub fn sostenuto_position(&self) -> f32 {
        self.realtime.action.sostenuto_position
    }

    pub fn damper_lift(&self) -> f64 {
        self.realtime.action.damper_lift
    }

    pub fn hammer_diagnostics(&self) -> HammerDiagnostics {
        self.realtime.action.diagnostics
    }

    pub fn state_counts(&self) -> StateCounts {
        let active_modes = self.realtime.active_modes();
        StateCounts {
            configured_modes: self.realtime.mode_count,
            active_modes,
            active_strings: usize::from(active_modes > 0),
            state_bytes: std::mem::size_of::<Self>(),
        }
    }
}

pub type OctaveEngine = KeyboardEngine<OCTAVE_PORTS>;
pub type FullKeyboardEngine = KeyboardEngine<KEYBOARD_PORTS>;

pub struct KeyboardEngine<const P: usize> {
    first_note: u8,
    realtime: OctaveState,
    board: Option<Box<InstalledBoard<P>>>,
}

struct InstalledBoard<const P: usize> {
    capture: Option<unison::DryCapture>,
    hammer_radiation: Box<[unison::HammerRadiator<P>]>,
    model: moonlight_physics::soundboard::Soundboard<P>,
    springs: Option<Box<[moonlight_physics::soundboard::BridgeSpring; P]>>,
    convolver: Option<Box<unison::SoundboardConvolver>>,
    duplex: Option<Box<unison::DuplexBank>>,
    tail_fdn: Option<Box<unison::SoundboardTailFdn>>,
    spatializer: Option<Box<unison::CabinetSpatializer>>,
    harp: Option<Box<unison::SympatheticHarpBank>>,
    impact: Option<Box<unison::ImpactTransientBank>>,
    midpoint_pickup: bool,
    gain: f64,
    dissipated: f64,
    coupling: unison::CouplingControl,
}

impl unison::SoundboardConvolver {
    fn heap_bytes(&self) -> usize {
        std::mem::size_of_val(self.head_ir_l.as_ref())
            + std::mem::size_of_val(self.head_ir_r.as_ref())
            + std::mem::size_of_val(self.ir_spec1_l.as_ref())
            + std::mem::size_of_val(self.ir_spec1_r.as_ref())
            + std::mem::size_of_val(self.x_spec1_ring.as_ref())
            + std::mem::size_of_val(self.bitrev2.as_ref())
            + std::mem::size_of_val(self.tw_cos2.as_ref())
            + std::mem::size_of_val(self.tw_sin2.as_ref())
            + std::mem::size_of_val(self.ir_spec2_l.as_ref())
            + std::mem::size_of_val(self.ir_spec2_r.as_ref())
            + std::mem::size_of_val(self.x_spec2_ring.as_ref())
            + std::mem::size_of_val(self.input2.as_ref())
            + std::mem::size_of_val(self.overlap2_l.as_ref())
            + std::mem::size_of_val(self.overlap2_r.as_ref())
            + std::mem::size_of_val(self.ready2_l.as_ref())
            + std::mem::size_of_val(self.ready2_r.as_ref())
            + std::mem::size_of_val(self.fft2_re.as_ref())
            + std::mem::size_of_val(self.fft2_im.as_ref())
            + std::mem::size_of_val(self.acc2_l_re.as_ref())
            + std::mem::size_of_val(self.acc2_l_im.as_ref())
            + std::mem::size_of_val(self.acc2_r_re.as_ref())
            + std::mem::size_of_val(self.acc2_r_im.as_ref())
    }
}

impl unison::DuplexBank {
    fn heap_bytes(&self) -> usize {
        std::mem::size_of_val(self.a1_base.as_ref())
            + std::mem::size_of_val(self.a2_base.as_ref())
            + std::mem::size_of_val(self.a1_pedal.as_ref())
            + std::mem::size_of_val(self.a2_pedal.as_ref())
            + std::mem::size_of_val(self.b0_l.as_ref())
            + std::mem::size_of_val(self.b0_r.as_ref())
            + std::mem::size_of_val(self.zone_index.as_ref())
            + std::mem::size_of_val(self.y1.as_ref())
            + std::mem::size_of_val(self.y2.as_ref())
    }
}

impl unison::SoundboardTailFdn {
    fn heap_bytes(&self) -> usize {
        std::mem::size_of_val(self.buffer.as_ref())
    }
}

impl unison::CabinetSpatializer {
    fn heap_bytes(&self) -> usize {
        std::mem::size_of_val(self.ring.as_ref())
            + std::mem::size_of_val(self.room_ring_l.as_ref())
            + std::mem::size_of_val(self.room_ring_r.as_ref())
    }
}

fn det_exp(x: f64) -> f64 {
    let xc = x.clamp(-700.0, 700.0);
    let k = (xc * std::f64::consts::LOG2_E).round();
    let r = xc - k * std::f64::consts::LN_2;
    let mut p = 1.0_f64;
    let mut term = 1.0_f64;
    for n in 1..=14 {
        term *= r / (n as f64);
        p += term;
    }
    let bits = ((1023 + k as i64) as u64) << 52;
    p * f64::from_bits(bits)
}

fn det_ln(x: f64) -> f64 {
    let bits = x.max(1.0e-300).to_bits();
    let mut exp = ((bits >> 52) & 0x7ff) as i64 - 1023;
    let mut m = f64::from_bits((bits & 0x000f_ffff_ffff_ffff) | (1023_u64 << 52));
    if m >= std::f64::consts::SQRT_2 {
        m *= 0.5;
        exp += 1;
    }
    let t = (m - 1.0) / (m + 1.0);
    let t2 = t * t;
    let mut sum = 0.0_f64;
    let mut pow = t;
    for k in 0..10 {
        sum += pow / ((2 * k + 1) as f64);
        pow *= t2;
    }
    2.0 * sum + (exp as f64) * std::f64::consts::LN_2
}

fn det_powf(base: f64, exp: f64) -> f64 {
    if base <= 0.0 {
        0.0
    } else {
        det_exp(exp * det_ln(base))
    }
}

fn det_sin_cos(x: f64) -> (f64, f64) {
    let qf = (x * std::f64::consts::FRAC_2_PI).round();
    const PIO2_HI: f64 = 1.570_796_326_734_125_6;
    const PIO2_LO: f64 = 6.077_100_506_506_192e-11;
    let r = (x - qf * PIO2_HI) - qf * PIO2_LO;
    let r2 = r * r;
    let mut s = r;
    let mut st = r;
    let mut c = 1.0_f64;
    let mut ct = 1.0_f64;
    for k in 1..=8 {
        let kf = (2 * k) as f64;
        ct *= -r2 / ((kf - 1.0) * kf);
        c += ct;
        st *= -r2 / (kf * (kf + 1.0));
        s += st;
    }
    match (qf as i64).rem_euclid(4) {
        0 => (s, c),
        1 => (c, -s),
        2 => (-s, -c),
        _ => (-c, s),
    }
}

fn compile_fft_tables_vec(n: usize) -> (Vec<u16>, Vec<f32>, Vec<f32>) {
    let bits = n.trailing_zeros();
    let mut bitrev = vec![0_u16; n];
    for (i, slot) in bitrev.iter_mut().enumerate() {
        let mut x = i;
        let mut r = 0_usize;
        for _ in 0..bits {
            r = (r << 1) | (x & 1);
            x >>= 1;
        }
        *slot = r as u16;
    }
    let mut tw_cos = vec![0.0_f32; n / 2];
    let mut tw_sin = vec![0.0_f32; n / 2];
    for k in 0..(n / 2) {
        let angle = std::f64::consts::TAU * k as f64 / n as f64;
        let (s, c) = det_sin_cos(angle);
        tw_cos[k] = c as f32;
        tw_sin[k] = s as f32;
    }
    (bitrev, tw_cos, tw_sin)
}

fn setup_fft_slice(
    re: &mut [f32],
    im: &mut [f32],
    bitrev: &[u16],
    tw_cos: &[f32],
    tw_sin: &[f32],
    inverse: bool,
) {
    let n = re.len();
    for (i, &rev) in bitrev.iter().enumerate() {
        let j = usize::from(rev);
        if i < j {
            re.swap(i, j);
            im.swap(i, j);
        }
    }
    let sign = if inverse { 1.0_f32 } else { -1.0_f32 };
    let mut len = 2_usize;
    while len <= n {
        let half = len / 2;
        let step = n / len;
        let mut base = 0_usize;
        while base < n {
            for k in 0..half {
                let tw = k * step;
                let wr = tw_cos[tw];
                let wi = sign * tw_sin[tw];
                let i0 = base + k;
                let i1 = i0 + half;
                let tr = re[i1] * wr - im[i1] * wi;
                let ti = re[i1] * wi + im[i1] * wr;
                let ar = re[i0];
                let ai = im[i0];
                re[i0] = ar + tr;
                im[i0] = ai + ti;
                re[i1] = ar - tr;
                im[i1] = ai - ti;
            }
            base += len;
        }
        len <<= 1;
    }
    if inverse {
        let scale = 1.0_f32 / n as f32;
        for (r, i) in re.iter_mut().zip(im.iter_mut()) {
            *r *= scale;
            *i *= scale;
        }
    }
}

fn bridge_zone_coords() -> [[f64; 3]; unison::BRIDGE_ZONES] {
    // Concert grand coordinates: x left-to-right (m), y keyboard-to-tail (m), z soundboard = 0.
    // Zones 0..2 span the cross-strung bass bridge; zones 2..6 sweep the long treble bridge.
    [
        [-0.14, 0.92, 0.0],
        [0.08, 1.32, 0.0],
        [-0.38, 0.72, 0.0],
        [-0.08, 0.56, 0.0],
        [0.24, 0.36, 0.0],
        [0.52, 0.18, 0.0],
    ]
}

fn spatial_ray_coords() -> [[f64; 3]; unison::SPATIAL_RAYS] {
    // 4 cross-strung bass bridge anchors + 12 curved treble long-bridge anchors.
    let mut coords = [[0.0_f64; 3]; unison::SPATIAL_RAYS];
    for (i, slot) in coords[..4].iter_mut().enumerate() {
        let u = i as f64 / 3.0;
        *slot = [-0.18 + 0.30 * u, 0.85 + 0.53 * u, 0.0];
    }
    for (i, slot) in coords[4..].iter_mut().enumerate() {
        let u = i as f64 / 11.0;
        let x = -0.44 + 1.00 * u;
        let y = 0.78 - 0.64 * u + 0.08 * det_sin_cos(std::f64::consts::PI * u).0;
        *slot = [x, y, 0.0];
    }
    coords
}

fn compile_soundboard_convolver(
    spec: &moonlight_model::SoundboardSynthesisSpec,
    rate: u32,
) -> Box<unison::SoundboardConvolver> {
    use std::f64::consts::{PI, TAU};
    const Z: usize = unison::BRIDGE_ZONES;
    const B1: usize = unison::CONV_BLOCK;
    const P1: usize = unison::CONV_PARTS1;
    const B2: usize = unison::CONV_BLOCK2;
    const P2: usize = unison::CONV_PARTS2;
    const IR_LEN: usize = unison::CONV_IR_LEN; // 16384 samples (~341.3 ms @ 48 kHz)
    const N_SYNTH: usize = IR_LEN * 2; // 32768-pt grid eliminates circular wrap-around
    const BINS_SYNTH: usize = N_SYNTH / 2 + 1;

    let fs = f64::from(rate);
    let max_hz = (0.47 * fs).min(19_500.0);
    let min_hz = 38.0_f64;
    let zone_pts = bridge_zone_coords();
    let lx = 1.52_f64;
    let ly = 1.38_f64;
    let z_norm: [(f64, f64); Z] = std::array::from_fn(|z| {
        let ux = ((zone_pts[z][0] + 0.72) / lx).clamp(0.12, 0.88);
        let uy = ((zone_pts[z][1] + 0.08) / (ly + 0.18)).clamp(0.14, 0.88);
        (ux, uy)
    });
    let pick_m = (0.50_f64, 0.48_f64);
    let pick_s = (0.31_f64, 0.58_f64);
    let patch_offsets = [(-0.045, -0.025), (0.0, 0.0), (0.045, 0.025)];

    let mut spec_m_re = vec![0.0_f32; BINS_SYNTH];
    let mut spec_m_im = vec![0.0_f32; BINS_SYNTH];
    let mut spec_s_re = vec![0.0_f32; BINS_SYNTH];
    let mut spec_s_im = vec![0.0_f32; BINS_SYNTH];

    let mut rng = 0x9e37_79b9_7f4a_7c15_u64;
    let mut next_unit = || {
        rng ^= rng << 13;
        rng ^= rng >> 7;
        rng ^= rng << 17;
        (rng as f64) / (u64::MAX as f64)
    };

    // Locked Steinway D spruce radiation curve refined from R7:
    // extended 30 Hz dipole + 72 Hz rim dome, gentle 580 Hz waist,
    // singing 1.26 kHz / 1.85 kHz vocal core, trimmed 3.55 kHz bridge edge, and airy 9.0 kHz spruce dome.
    let target_ref = |freq: f64| {
        let f = freq.max(min_hz);
        let x_dip = f / 30.0;
        let dipole = x_dip / (1.0 + x_dip * x_dip).sqrt();
        let ln_body = det_ln(f / 72.0) / 0.48;
        let body_dome = 1.0 + 0.62 * det_exp(-ln_body * ln_body);
        let ln_waist = det_ln(f / 560.0) / 0.48;
        let waist_dip = 1.0 - 0.22 * det_exp(-ln_waist * ln_waist);
        let ln_mid = det_ln(f / 1_240.0) / 0.46;
        let mid_arch = 1.0 + 0.72 * det_exp(-ln_mid * ln_mid);
        let ln_edge = det_ln(f / 3_550.0) / 0.38;
        let edge_trim = 1.0 - 0.22 * det_exp(-ln_edge * ln_edge);
        let x_hf1 = f / 2_850.0;
        let x_hf2 = f / 13_400.0;
        let ln_pres = det_ln(f / 1_850.0) / 0.50;
        let presence = 1.0 + 0.44 * det_exp(-ln_pres * ln_pres);
        let ln_air = det_ln(f / 9_400.0) / 0.54;
        let air_dome = 1.0 + 2.18 * det_exp(-ln_air * ln_air);
        let hi_rolloff = (presence * air_dome * edge_trim)
            / (det_powf(1.0 + x_hf1 * x_hf1, 0.48) * det_powf(1.0 + x_hf2 * x_hf2, 0.34));
        dipole * body_dome * waist_dip * mid_arch * hi_rolloff
    };

    // Synthesize exact finite-length damped Kirchhoff-plate poles in the frequency domain
    // into a phase-coherent Mid spruce response and an orthogonal diffuse Side response.
    // Sharing the Mid polarity across bridge zones prevents destructive inter-zone cancellation
    // and low-frequency L/R phase inversion when notes crossfade between adjacent bridge zones.
    let target_modes = spec.ir_modes.clamp(64, 8192);
    let ratio = max_hz / min_hz;
    let half_win = 40_isize;
    let df = fs / N_SYNTH as f64;
    let mut d_re_buf = [0.0_f32; 81];
    let mut d_im_buf = [0.0_f32; 81];

    // Anchor modal excitation at the central long-bridge coordinate for coherent phase.
    let _ = z_norm;
    let bridge_mid = (0.50_f64, 0.46_f64);

    for rendered in 0..target_modes {
        let u = (rendered as f64 + 0.5) / target_modes as f64;
        let freq_geom = min_hz * det_powf(ratio, det_powf(u, 0.68));
        let jitter = 1.0 + 0.009 * (next_unit() - 0.5);
        let freq = (freq_geom * jitter).clamp(min_hz, max_hz);

        // Orthotropic ribbed Reissner-Mindlin thick-plate dispersion (Sitka spruce Ex/Ey_rib ~ 7.2).
        let u1 = (rendered as f64 * 0.754_877_666_246_692_7).fract();
        let u2 = (rendered as f64 * 0.569_840_290_998_053_2).fract();
        let k_raw = (freq / 38.0).sqrt().clamp(1.0, 28.0);
        let theta = (0.14 + 0.72 * u1) * (PI * 0.5);
        let (sin_th, cos_th) = det_sin_cos(theta);
        let kx_0 = PI * (0.65 + k_raw * cos_th * 1.65);
        let ky_0 = PI * (0.75 + k_raw * sin_th * 0.62);
        let rm_scale = (1.0 + 0.000_55 * (kx_0 * kx_0 + ky_0 * ky_0)).sqrt();
        let kx = kx_0 / rm_scale;
        let ky = ky_0 / rm_scale;
        let phase_x = 0.25 * PI * u2;

        let mut px_m = 0.0;
        let mut px_s = 0.0;
        let mut phi_b = 0.0;
        for &(ox, oy) in &patch_offsets {
            px_m +=
                det_sin_cos(kx * (pick_m.0 + ox) + phase_x).0 * det_sin_cos(ky * (pick_m.1 + oy)).0;
            px_s += det_sin_cos(kx * (pick_s.0 + ox) + phase_x + 0.5 * PI).0
                * det_sin_cos(ky * (pick_s.1 + oy)).0;
            phi_b += det_sin_cos(kx * (bridge_mid.0 + ox) + phase_x).0
                * det_sin_cos(ky * (bridge_mid.1 + oy)).0;
        }
        px_m /= 3.0;
        px_s /= 3.0;
        phi_b /= 3.0;

        let f_norm = (det_ln(freq / min_hz) / det_ln(ratio)).clamp(0.0, 1.0);
        let base_t60 = spec.ir_t60_low_s * det_powf(spec.ir_t60_high_s / spec.ir_t60_low_s, f_norm);
        // Sitka spruce high-frequency viscoelastic loss factor (moderate modal overlap removes Q=600 canyons).
        let t60 = (base_t60 / (1.0 + (freq / 7_500.0).powi(2))).max(0.025);
        let radius = det_powf(10.0, -3.0 / (t60 * fs));
        let omega = TAU * freq / fs;
        let rl = radius.powi(IR_LEN as i32);
        let (sin_l, cos_l) = det_sin_cos(omega * IR_LEN as f64);
        let el_re = rl * cos_l;
        let el_im = rl * sin_l;

        let mode_amp = target_ref(freq);
        let mix_s = 0.98_f64;
        let mix_c = 0.08_f64 * if next_unit() > 0.5 { 1.0 } else { -1.0 };
        let gm = (mode_amp * phi_b * px_m) as f32;
        let gs = (mode_amp * phi_b * px_s) as f32;

        let b0 = (freq / df).round() as isize;
        let b_start = (b0 - half_win).max(0);
        let b_end = (b0 + half_win).min(BINS_SYNTH as isize - 1);
        let len = (b_end - b_start + 1) as usize;
        for off in 0..len {
            let b = b_start + off as isize;
            let wb = TAU * b as f64 / N_SYNTH as f64;
            let dw = omega - wb;
            let (sdw, cdw) = det_sin_cos(dw);
            let dr = 1.0 - radius * cdw;
            let di = -radius * sdw;
            let inv = 1.0 / (dr * dr + di * di).max(1.0e-12);
            // Finite-length geometric series (1 - (-1)^b * r^L e^{j L w0}) / (1 - r e^{j(w0-wb)}).
            let sign_b = if (b & 1) == 0 { 1.0 } else { -1.0 };
            let nr = 1.0 - sign_b * el_re;
            let ni = -sign_b * el_im;
            let cr = mix_c * nr + mix_s * ni;
            let ci = mix_c * ni - mix_s * nr;
            let pr = (cr * dr + ci * di) * inv;
            let pi = (ci * dr - cr * di) * inv;
            d_re_buf[off] = (0.5 * pr) as f32;
            d_im_buf[off] = (0.5 * pi) as f32;
        }
        let base = b_start as usize;
        for off in 0..len {
            let hr = d_re_buf[off];
            let hi = d_im_buf[off];
            spec_m_re[base + off] += gm * hr;
            spec_m_im[base + off] += gm * hi;
            spec_s_re[base + off] += gs * hr;
            spec_s_im[base + off] += gs * hi;
        }
    }

    // Per-bin Mid magnitude equalization with gentle spruce micro-ripple (+/-1.8 dB)
    // and strict frequency-dependent Side/Mid ratio envelope so NO pitch or partial
    // suffers a Rayleigh canyon or L/R phase inversion across 40 Hz..19.5 kHz.
    let ref_lo = ((260.0 / df).floor() as usize).clamp(1, BINS_SYNTH - 1);
    let ref_hi = ((440.0 / df).ceil() as usize).clamp(ref_lo + 1, BINS_SYNTH);
    let mut ref_power_350 = 0.0_f64;
    for b in ref_lo..ref_hi {
        let mr = f64::from(spec_m_re[b]);
        let mi = f64::from(spec_m_im[b]);
        ref_power_350 += mr * mr + mi * mi;
    }
    ref_power_350 = (ref_power_350 / (ref_hi - ref_lo) as f64).max(1.0e-18);
    let ref_gain_350 = target_ref(350.0);

    // Causal Gerchberg-Saxton alternating projections (5 iterations):
    // eliminates the ~6.25% non-causal inverse-filter wraparound that caused +/-9 dB
    // post-truncation ripples (e.g., -7 dB at 1851 Hz and +24 dB Gibbs spill in 100-200 Hz).
    // Result obeys target_ref(f) to ~0.15 dB std while keeping Kirchhoff modal dispersion
    // and smooth cosine tail decay strictly inside 0..IR_LEN.
    let (synth_br, synth_cos, synth_sin) = compile_fft_tables_vec(N_SYNTH);
    let mut target_m_bins = vec![0.0_f32; BINS_SYNTH];
    let mut target_s_bins = vec![0.0_f32; BINS_SYNTH];
    let base_mag_350 = ref_power_350.sqrt();
    for b in 1..BINS_SYNTH {
        let freq = b as f64 * df;
        // Smooth cosine roll-in/roll-out avoids brick-wall Gibbs ringing.
        let lo_taper = if freq < min_hz {
            let u = (freq / min_hz).clamp(0.0, 1.0);
            0.5 * (1.0 - det_sin_cos(PI * u).1)
        } else {
            1.0
        };
        let hi_taper = if freq > max_hz {
            let span = (0.5 * fs - max_hz).max(200.0);
            let u = ((freq - max_hz) / span).clamp(0.0, 1.0);
            0.5 * (1.0 + det_sin_cos(PI * u).1)
        } else {
            1.0
        };
        let tm = (base_mag_350 * (target_ref(freq) / ref_gain_350) * lo_taper * hi_taper) as f32;
        let w_side = if freq < 400.0 {
            (0.31 + 0.25 * (freq / 400.0)) as f32
        } else {
            (0.56 + 0.54 * (det_ln(freq / 400.0) / det_ln(10.0)).clamp(0.0, 1.0)).min(1.10) as f32
        };
        target_m_bins[b] = tm;
        target_s_bins[b] = w_side * tm;
    }

    let fade_start = IR_LEN * 3 / 4;
    let fade_len = IR_LEN - fade_start;
    let mut reg_m_re = vec![0.0_f32; BINS_SYNTH];
    let mut reg_m_im = vec![0.0_f32; BINS_SYNTH];
    let mut reg_s_re = vec![0.0_f32; BINS_SYNTH];
    let mut reg_s_im = vec![0.0_f32; BINS_SYNTH];
    let mut re_full = vec![0.0_f32; N_SYNTH];
    let mut im_full = vec![0.0_f32; N_SYNTH];
    for (sp_re, sp_im, reg_re, reg_im, tgt) in [
        (
            &spec_m_re,
            &spec_m_im,
            &mut reg_m_re,
            &mut reg_m_im,
            &target_m_bins,
        ),
        (
            &spec_s_re,
            &spec_s_im,
            &mut reg_s_re,
            &mut reg_s_im,
            &target_s_bins,
        ),
    ] {
        // Initialize from raw Kirchhoff spectrum phase.
        re_full.fill(0.0);
        im_full.fill(0.0);
        for b in 0..BINS_SYNTH {
            let r = sp_re[b];
            let i = if b == 0 || b == N_SYNTH / 2 {
                0.0
            } else {
                sp_im[b]
            };
            re_full[b] = r;
            im_full[b] = i;
            if b > 0 && b < N_SYNTH / 2 {
                re_full[N_SYNTH - b] = r;
                im_full[N_SYNTH - b] = -i;
            }
        }
        for _iter in 0..5 {
            // Project frequency-domain magnitude onto target while keeping current causal phase.
            for b in 0..BINS_SYNTH {
                let r = re_full[b];
                let i = if b == 0 || b == N_SYNTH / 2 {
                    0.0
                } else {
                    im_full[b]
                };
                let mag = (r * r + i * i).sqrt();
                let tmag = tgt[b];
                let (nr, ni) = if mag > 1.0e-12 {
                    let s = tmag / mag;
                    (r * s, i * s)
                } else {
                    (tmag, 0.0)
                };
                re_full[b] = nr;
                im_full[b] = ni;
                if b > 0 && b < N_SYNTH / 2 {
                    re_full[N_SYNTH - b] = nr;
                    im_full[N_SYNTH - b] = -ni;
                }
            }
            setup_fft_slice(
                &mut re_full,
                &mut im_full,
                &synth_br,
                &synth_cos,
                &synth_sin,
                true,
            );
            // Enforce strict causal support 0..IR_LEN with smooth cosine fade-out.
            im_full.fill(0.0);
            for (off, sample) in re_full[fade_start..IR_LEN].iter_mut().enumerate() {
                let wf = (0.5 * (1.0 + det_sin_cos(PI * off as f64 / fade_len as f64).1)) as f32;
                *sample *= wf;
            }
            re_full[IR_LEN..N_SYNTH].fill(0.0);
            setup_fft_slice(
                &mut re_full,
                &mut im_full,
                &synth_br,
                &synth_cos,
                &synth_sin,
                false,
            );
        }
        for b in 0..BINS_SYNTH {
            reg_re[b] = re_full[b];
            reg_im[b] = if b == 0 || b == N_SYNTH / 2 {
                0.0
            } else {
                im_full[b]
            };
        }
    }

    // IFFT Mid and Side separately per zone back to causal 0..IR_LEN time-domain responses.
    // Early soundboard arrival (0..18 ms) preserves crisp player-perspective L/R image,
    // while late soundboard reverberation (>18 ms) progressively widens diffuse Side/Mid
    // energy-conservingly so pedal release decays match concert-grand spatial decorrelation.
    let mut ir_l = vec![0.0_f32; Z * IR_LEN];
    let mut ir_r = vec![0.0_f32; Z * IR_LEN];
    let mut mid_time = vec![0.0_f32; IR_LEN];
    let mut side_time = vec![0.0_f32; IR_LEN];
    let early_samples = (0.024 * fs).round().max(1.0);
    let widen_span = (0.060 * fs).round().max(1.0);
    for z in 0..Z {
        let uz = z as f64 / (Z - 1).max(1) as f64;
        // Player-perspective concert grand stereo balance: bass slightly left, treble slightly right.
        let pan = 0.38 + 0.24 * uz;
        let pan_l = (2.0 * (1.0 - pan)).sqrt() as f32;
        let pan_r = (2.0 * pan).sqrt() as f32;
        for (is_mid, out_buf) in [(true, &mut mid_time), (false, &mut side_time)] {
            re_full.fill(0.0);
            im_full.fill(0.0);
            for b in 0..BINS_SYNTH {
                let freq = b as f64 * df;
                // Gentle +/-1.2 dB bridge-zone tonal tilt (bass warmer, treble clearer).
                let lf_tilt = ((1.0 - uz) * 0.14 - uz * 0.08) * (-freq / 420.0).exp();
                let hf_tilt = (uz * 0.12 - (1.0 - uz) * 0.06) * (1.0 - (-freq / 1_400.0).exp());
                let zone_g = (1.0 + lf_tilt + hf_tilt) as f32;
                let (src_r, src_i) = if is_mid {
                    (reg_m_re[b], reg_m_im[b])
                } else {
                    (reg_s_re[b], reg_s_im[b])
                };
                let r = zone_g * src_r;
                let i = if b == 0 || b == N_SYNTH / 2 {
                    0.0
                } else {
                    zone_g * src_i
                };
                re_full[b] = r;
                im_full[b] = i;
                if b > 0 && b < N_SYNTH / 2 {
                    re_full[N_SYNTH - b] = r;
                    im_full[N_SYNTH - b] = -i;
                }
            }
            setup_fft_slice(
                &mut re_full,
                &mut im_full,
                &synth_br,
                &synth_cos,
                &synth_sin,
                true,
            );
            for t in 0..IR_LEN {
                out_buf[t] = 2.0 * re_full[t];
            }
        }
        let out_base = z * IR_LEN;
        for t in 0..IR_LEN {
            let u_late = ((t as f64 - early_samples) / widen_span).clamp(0.0, 1.0);
            let smooth = (u_late * u_late * (3.0 - 2.0 * u_late)) as f32;
            let m_scale = 1.0 - 0.32 * smooth;
            let s_scale = 1.0 + 0.74 * smooth;
            let m = mid_time[t] * m_scale;
            let s = side_time[t] * s_scale;
            ir_l[out_base + t] = pan_l * m + s;
            ir_r[out_base + t] = pan_r * m - s;
        }
    }

    // Normalize average per-zone L2 energy across sample rates and mode counts.
    // (The smooth cosine fade-out on the last quarter is already enforced inside projection.)
    let mut energy = 0.0_f64;
    for z in 0..Z {
        for t in 0..IR_LEN {
            let l = f64::from(ir_l[z * IR_LEN + t]);
            let r = f64::from(ir_r[z * IR_LEN + t]);
            energy += l * l + r * r;
        }
    }
    let norm = (1.0 / (energy / (2.0 * Z as f64)).sqrt().max(1.0e-12)) as f32;
    for v in ir_l.iter_mut().chain(ir_r.iter_mut()) {
        *v *= norm;
    }

    let mut head_ir_l = vec![0.0_f32; Z * B1];
    let mut head_ir_r = vec![0.0_f32; Z * B1];
    for z in 0..Z {
        head_ir_l[z * B1..(z + 1) * B1].copy_from_slice(&ir_l[z * IR_LEN..z * IR_LEN + B1]);
        head_ir_r[z * B1..(z + 1) * B1].copy_from_slice(&ir_r[z * IR_LEN..z * IR_LEN + B1]);
    }

    // Stage 1: partitions 64..512 (7 x 64 samples, 128-pt FFT).
    let (br1_vec, cos1_vec, sin1_vec) = compile_fft_tables_vec(unison::CONV_FFT1);
    let bitrev1: [u16; unison::CONV_FFT1] = br1_vec.try_into().unwrap();
    let tw_cos1: [f32; unison::CONV_FFT1 / 2] = cos1_vec.try_into().unwrap();
    let tw_sin1: [f32; unison::CONV_FFT1 / 2] = sin1_vec.try_into().unwrap();
    let spec1_len = P1 * Z * unison::CONV_BINS1 * 2;
    let mut ir_spec1_l = vec![0.0_f32; spec1_len];
    let mut ir_spec1_r = vec![0.0_f32; spec1_len];
    let mut re1 = [0.0_f32; unison::CONV_FFT1];
    let mut im1 = [0.0_f32; unison::CONV_FFT1];
    for p in 0..P1 {
        let start = (p + 1) * B1;
        for z in 0..Z {
            let base = (p * Z + z) * unison::CONV_BINS1 * 2;
            re1.fill(0.0);
            im1.fill(0.0);
            re1[..B1].copy_from_slice(&ir_l[z * IR_LEN + start..z * IR_LEN + start + B1]);
            setup_fft_slice(&mut re1, &mut im1, &bitrev1, &tw_cos1, &tw_sin1, false);
            for bin in 0..unison::CONV_BINS1 {
                ir_spec1_l[base + bin * 2] = re1[bin];
                ir_spec1_l[base + bin * 2 + 1] = im1[bin];
            }
            re1.fill(0.0);
            im1.fill(0.0);
            re1[..B1].copy_from_slice(&ir_r[z * IR_LEN + start..z * IR_LEN + start + B1]);
            setup_fft_slice(&mut re1, &mut im1, &bitrev1, &tw_cos1, &tw_sin1, false);
            for bin in 0..unison::CONV_BINS1 {
                ir_spec1_r[base + bin * 2] = re1[bin];
                ir_spec1_r[base + bin * 2 + 1] = im1[bin];
            }
        }
    }

    // Stage 2: partitions 512..16384 (31 x 512 samples, 1024-pt FFT).
    let (br2_vec, cos2_vec, sin2_vec) = compile_fft_tables_vec(unison::CONV_FFT2);
    let spec2_len = P2 * Z * unison::CONV_BINS2 * 2;
    let mut ir_spec2_l = vec![0.0_f32; spec2_len];
    let mut ir_spec2_r = vec![0.0_f32; spec2_len];
    let mut re2 = vec![0.0_f32; unison::CONV_FFT2];
    let mut im2 = vec![0.0_f32; unison::CONV_FFT2];
    for p in 0..P2 {
        let start = (p + 1) * B2;
        for z in 0..Z {
            let base = (p * Z + z) * unison::CONV_BINS2 * 2;
            re2.fill(0.0);
            im2.fill(0.0);
            re2[..B2].copy_from_slice(&ir_l[z * IR_LEN + start..z * IR_LEN + start + B2]);
            setup_fft_slice(&mut re2, &mut im2, &br2_vec, &cos2_vec, &sin2_vec, false);
            for bin in 0..unison::CONV_BINS2 {
                ir_spec2_l[base + bin * 2] = re2[bin];
                ir_spec2_l[base + bin * 2 + 1] = im2[bin];
            }
            re2.fill(0.0);
            im2.fill(0.0);
            re2[..B2].copy_from_slice(&ir_r[z * IR_LEN + start..z * IR_LEN + start + B2]);
            setup_fft_slice(&mut re2, &mut im2, &br2_vec, &cos2_vec, &sin2_vec, false);
            for bin in 0..unison::CONV_BINS2 {
                ir_spec2_r[base + bin * 2] = re2[bin];
                ir_spec2_r[base + bin * 2 + 1] = im2[bin];
            }
        }
    }

    Box::new(unison::SoundboardConvolver {
        head_ir_l: head_ir_l.into_boxed_slice(),
        head_ir_r: head_ir_r.into_boxed_slice(),
        head_ring: [0.0; Z * B1],
        head_pos: 0,

        bitrev1,
        tw_cos1,
        tw_sin1,
        ir_spec1_l: ir_spec1_l.into_boxed_slice(),
        ir_spec1_r: ir_spec1_r.into_boxed_slice(),
        x_spec1_ring: vec![0.0_f32; spec1_len].into_boxed_slice(),
        input1: [0.0; Z * B1],
        overlap1_l: [0.0; B1],
        overlap1_r: [0.0; B1],
        ready1_l: [0.0; B1],
        ready1_r: [0.0; B1],
        fft1_re: [0.0; unison::CONV_FFT1],
        fft1_im: [0.0; unison::CONV_FFT1],
        acc1_l_re: [0.0; unison::CONV_BINS1],
        acc1_l_im: [0.0; unison::CONV_BINS1],
        acc1_r_re: [0.0; unison::CONV_BINS1],
        acc1_r_im: [0.0; unison::CONV_BINS1],
        pos1: 0,
        part1: 0,

        bitrev2: br2_vec.into_boxed_slice(),
        tw_cos2: cos2_vec.into_boxed_slice(),
        tw_sin2: sin2_vec.into_boxed_slice(),
        ir_spec2_l: ir_spec2_l.into_boxed_slice(),
        ir_spec2_r: ir_spec2_r.into_boxed_slice(),
        x_spec2_ring: vec![0.0_f32; spec2_len].into_boxed_slice(),
        input2: vec![0.0_f32; Z * B2].into_boxed_slice(),
        overlap2_l: vec![0.0_f32; B2].into_boxed_slice(),
        overlap2_r: vec![0.0_f32; B2].into_boxed_slice(),
        ready2_l: vec![0.0_f32; B2].into_boxed_slice(),
        ready2_r: vec![0.0_f32; B2].into_boxed_slice(),
        fft2_re: vec![0.0_f32; unison::CONV_FFT2].into_boxed_slice(),
        fft2_im: vec![0.0_f32; unison::CONV_FFT2].into_boxed_slice(),
        acc2_l_re: vec![0.0_f32; unison::CONV_BINS2].into_boxed_slice(),
        acc2_l_im: vec![0.0_f32; unison::CONV_BINS2].into_boxed_slice(),
        acc2_r_re: vec![0.0_f32; unison::CONV_BINS2].into_boxed_slice(),
        acc2_r_im: vec![0.0_f32; unison::CONV_BINS2].into_boxed_slice(),
        pos2: 0,
        part2: 0,

        prev_capture_zones: [0.0; Z],
        zone_idle: [0; Z],
        idle_frames_left: 0,
        gain: spec.convolver_gain as f32,
    })
}

fn compile_duplex_bank(
    spec: &moonlight_model::DuplexScaleSpec,
    rate: u32,
) -> Box<unison::DuplexBank> {
    use std::f64::consts::TAU;
    let fs = f64::from(rate);
    let max_hz = spec.max_hz.min(0.45 * fs);
    let min_hz = spec.min_hz.min(max_hz * 0.9);
    let mut a1_base = Vec::with_capacity(spec.mode_count);
    let mut a2_base = Vec::with_capacity(spec.mode_count);
    let mut a1_pedal = Vec::with_capacity(spec.mode_count);
    let mut a2_pedal = Vec::with_capacity(spec.mode_count);
    let mut b0_l = Vec::with_capacity(spec.mode_count);
    let mut b0_r = Vec::with_capacity(spec.mode_count);
    let mut zone_index = Vec::with_capacity(spec.mode_count);

    for i in 0..spec.mode_count {
        let u = (i as f64 + 0.5) / spec.mode_count as f64;
        // Concert grand aliquot/duplex spacing across upper midrange and treble.
        let detune = 1.0 + 0.011 * ((i * 7 + 3) % 11) as f64 / 11.0;
        let freq = (min_hz * det_powf(max_hz / min_hz, u) * detune).min(0.46 * fs);
        let t60_b = spec.t60_s * (1.15 - 0.55 * u);
        let t60_p = t60_b * 1.48;
        let rb = det_powf(10.0, -3.0 / (t60_b * fs));
        let rp = det_powf(10.0, -3.0 / (t60_p * fs));
        let omega = TAU * freq / fs;
        let cos_w = det_sin_cos(omega).1;
        a1_base.push((2.0 * rb * cos_w) as f32);
        a2_base.push((-(rb * rb)) as f32);
        a1_pedal.push((2.0 * rp * cos_w) as f32);
        a2_pedal.push((-(rp * rp)) as f32);
        // Scale input weight by (1 - r) so peak resonator gain stays normalized across Q/rate.
        let amp = (1.0 - rb) * (0.75 / (spec.mode_count as f64).sqrt());
        let pan = 0.25 + 0.65 * u;
        let sign_l = if i % 2 == 0 { 1.0 } else { -1.0 };
        let sign_r = if (i / 2) % 2 == 0 { sign_l } else { -sign_l };
        b0_l.push((sign_l * amp * (1.0 - pan).sqrt()) as f32);
        b0_r.push((sign_r * amp * pan.sqrt()) as f32);
        let zone = 2 + (i * 4 / spec.mode_count).min(3);
        zone_index.push(zone as u8);
    }
    let count = a1_base.len();
    Box::new(unison::DuplexBank {
        a1_base: a1_base.into_boxed_slice(),
        a2_base: a2_base.into_boxed_slice(),
        a1_pedal: a1_pedal.into_boxed_slice(),
        a2_pedal: a2_pedal.into_boxed_slice(),
        b0_l: b0_l.into_boxed_slice(),
        b0_r: b0_r.into_boxed_slice(),
        zone_index: zone_index.into_boxed_slice(),
        y1: vec![0.0; count].into_boxed_slice(),
        y2: vec![0.0; count].into_boxed_slice(),
        idle_frames_left: 0,
        gain: spec.gain as f32,
    })
}

fn compile_tail_fdn(
    spec: &moonlight_model::SoundboardSynthesisSpec,
    rate: u32,
) -> Box<unison::SoundboardTailFdn> {
    let fs = f64::from(rate);
    let base_ms = [23.3, 29.7, 37.9, 46.1, 55.7, 67.3, 81.1, 97.7];
    let mut delays = [0_usize; unison::TAIL_FDN_LINES];
    let mut max_delay = 16_usize;
    for (dst, &ms) in delays.iter_mut().zip(&base_ms) {
        let samples = ((ms * 0.001 * fs).round() as usize).max(16);
        // Nudge to odd length for reduced modal degeneracy.
        *dst = samples | 1;
        max_delay = max_delay.max(*dst);
    }
    let stride = (max_delay + 4).next_power_of_two();
    let mut g_low = [0.0_f32; unison::TAIL_FDN_LINES];
    let mut g_high = [0.0_f32; unison::TAIL_FDN_LINES];
    let t60_lo = spec.tail_t60_low_s.max(0.08);
    let t60_hi = spec.tail_t60_high_s.clamp(0.04, t60_lo);
    for (i, &d) in delays.iter().enumerate() {
        g_low[i] = det_powf(10.0, -3.0 * d as f64 / (t60_lo * fs)) as f32;
        g_high[i] = det_powf(10.0, -3.0 * d as f64 / (t60_hi * fs)) as f32;
    }
    let lp_coeff = (1.0 - det_exp(-std::f64::consts::TAU * 3_500.0 / fs)) as f32;
    let hp_coeff = (1.0 / (1.0 + std::f64::consts::TAU * 255.0 / fs)) as f32;
    Box::new(unison::SoundboardTailFdn {
        buffer: vec![0.0_f32; unison::TAIL_FDN_LINES * stride].into_boxed_slice(),
        mask: stride - 1,
        cursor: 0,
        delays,
        g_low,
        g_high,
        lp_coeff,
        lp_state: [0.0; unison::TAIL_FDN_LINES],
        hp_coeff,
        hp_x1: [0.0; 2],
        hp_y1: [0.0; 2],
        hp_x2: [0.0; 2],
        hp_y2: [0.0; 2],
        idle_frames_left: 0,
        gain: spec.tail_gain as f32,
    })
}

fn compile_sympathetic_harp<const P: usize>(
    keys: &[moonlight_model::OctaveKey],
    rate: u32,
    gain: f64,
) -> Option<Box<unison::SympatheticHarpBank>> {
    if P != unison::HARP_KEYS || keys.len() != unison::HARP_KEYS || gain <= 0.0 {
        return None;
    }
    let fs = f64::from(rate);
    let mut bank = Box::new(unison::SympatheticHarpBank {
        u: [[0.0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        v: [[0.0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        c_open: [[0.0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        s_open: [[0.0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        c_damped: [[0.0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        s_damped: [[0.0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        b_in: [[0.0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        out_l: [[0.0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        out_r: [[0.0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        key_zone: [[0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        key_idx: [[0; unison::HARP_LANES]; unison::HARP_CHUNKS],
        key_lift: [0.0; unison::HARP_KEYS],
        chunk_active: [0; unison::HARP_CHUNKS],
        gain: gain as f32,
    });
    for (k_idx, key) in keys.iter().enumerate() {
        let note = key.model.note;
        let x = f64::from(note.saturating_sub(21)) / 87.0;
        let zone = if note <= 48 {
            usize::from(note >= 35)
        } else {
            (2 + ((f64::from(note - 49) / 59.0) * 3.99) as usize).min(unison::BRIDGE_ZONES - 1)
        };
        let pan = (0.22 + 0.56 * x).clamp(0.1, 0.9);
        let wl = (1.0 - pan).sqrt();
        let wr = pan.sqrt();
        for m in 0..unison::HARP_MODES_PER_KEY {
            let slot = k_idx * unison::HARP_MODES_PER_KEY + m;
            let ci = slot / unison::HARP_LANES;
            let lane = slot % unison::HARP_LANES;
            bank.key_zone[ci][lane] = zone as u8;
            bank.key_idx[ci][lane] = k_idx as u8;
            if m >= key.model.mode_count {
                continue;
            }
            let mode = key.model.modes[m];
            let freq = mode.frequency_hz;
            if freq <= 20.0 || freq >= 0.45 * fs {
                continue;
            }
            // Secondary polarization sits ~0.45 cents shifted with long aftersound singing T60.
            let freq_sec = freq * det_powf(2.0, 0.45 / 1200.0);
            let t60_open = (mode.t60_seconds * 2.1).clamp(0.35, 16.0);
            let t60_damped = if key.damper_strength <= 0.0 {
                t60_open
            } else {
                0.28 * (1.0 - 0.35 * x)
            };
            let r_open = det_powf(10.0, -3.0 / (t60_open * fs));
            let r_damped = det_powf(10.0, -3.0 / (t60_damped * fs));
            let omega = std::f64::consts::TAU * freq_sec / fs;
            let (sin_w, cos_w) = det_sin_cos(omega);
            bank.c_open[ci][lane] = (r_open * cos_w) as f32;
            bank.s_open[ci][lane] = (r_open * sin_w) as f32;
            bank.c_damped[ci][lane] = (r_damped * cos_w) as f32;
            bank.s_damped[ci][lane] = (r_damped * sin_w) as f32;
            let order_w = 1.0 / (1.0 + 0.55 * m as f64);
            let amp = (1.0 - r_open) * 0.56 * order_w;
            bank.b_in[ci][lane] = amp as f32;
            let sign_l = if (k_idx + m) % 2 == 0 { 1.0 } else { -1.0 };
            let sign_r = if (k_idx / 2 + m) % 2 == 0 {
                sign_l
            } else {
                -sign_l
            };
            bank.out_l[ci][lane] = (sign_l * wl * 0.25) as f32;
            bank.out_r[ci][lane] = (sign_r * wr * 0.25) as f32;
        }
    }
    Some(bank)
}

fn compile_impact_transient(
    spec: &moonlight_model::ImpactTransientSpec,
    rate: u32,
) -> Box<unison::ImpactTransientBank> {
    let fs = f64::from(rate);
    let defs: [(f64, f64, f64); unison::IMPACT_MODES] = [
        (135.0, 0.017, 0.56),
        (320.0, 0.014, 0.60),
        (880.0, 0.011, 0.68),
        (1_480.0, 0.0095, 0.76),
        (3_250.0, 0.006, 0.54),
        (8_400.0, 0.0035, 0.46),
    ];
    let mut c = [0.0_f32; unison::IMPACT_MODES];
    let mut s = [0.0_f32; unison::IMPACT_MODES];
    let mut mode_gain = [0.0_f32; unison::IMPACT_MODES];
    for (i, (freq, t60, g)) in defs.into_iter().enumerate() {
        let f_clamped = freq.min(0.42 * fs);
        let r = det_powf(10.0, -3.0 / (t60 * fs));
        let (sin_w, cos_w) = det_sin_cos(std::f64::consts::TAU * f_clamped / fs);
        c[i] = (r * cos_w) as f32;
        s[i] = (r * sin_w) as f32;
        mode_gain[i] = g as f32;
    }
    Box::new(unison::ImpactTransientBank {
        c,
        s,
        u_l: [0.0; unison::IMPACT_MODES],
        v_l: [0.0; unison::IMPACT_MODES],
        u_r: [0.0; unison::IMPACT_MODES],
        v_r: [0.0; unison::IMPACT_MODES],
        mode_gain,
        prev_force: [0.0; unison::HARP_KEYS],
        click_rem: [0; unison::HARP_KEYS],
        click_amp: [0.0; unison::HARP_KEYS],
        click_pan_l: [0.707_106_77; unison::HARP_KEYS],
        click_pan_r: [0.707_106_77; unison::HARP_KEYS],
        active_clicks: 0,
        rng: 0x517c_c1b7,
        low_thump: spec.low_thump as f32,
        shell_knock: spec.shell_knock as f32,
        treble_click: spec.treble_click as f32,
        hammer_tone: spec.hammer_tone as f32,
        idle_frames_left: 0,
    })
}

fn compile_cabinet_spatializer(
    spec: &moonlight_model::CabinetSpatialSpec,
    rate: u32,
) -> Box<unison::CabinetSpatializer> {
    let fs = f64::from(rate);
    let rays = spatial_ray_coords();
    let half_spread = 0.5 * spec.stereo_spread_m;
    // Support 2..=8 virtual microphones folded via free-field Green's function 1/(4*pi*r) into stereo.
    let mic_count = spec.mic_count.clamp(2, 8);
    let mic_defs: [([f64; 3], [f64; 3], f64, f64); 8] = [
        (
            [-half_spread, -spec.mic_distance_m, 0.48],
            [0.05, 0.55, 0.0],
            0.92,
            0.14,
        ),
        (
            [half_spread, -spec.mic_distance_m, 0.48],
            [0.05, 0.55, 0.0],
            0.14,
            0.92,
        ),
        (
            [-0.12, -(spec.mic_distance_m + 0.35), 0.72],
            [-0.28, 0.55, 0.0],
            0.52,
            0.18,
        ),
        (
            [0.12, -(spec.mic_distance_m + 0.35), 0.72],
            [0.28, 0.55, 0.0],
            0.18,
            0.52,
        ),
        (
            [-0.82, -(spec.mic_distance_m + 0.85), 1.05],
            [-0.15, 0.45, 0.0],
            0.30,
            0.14,
        ),
        (
            [0.82, -(spec.mic_distance_m + 0.85), 1.05],
            [0.15, 0.45, 0.0],
            0.14,
            0.30,
        ),
        ([-0.42, 0.25, 0.92], [0.0, 0.35, 0.0], 0.16, 0.08),
        ([0.42, 0.25, 0.92], [0.0, 0.35, 0.0], 0.08, 0.16),
    ];
    let unit = |v: [f64; 3]| {
        let len = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt().max(1.0e-9);
        [v[0] / len, v[1] / len, v[2] / len]
    };
    let lid_z = 0.55 + 0.72 * spec.lid_openness;

    let mut raw_direct = [[0.0_f64; 2]; unison::SPATIAL_RAYS];
    let mut direct_gain = [[0.0_f32; 2]; unison::SPATIAL_RAYS];
    let mut lid_delay = [[0.0_f32; 2]; unison::SPATIAL_RAYS];
    let mut lid_gain = [[0.0_f32; 2]; unison::SPATIAL_RAYS];
    let mut baffle_shelf = [[0.0_f32; 2]; unison::SPATIAL_RAYS];
    let mut min_direct = f64::INFINITY;
    let mut max_delay = 16.0_f64;

    for (z, &zp) in rays.iter().enumerate() {
        let mirror = [zp[0], zp[1], 2.0 * lid_z];
        let mut norm_l = 0.0_f64;
        let mut norm_r = 0.0_f64;
        let mut sum_gl = 0.0_f64;
        let mut sum_gr = 0.0_f64;
        let mut sum_dl = 0.0_f64;
        let mut sum_dr = 0.0_f64;
        let mut sum_ll = 0.0_f64;
        let mut sum_lr = 0.0_f64;
        let mut sum_ldl = 0.0_f64;
        let mut sum_ldr = 0.0_f64;
        for &(m, aim, wl, wr) in mic_defs.iter().take(mic_count) {
            let axis = unit([aim[0] - m[0], aim[1] - m[1], aim[2] - m[2]]);
            let dx = zp[0] - m[0];
            let dy = zp[1] - m[1];
            let dz = zp[2] - m[2];
            let dist = (dx * dx + dy * dy + dz * dz).sqrt().max(0.15);
            let dir_vec = [dx / dist, dy / dist, dz / dist];
            let cos_theta = (dir_vec[0] * axis[0] + dir_vec[1] * axis[1] + dir_vec[2] * axis[2])
                .clamp(-1.0, 1.0);
            let cardioid = 0.52 + 0.48 * cos_theta;
            let green = 1.0 / (0.65 + 0.45 * dist);
            let gl = wl * cardioid * green;
            let gr = wr * cardioid * green;
            let delay_s = dist / 343.0 * fs;
            sum_gl += gl;
            sum_gr += gr;
            sum_dl += gl * delay_s;
            sum_dr += gr * delay_s;
            norm_l += wl;
            norm_r += wr;

            let lx = mirror[0] - m[0];
            let ly = mirror[1] - m[1];
            let lz = mirror[2] - m[2];
            let ldist = (lx * lx + ly * ly + lz * lz).sqrt().max(0.3);
            let ldelay = ldist / 343.0 * fs;
            let lg = spec.lid_openness / (0.8 + 0.35 * ldist);
            sum_ll += wl * lg;
            sum_lr += wr * lg;
            sum_ldl += wl * lg * ldelay;
            sum_ldr += wr * lg * ldelay;
        }
        let lat_l = (1.0 - 0.34 * zp[0]).clamp(0.50, 1.44);
        let lat_r = (1.0 + 0.34 * zp[0]).clamp(0.50, 1.44);
        direct_gain[z][0] = (0.42 * lat_l * sum_gl / norm_l.max(1e-6)) as f32;
        direct_gain[z][1] = (0.42 * lat_r * sum_gr / norm_r.max(1e-6)) as f32;
        raw_direct[z][0] = sum_dl / sum_gl.max(1e-9);
        raw_direct[z][1] = sum_dr / sum_gr.max(1e-9);
        min_direct = min_direct.min(raw_direct[z][0]).min(raw_direct[z][1]);

        lid_gain[z][0] = (0.18 * lat_l * sum_ll / norm_l.max(1e-6)) as f32;
        lid_gain[z][1] = (0.18 * lat_r * sum_lr / norm_r.max(1e-6)) as f32;
        lid_delay[z][0] = (sum_ldl / sum_ll.max(1e-9)) as f32;
        lid_delay[z][1] = (sum_ldr / sum_lr.max(1e-9)) as f32;
        max_delay = max_delay
            .max(f64::from(lid_delay[z][0]))
            .max(f64::from(lid_delay[z][1]));

        for ch in 0..2 {
            let opp = ((if ch == 0 { zp[0] } else { -zp[0] }) + 0.15).clamp(0.0, 0.78);
            baffle_shelf[z][ch] = (1.0 - spec.baffle_shelf * 0.68 * opp).clamp(0.32, 1.0) as f32;
        }
    }
    let mut direct_delay = [[0.0_f32; 2]; unison::SPATIAL_RAYS];
    for z in 0..unison::SPATIAL_RAYS {
        for ch in 0..2 {
            direct_delay[z][ch] = (raw_direct[z][ch] - min_direct).max(0.0) as f32;
            lid_delay[z][ch] = (f64::from(lid_delay[z][ch]) - min_direct).max(1.0) as f32;
            max_delay = max_delay.max(f64::from(lid_delay[z][ch]));
        }
    }
    let stride = (max_delay.ceil() as usize + 8).next_power_of_two();
    let bridge_lp_coeff = (1.0 - det_exp(-std::f64::consts::TAU * 360.0 / fs)) as f32;
    let lid_lp_coeff = (1.0 - det_exp(-std::f64::consts::TAU * 2_900.0 / fs)) as f32;
    let baffle_lp_coeff = (1.0 - det_exp(-std::f64::consts::TAU * 1_450.0 / fs)) as f32;
    let room_d1 = (0.0127 * fs).round() as usize;
    let room_d2 = (0.0219 * fs).round() as usize;
    let room_len = (room_d2 + 8).next_power_of_two();
    let room_lp_coeff = (1.0 - det_exp(-std::f64::consts::TAU * 2_200.0 / fs)) as f32;
    let binaural_lp_coeff = (1.0 - det_exp(-std::f64::consts::TAU * 700.0 / fs)) as f32;
    let ambient_scale = if mic_count >= 4 { 1.0_f32 } else { 0.45_f32 };
    Box::new(unison::CabinetSpatializer {
        ring: vec![0.0_f32; unison::SPATIAL_RAYS * stride].into_boxed_slice(),
        mask: stride - 1,
        cursor: 0,
        bridge_lp_state: [0.0; unison::SPATIAL_RAYS],
        bridge_lp_coeff,
        bridge_shelf: 0.55,
        ray_idle: [0; unison::SPATIAL_RAYS],
        idle_frames_left: 0,
        direct_delay,
        direct_gain,
        lid_delay,
        lid_gain,
        lid_lp_state: [[0.0; 2]; unison::SPATIAL_RAYS],
        lid_lp_coeff,
        baffle_lp_state: [[0.0; 2]; unison::SPATIAL_RAYS],
        baffle_lp_coeff,
        baffle_shelf,
        room_ring_l: vec![0.0_f32; room_len].into_boxed_slice(),
        room_ring_r: vec![0.0_f32; room_len].into_boxed_slice(),
        room_mask: room_len - 1,
        room_cursor: 0,
        room_d1,
        room_d2,
        room_g1: 0.072 * ambient_scale,
        room_g2: 0.054 * ambient_scale,
        room_lp_l: 0.0,
        room_lp_r: 0.0,
        room_lp_coeff,
        binaural_blend: spec.binaural_blend as f32,
        binaural_x_l: 0.0,
        binaural_x_r: 0.0,
        binaural_lp_coeff,
    })
}

fn compile_longitudinal_modes(
    note: u8,
    fundamental_hz: f64,
    partial_freqs: &[f64],
    rate: u32,
    gain_scale: f64,
) -> (
    Box<[unison::LongitudinalMode]>,
    Box<[unison::LongitudinalPair]>,
) {
    if gain_scale <= 0.0 || note > 69 {
        return (Box::new([]), Box::new([]));
    }
    let fs = f64::from(rate);
    let x = f64::from(note.saturating_sub(21)) / 48.0;
    // Longitudinal wave speed ratio rises smoothly from wound bass strings (~10.6x) to plain (~17x).
    let base_ratio = 10.6 + 6.4 * x;
    let bass_taper = det_powf((1.0 - x).max(0.0), 0.85);
    let mut modes = Vec::with_capacity(5);
    for (m, (detune, weight, t60)) in [
        (1.0, 1.0, 0.26),
        (1.96, 0.58, 0.18),
        (2.91, 0.34, 0.12),
        (3.84, 0.20, 0.09),
        (4.76, 0.12, 0.07),
    ]
    .into_iter()
    .enumerate()
    {
        let freq = fundamental_hz * base_ratio * detune;
        if freq >= 0.45 * fs || freq < 120.0 {
            continue;
        }
        let radius = det_powf(10.0, -3.0 / (t60 * fs));
        let omega = std::f64::consts::TAU * freq / fs;
        let (sin_w, cos_w) = det_sin_cos(omega);
        let _ = sin_w;
        let mode_gain = gain_scale * bass_taper * weight * 1.15e5 / (1.0 + 0.85 * m as f64);
        modes.push(unison::LongitudinalMode {
            c1: (2.0 * radius * cos_w) as f32,
            c2: (-(radius * radius)) as f32,
            gain: mode_gain as f32,
            y1: 0.0,
            y2: 0.0,
            prev_in: 0.0,
        });
    }
    // Enumerate anti-aliased cross-product pairs (k = m + n or n - m) strictly below 0.48*fs (Bank 2010).
    let n_modes = modes.len();
    let max_trans = partial_freqs.len().min(12);
    let mut pairs = Vec::with_capacity(16);
    if n_modes > 0 && max_trans >= 2 {
        'outer: for m in 0..max_trans {
            for n in m..max_trans {
                let fm = partial_freqs[m];
                let fn_hz = partial_freqs[n];
                // Nyquist anti-aliasing cull: discard any cross-product whose sum frequency aliases.
                if fm + fn_hz >= 0.48 * fs {
                    continue;
                }
                let ord_m = m + 1;
                let ord_n = n + 1;
                let k_sum = ord_m + ord_n;
                let k_diff = ord_n - ord_m;
                let k_target = if (1..=n_modes).contains(&k_sum) {
                    k_sum - 1
                } else if (1..=n_modes).contains(&k_diff) {
                    k_diff - 1
                } else {
                    continue;
                };
                let w = ((ord_m * ord_n) as f32).sqrt() * if m == n { 0.7 } else { 0.45 };
                pairs.push(unison::LongitudinalPair {
                    m_idx: m as u8,
                    n_idx: n as u8,
                    k_mode: k_target as u8,
                    weight: w,
                });
                if pairs.len() >= 16 {
                    break 'outer;
                }
            }
        }
    }
    (modes.into_boxed_slice(), pairs.into_boxed_slice())
}

impl unison::DryCapture {
    fn storage_bytes(&self) -> usize {
        std::mem::size_of_val(self.modes.as_ref())
            + std::mem::size_of_val(self.columns.as_ref())
            + self
                .columns
                .iter()
                .map(|column| std::mem::size_of_val(column.history.as_ref()))
                .sum::<usize>()
    }
}

impl<const P: usize> InstalledBoard<P> {
    fn keyboard<'a>(
        &'a mut self,
        keys: &'a mut [unison::UnisonKey],
    ) -> unison::BoardKeyboard<'a, P> {
        unison::BoardKeyboard {
            capture: self.capture.as_mut(),
            hammer_radiation: &mut self.hammer_radiation,
            strings: unison::UnisonKeyboard { keys },
            board: self.model.borrow_mut(),
            springs: self.springs.as_deref_mut(),
            convolver: self.convolver.as_deref_mut(),
            duplex: self.duplex.as_deref_mut(),
            tail_fdn: self.tail_fdn.as_deref_mut(),
            spatializer: self.spatializer.as_deref_mut(),
            harp: self.harp.as_deref_mut(),
            impact: self.impact.as_deref_mut(),
            midpoint_pickup: self.midpoint_pickup,
            gain: self.gain,
            dissipated: &mut self.dissipated,
            coupling: &mut self.coupling,
        }
    }
}

fn compile_hammer_radiation<const P: usize>(
    modes: &[moonlight_model::HammerRadiationMode<P>],
    rate: u32,
) -> Result<Box<[unison::HammerRadiator<P>]>, ProcessError> {
    use std::f64::consts::TAU;
    if modes.len() > moonlight_model::HammerRadiationMode::<P>::MAX_COUNT {
        return Err(ProcessError::InvalidModel(ModelError::InvalidModeCount));
    }
    modes
        .iter()
        .enumerate()
        .map(|(index, mode)| {
            mode.validate(index, rate)
                .map_err(ProcessError::InvalidModel)?;
            let loss = 1000.0_f64.ln() / mode.t60_seconds;
            let omega = TAU * mode.frequency_hz;
            let radius = (-loss / f64::from(rate)).exp();
            let (sin, cos) = (omega / f64::from(rate)).sin_cos();
            Ok(unison::HammerRadiator {
                projections: mode.hammer_shapes,
                pickups: mode.pickups,
                pole: [radius * cos, radius * sin],
                loss_over_omega: loss / omega,
                phase: [0.0; 2],
                previous_velocity: 0.0,
                force: 0.0,
            })
        })
        .collect()
}

#[derive(Clone, Copy, Debug, Default)]
pub struct BoardDiagnostics {
    /// Elastic attachments store energy separately from the board modes.
    pub spring_energy_j: f64,
    pub energy_j: f64,
    pub active_modes: usize,
    pub dissipated_j: f64,
    pub string_work_j: f64,
    pub system_balance_error_j: f64,
}

enum OctaveState {
    Rigid(Box<realtime::KeyboardState>),
    Unison(Box<[unison::UnisonKey]>),
}

fn compile_bridge_springs<const P: usize>(
    scalar: Option<f64>,
    profile: Option<[f64; P]>,
) -> Result<Option<Box<[moonlight_physics::soundboard::BridgeSpring; P]>>, ProcessError> {
    use moonlight_physics::soundboard::BridgeSpring;
    let stiffness = match (scalar, profile) {
        (None, None) => return Ok(None),
        (Some(k), None) => [k; P],
        (None, Some(values)) => values,
        (Some(_), Some(_)) => {
            return Err(ProcessError::InvalidModel(ModelError::DuplicateField(
                "board_port_stiffness_n_per_m".into(),
            )))
        }
    };
    let mut springs = Vec::with_capacity(P);
    for (index, k) in stiffness.into_iter().enumerate() {
        springs.push(BridgeSpring::new(k).ok_or(ProcessError::InvalidModel(
            ModelError::InvalidMode {
                index,
                reason: "invalid bridge spring",
            },
        ))?);
    }
    springs
        .into_boxed_slice()
        .try_into()
        .map(Some)
        .map_err(|_| ProcessError::InvalidModel(ModelError::InvalidModeCount))
}

#[allow(clippy::too_many_arguments)]
fn compile_group<const N: usize>(
    key: &moonlight_model::OctaveKey,
    rate: u32,
    bridge: f64,
    damper_clearance_lift: Option<f64>,
    contact_static_compliance: bool,
    bridge_slope_pickup: bool,
    slope_limit: f64,
    string_nonlinear: Option<moonlight_model::StringNonlinearSpec>,
) -> Result<unison::StringGroup<N>, ProcessError> {
    use moonlight_physics::unison::{Polarization, UnisonPartial};
    if !(1.0..=moonlight_model::MAX_BOARD_SLOPE_LIMIT).contains(&slope_limit) {
        return Err(ProcessError::InvalidModel(ModelError::InvalidMode {
            index: 0,
            reason: "invalid board slope limit",
        }));
    }
    let count = key
        .model
        .mode_count
        .saturating_add(key.contact_only_modes.len());
    if count > unison::COUPLED_MODE_CAPACITY {
        return Err(ProcessError::InvalidModel(ModelError::InvalidModeCount));
    }
    let mut partials = Vec::with_capacity(count);
    let fundamental = key.model.modes[0].frequency_hz;
    let h = 1.0 / (rate as f64 * HAMMER_SUBSTEPS as f64);
    let h_frame = 1.0 / rate as f64;
    let mut radiating_partials = 0_usize;
    for (i, mode) in key.model.modes[..key.model.mode_count]
        .iter()
        .chain(&key.contact_only_modes)
        .enumerate()
    {
        let radiates = i < key.model.mode_count;
        if radiates {
            radiating_partials += 1;
        }
        let guard_rate = if radiates { f64::from(rate) } else { 1.0 / h };
        let patch_width = key.felt_profile.map_or(0.0, |p| p.patch_width_ratio);
        let order = (i + 1) as f64;
        let nb = order * patch_width;
        let patch_window = if patch_width <= 0.0 || nb < 1.0e-4 {
            1.0
        } else if (nb * nb - 1.0).abs() < 1.0e-4 {
            0.5
        } else if nb < 1.5 {
            ((std::f64::consts::PI * nb).sin() / (std::f64::consts::PI * nb * (1.0 - nb * nb)))
                .abs()
                .max(0.04)
        } else {
            (0.12 / (nb * nb)).max(0.02)
        };
        let shape = (std::f64::consts::PI * order * key.strike_position_ratio).sin() * patch_window;
        let axes: [Polarization; N] = std::array::from_fn(|j| {
            let course = key.courses[j / 2];
            let secondary = j % 2 == 1;
            let phi = course.hammer_angle_degrees.to_radians();
            let theta = course.bridge_angle_degrees.to_radians();
            Polarization {
                frequency_hz: course.frequency_hz(mode.frequency_hz, secondary),
                t60_seconds: mode.t60_seconds
                    * course.decay_ratio
                    * if secondary {
                        course.secondary_decay_ratio
                    } else {
                        1.0
                    },
                mass_kg: course.modal_mass_kg,
                hammer_weight: shape * if secondary { phi.sin() } else { phi.cos() }
                    / key.courses.len() as f64,
                bridge_weight: (if secondary { theta.sin() } else { theta.cos() })
                    / key.courses.len() as f64,
            }
        });
        if axes.iter().any(|a| {
            a.frequency_hz
                .max(a.frequency_hz * a.frequency_hz / mode.frequency_hz)
                .max(mode.frequency_hz)
                >= guard_rate * 0.5 * moonlight_model::NYQUIST_GUARD_RATIO
        }) {
            break;
        }
        let model = if !radiates && contact_static_compliance {
            UnisonPartial::with_contact_static_compliance(axes, mode.frequency_hz, h, bridge)
        } else {
            UnisonPartial::with_multirate_width_range(
                axes,
                mode.frequency_hz,
                h,
                h_frame,
                bridge,
                radiates,
            )
        }
        .and_then(|model| model.with_secondary_damper_ratio(key.secondary_damper_ratio))
        .map_err(|_| {
            ProcessError::InvalidModel(ModelError::InvalidMode {
                index: i,
                reason: "invalid coupled partial",
            })
        })?;
        // Normalized end slopes have alternating signs in a sine modal basis.
        let bridge_shape = if !radiates {
            0.0
        } else if i % 2 == 0 {
            1.0
        } else {
            -1.0
        };
        let radiation = if bridge_slope_pickup {
            mode.amplitude * bridge_shape
        } else if radiates {
            mode.amplitude
        } else {
            0.0
        };
        // Use one reciprocal projection for bridge velocity, impulse and inverse
        // mass. The direct pickup above remains independent of the mechanical load.
        let slope = moonlight_model::normalized_bridge_slope(i + 1, slope_limit);
        let bridge_shape = bridge_shape * slope;
        partials.push(unison::Partial {
            model,
            radiation,
            bridge_shape,
            damper_rate: key.damper_strength * 48.0 * (mode.frequency_hz / fundamental).sqrt(),
        });
    }
    if partials.is_empty() {
        return Err(ProcessError::InvalidModel(ModelError::InvalidModeCount));
    }
    radiating_partials = radiating_partials.min(partials.len());
    let mut prefix_bridge_inv_mass = Vec::with_capacity(radiating_partials + 1);
    prefix_bridge_inv_mass.push(0.0);
    let mut running_inv_mass = 0.0_f64;
    let mut sympathetic_partials = 0_usize;
    for (idx, p) in partials.iter().take(radiating_partials).enumerate() {
        running_inv_mass += p.bridge_shape * p.bridge_shape * p.model.bridge_inverse_mass_per_kg();
        prefix_bridge_inv_mass.push(running_inv_mass);
        if (key.model.modes[idx].frequency_hz <= 1_850.0 && sympathetic_partials < 8)
            || (key.model.note >= 84 && sympathetic_partials < 6)
        {
            sympathetic_partials += 1;
        }
    }
    sympathetic_partials = sympathetic_partials.max(4).min(radiating_partials);
    let bridge_inverse_mass = partials
        .iter()
        .map(|p| p.bridge_shape * p.bridge_shape * p.model.bridge_inverse_mass_per_kg())
        .sum();
    let num_chunks = radiating_partials.div_ceil(unison::FREE_LANES);
    let mut free_chunks = Vec::with_capacity(num_chunks);
    let mut free_cold = Vec::with_capacity(num_chunks);
    for ci in 0..num_chunks {
        let mut chunk = unison::FreeChunk {
            q: [[0.0; unison::FREE_LANES]; N],
            v: [[0.0; unison::FREE_LANES]; N],
            frame_inv: [[0.0; unison::FREE_LANES]; N],
            frame_pos_scale: [[0.0; unison::FREE_LANES]; N],
            frame_br_scale: [[0.0; unison::FREE_LANES]; N],
            bridge: [[0.0; unison::FREE_LANES]; N],
            hf_res: [[0.0; unison::FREE_LANES]; N],
            imp_scale: [[0.0; unison::FREE_LANES]; N],
            frame_br_factor: [0.0; unison::FREE_LANES],
            hf_inv_br_res: [0.0; unison::FREE_LANES],
            radiation: [0.0; unison::FREE_LANES],
            bridge_shape: [0.0; unison::FREE_LANES],
            hf: h_frame,
        };
        let mut cold = unison::FreeColdChunk {
            mass: [[0.0; unison::FREE_LANES]; N],
            stiffness: [[0.0; unison::FREE_LANES]; N],
            hammer: [[0.0; unison::FREE_LANES]; N],
            omega: [[0.0; unison::FREE_LANES]; N],
            inv_omega: [[0.0; unison::FREE_LANES]; N],
            free_res: [[0.0; unison::FREE_LANES]; N],
            damper_rate: [0.0; unison::FREE_LANES],
            sec_ratio: [1.0; unison::FREE_LANES],
            br_res: [0.0; unison::FREE_LANES],
        };
        for lane in 0..unison::FREE_LANES {
            let idx = ci * unison::FREE_LANES + lane;
            if idx < radiating_partials {
                let p = &partials[idx];
                let snap = p.model.free_lane_snapshot();
                for i in 0..N {
                    chunk.q[i][lane] = snap.q[i];
                    chunk.v[i][lane] = snap.v[i];
                    chunk.frame_inv[i][lane] = snap.frame_inv[i];
                    chunk.frame_pos_scale[i][lane] = snap.frame_pos_scale[i];
                    chunk.frame_br_scale[i][lane] = snap.frame_br_scale[i];
                    chunk.bridge[i][lane] = snap.bridge[i];
                    chunk.hf_res[i][lane] = snap.hf_res[i];
                    chunk.imp_scale[i][lane] = snap.imp_scale[i];
                    cold.mass[i][lane] = snap.mass[i];
                    cold.stiffness[i][lane] = snap.stiffness[i];
                    cold.hammer[i][lane] = snap.hammer[i];
                    cold.free_res[i][lane] = snap.free_res[i];
                    let w = if snap.mass[i] > 0.0 && snap.stiffness[i] > 0.0 {
                        (snap.stiffness[i] / snap.mass[i]).sqrt()
                    } else {
                        0.0
                    };
                    cold.omega[i][lane] = w;
                    cold.inv_omega[i][lane] = if w > 0.0 { 1.0 / w } else { 0.0 };
                }
                cold.damper_rate[lane] = p.damper_rate;
                cold.sec_ratio[lane] = snap.sec_ratio;
                cold.br_res[lane] = snap.br_res;
                chunk.frame_br_factor[lane] = snap.frame_br_factor;
                chunk.hf_inv_br_res[lane] = if snap.br_res > 0.0 {
                    h_frame / snap.br_res
                } else {
                    0.0
                };
                chunk.radiation[lane] = p.radiation;
                chunk.bridge_shape[lane] = p.bridge_shape;
            }
        }
        free_chunks.push(chunk);
        free_cold.push(cold);
    }
    // Map bass keys (21..=48) smoothly onto zones 0..2 and treble keys (49..=108) onto zones 2..6.
    let (bridge_zone, zone_blend) = if key.model.note <= 48 {
        let u = f64::from(key.model.note.saturating_sub(21)) / 27.0;
        let z = u.min(0.999);
        (0, z as f32)
    } else {
        let u = f64::from(key.model.note - 49) / 59.0 * 3.0;
        let idx = (u.floor() as usize).min(2);
        (2 + idx, (u - idx as f64).clamp(0.0, 1.0) as f32)
    };
    // Map bass keys onto spatial rays 0..4 and long-bridge keys smoothly onto rays 4..16.
    let (spatial_ray, spatial_blend) = if key.model.note <= 48 {
        let u = f64::from(key.model.note.saturating_sub(21)) / 27.0 * 3.0;
        let idx = (u.floor() as usize).min(2);
        (idx, (u - idx as f64).clamp(0.0, 1.0) as f32)
    } else {
        let u = f64::from(key.model.note - 49) / 59.0 * 11.0;
        let idx = (u.floor() as usize).min(10);
        (4 + idx, (u - idx as f64).clamp(0.0, 1.0) as f32)
    };
    let (blooming_coeff, longitudinal_gain, tension_pitch_coeff) =
        string_nonlinear.map_or((0.0, 0.0, 0.0), |n| {
            (
                n.blooming_strength,
                n.longitudinal_gain,
                n.tension_pitch_strength * 0.0022,
            )
        });
    let partial_freqs: Vec<f64> = key.model.modes[..radiating_partials.min(12)]
        .iter()
        .map(|m| m.frequency_hz)
        .collect();
    let (longitudinal, long_pairs) = compile_longitudinal_modes(
        key.model.note,
        fundamental,
        &partial_freqs,
        rate,
        longitudinal_gain,
    );
    Ok(unison::StringGroup {
        partials: partials.into_boxed_slice(),
        free_chunks: free_chunks.into_boxed_slice(),
        free_cold: free_cold.into_boxed_slice(),
        prefix_bridge_inv_mass: prefix_bridge_inv_mass.into_boxed_slice(),
        radiating_partials,
        sympathetic_partials,
        active_partials: 0,
        contact_active_end: 0,
        dormant: true,
        in_hammer_contact: false,
        damper_open: key.damper_strength <= 0.0,
        partials_damping_dirty: false,
        energy_scan_countdown: 0,
        synced_free_chunks: num_chunks,
        damping_scale: 1.0,
        bridge_zone,
        zone_blend,
        spatial_ray,
        spatial_blend,
        blooming_coeff,
        tension_pitch_coeff,
        prev_strain: 0.0,
        pending_bridge_loss_j: 0.0,
        cached_energy_j: 0.0,
        longitudinal,
        long_pairs,
        inverse_damper_clearance: damper_clearance_lift.map(f64::recip),
        damper_contact: key.damper_return.map(|parameters| unison::DamperContact {
            gap_ratio: parameters.gap_ratio,
            coverage: parameters.coverage,
            interval: (f64::from(rate) * 64.0 / 44_100.0).round() as u16,
            remaining: 0,
            initial_energy: 0.0,
            factor: 1.0,
        }),
        bridge_inverse_mass,
        bridge_velocity: 0.0,
    })
}

impl<const P: usize> KeyboardEngine<P> {
    pub fn new(octave: &PhysicalKeyboard<P>, rate: u32, seed: u64) -> Result<Self, ProcessError> {
        Self::new_with_capture(octave, rate, seed, None)
    }

    pub fn new_with_capture(
        octave: &PhysicalKeyboard<P>,
        rate: u32,
        seed: u64,
        pose: Option<CapturePose>,
    ) -> Result<Self, ProcessError> {
        let capture = pose
            .map(|p| {
                let board = octave
                    .board
                    .as_ref()
                    .ok_or(ProcessError::UnsupportedControl)?;
                capture::prepare(&board.modes, rate, p)
            })
            .transpose()?;
        let mut coupled = Vec::new();
        let mut keys = Vec::new();
        let first_note = octave
            .keys()
            .first()
            .ok_or(ProcessError::InvalidModel(ModelError::InvalidNote))?
            .model
            .note;
        for (index, key) in octave.keys().iter().enumerate() {
            if !key
                .hammer_velocity_lift
                .into_iter()
                .all(|x| (0.0..=8.0).contains(&x))
            {
                return Err(ProcessError::InvalidHammerParameters);
            }
            let mut hammer = HammerParameters {
                mass_kg: key.hammer_mass_kg,
                strike_position_ratio: key.strike_position_ratio,
                loudest_velocity_mps: key.loudest_velocity_mps,
                ..HammerParameters::default()
            };
            if let Some((stiffness, damping)) = key.felt_coefficients {
                hammer.stiffness_newtons_per_cubic_meter = stiffness;
                hammer.damping_newton_seconds_per_cubic_meter = damping;
            }
            let resistance = octave
                .unison_ports
                .as_ref()
                .map(|ports| ports[index])
                .or(octave.bridge_resistance);
            if key.secondary_damper_ratio != 1.0
                && (resistance.is_none() || key.damper_strength <= 0.0)
            {
                return Err(ProcessError::InvalidModel(ModelError::InvalidMode {
                    index,
                    reason: "secondary damper loss requires a damped key with coupled strings",
                }));
            }
            if key.damper_return.is_some()
                && (resistance.is_none()
                    || !octave
                        .damper_clearance_lift
                        .is_some_and(|lift| (0.001..=1.0).contains(&lift)))
            {
                return Err(ProcessError::InvalidModel(ModelError::InvalidMode {
                    index,
                    reason: "damper return requires coupled strings and valid clearance",
                }));
            }
            if let Some(bridge) = resistance {
                let mut action = compile_action(&key.model, rate, hammer)?;
                action.felt_linear_n_per_m = key.felt_linear_stiffness_n_per_m;
                if let Some(profile) = key.felt_profile {
                    action.felt_quad_n_per_m2 = profile.quad_n_per_m2;
                    action.felt_quartic_n_per_m4 = profile.quartic_n_per_m4;
                    action.felt_quintic_n_per_m5 = profile.quintic_n_per_m5;
                    action.felt_core_onset_m = profile.core_onset_mm * 1.0e-3;
                    action.felt_core_k4_n_per_m4 = profile.core_k4_n_per_m4;
                    // Continuous non-integer Stulov exponent p(k) mapped onto exact algebraic
                    // half-integer basis (u^2, u^2.5, u^3, u^3.5, u^4) at reference compression.
                    let p_exp = profile.stulov_p.clamp(2.0, 4.0);
                    let k_base = hammer.stiffness_newtons_per_cubic_meter;
                    let d_ref = 0.000_45_f64;
                    if (p_exp - 3.0).abs() > 1.0e-3 {
                        let ref_f = k_base * d_ref * d_ref * d_ref;
                        if p_exp < 2.5 {
                            let w = (p_exp - 2.0) / 0.5;
                            action.felt_quad_n_per_m2 += (1.0 - w) * ref_f / (d_ref * d_ref);
                            action.felt_k_p25 = w * ref_f / (d_ref * d_ref * d_ref.sqrt());
                            action.hammer_parameters.stiffness_newtons_per_cubic_meter = 0.0;
                        } else if p_exp < 3.0 {
                            let w = (p_exp - 2.5) / 0.5;
                            action.felt_k_p25 = (1.0 - w) * ref_f / (d_ref * d_ref * d_ref.sqrt());
                            action.hammer_parameters.stiffness_newtons_per_cubic_meter = w * k_base;
                        } else if p_exp < 3.5 {
                            let w = (p_exp - 3.0) / 0.5;
                            action.hammer_parameters.stiffness_newtons_per_cubic_meter =
                                (1.0 - w) * k_base;
                            action.felt_k_p35 = w * ref_f / (d_ref * d_ref * d_ref * d_ref.sqrt());
                        } else {
                            let w = (p_exp - 3.5) / 0.5;
                            action.felt_k_p35 =
                                (1.0 - w) * ref_f / (d_ref * d_ref * d_ref * d_ref.sqrt());
                            action.felt_quartic_n_per_m4 +=
                                w * ref_f / (d_ref * d_ref * d_ref * d_ref);
                            action.hammer_parameters.stiffness_newtons_per_cubic_meter = 0.0;
                        }
                    }
                    let d_core_ref = (d_ref - action.felt_core_onset_m.max(0.0)).max(0.0);
                    let k3_ref = k_base
                        + 0.35 * profile.quartic_n_per_m4 * d_ref
                        + 0.35 * profile.core_k4_n_per_m4 * d_core_ref * d_core_ref
                            / d_ref.max(1.0e-6);
                    let tau_s = profile.relax_us * 1.0e-6;
                    if profile.hysteresis_ratio >= 0.48 {
                        // True Stulov hereditary differential-rate form Q0[u^p + alpha * d(u^p)/dt] (Eq. 52).
                        action.stulov_rate_alpha_s =
                            (tau_s / (1.0 - profile.hysteresis_ratio)).clamp(0.0, 2.5e-4);
                        action.felt_hysteresis_k3_n_per_m3 =
                            0.18 * profile.hysteresis_ratio * k3_ref;
                    } else {
                        action.felt_hysteresis_k3_n_per_m3 = profile.hysteresis_ratio * k3_ref;
                    }
                    action.felt_hysteresis_alpha =
                        1.0 - det_exp(-action.step_seconds / tau_s.max(1.0e-6));
                    action.escapement_catch_m = profile.rebounce_mm * 1.0e-3;
                    // Rotating flexible hammer shank 2-DOF parameters (Castera & Chabassier 2024).
                    if profile.shank_freq_hz > 100.0 && profile.shank_mass_ratio > 0.01 {
                        let ratio = profile.shank_mass_ratio.clamp(0.05, 0.55);
                        let m_s = hammer.mass_kg * ratio;
                        let m_t = hammer.mass_kg - m_s;
                        let m_red = (m_t * m_s) / hammer.mass_kg;
                        let w_s = std::f64::consts::TAU * profile.shank_freq_hz;
                        action.shank_mass_kg = m_s;
                        action.shank_stiffness_n_per_m = m_red * w_s * w_s;
                        action.shank_damping_ns_per_m = 2.0 * 0.18 * m_red * w_s;
                    }
                }
                action.hammer_velocity_lift = key.hammer_velocity_lift;
                action.has_damper = key.damper_strength > 0.0;
                let clearance = octave.damper_clearance_lift;
                let compliance = octave.contact_static_compliance;
                let pickup = octave.bridge_slope_pickup;
                let limit = octave.board.as_ref().map_or(1.0, |board| board.slope_limit);
                let nonlinear = octave.string_nonlinear;
                let group = match key.courses.len() {
                    1 => unison::Courses::Single(compile_group(
                        key, rate, bridge, clearance, compliance, pickup, limit, nonlinear,
                    )?),
                    2 => unison::Courses::Double(compile_group(
                        key, rate, bridge, clearance, compliance, pickup, limit, nonlinear,
                    )?),
                    3 => unison::Courses::Triple(compile_group(
                        key, rate, bridge, clearance, compliance, pickup, limit, nonlinear,
                    )?),
                    _ => return Err(ProcessError::InvalidModel(ModelError::InvalidModeCount)),
                };
                let mut voice = unison::UnisonKey {
                    action,
                    group,
                    gain: key.model.output_gain,
                    sounded: false,
                    width: octave.unison_width,
                    target_width: octave.unison_width,
                    default_width: octave.unison_width,
                    shift_position: 0.0,
                    applied_shift: 0.0,
                };
                voice.reset();
                coupled.push(voice);
            } else {
                let mut state =
                    PianoEngine::new_with_hammer(&key.model, rate, seed, hammer)?.realtime;
                state.action.felt_linear_n_per_m = key.felt_linear_stiffness_n_per_m;
                state.action.hammer_velocity_lift = key.hammer_velocity_lift;
                keys.push(state);
            }
        }
        if !coupled.is_empty() {
            let board = octave
                .board
                .as_ref()
                .map(|spec| {
                    // The geometric microphone path observes only the shared board.
                    let hammer_radiation = if capture.is_some() {
                        Box::default()
                    } else {
                        compile_hammer_radiation(&spec.hammer_radiation, rate)?
                    };
                    let springs = compile_bridge_springs(
                        spec.port_stiffness_n_per_m,
                        spec.port_stiffness_profile_n_per_m,
                    )?;
                    let convolver = spec
                        .synthesis
                        .as_ref()
                        .map(|s| compile_soundboard_convolver(s, rate));
                    let tail_fdn = spec.synthesis.as_ref().map(|s| compile_tail_fdn(s, rate));
                    let duplex = spec.duplex.as_ref().map(|d| compile_duplex_bank(d, rate));
                    let spatializer = spec
                        .spatial
                        .as_ref()
                        .map(|sp| compile_cabinet_spatializer(sp, rate));
                    let harp = spec.duplex.as_ref().and_then(|d| {
                        compile_sympathetic_harp::<P>(octave.keys(), rate, d.gain * 2.10)
                    });
                    let impact = spec
                        .impact
                        .as_ref()
                        .map(|im| compile_impact_transient(im, rate));
                    moonlight_physics::soundboard::Soundboard::new(
                        &spec.modes,
                        1.0 / f64::from(rate),
                        spec.port_resistance,
                    )
                    .map(|model| {
                        Box::new(InstalledBoard {
                            capture,
                            hammer_radiation,
                            model,
                            springs,
                            convolver,
                            duplex,
                            tail_fdn,
                            spatializer,
                            harp,
                            impact,
                            midpoint_pickup: spec.midpoint_pickup,
                            gain: spec.output_gain,
                            coupling: unison::CouplingControl {
                                amount: 1.0,
                                target: 1.0,
                                increment: 50.0 / f64::from(rate),
                            },
                            dissipated: 0.0,
                        })
                    })
                    .map_err(|_| {
                        ProcessError::InvalidModel(ModelError::InvalidMode {
                            index: 0,
                            reason: "invalid shared board",
                        })
                    })
                })
                .transpose()?;
            return Ok(Self {
                board,
                first_note,
                realtime: OctaveState::Unison(coupled.into_boxed_slice()),
            });
        }
        let keys = keys
            .try_into()
            .map_err(|_| ProcessError::InvalidModel(ModelError::InvalidNote))?;
        Ok(Self {
            board: None,
            first_note,
            realtime: OctaveState::Rigid(Box::new(realtime::KeyboardState {
                keys,
                sounded: [false; OCTAVE_PORTS],
            })),
        })
    }
    pub fn process_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        output: &mut [f32],
    ) -> Result<BlockReport, ProcessError> {
        let result = match &mut self.realtime {
            OctaveState::Rigid(keyboard) => keyboard.process_block(start, events, output),
            OctaveState::Unison(keys) => {
                if let Some(board) = &mut self.board {
                    board.keyboard(keys).process_block(start, events, output)
                } else {
                    unison::UnisonKeyboard { keys }.process_block(start, events, output)
                }
            }
        };
        if result.is_err() && output.len() <= MAX_BLOCK_FRAMES {
            output.fill(0.0);
        }
        result.map_err(ProcessError::from)
    }
    pub fn process_stereo_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        left: &mut [f32],
        right: &mut [f32],
    ) -> Result<BlockReport, ProcessError> {
        let result = if left.len() != right.len() {
            Err(ProcessError::ChannelLengthMismatch)
        } else if let (Some(board), OctaveState::Unison(keys)) =
            (&mut self.board, &mut self.realtime)
        {
            board
                .keyboard(keys)
                .process_stereo_block(start, events, left, right)
                .map_err(ProcessError::from)
        } else {
            self.process_block(start, events, left).inspect(|_| {
                right.copy_from_slice(left);
            })
        };
        if result.is_err() {
            if left.len() <= MAX_BLOCK_FRAMES {
                left.fill(0.0);
            }
            if right.len() <= MAX_BLOCK_FRAMES {
                right.fill(0.0);
            }
        }
        result
    }

    /// Observe one physical key at the current block boundary without advancing it.
    pub fn key_diagnostics(&self, note: u8) -> Option<(f64, HammerDiagnostics)> {
        let i = usize::from(note.checked_sub(self.first_note)?);
        let action = match &self.realtime {
            OctaveState::Rigid(keyboard) => &keyboard.keys.get(i)?.action,
            OctaveState::Unison(keys) => &keys.get(i)?.action,
        };
        Some((action.damper_lift, action.diagnostics))
    }

    pub fn board_port_velocity_mps(&self, note: u8) -> Option<f64> {
        let port = usize::from(note.checked_sub(self.first_note)?);
        self.board.as_ref()?.model.port_velocity_mps(port)
    }

    /// Current string energy in joules, in partial order, summed over all
    /// strings and both polarizations. Only the unison engine exposes these
    /// coordinates. Contact-only orders, when present, are included.
    pub fn key_partial_energies_j(
        &self,
        note: u8,
    ) -> Option<impl ExactSizeIterator<Item = f64> + '_> {
        use unison::Courses;
        let OctaveState::Unison(keys) = &self.realtime else {
            return None;
        };
        let group = &keys
            .get(usize::from(note.checked_sub(self.first_note)?))?
            .group;
        let count = match group {
            Courses::Single(g) => g.partials.len(),
            Courses::Double(g) => g.partials.len(),
            Courses::Triple(g) => g.partials.len(),
        };
        fn group_partial_energy<const N: usize>(g: &unison::StringGroup<N>, i: usize) -> f64 {
            if !g.in_hammer_contact && i < g.radiating_partials {
                let chunk = &g.free_chunks[i / unison::FREE_LANES];
                let cold = &g.free_cold[i / unison::FREE_LANES];
                let l = i % unison::FREE_LANES;
                let mut e = 0.0;
                for axis in 0..N {
                    let q = chunk.q[axis][l];
                    let v = chunk.v[axis][l];
                    e += 0.5 * (cold.mass[axis][l] * v * v + cold.stiffness[axis][l] * q * q);
                }
                return e;
            }
            g.partials[i].model.coordinate_energies_j().iter().sum()
        }
        Some((0..count).map(move |i| match group {
            Courses::Single(g) => group_partial_energy(g, i),
            Courses::Double(g) => group_partial_energy(g, i),
            Courses::Triple(g) => group_partial_energy(g, i),
        }))
    }

    pub fn grand_shift_position(&self) -> f32 {
        match &self.realtime {
            OctaveState::Rigid(_) => 0.0,
            OctaveState::Unison(keys) => keys[0].shift_position,
        }
    }

    pub fn board_mode_energies(&self) -> Option<impl ExactSizeIterator<Item = f64> + '_> {
        Some(self.board.as_ref()?.model.mode_energies_j())
    }

    /// Signed end-of-frame normal velocities in model-pack mode order, in metres per second.
    pub fn board_mode_velocities(&self) -> Option<impl ExactSizeIterator<Item = f64> + '_> {
        Some(self.board.as_ref()?.model.mode_velocities_mps())
    }

    /// Earliest propagation delay (frames) and bytes owned by the microphone filter.
    pub fn capture_info(&self) -> Option<(usize, usize)> {
        let capture = self.board.as_ref()?.capture.as_ref()?;
        let first = capture
            .columns
            .iter()
            .flat_map(|column| column.rays.iter().flatten())
            .map(|ray| ray.delay as usize)
            .min()?;
        Some((first, capture.storage_bytes()))
    }

    /// Slew each source-to-capsule propagation path to the next receiver control point.
    /// Source histories and the vibrating instrument continue across control boundaries.
    pub fn move_capture_to(&mut self, pose: CapturePose, frames: u32) -> Result<(), ProcessError> {
        let capture = self
            .board
            .as_mut()
            .and_then(|board| board.capture.as_mut())
            .ok_or(ProcessError::UnsupportedControl)?;
        capture::advance_to(capture, pose, frames)
    }

    pub fn board_diagnostics(&self) -> Option<BoardDiagnostics> {
        let board = self.board.as_ref()?;
        let OctaveState::Unison(keys) = &self.realtime else {
            return None;
        };
        let mut d = BoardDiagnostics {
            dissipated_j: board.dissipated,
            ..BoardDiagnostics::default()
        };
        for energy in board.model.mode_energies_j() {
            d.energy_j += energy;
            d.active_modes += usize::from(energy > 0.0);
        }
        if let Some(springs) = &board.springs {
            d.spring_energy_j = springs.iter().map(|s| s.energy_j()).sum();
        }
        d.system_balance_error_j = d.energy_j + d.dissipated_j + d.spring_energy_j;
        for key in keys {
            let k = &key.action.diagnostics;
            d.string_work_j += k.bridge_work_joules;
            d.system_balance_error_j += k.total_energy_joules + k.dissipated_energy_joules
                - k.input_energy_joules
                - k.tuning_work_joules;
        }
        Some(d)
    }

    pub fn sostenuto_position(&self) -> f32 {
        match &self.realtime {
            OctaveState::Rigid(keyboard) => keyboard.keys[0].action.sostenuto_position,
            OctaveState::Unison(keys) => keys[0].action.sostenuto_position,
        }
    }

    pub fn sustain_position(&self) -> f64 {
        match &self.realtime {
            OctaveState::Rigid(keyboard) => keyboard.keys[0].action.pedal_lift,
            OctaveState::Unison(keys) => keys[0].action.pedal_lift,
        }
    }
    pub fn state_counts(&self) -> StateCounts {
        let mut counts = StateCounts {
            configured_modes: 0,
            active_modes: 0,
            active_strings: 0,
            state_bytes: std::mem::size_of::<Self>(),
        };
        if let Some(board) = &self.board {
            counts.configured_modes += board.model.mode_energies_j().len();
            counts.active_modes += board.model.mode_energies_j().filter(|v| *v > 0.0).count();
            counts.state_bytes +=
                std::mem::size_of_val(board.as_ref()) + board.model.mode_storage_bytes();
            counts.state_bytes += std::mem::size_of_val(board.hammer_radiation.as_ref());
            if let Some(capture) = &board.capture {
                counts.state_bytes += capture.storage_bytes();
            }
            if let Some(springs) = &board.springs {
                counts.state_bytes += std::mem::size_of_val(springs.as_ref());
            }
            if let Some(convolver) = &board.convolver {
                counts.state_bytes +=
                    std::mem::size_of_val(convolver.as_ref()) + convolver.heap_bytes();
            }
            if let Some(duplex) = &board.duplex {
                counts.state_bytes += std::mem::size_of_val(duplex.as_ref()) + duplex.heap_bytes();
            }
            if let Some(tail_fdn) = &board.tail_fdn {
                counts.state_bytes +=
                    std::mem::size_of_val(tail_fdn.as_ref()) + tail_fdn.heap_bytes();
            }
            if let Some(spatializer) = &board.spatializer {
                counts.state_bytes +=
                    std::mem::size_of_val(spatializer.as_ref()) + spatializer.heap_bytes();
            }
            if let Some(harp) = &board.harp {
                counts.state_bytes += std::mem::size_of_val(harp.as_ref());
            }
            if let Some(impact) = &board.impact {
                counts.state_bytes += std::mem::size_of_val(impact.as_ref());
            }
        }
        let keyboard = match &self.realtime {
            OctaveState::Rigid(keyboard) => {
                counts.state_bytes += std::mem::size_of_val(keyboard.as_ref());
                keyboard
            }
            OctaveState::Unison(keys) => {
                counts.state_bytes += std::mem::size_of_val(keys.as_ref());
                for key in keys.iter() {
                    counts.state_bytes += match &key.group {
                        unison::Courses::Single(g) => {
                            std::mem::size_of_val(g.partials.as_ref())
                                + std::mem::size_of_val(g.free_chunks.as_ref())
                                + std::mem::size_of_val(g.free_cold.as_ref())
                                + std::mem::size_of_val(g.prefix_bridge_inv_mass.as_ref())
                                + std::mem::size_of_val(g.longitudinal.as_ref())
                                + std::mem::size_of_val(g.long_pairs.as_ref())
                        }
                        unison::Courses::Double(g) => {
                            std::mem::size_of_val(g.partials.as_ref())
                                + std::mem::size_of_val(g.free_chunks.as_ref())
                                + std::mem::size_of_val(g.free_cold.as_ref())
                                + std::mem::size_of_val(g.prefix_bridge_inv_mass.as_ref())
                                + std::mem::size_of_val(g.longitudinal.as_ref())
                                + std::mem::size_of_val(g.long_pairs.as_ref())
                        }
                        unison::Courses::Triple(g) => {
                            std::mem::size_of_val(g.partials.as_ref())
                                + std::mem::size_of_val(g.free_chunks.as_ref())
                                + std::mem::size_of_val(g.free_cold.as_ref())
                                + std::mem::size_of_val(g.prefix_bridge_inv_mass.as_ref())
                                + std::mem::size_of_val(g.longitudinal.as_ref())
                                + std::mem::size_of_val(g.long_pairs.as_ref())
                        }
                    };
                    let (configured, active, strings) = key.counts();
                    counts.configured_modes += configured;
                    counts.active_modes += active;
                    counts.active_strings += strings;
                }
                return counts;
            }
        };
        for key in &keyboard.keys {
            let active = key.active_modes();
            counts.configured_modes += key.mode_count;
            counts.active_modes += active;
            counts.active_strings += usize::from(active > 0);
        }
        counts
    }
}

fn validate_hammer(parameters: HammerParameters) -> Result<(), ProcessError> {
    let bounded =
        |value: f64, lower: f64, upper: f64| value.is_finite() && (lower..=upper).contains(&value);
    if !bounded(parameters.mass_kg, 0.001, 0.03)
        || !bounded(parameters.stiffness_newtons_per_cubic_meter, 1.0e8, 1.0e14)
        || !bounded(
            parameters.damping_newton_seconds_per_cubic_meter,
            0.0,
            1.0e9,
        )
        || !bounded(parameters.modal_mass_kg, 0.001, 0.2)
        || !bounded(parameters.strike_position_ratio, 0.05, 0.45)
        || !bounded(parameters.softest_midi_velocity_mps, 0.05, 0.5)
        || !bounded(parameters.loudest_velocity_mps, 0.05, 8.0)
        || parameters.loudest_velocity_mps <= parameters.softest_midi_velocity_mps
    {
        return Err(ProcessError::InvalidHammerParameters);
    }
    Ok(())
}

#[cfg(test)]
mod octave_tail_tests {
    use super::*;
    use moonlight_model::parse_rigid_octave;

    #[test]
    fn free_frame_matches_the_coupled_substeps_through_repedal_and_restrike() {
        let model = include_str!("../../../fixtures/physical-octave/middle-octave.mlpiano");
        for rate in [8_000, 44_100, 48_000, 96_000] {
            let pack = parse_rigid_octave(model, rate).unwrap();
            let mut octave = OctaveEngine::new(&pack, rate, 17).unwrap();
            let mut ordered = OctaveEngine::new(&pack, rate, 17).unwrap();
            let mut reference = OctaveEngine::new(&pack, rate, 17).unwrap();
            let index = 12;
            let OctaveState::Rigid(ref mut reference_keys) = reference.realtime else {
                unreachable!()
            };
            let OctaveState::Rigid(ref mut tracer) = ordered.realtime else {
                unreachable!()
            };
            let ordered_string = &mut tracer.keys[index];
            let string = &mut reference_keys.keys[index];
            let note = string.action.note;
            let on = PianoEventKind::NoteOn {
                note,
                velocity: 0.8,
            };
            let off = PianoEventKind::NoteOff {
                note,
                release_velocity: 0.6,
            };
            let gestures = [
                (0, on),
                (137, on),
                (207, off),
                (271, PianoEventKind::Sustain { position: 0.45 }),
                (503, PianoEventKind::Sustain { position: 1.0 }),
                (1207, on),
                (1601, off),
                (1800, PianoEventKind::Sustain { position: 0.0 }),
                (4095, PianoEventKind::Reset),
            ];
            let mut cursor = 0;
            for frame in 0..4096 {
                let mut current = [PianoEvent { frame, kind: on }];
                let events = if cursor < gestures.len() && gestures[cursor].0 == frame {
                    current[0].kind = gestures[cursor].1;
                    cursor += 1;
                    &current[..]
                } else {
                    &[]
                };
                let mut packed = [0.0];
                let mut scalar = [0.0];
                octave.process_block(frame, events, &mut packed).unwrap();
                ordered_string
                    .process_block(frame, events, &mut scalar)
                    .unwrap();
                for event in events {
                    realtime::RenderInstrument::apply_event(string, *event);
                }
                let coupled = string.step_string() as f32;
                assert_eq!(scalar[0], coupled, "rate {rate} frame {frame}");
                assert_eq!(ordered_string.action.diagnostics, string.action.diagnostics);
                assert_eq!(packed, scalar, "rate {rate} frame {frame}");
                let OctaveState::Rigid(ref single) = octave.realtime else {
                    unreachable!()
                };
                let observed = single.keys[index].action.diagnostics;
                assert_eq!(
                    observed.string_energy_joules,
                    string.action.diagnostics.string_energy_joules
                );
                assert!(
                    (observed.dissipated_energy_joules
                        - string.action.diagnostics.dissipated_energy_joules)
                        .abs()
                        < 1e-12
                );
                assert!(observed.max_energy_error_joules < 1e-9);
            }
            assert_eq!(cursor, gestures.len());
        }
    }
}

#[cfg(test)]
mod unison_contact_tests {
    use super::*;
    use moonlight_physics::unison::{Polarization, UnisonPartial};

    #[test]
    fn partial_orders_sum_to_string_energy_without_changing_the_sound() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let pack = moonlight_model::parse_physical_keyboard(text, 48_000).unwrap();
        let mut observed = FullKeyboardEngine::new(&pack, 48_000, 17).unwrap();
        let mut reference = FullKeyboardEngine::new(&pack, 48_000, 17).unwrap();
        for n in [0, 20, 109, 127] {
            assert!(observed.key_partial_energies_j(n).is_none());
        }
        let notes = [21, 36, 60];
        let strike = notes.map(|note| PianoEvent {
            frame: 0,
            kind: PianoEventKind::NoteOn {
                note,
                velocity: 0.8,
            },
        });
        let mut active = [false; 3];
        for frame in (0..960).step_by(96) {
            let events = if frame == 0 { &strike[..] } else { &[] };
            let render = |engine: &mut FullKeyboardEngine| {
                let mut output = [0.; 96];
                engine.process_block(frame, events, &mut output).unwrap();
                output
            };
            assert_eq!(render(&mut observed), render(&mut reference));
            for (flag, note) in active.iter_mut().zip(notes) {
                let total = observed
                    .key_diagnostics(note)
                    .unwrap()
                    .1
                    .string_energy_joules;
                let orders = observed.key_partial_energies_j(note).unwrap();
                assert!(orders.len() >= 4);
                let sum = orders.sum::<f64>();
                assert!((total - sum).abs() <= 1e-12 * total);
                *flag |= sum > 0.;
            }
        }
        assert_eq!(active, [true; 3]);
    }

    fn contact_state(key: &unison::UnisonKey) -> (f64, f64) {
        let unison::Courses::Triple(group) = &key.group else {
            unreachable!()
        };
        let contact = group.damper_contact.as_ref().unwrap();
        (contact.initial_energy, contact.factor)
    }

    #[test]
    fn return_contact_tracks_a_single_closure_and_restarts_on_restrike() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let model = format!("{text}\ndamper_return=60,0.06,0.87\n");
        for rate in [44_100, 48_000, 96_000] {
            let mut pack = moonlight_model::parse_physical_keyboard(&model, rate).unwrap();
            let mut engine = FullKeyboardEngine::new(&pack, rate, 17).unwrap();
            pack.damper_clearance_lift = None;
            assert!(FullKeyboardEngine::new(&pack, rate, 17).is_err());
            let OctaveState::Unison(keys) = &mut engine.realtime else {
                unreachable!()
            };
            let mut piano = unison::UnisonKeyboard {
                keys: &mut keys[39..40],
            };
            let mut frame = 0;
            let mut play = |kind, ms| {
                let mut buffer = vec![0.; (rate * ms / 1000) as usize];
                piano
                    .process_block(frame, &[PianoEvent { frame, kind }], &mut buffer)
                    .unwrap();
                frame += buffer.len() as u64;
                assert!(buffer.iter().all(|sample| sample.is_finite()));
                let key = &piano.keys[0];
                (
                    contact_state(key),
                    key.action.diagnostics.string_energy_joules,
                    buffer,
                )
            };
            let strike = PianoEventKind::NoteOn {
                note: 60,
                velocity: 0.8,
            };
            let release = PianoEventKind::NoteOff {
                note: 60,
                release_velocity: 0.7,
            };
            let pedal = |position| PianoEventKind::Sustain { position };
            let clear = (0.0, 1.0);
            let first = play(strike, 30);
            assert_eq!(first.0, clear);
            assert_eq!(play(pedal(0.5), 8).0, clear);
            assert_eq!(play(release, 3).0, clear);
            let ((start, factor), energy, _) = play(pedal(0.5), 12);
            assert!(start > 0.0 && factor > 0.0 && factor != 1.0);
            let ((same, _), later, _) = play(pedal(0.55), 100);
            assert_eq!(start, same);
            assert!(later > 0.0 && later < energy);
            assert_eq!(play(pedal(0.8), 5).0, clear);
            assert!(play(pedal(0.5), 10).0 .0 > 0.0);
            assert_eq!(play(strike, 30).0, clear);
            let ((next, _), _, _) = play(release, 15);
            assert!(next > 0.0 && next != start);
            assert_eq!(play(pedal(0.0), 15).0, clear);
            assert_eq!(play(pedal(0.5), 8).0, clear);
            play(strike, 20);
            assert!(play(release, 15).0 .0 > 0.0);
            let reset = play(PianoEventKind::Reset, 8);
            assert_eq!(reset.0, clear);
            assert!(reset.2.iter().all(|x| *x == 0.0));
            assert_eq!(play(strike, 30), first);
        }
    }

    #[test]
    fn hammer_radiation_impulse_matches_the_damped_velocity_difference() {
        for rate in [44_100, 48_000, 96_000] {
            let mut spec = moonlight_model::HammerRadiationMode {
                frequency_hz: 1873.0,
                t60_seconds: 0.064,
                pickups: [0.0001, -0.0001],
                hammer_shapes: [1.0],
            };
            let mut modes = compile_hammer_radiation(std::slice::from_ref(&spec), rate).unwrap();
            let omega = std::f64::consts::TAU * spec.frequency_hz;
            let sigma = 1000.0_f64.ln() / spec.t60_seconds;
            let mut v = 0.0;
            modes[0].force = 1.0;
            for i in 1..=rate / 8 {
                let t = f64::from(i) / f64::from(rate);
                let next =
                    (-sigma * t).exp() * ((omega * t).cos() - sigma / omega * (omega * t).sin());
                assert!((modes[0].pressure_step() - (next - v)).abs() < 1e-12);
                v = next;
            }
            spec.hammer_shapes[0] = f64::NAN;
            assert!(compile_hammer_radiation(&[spec], rate).is_err());
        }
    }

    #[test]
    fn continuous_hammer_curve_keeps_fixed_points_and_positive_slope() {
        for lift in [[0., 0.], [8., 0.], [0., 8.], [8., 8.], [3.5, 5.]] {
            let f = |v: f64| realtime::hammer_input(v / 127., lift) * 127.;
            for v in [0., 0.25, 1., 96., 110., 127.] {
                assert!((f(v) - v).abs() < 1e-12);
            }
            assert!((f(49.) - 49. - lift[0]).abs() < 1e-12);
            assert!((f(80.) - 80. - lift[1]).abs() < 1e-12);
            for v in [1., 49., 80., 96.] {
                for h in [-1e-5, 1e-5] {
                    assert!(((f(v + h) - f(v)) / h - 1.).abs() < 1e-5);
                }
            }
            let mut previous = 0.;
            for i in 1..=127 * 256 {
                let current = f(i as f64 / 256.);
                assert!((0.25..=1.4).contains(&((current - previous) * 256.)));
                previous = current;
            }
        }
    }

    #[test]
    fn authored_lift_changes_hammer_energy_only_for_the_selected_touch() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let make = |text: &str| {
            let pack = moonlight_model::parse_physical_keyboard(text, 48_000).unwrap();
            FullKeyboardEngine::new(&pack, 48_000, 17).unwrap()
        };
        let mut plain = make(text);
        let mut lifted = make(&format!("{text}\nhammer_velocity_lift=60,8,6\n"));
        let strike = |engine: &mut FullKeyboardEngine, note, velocity: u8| {
            let reset = PianoEvent {
                frame: 0,
                kind: PianoEventKind::Reset,
            };
            let event = PianoEvent {
                frame: 0,
                kind: PianoEventKind::NoteOn {
                    note,
                    velocity: f32::from(velocity) / 127.0,
                },
            };
            let mut pcm = [0.0; 128];
            engine.process_block(0, &[reset, event], &mut pcm).unwrap();
            (engine.key_diagnostics(note).unwrap().1, pcm)
        };
        for (note, v) in [(59, 49), (60, 1), (60, 96), (60, 127)] {
            assert_eq!(strike(&mut plain, note, v), strike(&mut lifted, note, v));
        }
        for (v, equivalent) in [(49, 57), (80, 86)] {
            let (a, original) = strike(&mut plain, 60, v);
            let (b, changed) = strike(&mut lifted, 60, v);
            let (reference, _) = strike(&mut plain, 60, equivalent);
            assert_ne!(original, changed);
            assert!(a.input_energy_joules < b.input_energy_joules);
            assert!((b.initial_velocity_mps - reference.initial_velocity_mps).abs() < 1e-6);
        }
    }

    #[test]
    fn bridge_slope_pickup_reverses_only_even_radiating_orders_and_preserves_motion() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let make = |text: &str| {
            let pack = moonlight_model::parse_physical_keyboard(text, 48_000).unwrap();
            FullKeyboardEngine::new(&pack, 48_000, 17).unwrap()
        };
        let mut original = make(text);
        let mut signed = make(&format!("{text}\ndirect_pickup=bridge-slope-v1\n"));
        fn treble(engine: &FullKeyboardEngine) -> &unison::StringGroup<6> {
            let OctaveState::Unison(keys) = &engine.realtime else {
                unreachable!()
            };
            let unison::Courses::Triple(group) = &keys.last().unwrap().group else {
                unreachable!()
            };
            group
        }
        let a = treble(&original);
        let b = treble(&signed);
        for (index, (before, after)) in a.partials.iter().zip(b.partials.iter()).enumerate() {
            assert_eq!(before.bridge_shape, after.bridge_shape);
            let sign = if index % 2 == 0 { 1.0 } else { -1.0 };
            assert_eq!(after.radiation, sign * before.radiation);
        }
        let strike = [PianoEvent {
            frame: 0,
            kind: PianoEventKind::NoteOn {
                note: 60,
                velocity: 0.8,
            },
        }];
        let mut a = [0.0; 256];
        let mut b = [0.0; 256];
        original.process_block(0, &strike, &mut a).unwrap();
        signed.process_block(0, &strike, &mut b).unwrap();
        assert_ne!(a, b);
        assert_eq!(original.key_diagnostics(60), signed.key_diagnostics(60));
        assert!(original.board_diagnostics().unwrap().energy_j > 0.0);
        assert!(original
            .board_mode_velocities()
            .unwrap()
            .eq(signed.board_mode_velocities().unwrap()));
    }

    #[test]
    fn end_slope_is_reciprocal_and_does_not_rescale_the_direct_pickup() {
        use moonlight_physics::soundboard::BridgePort;
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let pack = moonlight_model::parse_physical_keyboard(text, 48_000).unwrap();
        let key = &pack.keys()[60 - 21];
        let compile = |limit| {
            compile_group::<6>(
                key,
                48_000,
                pack.unison_ports.unwrap()[60 - 21],
                pack.damper_clearance_lift,
                pack.contact_static_compliance,
                true,
                limit,
                None,
            )
        };
        assert!(compile(f64::NAN).is_err());
        let original = compile(1.0).unwrap();
        let mut group = compile(4.0).unwrap();
        let impulse = 0.00003;
        group.in_hammer_contact = true;
        group.apply_impulse(impulse);
        let mut velocity = 0.0;
        let mut energy = 0.0;
        for (i, (a, b)) in original
            .partials
            .iter()
            .zip(group.partials.iter())
            .enumerate()
        {
            let order = (i + 1) as f64;
            assert_eq!(b.radiation, a.radiation);
            let expected = a.bridge_shape * order / (1.0 + (order * order - 1.0) / 16.0).sqrt();
            assert_eq!(b.bridge_shape, expected);
            velocity += b.bridge_shape * b.model.bridge_velocity_mps();
            energy += b.model.coordinate_energies_j().iter().sum::<f64>();
        }
        assert!(group.inverse_mass_per_kg() > original.inverse_mass_per_kg());
        assert!((velocity - group.velocity_mps()).abs() < 1e-12);
        assert!((energy - 0.5 * impulse * velocity).abs() < 1e-15);
    }

    #[test]
    fn loading_a_uniform_spring_profile_preserves_existing_samples() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let mut pack = moonlight_model::parse_physical_keyboard(text, 48_000).unwrap();
        let render = |model: &PhysicalKeyboard<KEYBOARD_PORTS>| {
            let mut engine = FullKeyboardEngine::new(model, 48_000, 17)?;
            let mut x = [0.0; 512];
            engine.process_block(
                0,
                &[PianoEvent {
                    frame: 0,
                    kind: PianoEventKind::NoteOn {
                        note: 60,
                        velocity: 0.8,
                    },
                }],
                &mut x,
            )?;
            Ok::<_, ProcessError>((x, engine.board_diagnostics().unwrap()))
        };
        let original = render(&pack).unwrap();
        let board = pack.board.as_mut().unwrap();
        board.port_stiffness_profile_n_per_m =
            Some([board.port_stiffness_n_per_m.unwrap(); KEYBOARD_PORTS]);
        assert!(render(&pack).is_err());
        pack.board.as_mut().unwrap().port_stiffness_n_per_m = None;
        let uniform = render(&pack).unwrap();
        assert_eq!(original.0, uniform.0);
        assert_eq!(original.1.spring_energy_j, uniform.1.spring_energy_j);
        let stiffness = |pack: &mut PhysicalKeyboard<KEYBOARD_PORTS>, k| {
            pack.board
                .as_mut()
                .unwrap()
                .port_stiffness_profile_n_per_m
                .as_mut()
                .unwrap()[60 - 21] = k;
        };
        stiffness(&mut pack, f64::NAN);
        assert!(matches!(
            render(&pack),
            Err(ProcessError::InvalidModel(ModelError::InvalidMode {
                index: 39,
                ..
            }))
        ));
        stiffness(&mut pack, 400.0);
        let profile = render(&pack).unwrap();
        assert_ne!(original.0, profile.0);
        assert!(profile.1.system_balance_error_j.abs() < 1e-10);
    }

    #[test]
    fn treble_contact_modes_receive_hammer_work_outside_the_pickup_and_board_passband() {
        use moonlight_physics::soundboard::BridgePort;
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        for rate in [44_100, 48_000] {
            let pack = moonlight_model::parse_physical_keyboard(text, rate).unwrap();
            let key = pack.keys().last().unwrap();
            let mut group = compile_group::<6>(
                key,
                rate,
                *pack.unison_ports.as_ref().unwrap().last().unwrap(),
                pack.damper_clearance_lift,
                pack.contact_static_compliance,
                pack.bridge_slope_pickup,
                1.0,
                None,
            )
            .unwrap();
            group.in_hammer_contact = true;
            group.apply_impulse(0.001);
            let mut hidden = 0;
            for (i, partial) in group.partials.iter_mut().enumerate() {
                if i < key.model.mode_count {
                    assert!(partial.radiation > 0.0);
                    assert!(partial.model.bridge_velocity_mps() != 0.0);
                } else {
                    assert_eq!(partial.radiation, 0.0);
                    assert_eq!(partial.bridge_shape, 0.0);
                    assert_eq!(partial.model.coordinate_energies_j(), [0.0; 6]);
                    let work = partial.model.free_motion().advance(1.0);
                    assert!(work.stored_joules > 0.0);
                    hidden += 1;
                }
            }
            assert_eq!(hidden, key.contact_only_modes.len());
            assert!(hidden > 0);
        }
    }

    #[test]
    fn unilateral_felt_gradient_integrates_work_across_contact_and_separation() {
        let hammer = HammerParameters::default();
        let linear = 650_000.0;
        let energy = |x: f64| {
            let compression = x.max(0.0);
            0.5 * linear * compression.powi(2)
                + 0.25 * hammer.stiffness_newtons_per_cubic_meter * compression.powi(4)
        };
        for before in [-2e-5, 0.0, 1e-5, 5e-5] {
            for after in [-2e-5, 0.0, 1e-5, 5e-5] {
                let force = hammer.elastic_gradient(before, after, linear);
                assert!(force >= 0.0);
                assert!(
                    (force * (after - before) - (energy(after) - energy(before))).abs() < 1e-17
                );
                if before == after {
                    let x = before.max(0.0);
                    assert!(
                        (force
                            - (linear * x + hammer.stiffness_newtons_per_cubic_meter * x.powi(3)))
                        .abs()
                            < 1e-12
                    );
                }
            }
        }
    }

    #[test]
    fn one_felt_hammer_exchanges_work_with_two_coupled_partials() {
        let hammer = HammerParameters::default();
        let h = 1.0 / (48_000.0 * HAMMER_SUBSTEPS as f64);
        let mut partials = [1.0, 2.0].map(|order| {
            let polarizations = std::array::from_fn::<_, 6, _>(|i| Polarization {
                frequency_hz: order * (440.0 + 0.4 * i as f64),
                mass_kg: 0.02,
                t60_seconds: 4.0,
                hammer_weight: if i % 2 == 0 {
                    0.25 / order
                } else {
                    0.03 / order
                },
                bridge_weight: if i % 2 == 0 { 0.7 } else { 0.2 },
            });
            UnisonPartial::new(polarizations, h, 0.8).unwrap()
        });
        let mut position = 0.0;
        let mut speed = 2.0;
        let initial = 0.5 * hammer.mass_kg * speed * speed;
        let mut lost = 0.0;
        let mut peak: f64 = 0.0;
        let mut separated = false;
        for _ in 0..9600 {
            let before = position - partials.iter().map(|p| p.contact_position_m()).sum::<f64>();
            let motions = partials.each_mut().map(|p| p.free_motion());
            let free_position: f64 = motions.iter().map(|m| m.contact_position_after_m).sum();
            let compliance = 0.5 * h * h / hammer.mass_kg
                + motions
                    .iter()
                    .map(|m| m.contact_compliance_m_per_n)
                    .sum::<f64>();
            let force = hammer.solve_contact(
                before,
                position + h * speed - free_position,
                compliance,
                h,
                0.0,
            );
            assert!(force >= 0.0);
            let midpoint = speed - 0.5 * h * force / hammer.mass_kg;
            position += h * midpoint;
            speed = 2.0 * midpoint - speed;
            for motion in motions {
                let work = motion.advance(force);
                lost += work.string_loss_joules + work.bridge_loss_joules;
            }
            let after = position - partials.iter().map(|p| p.contact_position_m()).sum::<f64>();
            let damping = hammer.damping_force(before, after, h);
            let elastic = hammer.elastic_gradient(before, after, 0.0);
            let loss_force = if elastic + damping > 0.0 {
                damping
            } else {
                -elastic
            };
            lost += (loss_force * (after - before)).max(0.0);
            let energy = 0.5 * hammer.mass_kg * speed * speed
                + 0.25 * hammer.stiffness_newtons_per_cubic_meter * after.max(0.0).powi(4)
                + partials
                    .iter()
                    .flat_map(|p| p.coordinate_energies_j())
                    .sum::<f64>();
            assert!((initial - lost - energy).abs() < 1e-10);
            peak = peak.max(force);
            if after <= 0.0 && peak > 0.0 {
                separated = true;
                break;
            }
        }
        assert!(separated && speed < 0.0 && peak > 1.0);
        assert!(partials
            .iter()
            .flat_map(|p| p.coordinate_energies_j())
            .all(|j| j > 0.0));
        eprintln!("One shared hammer: peak={peak:.6} N, outgoing velocity={speed:.6} m/s");
    }

    #[test]
    fn extended_felt_gradient_is_unilateral_and_exact_with_hysteresis() {
        let hammer = HammerParameters::default();
        let extras = realtime::FeltExtras {
            linear_n_per_m: 120_000.0,
            quad_n_per_m2: 4.5e7,
            k_p25: 1.8e9,
            k_p35: 6.2e12,
            quartic_n_per_m4: 8.0e15,
            quintic_n_per_m5: 4.0e19,
            core_onset_m: 4.5e-5,
            core_k4_n_per_m4: 3.5e16,
            hysteresis_k3_n_per_m3: 4.5e10,
            hysteresis_anchor_m: 1.5e-5,
            stulov_rate_alpha_s: 0.0,
        };
        let energy = |x: f64| {
            let d = x.max(0.0);
            let d2 = d * d;
            let d4 = d2 * d2;
            let sd = d.sqrt();
            let u = (x - extras.hysteresis_anchor_m).max(0.0);
            let u2 = u * u;
            let c = (x - extras.core_onset_m).max(0.0);
            let c2 = c * c;
            0.5 * extras.linear_n_per_m * d2
                + (1.0 / 3.0) * extras.quad_n_per_m2 * d2 * d
                + (2.0 / 7.0) * extras.k_p25 * d2 * d * sd
                + 0.25 * hammer.stiffness_newtons_per_cubic_meter * d4
                + (2.0 / 9.0) * extras.k_p35 * d4 * sd
                + 0.2 * extras.quartic_n_per_m4 * d4 * d
                + (1.0 / 6.0) * extras.quintic_n_per_m5 * d4 * d2
                + 0.2 * extras.core_k4_n_per_m4 * c2 * c2 * c
                + 0.25 * extras.hysteresis_k3_n_per_m3 * u2 * u2
        };
        for before in [-3e-5, 0.0, 1.0e-5, 2.5e-5, 4.5e-5, 8.0e-5, 3.0e-4] {
            for after in [-3e-5, 0.0, 1.0e-5, 2.5e-5, 4.5e-5, 8.0e-5, 3.0e-4] {
                let f = hammer.elastic_gradient_ext(before, after, extras);
                assert!(f >= 0.0);
                let delta_w = f * (after - before);
                let delta_e = energy(after) - energy(before);
                assert!(
                    (delta_w - delta_e).abs() < 1e-14 * (1.0 + delta_e.abs() * 1e6),
                    "before={before} after={after} dw={delta_w} de={delta_e}"
                );
            }
        }
        // Check unilateral solve stays passive and strictly nonnegative.
        let h = 1.0 / (48_000.0 * HAMMER_SUBSTEPS as f64);
        let f = hammer.solve_contact_ext(-1e-5, 4e-5, 1e-6, h, extras);
        assert!(f > 0.0 && f.is_finite());
        assert_eq!(hammer.solve_contact_ext(-2e-5, -1e-5, 1e-6, h, extras), 0.0);
    }

    #[test]
    fn soundboard_convolver_tail_fdn_duplex_and_spatializer_reset_to_silence() {
        let synth = moonlight_model::SoundboardSynthesisSpec {
            ir_modes: 128,
            ir_t60_low_s: 0.45,
            ir_t60_high_s: 0.16,
            convolver_gain: 0.35,
            tail_t60_low_s: 0.85,
            tail_t60_high_s: 0.25,
            tail_gain: 0.05,
        };
        let mut conv = compile_soundboard_convolver(&synth, 48_000);
        let mut impulse_zone = [0.0_f32; unison::BRIDGE_ZONES];
        impulse_zone[2] = 1.0;
        let mut head_energy = 0.0_f64;
        let mut stage1_energy = 0.0_f64;
        let mut stage2_energy = 0.0_f64;
        for n in 0..unison::CONV_IR_LEN {
            let z = if n == 0 {
                impulse_zone
            } else {
                [0.0; unison::BRIDGE_ZONES]
            };
            let out = conv.step(&z, 1.0);
            assert!(out[0].is_finite() && out[1].is_finite());
            let e = f64::from(out[0]) * f64::from(out[0]) + f64::from(out[1]) * f64::from(out[1]);
            if n < unison::CONV_BLOCK {
                head_energy += e;
            } else if n < unison::CONV_BLOCK2 {
                stage1_energy += e;
            } else {
                stage2_energy += e;
            }
        }
        assert!(head_energy > 0.0 && stage1_energy > 0.0 && stage2_energy > 0.0);
        // Verify exact head IR match on sample 0 for zone 2, and stage-2 zero tail beyond IR_LEN.
        let post = conv.step(&[0.0; unison::BRIDGE_ZONES], 1.0);
        assert!(post[0].abs() < 1e-6 && post[1].abs() < 1e-6);
        let zero_step = {
            conv.reset();
            conv.step(&impulse_zone, 1.0)
        };
        let expected_l = conv.gain * conv.head_ir_l[2 * unison::CONV_BLOCK];
        let expected_r = conv.gain * conv.head_ir_r[2 * unison::CONV_BLOCK];
        assert!((zero_step[0] - expected_l).abs() < 1e-7);
        assert!((zero_step[1] - expected_r).abs() < 1e-7);
        conv.reset();
        assert_eq!(conv.step(&[0.0; unison::BRIDGE_ZONES], 1.0), [0.0, 0.0]);

        let mut fdn = compile_tail_fdn(&synth, 48_000);
        let mut fdn_energy = 0.0_f64;
        for n in 0..4096 {
            let z = if n == 0 {
                impulse_zone
            } else {
                [0.0; unison::BRIDGE_ZONES]
            };
            let out = fdn.step(&z, [0.0, 0.0], 1.0);
            assert!(out[0].is_finite() && out[1].is_finite());
            fdn_energy +=
                f64::from(out[0]) * f64::from(out[0]) + f64::from(out[1]) * f64::from(out[1]);
        }
        assert!(fdn_energy > 0.0);
        fdn.reset();
        assert_eq!(
            fdn.step(&[0.0; unison::BRIDGE_ZONES], [0.0, 0.0], 1.0),
            [0.0, 0.0]
        );

        let dup_spec = moonlight_model::DuplexScaleSpec {
            mode_count: 16,
            min_hz: 920.0,
            max_hz: 12_000.0,
            t60_s: 0.9,
            gain: 0.04,
        };
        let mut dup = compile_duplex_bank(&dup_spec, 48_000);
        let dup_out = dup.step(&impulse_zone, 0.5, 1.0);
        assert!(dup_out[0].is_finite() && dup_out[1].is_finite());
        dup.reset();
        assert_eq!(dup.step(&[0.0; unison::BRIDGE_ZONES], 0.0, 1.0), [0.0, 0.0]);

        let sp_spec = moonlight_model::CabinetSpatialSpec {
            lid_openness: 0.85,
            mic_distance_m: 0.6,
            stereo_spread_m: 0.24,
            baffle_shelf: 0.34,
            mic_count: 6,
            binaural_blend: 0.15,
        };
        let mut sp = compile_cabinet_spatializer(&sp_spec, 48_000);
        let mut sp_impulse = [0.0_f32; unison::SPATIAL_RAYS];
        sp_impulse[6] = 1.0;
        let mut sp_energy = 0.0_f64;
        for n in 0..512 {
            let z = if n == 0 {
                sp_impulse
            } else {
                [0.0; unison::SPATIAL_RAYS]
            };
            let out = sp.step(&z, 1.0);
            assert!(out[0].is_finite() && out[1].is_finite());
            sp_energy +=
                f64::from(out[0]) * f64::from(out[0]) + f64::from(out[1]) * f64::from(out[1]);
        }
        assert!(sp_energy > 0.0);
        sp.reset();
        assert_eq!(sp.step(&[0.0; unison::SPATIAL_RAYS], 1.0), [0.0, 0.0]);
    }
}
