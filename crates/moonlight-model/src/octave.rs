use super::{
    parse_f64, set_once, ModeSpec, ModelError, ModelPack, MAX_MODES, MODEL_SCHEMA_VERSION,
    NYQUIST_GUARD_RATIO,
};
use moonlight_physics::{
    rigid_string_frequency,
    soundboard::{BoardMode, BridgeSpring},
    timoshenko_string_frequency,
};

pub const OCTAVE_MAGIC: &str = "MOONLIGHT_RIGID_OCTAVE_V1";
pub const OCTAVE_FIRST: u8 = 60;
pub const OCTAVE_LAST: u8 = 72;
pub const KEYBOARD_MAGIC: &str = "MOONLIGHT_PHYSICAL_KEYBOARD_V1";
pub const KEYBOARD_FIRST: u8 = 21;
pub const KEYBOARD_PORTS: usize = 88;

#[derive(Clone, Copy, Debug)]
pub struct StringCourse {
    pub detune_cents: f64,
    pub decay_ratio: f64,
    pub modal_mass_kg: f64,
    pub polarization_cents: f64,
    pub secondary_decay_ratio: f64,
    pub hammer_angle_degrees: f64,
    pub bridge_angle_degrees: f64,
}

impl StringCourse {
    pub fn frequency_hz(&self, partial_hz: f64, secondary: bool) -> f64 {
        let cents = self.detune_cents
            + if secondary {
                self.polarization_cents
            } else {
                0.0
            };
        partial_hz * 2.0_f64.powf(cents / 1200.0)
    }

    fn exceeds_guard(&self, partial_hz: f64, ceiling: f64) -> bool {
        [false, true].into_iter().any(|secondary| {
            let hz = self.frequency_hz(partial_hz, secondary);
            hz.max(hz * hz / partial_hz) >= ceiling
        })
    }
}

/// Dimensionless contact parameters for a damper that stops above rest.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct DamperReturn {
    pub gap_ratio: f64,
    pub coverage: f64,
}

/// Multi-layer nonlinear felt stiffness, viscoelastic Maxwell hysteresis, and
/// escapement rebounce window for authentic dynamic brightness and micro-bounces.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct FeltProfile {
    pub quad_n_per_m2: f64,
    pub quartic_n_per_m4: f64,
    pub quintic_n_per_m5: f64,
    pub hysteresis_ratio: f64,
    pub relax_us: f64,
    pub rebounce_mm: f64,
    pub patch_width_ratio: f64,
    pub stulov_p: f64,
    pub shank_freq_hz: f64,
    pub shank_mass_ratio: f64,
    pub core_onset_mm: f64,
    pub core_k4_n_per_m4: f64,
}

/// Optional directive extending a 16-row base partial table across the full audible band.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct PartialExtension {
    pub max_order: usize,
    pub t60_exp: f64,
    pub rolloff_order: f64,
    pub rolloff_exp: f64,
    pub max_partial_hz: Option<f64>,
    pub visco_khz: f64,
    pub admittance_coupling: f64,
}

/// Per-pack nonlinear transverse blooming, longitudinal cross-product phantom partials,
/// tension-modulation pitch shift, and Timoshenko bass shear correction.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct StringNonlinearSpec {
    pub blooming_strength: f64,
    pub longitudinal_gain: f64,
    pub tension_pitch_strength: f64,
    pub timoshenko_zeta: f64,
}

/// Broadband non-periodic attack impact transient b(p, t) (keybed/bridge thump,
/// spruce shell knock, treble hardened-felt click, and Hammer Tone tilt).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ImpactTransientSpec {
    pub low_thump: f64,
    pub shell_knock: f64,
    pub treble_click: f64,
    pub hammer_tone: f64,
}

/// Configuration for the synthesized high-density orthotropic soundboard IR convolver
/// and lossless Householder late soundboard/harp tail FDN.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct SoundboardSynthesisSpec {
    pub ir_modes: usize,
    pub ir_t60_low_s: f64,
    pub ir_t60_high_s: f64,
    pub convolver_gain: f64,
    pub tail_t60_low_s: f64,
    pub tail_t60_high_s: f64,
    pub tail_gain: f64,
}

/// Configuration for the undamped upper-register duplex/aliquot resonator bank.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct DuplexScaleSpec {
    pub mode_count: usize,
    pub min_hz: f64,
    pub max_hz: f64,
    pub t60_s: f64,
    pub gain: f64,
}

/// Configuration for 3D bridge-to-microphone rays, lid mirror reflection, rim shadow,
/// multi-microphone array count (2..=8), and optional binaural head-shadow blend.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct CabinetSpatialSpec {
    pub lid_openness: f64,
    pub mic_distance_m: f64,
    pub stereo_spread_m: f64,
    pub baffle_shelf: f64,
    pub mic_count: usize,
    pub binaural_blend: f64,
}

#[derive(Clone, Debug)]
pub struct OctaveKey {
    pub model: ModelPack,
    /// Above the pickup passband, these modes still load the nonlinear hammer.
    pub contact_only_modes: Vec<ModeSpec>,
    pub courses: Vec<StringCourse>,
    pub tuning_cents: f64,
    pub inharmonicity: f64,
    pub strike_position_ratio: f64,
    pub hammer_mass_kg: f64,
    pub loudest_velocity_mps: f64,
    /// Continuous hammer-speed curve offsets at velocities 49 and 80, in MIDI units.
    pub hammer_velocity_lift: [f64; 2],
    pub damper_strength: f64,
    /// Damper loss on the second transverse axis relative to the first.
    pub secondary_damper_ratio: f64,
    pub damper_return: Option<DamperReturn>,
    pub felt_coefficients: Option<(f64, f64)>,
    pub felt_linear_stiffness_n_per_m: f64,
    pub felt_profile: Option<FeltProfile>,
}

impl OctaveKey {
    /// Acoustic tuning target for the assembled instrument, including any bridge load.
    pub fn target_pitch_hz(&self) -> f64 {
        pitch_hz(self.model.note, self.tuning_cents)
    }
}

fn pitch_hz(note: u8, cents: f64) -> f64 {
    440.0 * 2.0_f64.powf((f64::from(note) - 69.0 + cents / 100.0) / 12.0)
}

pub const OCTAVE_PORTS: usize = (OCTAVE_LAST - OCTAVE_FIRST + 1) as usize;

#[derive(Clone, Debug)]
pub struct KeyboardBoard<const P: usize> {
    pub modes: Vec<BoardMode<P>>,
    pub hammer_radiation: Vec<HammerRadiationMode<P>>,
    pub port_resistance: [f64; P],
    pub port_stiffness_n_per_m: Option<f64>,
    /// One spring per port in ascending key order, exclusive with scalar stiffness.
    pub port_stiffness_profile_n_per_m: Option<[f64; P]>,
    /// High-order limit of the mechanical end-slope projection, relative to mode one.
    pub slope_limit: f64,
    pub midpoint_pickup: bool,
    pub output_gain: f64,
    pub synthesis: Option<SoundboardSynthesisSpec>,
    pub duplex: Option<DuplexScaleSpec>,
    pub spatial: Option<CabinetSpatialSpec>,
    pub impact: Option<ImpactTransientSpec>,
}

/// One pole pair of the contact-force to stereo pressure transfer.
/// The gains include the inverse modal mass and the microphone trim.
#[derive(Clone, Debug)]
pub struct HammerRadiationMode<const P: usize> {
    pub frequency_hz: f64,
    pub t60_seconds: f64,
    pub pickups: [f64; 2],
    pub hammer_shapes: [f64; P],
}

impl<const P: usize> HammerRadiationMode<P> {
    pub const MAX_COUNT: usize = 64;

    pub fn validate(&self, index: usize, rate: u32) -> Result<(), ModelError> {
        let cutoff = 0.5 * f64::from(rate) * NYQUIST_GUARD_RATIO;
        if !(0.1..cutoff).contains(&self.frequency_hz)
            || !(0.001..=1.0).contains(&self.t60_seconds)
            || !self.pickups.iter().all(|v| (-0.001..=0.001).contains(v))
            || !self.hammer_shapes.iter().all(|v| (-1.0..=1.0).contains(v))
        {
            return Err(ModelError::InvalidMode {
                index,
                reason: "invalid hammer radiation mode",
            });
        }
        Ok(())
    }
}

#[derive(Clone, Debug)]
pub struct PhysicalKeyboard<const P: usize> {
    keys: Vec<OctaveKey>,
    pub contact_static_compliance: bool,
    /// Project the direct pickup onto signed bridge slopes at compile time.
    pub bridge_slope_pickup: bool,
    pub bridge_resistance: Option<f64>,
    pub unison_ports: Option<[f64; P]>,
    pub unison_width: f64,
    pub damper_clearance_lift: Option<f64>,
    pub board: Option<KeyboardBoard<P>>,
    pub string_nonlinear: Option<StringNonlinearSpec>,
}
pub type RigidOctave = PhysicalKeyboard<OCTAVE_PORTS>;
pub type OctaveBoard = KeyboardBoard<OCTAVE_PORTS>;

impl<const P: usize> PhysicalKeyboard<P> {
    pub fn instrument_id(&self) -> &str {
        &self.keys[0].model.instrument_id
    }
    pub fn keys(&self) -> &[OctaveKey] {
        &self.keys
    }
}

fn fields<const N: usize>(value: &str) -> Result<[&str; N], ModelError> {
    let mut parts = value.split(',').map(str::trim);
    let mut row = [""; N];
    for cell in &mut row {
        *cell = parts
            .next()
            .ok_or_else(|| ModelError::InvalidFloat(value.to_owned()))?;
    }
    if parts.next().is_some() {
        return Err(ModelError::InvalidFloat(value.to_owned()));
    }
    Ok(row)
}

