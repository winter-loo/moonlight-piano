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
    midpoint_pickup: bool,
    gain: f64,
    dissipated: f64,
    coupling: unison::CouplingControl,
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

fn compile_group<const N: usize>(
    key: &moonlight_model::OctaveKey,
    rate: u32,
    bridge: f64,
    damper_clearance_lift: Option<f64>,
    contact_static_compliance: bool,
    bridge_slope_pickup: bool,
    slope_limit: f64,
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
    for (i, mode) in key.model.modes[..key.model.mode_count]
        .iter()
        .chain(&key.contact_only_modes)
        .enumerate()
    {
        let radiates = i < key.model.mode_count;
        let guard_rate = if radiates { f64::from(rate) } else { 1.0 / h };
        let shape = (std::f64::consts::PI * (i + 1) as f64 * key.strike_position_ratio).sin();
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
            UnisonPartial::with_width_range(axes, mode.frequency_hz, h, bridge)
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
    let bridge_inverse_mass = partials
        .iter()
        .map(|p| p.bridge_shape * p.bridge_shape * p.model.bridge_inverse_mass_per_kg())
        .sum();
    Ok(unison::StringGroup {
        partials: partials.into_boxed_slice(),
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
                action.hammer_velocity_lift = key.hammer_velocity_lift;
                action.has_damper = key.damper_strength > 0.0;
                let clearance = octave.damper_clearance_lift;
                let compliance = octave.contact_static_compliance;
                let pickup = octave.bridge_slope_pickup;
                let limit = octave.board.as_ref().map_or(1.0, |board| board.slope_limit);
                let group = match key.courses.len() {
                    1 => unison::Courses::Single(compile_group(
                        key, rate, bridge, clearance, compliance, pickup, limit,
                    )?),
                    2 => unison::Courses::Double(compile_group(
                        key, rate, bridge, clearance, compliance, pickup, limit,
                    )?),
                    3 => unison::Courses::Triple(compile_group(
                        key, rate, bridge, clearance, compliance, pickup, limit,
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
        Some((0..count).map(move |i| match group {
            Courses::Single(g) => g.partials[i].model.coordinate_energies_j().iter().sum(),
            Courses::Double(g) => g.partials[i].model.coordinate_energies_j().iter().sum(),
            Courses::Triple(g) => g.partials[i].model.coordinate_energies_j().iter().sum(),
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
                        unison::Courses::Single(g) => std::mem::size_of_val(g.partials.as_ref()),
                        unison::Courses::Double(g) => std::mem::size_of_val(g.partials.as_ref()),
                        unison::Courses::Triple(g) => std::mem::size_of_val(g.partials.as_ref()),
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
            )
        };
        assert!(compile(f64::NAN).is_err());
        let original = compile(1.0).unwrap();
        let mut group = compile(4.0).unwrap();
        let impulse = 0.00003;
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
            )
            .unwrap();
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
}