fn bounded(value: &str, min: f64, max: f64) -> Result<f64, ModelError> {
    let number = parse_f64(value)?;
    if !(min..=max).contains(&number) {
        return Err(ModelError::InvalidFloat(value.to_owned()));
    }
    Ok(number)
}

fn profile<const P: usize>(value: &str, min: f64, max: f64) -> Result<[f64; P], ModelError> {
    let mut values = [0.0; P];
    for (target, cell) in values.iter_mut().zip(fields::<P>(value)?) {
        *target = bounded(cell, min, max)?;
    }
    Ok(values)
}

/// Non-realtime compilation. The first rigid-string partial is tuned to the
/// requested pitch. Upper partials inherit dispersion and the Nyquist guard.
pub fn parse_rigid_octave(text: &str, rate: u32) -> Result<RigidOctave, ModelError> {
    parse_keyboard(text, rate, OCTAVE_FIRST, OCTAVE_MAGIC)
}

pub fn parse_physical_keyboard(
    text: &str,
    rate: u32,
) -> Result<PhysicalKeyboard<KEYBOARD_PORTS>, ModelError> {
    if text.len() > super::KEYBOARD_PACK_MAX_BYTES {
        return Err(ModelError::KeyboardPackTooLarge);
    }
    parse_keyboard(text, rate, KEYBOARD_FIRST, KEYBOARD_MAGIC)
}

fn parse_keyboard<const P: usize>(
    text: &str,
    rate: u32,
    first: u8,
    magic: &str,
) -> Result<PhysicalKeyboard<P>, ModelError> {
    let mut lines = text
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty() && !line.starts_with('#'));
    if lines.next() != Some(magic) {
        return Err(ModelError::MissingMagic);
    }
    let mut id = None;
    let mut gain = None;
    let mut partials = Vec::new();
    let mut partial_counts = None;
    let mut partial_extension = None;
    let mut string_nonlinear = None;
    let mut soundboard_synthesis = None;
    let mut duplex_scale = None;
    let mut cabinet_spatial = None;
    let mut impact_transient = None;
    let mut contact_static_compliance = None;
    let mut bridge_slope_pickup = None;
    let mut midpoint_pickup = None;
    let mut strings = Vec::new();
    let mut courses: [Vec<StringCourse>; P] = std::array::from_fn(|_| Vec::new());
    let mut bridge_resistance = None;
    let mut unison_ports = None;
    let mut width = None;
    let mut damper_clearance_lift = None;
    let mut board_modes = Vec::new();
    let mut hammer_radiation = Vec::new();
    let mut board_resistance = None;
    let mut board_stiffness = None;
    let mut stiffness_profile = None;
    let mut slope_limit = None;
    let mut unloaded_tuning = None;
    let mut bridge_compensation = None;
    let mut low_order_loss = None;
    let mut board_gain = None;
    let last = first + (P - 1) as u8;
    let mut damper_strength = [None; P];
    let mut secondary_damper_ratio = [None; P];
    let mut damper_return = [None; P];
    let mut hammer_velocity_lift = [None; P];
    let mut felt = [None; P];
    let mut felt_linear = [None; P];
    let mut felt_profile = [None; P];
    for line in lines {
        let (name, value) = line
            .split_once('=')
            .ok_or_else(|| ModelError::UnknownField(line.to_owned()))?;
        match name.trim() {
            "unloaded_tuning_cents" if magic == KEYBOARD_MAGIC => set_once(
                &mut unloaded_tuning,
                profile::<P>(value, -100.0, 100.0)?,
                "unloaded_tuning_cents",
            )?,
            "bridge_compensation" if magic == KEYBOARD_MAGIC => {
                if value.trim() != "partial-stiffness-v1" {
                    return Err(ModelError::UnknownField(line.to_owned()));
                }
                set_once(&mut bridge_compensation, true, "bridge_compensation")?;
            }
            "low_order_loss_db_per_s" if magic == KEYBOARD_MAGIC => set_once(
                &mut low_order_loss,
                profile::<P>(value, 0.0, 60.0)?,
                "low_order_loss_db_per_s",
            )?,
            "board_port_stiffness_n_per_m" => set_once(
                &mut board_stiffness,
                bounded(
                    value.trim(),
                    BridgeSpring::MIN_STIFFNESS,
                    BridgeSpring::MAX_STIFFNESS,
                )?,
                "board_port_stiffness_n_per_m",
            )?,
            "board_port_stiffness_profile_n_per_m" if magic == KEYBOARD_MAGIC => {
                set_once(
                    &mut stiffness_profile,
                    profile::<P>(
                        value,
                        BridgeSpring::MIN_STIFFNESS,
                        BridgeSpring::MAX_STIFFNESS,
                    )?,
                    "board_port_stiffness_profile_n_per_m",
                )?;
            }
            "board_slope_limit" if magic == KEYBOARD_MAGIC => set_once(
                &mut slope_limit,
                bounded(value.trim(), 1.0, super::MAX_BOARD_SLOPE_LIMIT)?,
                "board_slope_limit",
            )?,
            "contact_only_discretization" if magic == KEYBOARD_MAGIC => {
                let enabled = match value.trim() {
                    "fixed-mass-v1" => false,
                    "static-compliance-v1" => true,
                    other => {
                        return Err(ModelError::InvalidContactDiscretization(other.to_owned()))
                    }
                };
                set_once(
                    &mut contact_static_compliance,
                    enabled,
                    "contact_only_discretization",
                )?;
            }
            "direct_pickup" if magic == KEYBOARD_MAGIC => {
                if value.trim() != "bridge-slope-v1" {
                    return Err(ModelError::UnknownField(line.to_owned()));
                }
                set_once(&mut bridge_slope_pickup, true, "direct_pickup")?;
            }
            "board_pickup" if magic == KEYBOARD_MAGIC => {
                if value.trim() != "midpoint-velocity-v1" {
                    return Err(ModelError::UnknownField(line.to_owned()));
                }
                set_once(&mut midpoint_pickup, true, "board_pickup")?;
            }
            "instrument_id" => set_once(&mut id, value.trim().to_owned(), "instrument_id")?,
            "output_gain" => set_once(&mut gain, parse_f64(value.trim())?, "output_gain")?,
            "partial_extension" if magic == KEYBOARD_MAGIC => {
                let parts: Vec<&str> = value.split(',').map(str::trim).collect();
                let (
                    max_order,
                    t60_exp,
                    rolloff_order,
                    rolloff_exp,
                    max_partial_hz,
                    visco_khz,
                    admittance_coupling,
                ) = match parts.as_slice() {
                    [max_order, t60_exp, rolloff_order, rolloff_exp] => (
                        *max_order,
                        *t60_exp,
                        *rolloff_order,
                        *rolloff_exp,
                        None,
                        0.0,
                        0.0,
                    ),
                    [max_order, t60_exp, rolloff_order, rolloff_exp, cap_hz] => (
                        *max_order,
                        *t60_exp,
                        *rolloff_order,
                        *rolloff_exp,
                        Some(bounded(cap_hz, 4000.0, 24000.0)?),
                        0.0,
                        0.0,
                    ),
                    [max_order, t60_exp, rolloff_order, rolloff_exp, cap_hz, visco, adm] => (
                        *max_order,
                        *t60_exp,
                        *rolloff_order,
                        *rolloff_exp,
                        Some(bounded(cap_hz, 4000.0, 24000.0)?),
                        bounded(visco, 0.0, 20.0)?,
                        bounded(adm, 0.0, 2.0)?,
                    ),
                    _ => return Err(ModelError::InvalidFloat(value.to_owned())),
                };
                let max_order = max_order
                    .parse::<usize>()
                    .map_err(|_| ModelError::InvalidInteger(max_order.to_owned()))?;
                if !(17..=MAX_MODES).contains(&max_order) {
                    return Err(ModelError::InvalidModeCount);
                }
                set_once(
                    &mut partial_extension,
                    PartialExtension {
                        max_order,
                        t60_exp: bounded(t60_exp, 0.1, 2.0)?,
                        rolloff_order: bounded(rolloff_order, 2.0, 96.0)?,
                        rolloff_exp: bounded(rolloff_exp, 0.1, 3.0)?,
                        max_partial_hz,
                        visco_khz,
                        admittance_coupling,
                    },
                    "partial_extension",
                )?;
            }
            "string_nonlinear" if magic == KEYBOARD_MAGIC => {
                let parts: Vec<&str> = value.split(',').map(str::trim).collect();
                let (blooming, longitudinal, tension_pitch_strength, timoshenko_zeta) =
                    match parts.as_slice() {
                        [blooming, longitudinal] => (*blooming, *longitudinal, 0.0, 0.0),
                        [blooming, longitudinal, tension, zeta] => (
                            *blooming,
                            *longitudinal,
                            bounded(tension, 0.0, 1.0)?,
                            bounded(zeta, 0.0, 0.5)?,
                        ),
                        _ => return Err(ModelError::InvalidFloat(value.to_owned())),
                    };
                set_once(
                    &mut string_nonlinear,
                    StringNonlinearSpec {
                        blooming_strength: bounded(blooming, 0.0, 1.0)?,
                        longitudinal_gain: bounded(longitudinal, 0.0, 1.0)?,
                        tension_pitch_strength,
                        timoshenko_zeta,
                    },
                    "string_nonlinear",
                )?;
            }
            "impact_transient" if magic == KEYBOARD_MAGIC => {
                let [low_thump, shell_knock, treble_click, hammer_tone] = fields(value)?;
                set_once(
                    &mut impact_transient,
                    ImpactTransientSpec {
                        low_thump: bounded(low_thump, 0.0, 4.0)?,
                        shell_knock: bounded(shell_knock, 0.0, 4.0)?,
                        treble_click: bounded(treble_click, 0.0, 4.0)?,
                        hammer_tone: bounded(hammer_tone, -1.0, 1.0)?,
                    },
                    "impact_transient",
                )?;
            }
            "soundboard_synthesis" if magic == KEYBOARD_MAGIC => {
                let [modes, ir_low, ir_high, conv_gain, tail_low, tail_high, tail_gain] =
                    fields(value)?;
                let ir_modes = modes
                    .parse::<usize>()
                    .map_err(|_| ModelError::InvalidInteger(modes.to_owned()))?;
                if !(64..=8192).contains(&ir_modes) {
                    return Err(ModelError::InvalidModeCount);
                }
                set_once(
                    &mut soundboard_synthesis,
                    SoundboardSynthesisSpec {
                        ir_modes,
                        ir_t60_low_s: bounded(ir_low, 0.05, 5.0)?,
                        ir_t60_high_s: bounded(ir_high, 0.02, 2.0)?,
                        convolver_gain: bounded(conv_gain, 0.0, 200.0)?,
                        tail_t60_low_s: bounded(tail_low, 0.1, 6.0)?,
                        tail_t60_high_s: bounded(tail_high, 0.05, 3.0)?,
                        tail_gain: bounded(tail_gain, 0.0, 100.0)?,
                    },
                    "soundboard_synthesis",
                )?;
            }
            "duplex_scale" if magic == KEYBOARD_MAGIC => {
                let [count, min_hz, max_hz, t60_s, gain] = fields(value)?;
                let mode_count = count
                    .parse::<usize>()
                    .map_err(|_| ModelError::InvalidInteger(count.to_owned()))?;
                let min_hz = bounded(min_hz, 400.0, 8000.0)?;
                let max_hz = bounded(max_hz, 1000.0, 20000.0)?;
                if !(4..=64).contains(&mode_count) || min_hz >= max_hz {
                    return Err(ModelError::InvalidModeCount);
                }
                set_once(
                    &mut duplex_scale,
                    DuplexScaleSpec {
                        mode_count,
                        min_hz,
                        max_hz,
                        t60_s: bounded(t60_s, 0.05, 5.0)?,
                        gain: bounded(gain, 0.0, 50.0)?,
                    },
                    "duplex_scale",
                )?;
            }
            "cabinet_spatial" if magic == KEYBOARD_MAGIC => {
                let parts: Vec<&str> = value.split(',').map(str::trim).collect();
                let (lid, dist, spread, shelf, mic_count, binaural_blend) = match parts.as_slice() {
                    [lid, dist, spread, shelf] => (*lid, *dist, *spread, *shelf, 2_usize, 0.0),
                    [lid, dist, spread, shelf, mics, binaural] => {
                        let count = mics
                            .parse::<usize>()
                            .map_err(|_| ModelError::InvalidInteger((*mics).to_owned()))?;
                        if !(2..=8).contains(&count) {
                            return Err(ModelError::InvalidModeCount);
                        }
                        (
                            *lid,
                            *dist,
                            *spread,
                            *shelf,
                            count,
                            bounded(binaural, 0.0, 1.0)?,
                        )
                    }
                    _ => return Err(ModelError::InvalidFloat(value.to_owned())),
                };
                set_once(
                    &mut cabinet_spatial,
                    CabinetSpatialSpec {
                        lid_openness: bounded(lid, 0.0, 1.0)?,
                        mic_distance_m: bounded(dist, 0.15, 4.0)?,
                        stereo_spread_m: bounded(spread, 0.05, 1.5)?,
                        baffle_shelf: bounded(shelf, 0.0, 1.0)?,
                        mic_count,
                        binaural_blend,
                    },
                    "cabinet_spatial",
                )?;
            }
            "felt_profile" if magic == KEYBOARD_MAGIC => {
                let parts: Vec<&str> = value.split(',').map(str::trim).collect();
                let (
                    note,
                    quad,
                    quartic,
                    quintic,
                    hyst,
                    relax,
                    rebounce,
                    patch_width,
                    stulov_p,
                    shank_freq_hz,
                    shank_mass_ratio,
                    core_onset_mm,
                    core_k4_n_per_m4,
                ) = match parts.as_slice() {
                    [note, quad, quartic, hyst, relax, rebounce] => (
                        *note, *quad, *quartic, None, *hyst, *relax, *rebounce, None, 3.0, 0.0,
                        0.0, 0.0, 0.0,
                    ),
                    [note, quad, quartic, quintic, hyst, relax, rebounce, patch_width] => (
                        *note,
                        *quad,
                        *quartic,
                        Some(*quintic),
                        *hyst,
                        *relax,
                        *rebounce,
                        Some(*patch_width),
                        3.0,
                        0.0,
                        0.0,
                        0.0,
                        0.0,
                    ),
                    [note, quad, quartic, quintic, hyst, relax, rebounce, patch_width, p_exp, sf, sr] => {
                        (
                            *note,
                            *quad,
                            *quartic,
                            Some(*quintic),
                            *hyst,
                            *relax,
                            *rebounce,
                            Some(*patch_width),
                            bounded(p_exp, 2.0, 4.5)?,
                            bounded(sf, 0.0, 6000.0)?,
                            bounded(sr, 0.0, 0.6)?,
                            0.0,
                            0.0,
                        )
                    }
                    [note, quad, quartic, quintic, hyst, relax, rebounce, patch_width, p_exp, sf, sr, core_onset, core_k4] => {
                        (
                            *note,
                            *quad,
                            *quartic,
                            Some(*quintic),
                            *hyst,
                            *relax,
                            *rebounce,
                            Some(*patch_width),
                            bounded(p_exp, 2.0, 4.5)?,
                            bounded(sf, 0.0, 6000.0)?,
                            bounded(sr, 0.0, 0.6)?,
                            bounded(core_onset, 0.0, 3.0)?,
                            bounded(core_k4, 0.0, 1e20)?,
                        )
                    }
                    _ => return Err(ModelError::InvalidFloat(value.to_owned())),
                };
                let note = note.parse::<u8>().map_err(|_| ModelError::InvalidNote)?;
                if !(first..=last).contains(&note) {
                    return Err(ModelError::InvalidNote);
                }
                let quintic_n_per_m5 = match quintic {
                    Some(v) => bounded(v, 0.0, 1e22)?,
                    None => 0.0,
                };
                let patch_width_ratio = match patch_width {
                    Some(v) => bounded(v, 0.0, 0.20)?,
                    None => 0.0,
                };
                set_once(
                    &mut felt_profile[usize::from(note - first)],
                    FeltProfile {
                        quad_n_per_m2: bounded(quad, 0.0, 1e11)?,
                        quartic_n_per_m4: bounded(quartic, 0.0, 1e18)?,
                        quintic_n_per_m5,
                        hysteresis_ratio: bounded(hyst, 0.0, 0.995)?,
                        relax_us: bounded(relax, 10.0, 5000.0)?,
                        rebounce_mm: bounded(rebounce, 0.0, 3.0)?,
                        patch_width_ratio,
                        stulov_p,
                        shank_freq_hz,
                        shank_mass_ratio,
                        core_onset_mm,
                        core_k4_n_per_m4,
                    },
                    "felt_profile",
                )?;
            }
            "partial_counts" if magic == KEYBOARD_MAGIC => {
                let mut counts = [0_usize; P];
                for (count, cell) in counts.iter_mut().zip(fields::<P>(value)?) {
                    *count = cell
                        .parse()
                        .map_err(|_| ModelError::InvalidInteger(cell.to_owned()))?;
                }
                set_once(&mut partial_counts, counts, "partial_counts")?;
            }
            "partial" => {
                if partials.len() == MAX_MODES {
                    return Err(ModelError::InvalidModeCount);
                }
                let [decay, weight] = fields(value)?;
                partials.push((bounded(decay, 0.001, 120.0)?, bounded(weight, 0.0, 4.0)?));
            }
            "hammer_radiation_mode" if magic == KEYBOARD_MAGIC => {
                if hammer_radiation.len() >= HammerRadiationMode::<P>::MAX_COUNT {
                    return Err(ModelError::InvalidModeCount);
                }
                let mut values = value.splitn(5, ',').map(str::trim);
                let mut next = || {
                    values
                        .next()
                        .ok_or_else(|| ModelError::InvalidFloat(value.to_owned()))
                };
                let frequency_hz = parse_f64(next()?)?;
                let t60_seconds = parse_f64(next()?)?;
                let pickups = [parse_f64(next()?)?, parse_f64(next()?)?];
                let mut hammer_shapes = [0.0; P];
                for (shape, cell) in hammer_shapes.iter_mut().zip(fields::<P>(next()?)?) {
                    *shape = parse_f64(cell)?;
                }
                let mode = HammerRadiationMode {
                    frequency_hz,
                    t60_seconds,
                    pickups,
                    hammer_shapes,
                };
                mode.validate(hammer_radiation.len(), rate)?;
                hammer_radiation.push(mode);
            }
            "board_mode" => {
                // The model supplies the order. This cap bounds untrusted input at load time.
                if board_modes.len() >= 512 {
                    return Err(ModelError::InvalidModeCount);
                }
                let mut values = value.split(',').map(str::trim);
                let mut next = || {
                    values
                        .next()
                        .ok_or_else(|| ModelError::InvalidFloat(value.to_owned()))
                };
                let frequency_hz =
                    bounded(next()?, 0.1, 0.5 * f64::from(rate) * NYQUIST_GUARD_RATIO)?;
                let t60_seconds = bounded(next()?, 0.001, 1000.0)?;
                let mass_kg = bounded(next()?, 1e-5, 1e4)?;
                let pickups = [bounded(next()?, -1.0, 1.0)?, bounded(next()?, -1.0, 1.0)?];
                let mut bridge_shapes = [0.0; P];
                for shape in &mut bridge_shapes {
                    *shape = bounded(next()?, -1.0, 1.0)?;
                }
                if values.next().is_some() {
                    return Err(ModelError::InvalidFloat(value.to_owned()));
                }
                board_modes.push(BoardMode {
                    frequency_hz,
                    t60_seconds,
                    mass_kg,
                    pickups,
                    bridge_shapes,
                });
            }
            "board_ports" | "unison_ports" => {
                let row = fields::<P>(value)?;
                let mut ports = [0.0; P];
                let is_board = name.trim() == "board_ports";
                for (dst, src) in ports.iter_mut().zip(row) {
                    *dst = bounded(src, 0.0, if is_board { 1e5 } else { 50.0 })?;
                }
                if is_board {
                    set_once(&mut board_resistance, ports, "board_ports")?;
                } else {
                    set_once(&mut unison_ports, ports, "unison_ports")?;
                }
            }
            "board_output_gain" => set_once(
                &mut board_gain,
                bounded(value.trim(), 0.0, 100.0)?,
                "board_output_gain",
            )?,
            "unison_width" => {
                set_once(&mut width, bounded(value.trim(), 0.0, 2.0)?, "unison_width")?
            }
            "unison_bridge" => set_once(
                &mut bridge_resistance,
                bounded(value.trim(), 0.0, 50.0)?,
                "unison_bridge",
            )?,
            "course" => {
                let [note, cents, decay, mass, split, secondary, hammer_angle, bridge_angle] =
                    fields(value)?;
                let note = note.parse::<u8>().map_err(|_| ModelError::InvalidNote)?;
                let index = note.checked_sub(first).ok_or(ModelError::InvalidNote)?;
                let group = courses
                    .get_mut(usize::from(index))
                    .ok_or(ModelError::InvalidNote)?;
                if group.len() >= 3 {
                    return Err(ModelError::InvalidModeCount);
                }
                group.push(StringCourse {
                    detune_cents: bounded(cents, -25.0, 25.0)?,
                    decay_ratio: bounded(decay, 0.2, 3.0)?,
                    modal_mass_kg: bounded(
                        mass,
                        if magic == KEYBOARD_MAGIC { 1e-5 } else { 0.001 },
                        0.2,
                    )?,
                    polarization_cents: bounded(split, -10.0, 10.0)?,
                    secondary_decay_ratio: bounded(secondary, 0.2, 12.0)?,
                    hammer_angle_degrees: bounded(hammer_angle, -90.0, 90.0)?,
                    bridge_angle_degrees: bounded(bridge_angle, -90.0, 90.0)?,
                });
            }
            "damper_clearance_lift" if magic == KEYBOARD_MAGIC => set_once(
                &mut damper_clearance_lift,
                bounded(value.trim(), 0.001, 1.0)?,
                "damper_clearance_lift",
            )?,
            "damper" if magic == KEYBOARD_MAGIC => {
                let [note, strength] = fields(value)?;
                let note = note.parse::<u8>().map_err(|_| ModelError::InvalidNote)?;
                let index = note.checked_sub(first).ok_or(ModelError::InvalidNote)?;
                let slot = damper_strength
                    .get_mut(usize::from(index))
                    .ok_or(ModelError::InvalidNote)?;
                set_once(slot, bounded(strength, 0.0, 4.0)?, "damper")?;
            }
            "secondary_damper_ratio" if magic == KEYBOARD_MAGIC => {
                let [note, ratio] = fields(value)?;
                let note = note.parse::<u8>().map_err(|_| ModelError::InvalidNote)?;
                if !(first..=last).contains(&note) {
                    return Err(ModelError::InvalidNote);
                }
                set_once(
                    &mut secondary_damper_ratio[usize::from(note - first)],
                    bounded(ratio, 0.1, 1.0)?,
                    "secondary_damper_ratio",
                )?;
            }
            "damper_return" if magic == KEYBOARD_MAGIC => {
                let [note, gap, coverage] = fields(value)?;
                let note = note.parse::<u8>().map_err(|_| ModelError::InvalidNote)?;
                if !(first..=last).contains(&note) {
                    return Err(ModelError::InvalidNote);
                }
                set_once(
                    &mut damper_return[usize::from(note - first)],
                    DamperReturn {
                        gap_ratio: bounded(gap, 0.001, 1.0)?,
                        coverage: bounded(coverage, 0.1, 1.5)?,
                    },
                    "damper_return",
                )?;
            }
            "hammer_velocity_lift" if magic == KEYBOARD_MAGIC => {
                let [note, soft, medium] = fields(value)?;
                let note = note.parse::<u8>().map_err(|_| ModelError::InvalidNote)?;
                if !(first..=last).contains(&note) {
                    return Err(ModelError::InvalidNote);
                }
                set_once(
                    &mut hammer_velocity_lift[usize::from(note - first)],
                    [bounded(soft, 0.0, 8.0)?, bounded(medium, 0.0, 8.0)?],
                    "hammer_velocity_lift",
                )?;
            }
            "felt_linear_n_per_m" if magic == KEYBOARD_MAGIC => {
                let [note, stiffness] = fields(value)?;
                let note = note.parse::<u8>().map_err(|_| ModelError::InvalidNote)?;
                if !(first..=last).contains(&note) {
                    return Err(ModelError::InvalidNote);
                }
                set_once(
                    &mut felt_linear[usize::from(note - first)],
                    bounded(stiffness, 0.0, 1e7)?,
                    "felt_linear_n_per_m",
                )?;
            }
            "felt" => {
                let [note, stiffness, damping] = fields(value)?;
                let note = note.parse::<u8>().map_err(|_| ModelError::InvalidNote)?;
                if !(first..=last).contains(&note) {
                    return Err(ModelError::InvalidNote);
                }
                let slot = &mut felt[usize::from(note - first)];
                if slot.is_some() {
                    return Err(ModelError::DuplicateField(format!("felt {note}")));
                }
                *slot = Some((bounded(stiffness, 1e8, 1e14)?, bounded(damping, 0.0, 1e9)?));
            }
            "string" => {
                if strings.len() >= P {
                    return Err(ModelError::InvalidNote);
                }
                strings.push(fields::<7>(value)?);
            }
            other => return Err(ModelError::UnknownField(other.to_owned())),
        }
    }
    let id = id.ok_or(ModelError::MissingField("instrument_id"))?;
    let gain = gain.ok_or(ModelError::MissingField("output_gain"))?;
    if let Some(counts) = &partial_counts {
        if counts
            .iter()
            .any(|count| !(1..=partials.len()).contains(count))
        {
            return Err(ModelError::InvalidModeCount);
        }
    } else if partials.len() > super::V1_DEFAULT_MODE_LIMIT {
        return Err(ModelError::InvalidModeCount);
    } else if let Some(ext) = partial_extension {
        let Some(&(base_t60, _)) = partials.first() else {
            return Err(ModelError::InvalidModeCount);
        };
        let anchor_order = partials.len() as f64;
        let anchor_weight = partials.last().map_or(1.0, |p| p.1);
        let anchor_denom =
            (1.0 + ((anchor_order - 1.0) / ext.rolloff_order).powi(2)).powf(0.5 * ext.rolloff_exp);
        for order in (partials.len() + 1)..=ext.max_order {
            let n = order as f64;
            let t60 = (base_t60 / n.powf(ext.t60_exp)).clamp(0.01, 120.0);
            let denom = (1.0 + ((n - 1.0) / ext.rolloff_order).powi(2)).powf(0.5 * ext.rolloff_exp);
            let weight = (anchor_weight * anchor_denom / denom).clamp(0.001, 4.0);
            partials.push((t60, weight));
        }
    }
    if strings.len() != P {
        return Err(ModelError::InvalidNote);
    }
    if unison_ports.is_some() && bridge_resistance.is_some() {
        return Err(ModelError::DuplicateField(
            "unison_bridge and unison_ports".into(),
        ));
    }
    let coupled = bridge_resistance.is_some() || unison_ports.is_some();
    if damper_return.iter().any(Option::is_some) && (!coupled || damper_clearance_lift.is_none()) {
        return Err(ModelError::MissingField(
            "coupled strings and damper clearance",
        ));
    }
    let compensate = bridge_compensation.unwrap_or(false);
    if compensate
        && (unloaded_tuning.is_none() || (board_stiffness.is_none() && stiffness_profile.is_none()))
    {
        return Err(ModelError::MissingField(
            "unloaded tuning and bridge springs",
        ));
    }
    if courses.iter().any(|group| group.is_empty() == coupled) {
        return Err(ModelError::MissingField(
            "complete course topology and unison_bridge",
        ));
    }
    if width.is_some() && !coupled {
        return Err(ModelError::MissingField("unison_bridge"));
    }
    let mut keys = Vec::with_capacity(strings.len());
    for (expected_note, [note, cents, stiffness, decay, strike, mass, speed]) in
        (first..=last).zip(strings)
    {
        let note: u8 = note.parse().map_err(|_| ModelError::InvalidNote)?;
        if note != expected_note {
            return Err(ModelError::InvalidNote);
        }
        let tuning_cents = bounded(cents, -100.0, 100.0)?;
        let inharmonicity = bounded(stiffness, 0.0, 0.1)?;
        let decay = bounded(decay, 0.01, 10.0)?;
        let strike_position_ratio = bounded(strike, 0.05, 0.45)?;
        let hammer_mass_kg = bounded(mass, 0.001, 0.03)?;
        let loudest_velocity_mps = bounded(speed, 0.13, 8.0)?;
        let unloaded_cents = unloaded_tuning
            .as_ref()
            .map_or(tuning_cents, |tuning| tuning[usize::from(note - first)]);
        let pitch = pitch_hz(note, unloaded_cents);
        let target = if compensate {
            pitch_hz(note, tuning_cents)
        } else {
            pitch
        };
        let timo_zeta = string_nonlinear.map_or(0.0, |n| {
            if note <= 54 {
                let x = f64::from(54 - note) / 33.0;
                n.timoshenko_zeta * x.powf(1.4)
            } else {
                0.0
            }
        });
        let ideal_string_hz =
            target * ((1.0 + timo_zeta * inharmonicity) / (1.0 + inharmonicity)).sqrt();
        let mut model = ModelPack {
            schema_version: MODEL_SCHEMA_VERSION,
            instrument_id: id.clone(),
            note,
            output_gain: gain,
            modes: [ModeSpec::default(); MAX_MODES],
            mode_count: 0,
        };
        let full = magic == KEYBOARD_MAGIC;
        let solver_rate = if full {
            rate.saturating_mul(moonlight_physics::unison::HAMMER_SUBSTEPS as u32)
        } else {
            rate
        };
        let pickup_guard = f64::from(rate) * 0.5 * NYQUIST_GUARD_RATIO;
        let solver_guard = f64::from(solver_rate) * 0.5 * NYQUIST_GUARD_RATIO;
        let mut radiating_count = 0;
        let count = partial_counts
            .as_ref()
            .map_or(partials.len(), |counts| counts[usize::from(note - first)]);
        let max_count = partial_extension
            .filter(|_| partial_counts.is_none())
            .and_then(|ext| {
                ext.max_partial_hz.map(|_| match note {
                    ..=35 => 28,
                    36..=47 => 36,
                    48..=59 => 36,
                    60..=65 => 36,
                    66..=71 => 28,
                    72..=77 => 20,
                    _ => 16,
                })
            })
            .map_or(count, |cap| count.min(cap));
        let extra_loss = low_order_loss
            .as_ref()
            .map_or(0.0, |values| values[usize::from(note - first)]);
        let visco_khz = partial_extension.map_or(0.0, |e| e.visco_khz);
        let adm_coupling = partial_extension.map_or(0.0, |e| e.admittance_coupling);
        let key_idx = usize::from(note - first);
        for (i, &(t60, amplitude)) in partials[..max_count].iter().enumerate() {
            let mut nominal = if timo_zeta > 0.0 {
                timoshenko_string_frequency(ideal_string_hz, i as u32 + 1, inharmonicity, timo_zeta)
            } else {
                rigid_string_frequency(ideal_string_hz, i as u32 + 1, inharmonicity)
            }
            .map_err(|_| ModelError::InvalidMode {
                index: i,
                reason: "invalid rigid-string partial",
            })?;
            let outside = |frequency_hz, guard| {
                frequency_hz >= guard
                    || (full
                        && courses[key_idx]
                            .iter()
                            .any(|c| c.exceeds_guard(frequency_hz, guard)))
            };
            if outside(nominal, solver_guard) {
                break;
            }
            // Add Euler-Bernoulli fourth-order viscoelastic internal bending loss (+2*eta*mu*d3y/dtdx2 -> ~f^2).
            let mut t60_seconds = t60 * decay;
            if visco_khz > 0.0 {
                let f_ratio = nominal / (1000.0 * visco_khz);
                let sigma_visc = f_ratio * f_ratio;
                let inv_t60 = 1.0 / t60_seconds + sigma_visc / 1000.0_f64.ln();
                t60_seconds = (1.0 / inv_t60).max(0.012);
            }
            // Presynthesis holomorphic nonlinear eigenvalue step (Guillaume 1999 / US 7,915,515 B2):
            // evaluated on the nominal unloaded mode before bridge spring compensation and local loss.
            if adm_coupling > 0.0 && !board_modes.is_empty() {
                let mut re_l = -1000.0_f64.ln() / t60_seconds;
                let mut im_l = std::f64::consts::TAU * nominal;
                let omega0 = im_l;
                let sigma0 = -re_l;
                let scale = adm_coupling * 0.025 / (1.0 + 0.12 * i as f64);
                let x_norm = f64::from(note.saturating_sub(KEYBOARD_FIRST)) / 87.0;
                let y_inf = 0.0022 * (0.65 + 0.70 * x_norm);
                for _ in 0..3 {
                    let w = im_l.max(10.0);
                    let mut yb_re = y_inf;
                    let mut yb_im = 0.0_f64;
                    for bm in &board_modes {
                        let phi = bm.bridge_shapes[key_idx];
                        if phi == 0.0 {
                            continue;
                        }
                        let wm = std::f64::consts::TAU * bm.frequency_hz;
                        let gm = 2.0 * 1000.0_f64.ln() / bm.t60_seconds;
                        let den_re = wm * wm - w * w;
                        let den_im = gm * w;
                        let den2 = den_re * den_re + den_im * den_im + 1.0e-6;
                        let coeff = phi * phi * w / bm.mass_kg;
                        yb_re += coeff * den_im / den2;
                        yb_im += coeff * den_re / den2;
                    }
                    let target_re = -sigma0 - scale * 180.0 * yb_re;
                    let df_ratio = (-scale * 0.18 * yb_im).clamp(-0.00046, 0.00046);
                    let target_im = omega0 * (1.0 + df_ratio);
                    re_l += 0.65 * (target_re - re_l);
                    im_l += 0.65 * (target_im - im_l);
                }
                if i > 0 {
                    let perturbed_hz = im_l / std::f64::consts::TAU;
                    if perturbed_hz > 10.0
                        && !outside(perturbed_hz, solver_guard)
                        && outside(perturbed_hz, pickup_guard) == outside(nominal, pickup_guard)
                    {
                        nominal = perturbed_hz;
                    }
                }
                let eff_sigma = (-re_l).clamp(0.05, 400.0);
                t60_seconds = (1000.0_f64.ln() / eff_sigma).clamp(0.015, 120.0);
            }
            // A common spring adds stiffness proportional to the squared port
            // shape. Infer that load from the fundamental's tuning adjustment.
            // Contact-only modes have no bridge port and keep their nominal pitch.
            let frequency_hz = if !compensate || outside(nominal, pickup_guard) {
                nominal
            } else if i == 0 {
                pitch
            } else {
                let slope = super::normalized_bridge_slope(i + 1, slope_limit.unwrap_or(1.0));
                let tuned =
                    (nominal * nominal + (pitch * pitch - target * target) * slope * slope).sqrt();
                if outside(tuned, pickup_guard) {
                    return Err(ModelError::InvalidMode {
                        index: i,
                        reason: "bridge compensation crosses the output guard",
                    });
                }
                tuned
            };
            // Add a nonnegative decay rate in dB/s before course and polarization ratios.
            let loss = extra_loss / (1.0 + (i as f64).powi(4));
            t60_seconds /= 1.0 + t60_seconds * loss / 60.0;
            if !outside(frequency_hz, pickup_guard) {
                radiating_count += 1;
            }
            model.modes[i] = ModeSpec {
                frequency_hz,
                t60_seconds,
                amplitude,
            };
            model.mode_count += 1;
        }
        let contact_only_modes = if radiating_count < model.mode_count {
            model.validate(solver_rate)?;
            let tail = &mut model.modes[radiating_count..model.mode_count];
            let contact_modes = tail.to_vec();
            tail.fill(ModeSpec::default());
            model.mode_count = radiating_count;
            contact_modes
        } else {
            Vec::new()
        };
        model.validate(rate)?;
        let index = usize::from(note - first);
        let strength = damper_strength[index].unwrap_or(1.0);
        if secondary_damper_ratio[index].is_some() && (!coupled || strength == 0.0) {
            return Err(ModelError::InvalidMode {
                index,
                reason: "secondary damper loss requires a damped key with coupled strings",
            });
        }
        if damper_return[index].is_some() && strength == 0.0 {
            return Err(ModelError::InvalidMode {
                index,
                reason: "damper return requires a damped key",
            });
        }
        keys.push(OctaveKey {
            contact_only_modes,
            courses: std::mem::take(&mut courses[index]),
            model,
            tuning_cents,
            inharmonicity,
            strike_position_ratio,
            hammer_mass_kg,
            loudest_velocity_mps,
            hammer_velocity_lift: hammer_velocity_lift[index].unwrap_or_default(),
            damper_strength: strength,
            secondary_damper_ratio: secondary_damper_ratio[index].unwrap_or(1.0),
            damper_return: damper_return[index],
            felt_coefficients: felt[index],
            felt_linear_stiffness_n_per_m: felt_linear[index].unwrap_or(0.0),
            felt_profile: felt_profile[index],
        });
    }
    if board_stiffness.is_some() && stiffness_profile.is_some() {
        return Err(ModelError::DuplicateField(
            "board_port_stiffness_n_per_m".into(),
        ));
    }
    let board = match (board_modes.is_empty(), board_resistance, board_gain) {
        (true, None, None) if board_stiffness.is_none() => None,
        (false, Some(port_resistance), Some(output_gain)) if coupled => Some(KeyboardBoard {
            modes: board_modes,
            hammer_radiation,
            port_resistance,
            port_stiffness_n_per_m: board_stiffness,
            port_stiffness_profile_n_per_m: stiffness_profile,
            slope_limit: slope_limit.unwrap_or(1.0),
            midpoint_pickup: midpoint_pickup.unwrap_or(false),
            output_gain,
            synthesis: soundboard_synthesis,
            duplex: duplex_scale,
            spatial: cabinet_spatial,
            impact: impact_transient,
        }),
        _ => {
            return Err(ModelError::MissingField(
                "board_mode, board_ports, board_output_gain and course topology",
            ))
        }
    };
    if magic == KEYBOARD_MAGIC
        && (board.is_none() || felt.contains(&None) || damper_strength.contains(&None))
    {
        return Err(ModelError::MissingField(
            "full keyboard requires shared board, felt and damper mappings",
        ));
    }
    Ok(PhysicalKeyboard {
        board,
        keys,
        contact_static_compliance: contact_static_compliance.unwrap_or(false),
        bridge_slope_pickup: bridge_slope_pickup.unwrap_or(false),
        bridge_resistance,
        unison_ports,
        unison_width: width.unwrap_or(1.0),
        damper_clearance_lift,
        string_nonlinear,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    const MODEL: &str = include_str!("../../../fixtures/physical-octave/middle-octave.mlpiano");

    #[test]
    fn hammer_radiation_requires_a_complete_rate_safe_bounded_keyboard_projection() {
        let base = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let shapes = ["-0.5"; KEYBOARD_PORTS].join(",");
        let row = format!("\nhammer_radiation_mode=22000,0.12,0.0002,-0.0001,{shapes}\n");
        let parse = |extra: &str, rate| parse_physical_keyboard(&format!("{base}{extra}"), rate);
        let pack = parse(&row, 48_000).unwrap();
        let modes = pack.board.unwrap().hammer_radiation;
        assert_eq!(modes.len(), 1);
        assert_eq!(modes[0].hammer_shapes, [-0.5; KEYBOARD_PORTS]);
        assert!(parse_rigid_octave(&format!("{MODEL}{row}"), 48_000).is_err());
        assert!(parse(&row, 44_100).is_err());
        for bad in [
            row.replace("22000", "NaN"),
            row.replace("0.12", "0"),
            row.replace("-0.0001", "-0.002"),
            row.replace("-0.5", "1.1"),
            row.replacen(",-0.5", "", 1),
            row.replace(&shapes, &format!("{shapes},0")),
        ] {
            assert!(parse(&bad, 48_000).is_err());
        }
        assert!(parse(&row.repeat(64), 48_000).is_ok());
        assert!(matches!(
            parse(&row.repeat(65), 48_000),
            Err(ModelError::InvalidModeCount)
        ));
    }

    #[test]
    fn keyboard_bridge_profile_has_exactly_one_bounded_value_per_key() {
        let base = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let scalar = "board_port_stiffness_n_per_m=50";
        let values = (1..=KEYBOARD_PORTS)
            .map(|n| n.to_string())
            .collect::<Vec<_>>()
            .join(",");
        let profile = format!("board_port_stiffness_profile_n_per_m={values}");
        let parse =
            |replacement: &str| parse_physical_keyboard(&base.replace(scalar, replacement), 48_000);
        let original = parse(scalar).unwrap().board.unwrap();
        assert_eq!(original.port_stiffness_n_per_m, Some(50.0));
        assert!(original.port_stiffness_profile_n_per_m.is_none());
        assert_eq!(original.slope_limit, 1.0);
        let board = parse(&format!("{profile}\nboard_slope_limit=4"))
            .unwrap()
            .board
            .unwrap();
        assert_eq!(board.slope_limit, 4.0);
        assert!(board.port_stiffness_n_per_m.is_none());
        assert_eq!(
            board.port_stiffness_profile_n_per_m.unwrap(),
            std::array::from_fn(|i| (i + 1) as f64)
        );
        for invalid in [
            format!("{scalar}\n{profile}"),
            format!("{profile}\n{scalar}"),
            format!("{profile}\n{profile}"),
            format!("{profile},89"),
            profile.replace(",88", ""),
            profile.replace(",53,", ",NaN,"),
            profile.replace(",53,", ",0,"),
            profile.replace(",53,", ",10000001,"),
            "board_slope_limit=4\nboard_slope_limit=4".into(),
            "board_slope_limit=inf".into(),
            "board_slope_limit=0.99".into(),
            "board_slope_limit=24.01".into(),
        ] {
            assert!(parse(&invalid).is_err(), "accepted {invalid}");
        }
        for extra in [profile.as_str(), "board_slope_limit=2"] {
            assert!(matches!(
                parse_rigid_octave(&format!("{MODEL}\n{extra}"), 48_000),
                Err(ModelError::UnknownField(_))
            ));
        }
    }

    #[test]
    fn midpoint_board_pickup_is_opt_in_and_keyboard_only() {
        let base = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let field = "\nboard_pickup=midpoint-velocity-v1\n";
        let parse = |extra: &str| parse_physical_keyboard(&format!("{base}{extra}"), 48_000);
        assert!(!parse("").unwrap().board.unwrap().midpoint_pickup);
        assert!(parse(field).unwrap().board.unwrap().midpoint_pickup);
        assert!(parse(&field.repeat(2)).is_err());
        assert!(parse("\nboard_pickup=unspecified\n").is_err());
        assert!(parse_rigid_octave(&format!("{MODEL}{field}"), 48_000).is_err());
    }

    #[test]
    fn bridge_slope_pickup_is_opt_in_and_keyboard_only() {
        let base = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let field = "\ndirect_pickup=bridge-slope-v1\n";
        let text = format!("{base}{field}");
        assert!(
            !parse_physical_keyboard(base, 48_000)
                .unwrap()
                .bridge_slope_pickup
        );
        assert!(
            parse_physical_keyboard(&text, 48_000)
                .unwrap()
                .bridge_slope_pickup
        );
        assert!(matches!(
            parse_physical_keyboard(&format!("{text}{field}"), 48_000),
            Err(ModelError::DuplicateField(_))
        ));
        assert!(matches!(
            parse_physical_keyboard(&format!("{base}\ndirect_pickup=unknown\n"), 48_000),
            Err(ModelError::UnknownField(_))
        ));
        assert!(matches!(
            parse_rigid_octave(&format!("{MODEL}{field}"), 48_000),
            Err(ModelError::UnknownField(_))
        ));
        assert!(
            parse_physical_keyboard(&text.replace("partial=6,1", "partial=6,-1"), 48_000).is_err()
        );
    }

    #[test]
    fn full_keyboard_contact_discretization_is_explicit_and_optional() {
        let base = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        assert!(
            !parse_physical_keyboard(base, 48_000)
                .unwrap()
                .contact_static_compliance
        );
        for (name, enabled) in [("fixed-mass-v1", false), ("static-compliance-v1", true)] {
            let field = format!("\ncontact_only_discretization={name}\n");
            let text = format!("{base}{field}");
            assert_eq!(
                parse_physical_keyboard(&text, 48_000)
                    .unwrap()
                    .contact_static_compliance,
                enabled
            );
            assert!(matches!(
                parse_physical_keyboard(&(text + &field), 48_000),
                Err(ModelError::DuplicateField(_))
            ));
        }
        assert!(matches!(
            parse_physical_keyboard(
                &format!("{base}\ncontact_only_discretization=unknown\n"),
                48_000
            ),
            Err(ModelError::InvalidContactDiscretization(_))
        ));
    }
    #[test]
    fn extra_loss_is_local_to_the_key_and_falls_off_with_order() {
        let base = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let parse = |values: &str| {
            parse_physical_keyboard(
                &format!("{base}\nlow_order_loss_db_per_s={values}\n"),
                48_000,
            )
        };
        let values = ["0"; KEYBOARD_PORTS].join(",");
        let original = parse_physical_keyboard(base, 48_000).unwrap();
        let zero = parse(&values).unwrap();
        let mut losses = ["0"; KEYBOARD_PORTS];
        losses[60 - 21] = "30";
        losses[108 - 21] = "60";
        let loaded = parse(&losses.join(",")).unwrap();
        for ((base, flat), changed) in original.keys().iter().zip(zero.keys()).zip(loaded.keys()) {
            assert_eq!(base.model.modes, flat.model.modes);
            assert_eq!(base.contact_only_modes, flat.contact_only_modes);
            let extra = match base.model.note {
                60 => 30.0,
                108 => 60.0,
                _ => 0.0,
            };
            let before = base.model.modes[..base.model.mode_count]
                .iter()
                .chain(&base.contact_only_modes);
            let after = changed.model.modes[..changed.model.mode_count]
                .iter()
                .chain(&changed.contact_only_modes);
            assert_eq!(before.clone().count(), after.clone().count());
            for (i, (a, b)) in before.zip(after).enumerate() {
                assert_eq!(a.frequency_hz, b.frequency_hz);
                assert_eq!(a.amplitude, b.amplitude);
                let delta = 60.0 / b.t60_seconds - 60.0 / a.t60_seconds;
                assert!((delta - extra / (1.0 + (i as f64).powi(4))).abs() < 1e-10);
            }
        }
        for invalid in [
            values.replacen('0', "-1", 1),
            values.replacen('0', "60.01", 1),
            values.replacen('0', "NaN", 1),
            values[2..].to_owned(),
            format!("{values},0"),
            format!("{values}\nlow_order_loss_db_per_s={values}"),
        ] {
            assert!(parse(&invalid).is_err());
        }
        assert!(parse_rigid_octave(
            &format!("{MODEL}\nlow_order_loss_db_per_s={values}"),
            48_000
        )
        .is_err());
    }

    #[test]
    fn full_keyboard_requires_explicit_bounded_counts_for_extended_orders() {
        let base = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let extra = "partial=0.3,1\n".repeat(MAX_MODES - 16);
        let pack = format!("{base}\n{extra}");
        assert!(parse_physical_keyboard(&pack, 48_000).is_err());
        let mut counts = ["16"; 88];
        counts[0] = "96";
        counts[2] = "32";
        counts[3] = "33";
        let extended = format!("{pack}partial_counts={}\n", counts.join(","));
        let keyboard = parse_physical_keyboard(&extended, 48_000).unwrap();
        assert_eq!(keyboard.keys()[0].model.mode_count, 96);
        assert_eq!(keyboard.keys()[1].model.mode_count, 16);
        assert_eq!(keyboard.keys()[2].model.mode_count, 32);
        assert_eq!(keyboard.keys()[3].model.mode_count, 33);
        for invalid in ["0", "97", "NaN"] {
            counts[0] = invalid;
            assert!(parse_physical_keyboard(
                &format!("{pack}partial_counts={}", counts.join(",")),
                48_000
            )
            .is_err());
        }
        assert!(parse_physical_keyboard(&format!("{extended}partial=0.3,1\n"), 48_000).is_err());
        counts[0] = "33";
        let short = "partial=0.3,1\n".repeat(16);
        assert!(parse_physical_keyboard(
            &format!("{base}\n{short}partial_counts={}", counts.join(",")),
            48_000
        )
        .is_err());
    }
    #[test]
    fn full_keyboard_bounds_encoded_bytes_before_parsing() {
        let mut text =
            include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano").to_string();
        text.push_str("\n#");
        text.push_str(&" ".repeat(crate::KEYBOARD_PACK_MAX_BYTES - text.len()));
        assert!(parse_physical_keyboard(&text, 48_000).is_ok());
        text.push(' ');
        assert_eq!(
            parse_physical_keyboard(&text, 48_000).unwrap_err(),
            ModelError::KeyboardPackTooLarge
        );
    }
    #[test]
    fn secondary_damper_ratio_requires_a_damped_coupled_key() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let parse = |row: &str| {
            parse_physical_keyboard(&format!("{text}\nsecondary_damper_ratio={row}"), 48_000)
        };
        let pack = parse("60,0.35").unwrap();
        assert_eq!(pack.keys()[60 - 21].secondary_damper_ratio, 0.35);
        assert_eq!(pack.keys()[59 - 21].secondary_damper_ratio, 1.);
        for valid in ["21,1", "89,0.1"] {
            assert!(parse(valid).is_ok());
        }
        for invalid in [
            "20,0.25",
            "109,0.4",
            "90,0.5",
            "60,0.09",
            "60,1.01",
            "60,NaN",
            "60,inf",
            "60,0.5,0.4",
            "60,0.3\nsecondary_damper_ratio=60,0.4",
        ] {
            assert!(parse(invalid).is_err(), "{invalid}");
        }
    }

    #[test]
    fn damper_return_is_optional_bounded_and_only_applies_to_damped_keys() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let parse = |rows: &str| parse_physical_keyboard(&format!("{text}\n{rows}"), 48_000);
        let pack = parse("damper_return=60,0.06,0.87\ndamper_return=89,1,0.1").unwrap();
        assert_eq!(pack.keys()[59 - 21].damper_return, None);
        assert_eq!(
            pack.keys()[60 - 21].damper_return,
            Some(DamperReturn {
                gap_ratio: 0.06,
                coverage: 0.87
            })
        );
        for row in [
            "20,0.1,1",
            "109,0.1,1",
            "90,0.1,1",
            "60,0.1",
            "60,0.1,1,1",
            "60,0,1",
            "60,1.01,1",
            "60,NaN,1",
            "60,0.1,0.09",
            "60,0.1,1.51",
            "60,0.1,inf",
            "60,0.1,1\ndamper_return=60,0.06,0.87",
        ] {
            assert!(parse(&format!("damper_return={row}")).is_err(), "{row}");
        }
        let legacy = text
            .replace("\r\n", "\n")
            .replace("damper_clearance_lift=0.75\n", "");
        let field = "\ndamper_return=60,0.06,1\n";
        assert!(parse_physical_keyboard(&format!("{legacy}{field}"), 48_000).is_err());
        assert!(parse_rigid_octave(&format!("{MODEL}{field}"), 48_000).is_err());
    }

    #[test]
    fn full_keyboard_clearance_is_optional_and_bounded() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let normalized = text.replace("\r\n", "\n");
        let legacy = normalized.replace("damper_clearance_lift=0.75\n", "");
        assert_eq!(
            parse_physical_keyboard(&legacy, 48_000)
                .unwrap()
                .damper_clearance_lift,
            None
        );
        assert_eq!(
            parse_physical_keyboard(text, 48_000)
                .unwrap()
                .damper_clearance_lift,
            Some(0.75)
        );
        for invalid in ["0", "1.1", "NaN"] {
            let pack = format!("{legacy}damper_clearance_lift={invalid}\n");
            assert!(parse_physical_keyboard(&pack, 48_000).is_err());
        }
        assert!(
            parse_physical_keyboard(&format!("{text}damper_clearance_lift=1\n"), 48_000).is_err()
        );
    }
    #[test]
    fn hammer_velocity_lift_is_optional_bounded_and_key_specific() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let input = format!("{text}\nhammer_velocity_lift=60,6.5,8\n");
        let pack = parse_physical_keyboard(&input, 48_000).unwrap();
        for key in pack.keys() {
            assert_eq!(
                key.hammer_velocity_lift,
                if key.model.note == 60 {
                    [6.5, 8.0]
                } else {
                    [0.; 2]
                }
            );
        }
        for invalid in [
            "60,0,0", "20,1,1", "109,0,0", "40,-1,7", "55,0,8.1", "55,NaN,1", "55,1",
        ] {
            assert!(parse_physical_keyboard(
                &format!("{input}hammer_velocity_lift={invalid}"),
                48_000
            )
            .is_err());
        }
        assert!(
            parse_rigid_octave(&format!("{MODEL}\nhammer_velocity_lift=60,2,2"), 48_000).is_err()
        );
    }

    #[test]
    fn optional_linear_felt_maps_only_the_authored_note() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let input = format!("{text}\nfelt_linear_n_per_m=107,650000\n");
        let pack = parse_physical_keyboard(&input, 48_000).unwrap();
        for key in pack.keys() {
            assert_eq!(
                key.felt_linear_stiffness_n_per_m,
                if key.model.note == 107 { 650000.0 } else { 0.0 }
            );
        }
        for invalid in ["107,0", "109,1", "96,-1", "96,1e8", "96,NaN"] {
            assert!(parse_physical_keyboard(
                &format!("{input}felt_linear_n_per_m={invalid}"),
                48_000
            )
            .is_err());
        }
    }

    #[test]
    fn full_keyboard_requires_all_physical_mappings_and_filters_ultrasonic_partials() {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        for rate in [44_100, 48_000, 96_000] {
            let pack = parse_physical_keyboard(text, rate).unwrap();
            assert_eq!(pack.keys().len(), 88);
            for (note, key) in (21..=108).zip(pack.keys()) {
                assert_eq!(key.model.note, note);
                assert_eq!(
                    key.courses.len(),
                    if note <= 32 {
                        1
                    } else if note <= 51 {
                        2
                    } else {
                        3
                    }
                );
                assert_eq!(key.damper_strength > 0.0, note < 90);
                assert!(key.model.modes[..key.model.mode_count]
                    .iter()
                    .all(|mode| mode.frequency_hz < f64::from(rate) * 0.5 * NYQUIST_GUARD_RATIO));
            }
            let solver_rate = rate * moonlight_physics::unison::HAMMER_SUBSTEPS as u32;
            let high = parse_physical_keyboard(text, solver_rate).unwrap();
            for (key, reference) in pack.keys().iter().zip(high.keys()) {
                let visible = key.model.mode_count;
                assert_eq!(
                    &key.model.modes[..visible],
                    &reference.model.modes[..visible]
                );
                assert_eq!(
                    key.contact_only_modes,
                    reference.model.modes[visible..reference.model.mode_count]
                );
            }
            assert!(pack.keys()[0].contact_only_modes.is_empty());
            assert!(!pack.keys()[87].contact_only_modes.is_empty());
            assert!(pack.keys()[87].model.mode_count < pack.keys()[0].model.mode_count);
            assert_eq!(pack.board.unwrap().port_resistance.len(), 88);
        }
        for prefix in [
            "course=21,",
            "felt=108,",
            "damper=90,",
            "string=32,",
            "board_ports=",
        ] {
            let damaged = text
                .lines()
                .filter(|line| !line.starts_with(prefix))
                .collect::<Vec<_>>()
                .join("\n");
            assert!(
                parse_physical_keyboard(&damaged, 48_000).is_err(),
                "{prefix}"
            );
        }
        assert!(parse_physical_keyboard(&format!("{text}unison_bridge=1.0\n"), 48_000).is_err());
        assert!(parse_rigid_octave(text, 48_000).is_err());
    }

    #[test]
    fn course_topology_is_explicit_and_complete() {
        let text = include_str!("../../../fixtures/physical-octave/unison-octave.mlpiano");
        let pack = parse_rigid_octave(text, 48000).unwrap();
        assert_eq!(
            pack.keys()
                .iter()
                .map(|k| k.courses.len())
                .collect::<Vec<_>>(),
            [1, 2, 2, 2, 2, 3, 3, 3, 3, 3, 3, 3, 3]
        );
        for damaged in [
            text.replace("unison_bridge=0.072", ""),
            text.lines()
                .filter(|l| !l.starts_with("course=60,"))
                .collect::<Vec<_>>()
                .join("\n"),
            format!(
                "{}\n{}",
                text,
                text.lines().find(|l| l.starts_with("course=72,")).unwrap()
            ),
        ] {
            assert!(parse_rigid_octave(&damaged, 48000).is_err());
        }
    }

    #[test]
    fn compensation_removes_the_projected_spring_load_from_radiating_modes_only() {
        let base = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let plain = base
            .lines()
            .filter(|s| !s.starts_with("unloaded_tuning_cents="))
            .collect::<Vec<_>>()
            .join("\n");
        let law = "bridge_compensation=partial-stiffness-v1";
        let trial = format!("{base}\nboard_slope_limit=4\n{law}");
        let original = parse_physical_keyboard(&plain, 48_000).unwrap();
        let uniform = parse_physical_keyboard(base, 48_000).unwrap();
        let revised = parse_physical_keyboard(&trial, 48_000).unwrap();
        let mut contacts = 0;
        for ((before, flat), after) in original
            .keys()
            .iter()
            .zip(uniform.keys())
            .zip(revised.keys())
        {
            assert_eq!(before.target_pitch_hz(), after.target_pitch_hz());
            assert_eq!(before.model.mode_count, after.model.mode_count);
            assert_eq!(before.contact_only_modes, after.contact_only_modes);
            contacts += after.contact_only_modes.len();
            let fundamental = after.model.modes[0].frequency_hz;
            assert!((fundamental - flat.model.modes[0].frequency_hz).abs() < 1e-10);
            let offset = fundamental.powi(2) - before.target_pitch_hz().powi(2);
            for i in 0..after.model.mode_count {
                let a = before.model.modes[i];
                let b = after.model.modes[i];
                let n2 = ((i + 1) * (i + 1)) as f64;
                let expected = a.frequency_hz.powi(2) + offset * n2 / (1. + (n2 - 1.) / 16.);
                assert!((b.frequency_hz.powi(2) - expected).abs() < 1e-12 * expected);
                assert_eq!(a.amplitude, b.amplitude);
                assert_eq!(a.t60_seconds, b.t60_seconds);
            }
        }
        assert!(contacts > 0);
        let no_spring = trial
            .lines()
            .filter(|s| !s.starts_with("board_port_stiffness_n_per_m="))
            .collect::<Vec<_>>()
            .join("\n");
        for bad in [
            no_spring,
            format!("{plain}\n{law}"),
            format!("{trial}\n{law}"),
            format!("{base}\nbridge_compensation=unknown"),
        ] {
            assert!(parse_physical_keyboard(&bad, 48_000).is_err());
        }
        assert!(parse_rigid_octave(&format!("{MODEL}\n{law}"), 48_000).is_err());
    }

    #[test]
    fn bridge_load_compensation_keeps_the_acoustic_pitch_target() {
        let pack = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano")
            .lines()
            .filter(|line| !line.starts_with("unloaded_tuning_cents="))
            .collect::<Vec<_>>()
            .join("\n");
        let base = parse_physical_keyboard(&pack, 48_000).unwrap();
        let mut cents: Vec<_> = base
            .keys()
            .iter()
            .map(|k| k.tuning_cents.to_string())
            .collect();
        let index = usize::from(60 - KEYBOARD_FIRST);
        cents[index] = (base.keys()[index].tuning_cents - 20.0).to_string();
        let field = format!("unloaded_tuning_cents={}", cents.join(","));
        let text = format!("{pack}\n{field}");
        let candidate = parse_physical_keyboard(&text, 48_000).unwrap();
        for (i, (before, after)) in base.keys().iter().zip(candidate.keys()).enumerate() {
            assert_eq!(before.target_pitch_hz(), after.target_pitch_hz());
            let ratio = after.model.modes[0].frequency_hz / before.model.modes[0].frequency_hz;
            let difference = 1200.0 * ratio.log2();
            assert!((difference - if i == index { -20.0 } else { 0.0 }).abs() < 1e-9);
        }
        assert!(parse_physical_keyboard(&format!("{text}\n{field}"), 48_000).is_err());
        assert!(
            parse_physical_keyboard(&format!("{pack}\nunloaded_tuning_cents=0"), 48_000).is_err()
        );
        cents[index] = "NaN".into();
        assert!(parse_physical_keyboard(
            &format!("{pack}\nunloaded_tuning_cents={}", cents.join(",")),
            48_000
        )
        .is_err());
    }

    #[test]
    fn board_models_require_complete_ports_and_rate_safe_modes() {
        let text = include_str!("../../../fixtures/physical-octave/board-octave.mlpiano");
        let parsed = parse_rigid_octave(text, 48_000).unwrap();
        let board = parsed.board.unwrap();
        assert!(board.port_stiffness_n_per_m.is_none());
        let elastic = format!("{text}\nboard_port_stiffness_n_per_m=500\n");
        assert_eq!(
            parse_rigid_octave(&elastic, 48_000)
                .unwrap()
                .board
                .unwrap()
                .port_stiffness_n_per_m,
            Some(500.0)
        );
        for invalid in ["0", "-1", "NaN", "10000001"] {
            assert!(parse_rigid_octave(
                &format!("{text}\nboard_port_stiffness_n_per_m={invalid}"),
                48_000
            )
            .is_err());
        }
        assert!(parse_rigid_octave(
            &format!("{elastic}\nboard_port_stiffness_n_per_m=500"),
            48_000
        )
        .is_err());
        assert_eq!(board.modes.len(), 10);
        assert_eq!(board.port_resistance.len(), 13);
        for field in [
            "board_mode=",
            "board_ports=",
            "board_output_gain=",
            "unison_bridge=",
        ] {
            let partial = text
                .lines()
                .filter(|l| !l.starts_with(field))
                .collect::<Vec<_>>()
                .join("\n");
            assert!(parse_rigid_octave(&partial, 48000).is_err());
        }
        for damaged in [
            text.replace("board_mode=148,", "board_mode=24000,"),
            text.replace("board_ports=0.75,", "board_ports=-0.1,"),
            text.replace("board_ports=0.75,", "board_ports="),
        ] {
            assert!(parse_rigid_octave(&damaged, 48_000).is_err());
        }
    }

    #[test]
    fn tuning_and_guard_follow_each_key_at_multiple_rates() {
        for rate in [8000, 44100, 48000, 96000] {
            let octave = parse_rigid_octave(MODEL, rate).unwrap();
            assert_eq!(octave.keys().len(), 13);
            for key in octave.keys() {
                let model = &key.model;
                let target = 440.0
                    * 2.0_f64
                        .powf((f64::from(model.note) - 69.0 + key.tuning_cents / 100.0) / 12.0);
                assert!((1200.0 * (model.modes[0].frequency_hz / target).log2()).abs() < 1e-9);
                for (i, mode) in model.modes[..model.mode_count].iter().enumerate() {
                    let n = (i + 1) as f64;
                    let expected = target
                        * n
                        * ((1.0 + n * n * key.inharmonicity) / (1.0 + key.inharmonicity)).sqrt();
                    assert!((mode.frequency_hz - expected).abs() < 1e-9);
                    assert!(mode.frequency_hz < f64::from(rate) * 0.5 * NYQUIST_GUARD_RATIO);
                }
            }
            assert_eq!(
                octave.keys()[12].model.mode_count,
                if rate == 8000 { 7 } else { 8 }
            );
        }
    }
    #[test]
    fn malformed_topology_and_nonfinite_parameters_are_rejected() {
        for variant in [
            MODEL.replace("string=61,", "string=60,"),
            MODEL.replace("felt=72,", "felt=60,"),
            format!("{MODEL}\nfelt=59,1e11,3e6"),
            MODEL.replace("felt=60,100000000000.00,", "felt=60,inf,"),
            MODEL.replace("string=72,", "#string=72,"),
            MODEL.replace("0.00800000", "NaN"),
            MODEL.replace("partial=6.5,1", "partial=6.5,1,1"),
        ] {
            assert!(parse_rigid_octave(&variant, 48_000).is_err());
        }
    }

    #[test]
    fn felt_profile_supports_optional_progressive_inner_core_fields() {
        let base = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let parsed = parse_physical_keyboard(base, 48_000).unwrap();
        let c4 = parsed.keys()[usize::from(60 - KEYBOARD_FIRST)]
            .felt_profile
            .unwrap();
        assert_eq!(c4.core_onset_mm, c4.core_onset_mm);
        let legacy = base
            .lines()
            .filter(|l| !l.starts_with("felt_profile=60,"))
            .collect::<Vec<_>>()
            .join("\n");
        let p11 = format!("{legacy}\nfelt_profile=60,0,0,0,0.33,60,0.28,0.012,2.8,2000,0.18\n");
        let k11 = parse_physical_keyboard(&p11, 48_000).unwrap().keys()
            [usize::from(60 - KEYBOARD_FIRST)]
        .felt_profile
        .unwrap();
        assert_eq!(k11.core_onset_mm, 0.0);
        assert_eq!(k11.core_k4_n_per_m4, 0.0);
        let p13 = format!(
            "{legacy}\nfelt_profile=60,0,0,0,0.33,60,0.28,0.012,2.8,2000,0.18,0.44,5.5e15\n"
        );
        let k13 = parse_physical_keyboard(&p13, 48_000).unwrap().keys()
            [usize::from(60 - KEYBOARD_FIRST)]
        .felt_profile
        .unwrap();
        assert!((k13.core_onset_mm - 0.44).abs() < 1e-12);
        assert!((k13.core_k4_n_per_m4 - 5.5e15).abs() < 1e3);
        for bad in [
            format!("{legacy}\nfelt_profile=60,0,0,0,0.33,60,0.28,0.012,2.8,2000,0.18,3.1,1e15\n"),
            format!("{legacy}\nfelt_profile=60,0,0,0,0.33,60,0.28,0.012,2.8,2000,0.18,-0.1,1e15\n"),
            format!("{legacy}\nfelt_profile=60,0,0,0,0.33,60,0.28,0.012,2.8,2000,0.18,0.4,1e21\n"),
            format!("{legacy}\nfelt_profile=60,0,0,0,0.33,60,0.28,0.012,2.8,2000,0.18,0.4\n"),
        ] {
            assert!(parse_physical_keyboard(&bad, 48_000).is_err(), "{bad}");
        }
    }
}
