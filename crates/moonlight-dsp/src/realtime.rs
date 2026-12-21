//! Allocation-free render closure. Also compiled independently without std by CI.
//! Host-owned event/output slices are borrowed, never queued or retained.
#![forbid(unsafe_code)]

pub const MODE_CAPACITY: usize = 24;
pub const MAX_BLOCK_FRAMES: usize = 16_384;
pub const MAX_EVENTS_PER_BLOCK: usize = 256;
pub use moonlight_physics::unison::HAMMER_SUBSTEPS;
const CONTACT_ITERATIONS: usize = 32;

/// Prototype physical parameters. These are independently chosen, not measured
/// piano parameters. Exponents are fixed at p=3 and q=2 in this solver.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct HammerParameters {
    pub mass_kg: f64,
    pub stiffness_newtons_per_cubic_meter: f64,
    pub damping_newton_seconds_per_cubic_meter: f64,
    pub modal_mass_kg: f64,
    pub strike_position_ratio: f64,
    pub softest_midi_velocity_mps: f64,
    pub loudest_velocity_mps: f64,
}

impl Default for HammerParameters {
    fn default() -> Self {
        Self {
            mass_kg: 0.008,
            stiffness_newtons_per_cubic_meter: 100_000_000_000.0,
            damping_newton_seconds_per_cubic_meter: 3_000_000.0,
            modal_mass_kg: 0.02,
            strike_position_ratio: 1.0 / 7.0,
            softest_midi_velocity_mps: 0.12,
            loudest_velocity_mps: 5.0,
        }
    }
}

impl HammerParameters {
    pub(crate) fn solve_contact(
        &self,
        compression_before: f64,
        free_compression: f64,
        compliance: f64,
        step_seconds: f64,
        linear_n_per_m: f64,
    ) -> f64 {
        // H(delta) is monotone. Since delta(F)=a-bF with b>0, the
        // residual F-max(0,H(a-bF)) is strictly increasing. This bracket
        // follows directly; no unbounded search or convergence loop.
        let mut low: f64 = 0.0;
        let mut high = self
            .contact_force(
                compression_before,
                free_compression,
                step_seconds,
                linear_n_per_m,
            )
            .max(0.0);
        let resolution = high / (1_u64 << CONTACT_ITERATIONS) as f64;
        // The clipped law H(F) decreases with trial force, so H(high)
        // is a lower bound and H(low) an upper bound. In the normal
        // compliant contact regime these enclosures contract rapidly.
        for _ in 0..3 {
            low = low.max(
                self.contact_force(
                    compression_before,
                    free_compression - compliance * high,
                    step_seconds,
                    linear_n_per_m,
                )
                .max(0.0),
            );
            high = high.min(
                self.contact_force(
                    compression_before,
                    free_compression - compliance * low,
                    step_seconds,
                    linear_n_per_m,
                )
                .max(0.0),
            );
            if high - low <= resolution {
                break;
            }
        }
        for _ in 0..CONTACT_ITERATIONS {
            if high - low <= resolution {
                break;
            }
            let middle = 0.5 * (low + high);
            let compression_after = free_compression - compliance * middle;
            let candidate = self
                .contact_force(
                    compression_before,
                    compression_after,
                    step_seconds,
                    linear_n_per_m,
                )
                .max(0.0);
            if middle < candidate {
                low = middle;
            } else {
                high = middle;
            }
        }
        0.5 * (low + high)
    }

    fn contact_force(
        &self,
        before: f64,
        after: f64,
        step_seconds: f64,
        linear_n_per_m: f64,
    ) -> f64 {
        self.elastic_gradient(before, after, linear_n_per_m)
            + self.damping_force(before, after, step_seconds)
    }

    pub(crate) fn elastic_gradient(&self, before: f64, after: f64, linear_n_per_m: f64) -> f64 {
        let a = before.max(0.0);
        let b = after.max(0.0);
        let coefficient = 0.25 * self.stiffness_newtons_per_cubic_meter;
        if before >= 0.0 && after >= 0.0 {
            coefficient * (a + b) * (a * a + b * b) + 0.5 * linear_n_per_m * (a + b)
        } else if a > 0.0 {
            coefficient * a * a * a * (a / (before - after))
                + 0.5 * linear_n_per_m * a * (a / (before - after))
        } else if b > 0.0 {
            coefficient * b * b * b * (b / (after - before))
                + 0.5 * linear_n_per_m * b * (b / (after - before))
        } else {
            0.0
        }
    }

    pub(crate) fn damping_force(&self, before: f64, after: f64, step_seconds: f64) -> f64 {
        let a = before.max(0.0);
        let b = after.max(0.0);
        // Integral mean of C*delta^2 over the compression change. This is a
        // nonnegative secant times relative velocity, and is monotone in b.
        self.damping_newton_seconds_per_cubic_meter * (b - a) * (b * b + a * b + a * a)
            / (3.0 * step_seconds)
    }
}

/// Last strike contact measurements survive separation; energy totals cover all
/// strikes since Reset. `force_newtons` is the last substep's average force while
/// contact remains closed, and exactly zero once the backcheck catches it.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct HammerDiagnostics {
    pub force_newtons: f64,
    pub peak_force_newtons: f64,
    pub compression_meters: f64,
    pub peak_compression_meters: f64,
    pub initial_velocity_mps: f64,
    pub hammer_velocity_mps: f64,
    pub contact_seconds: f64,
    pub hammer_energy_joules: f64,
    pub string_energy_joules: f64,
    pub total_energy_joules: f64,
    pub dissipated_energy_joules: f64,
    pub input_energy_joules: f64,
    pub tuning_work_joules: f64,
    pub bridge_work_joules: f64,
    pub max_energy_error_joules: f64,
    pub contact_count: u32,
    pub in_contact: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum PianoEventKind {
    SilentKeyDown { note: u8 },
    NoteOn { note: u8, velocity: f32 },
    NoteOff { note: u8, release_velocity: f32 },
    Sustain { position: f32 },
    Sostenuto { position: f32 },
    UnaCorda { position: f32 },
    UnisonWidth { width: f32 },
    BoardCoupling { amount: f32 },
    Reset,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PianoEvent {
    pub frame: u64,
    pub kind: PianoEventKind,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BlockReport {
    pub start_frame: u64,
    pub rendered_frames: usize,
    pub applied_events: usize,
    pub key_down: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum RenderError {
    ChannelLengthMismatch,
    EmptyOutput,
    BlockTooLarge,
    TooManyEvents,
    EventOutsideBlock { frame: u64, start: u64, end: u64 },
    EventsOutOfOrder,
    UnsupportedNote(u8),
    UnsupportedControl,
    InvalidVelocity,
    InvalidPedalPosition,
    NonFiniteOutput,
}

/// Each column contains contiguous partials of one physical string. The live
/// state and compiled coefficients share a mode index across scalar and Web.
#[repr(C, align(32))]
#[derive(Default)]
pub struct ModalBank {
    pub position: [f64; MODE_CAPACITY],
    pub velocity: [f64; MODE_CAPACITY],
    pub midpoint_velocity: [f64; MODE_CAPACITY],
    pub velocity_scale: [f64; MODE_CAPACITY],
    pub position_scale: [f64; MODE_CAPACITY],
    pub force_scale: [f64; MODE_CAPACITY],
    pub strike_weight: [f64; MODE_CAPACITY],
    pub output_weight: [f64; MODE_CAPACITY],
    pub stiffness: [f64; MODE_CAPACITY],
    pub damping: [f64; MODE_CAPACITY],
    pub free_damping: [f64; MODE_CAPACITY],
    pub felt_resistance: [f64; MODE_CAPACITY],
    pub free_velocity_scale: [f64; MODE_CAPACITY],
    pub free_position_scale: [f64; MODE_CAPACITY],
    pub free_force_scale: [f64; MODE_CAPACITY],
}

pub struct RealtimeState {
    pub action: KeyAction,
    pub output_gain: f64,
    pub mode_count: usize,
    pub modes: ModalBank,
    pub compliance: f64,
}

pub struct KeyAction {
    pub note: u8,
    pub key_down: bool,
    pub pedal_lift: f64,
    pub sostenuto_position: f32,
    pub caught_by_sostenuto: bool,
    pub damper_lift: f64,
    pub has_damper: bool,
    pub closing_speed: f64,
    pub hammer_parameters: HammerParameters,
    pub(crate) felt_linear_n_per_m: f64,
    pub(crate) hammer_velocity_lift: [f64; 2],
    pub velocity_log_ratio: f64,
    pub step_seconds: f64,
    pub hammer_position: f64,
    pub hammer_velocity: f64,
    pub hammer_active: bool,
    pub contacted: bool,
    pub flight_seconds: f64,
    pub diagnostics: HammerDiagnostics,
}

pub trait RenderInstrument {
    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError>;
    fn apply_event(&mut self, event: PianoEvent);
    fn render_frame(&mut self) -> f64;
    fn key_down(&self) -> bool;
    fn reset(&mut self);
}

pub fn process_block(
    instrument: &mut impl RenderInstrument,
    start: u64,
    events: &[PianoEvent],
    output: &mut [f32],
) -> Result<BlockReport, RenderError> {
    process_frames(instrument, start, events, output, |instrument, sample| {
        *sample = instrument.render_frame() as f32;
        sample.is_finite()
    })
}

pub fn process_frames<I: RenderInstrument, T>(
    instrument: &mut I,
    start: u64,
    events: &[PianoEvent],
    output: &mut [T],
    mut render: impl FnMut(&mut I, &mut T) -> bool,
) -> Result<BlockReport, RenderError> {
    // Reject untrusted host sizes before loops, indexing, or state changes.
    if output.is_empty() {
        return Err(RenderError::EmptyOutput);
    }
    if output.len() > MAX_BLOCK_FRAMES {
        return Err(RenderError::BlockTooLarge);
    }
    if events.len() > MAX_EVENTS_PER_BLOCK {
        return Err(RenderError::TooManyEvents);
    }
    let end = start
        .checked_add(output.len() as u64)
        .ok_or(RenderError::EventOutsideBlock {
            frame: u64::MAX,
            start,
            end: u64::MAX,
        })?;
    let mut previous = None;
    for event in events {
        if event.frame < start || event.frame >= end {
            return Err(RenderError::EventOutsideBlock {
                frame: event.frame,
                start,
                end,
            });
        }
        if previous.is_some_and(|frame| event.frame < frame) {
            return Err(RenderError::EventsOutOfOrder);
        }
        previous = Some(event.frame);
        instrument.validate_event(*event)?;
    }
    let mut events = events.iter().peekable();
    let mut applied_events = 0;
    for (offset, sample) in output.iter_mut().enumerate() {
        let frame = start + offset as u64;
        while events.peek().is_some_and(|event| event.frame == frame) {
            if let Some(event) = events.next() {
                instrument.apply_event(*event);
                applied_events += 1;
            }
        }
        if !render(instrument, sample) {
            instrument.reset();
            return Err(RenderError::NonFiniteOutput);
        }
    }
    Ok(BlockReport {
        start_frame: start,
        rendered_frames: output.len(),
        applied_events,
        key_down: instrument.key_down(),
    })
}

// Interpolate the offset with zero slope at each knot. The shortest interval spans
// 16 units, so the map's derivative is at least 1 - 1.5 * 8 / 16 = 0.25.
pub(crate) fn hammer_input(velocity: f64, lift: [f64; 2]) -> f64 {
    let v = velocity * 127.0;
    if lift == [0.0; 2] || v <= 1.0 || v >= 96.0 {
        return velocity;
    }
    let [soft, medium] = lift;
    let (from, to, t) = if v <= 49.0 {
        (0.0, soft, (v - 1.0) / 48.0)
    } else if v <= 80.0 {
        (soft, medium, (v - 49.0) / 31.0)
    } else {
        // Evaluate from the fixed endpoint so rounding at MIDI 96 cannot
        // amplify cancellation in the interpolated offset.
        (0.0, medium, (96.0 - v) / 16.0)
    };
    velocity + (from + (to - from) * t * t * (3.0 - 2.0 * t)) / 127.0
}

impl KeyAction {
    pub fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        let (note, velocity) = match event.kind {
            PianoEventKind::SilentKeyDown { note } => {
                return if note == self.note {
                    Ok(())
                } else {
                    Err(RenderError::UnsupportedNote(note))
                }
            }
            PianoEventKind::NoteOn { note, velocity } => (note, velocity),
            PianoEventKind::NoteOff {
                note,
                release_velocity,
            } => (note, release_velocity),
            PianoEventKind::Reset => return Ok(()),
            PianoEventKind::UnaCorda { .. }
            | PianoEventKind::UnisonWidth { .. }
            | PianoEventKind::BoardCoupling { .. } => return Err(RenderError::UnsupportedControl),
            PianoEventKind::Sustain { position } | PianoEventKind::Sostenuto { position } => {
                return if (0.0..=1.0).contains(&position) {
                    Ok(())
                } else {
                    Err(RenderError::InvalidPedalPosition)
                }
            }
        };
        if note != self.note {
            return Err(RenderError::UnsupportedNote(note));
        }
        if !velocity.is_finite() {
            return Err(RenderError::InvalidVelocity);
        }
        Ok(())
    }

    pub fn apply_event(&mut self, event: PianoEvent, string_position: f64) {
        match event.kind {
            PianoEventKind::SilentKeyDown { .. } => {
                self.key_down = true;
            }
            PianoEventKind::NoteOn { velocity, .. } => {
                self.strike(f64::from(velocity).clamp(0.0, 1.0), string_position);
            }
            PianoEventKind::NoteOff {
                release_velocity, ..
            } => {
                self.key_down = false;
                self.closing_speed = 20.0 + 60.0 * f64::from(release_velocity).clamp(0.0, 1.0);
            }
            PianoEventKind::UnaCorda { .. }
            | PianoEventKind::UnisonWidth { .. }
            | PianoEventKind::BoardCoupling { .. } => {}
            PianoEventKind::Reset => self.reset(),
            PianoEventKind::Sustain { position } => self.pedal_lift = f64::from(position),
            PianoEventKind::Sostenuto { position } => {
                if position < 0.5 {
                    self.caught_by_sostenuto = false;
                } else if self.sostenuto_position < 0.5 {
                    self.caught_by_sostenuto = self.has_damper && self.key_down;
                }
                self.sostenuto_position = position;
            }
        }
    }

    pub fn move_damper(&mut self) -> bool {
        let target = if self.key_down || self.caught_by_sostenuto || !self.has_damper {
            1.0
        } else {
            self.pedal_lift
        };
        if self.damper_lift == target {
            return false;
        }
        let frame_seconds = self.step_seconds * HAMMER_SUBSTEPS as f64;
        let lift = if target > self.damper_lift {
            (self.damper_lift + 160.0 * frame_seconds).min(target)
        } else {
            (self.damper_lift - self.closing_speed * frame_seconds).max(target)
        };
        self.damper_lift = lift;
        true
    }

    fn felt_energy(&self, compression: f64) -> f64 {
        let squared = compression.max(0.0) * compression.max(0.0);
        0.25 * self.hammer_parameters.stiffness_newtons_per_cubic_meter * squared * squared
            + 0.5 * self.felt_linear_n_per_m * squared
    }

    fn strike(&mut self, velocity: f64, string_position: f64) {
        // Replacing a still-flying hammer is an explicit passive backcheck, not
        // an impulse to or reset of the already moving modal string.
        self.catch_hammer(string_position);
        let parameters = self.hammer_parameters;
        let speed = self.hammer_speed(velocity);
        self.hammer_velocity = speed;
        self.hammer_position = string_position;
        self.hammer_active = speed > 0.0;
        self.key_down = speed > 0.0;
        self.contacted = false;
        self.flight_seconds = 0.0;
        self.diagnostics.initial_velocity_mps = speed;
        self.diagnostics.peak_force_newtons = 0.0;
        self.diagnostics.peak_compression_meters = 0.0;
        self.diagnostics.contact_seconds = 0.0;
        self.diagnostics.input_energy_joules += 0.5 * parameters.mass_kg * speed * speed;
    }

    fn hammer_speed(&self, velocity: f64) -> f64 {
        let parameters = self.hammer_parameters;
        let velocity = hammer_input(velocity, self.hammer_velocity_lift);
        const FIRST_MIDI_VELOCITY: f64 = 1.0 / 127.0;
        if velocity < FIRST_MIDI_VELOCITY {
            // Monotone cubic Hermite: exactly silent at zero and C1 with the
            // playable range. This is not a positive-velocity floor or layer.
            let t = velocity / FIRST_MIDI_VELOCITY;
            let end_slope = parameters.softest_midi_velocity_mps * self.velocity_log_ratio / 126.0;
            let softest = parameters.softest_midi_velocity_mps;
            t * t * ((3.0 * softest - end_slope) + (end_slope - 2.0 * softest) * t)
        } else {
            let t = (velocity - FIRST_MIDI_VELOCITY) / (1.0 - FIRST_MIDI_VELOCITY);
            // exp(x) with x/16 <= ln(160)/16 < 0.318: positive sixth-order
            // Taylor polynomial followed by four squarings. Fixed work, no
            // runtime libm call, no table/layer boundaries. Relative error is
            // < 1.1e-6 throughout the validated anchor range (< 1e-7 default).
            let x = self.velocity_log_ratio * t / 16.0;
            let mut exponential = 1.0
                + x * (1.0
                    + x * (0.5
                        + x * (1.0 / 6.0 + x * (1.0 / 24.0 + x * (1.0 / 120.0 + x / 720.0)))));
            for _ in 0..4 {
                exponential *= exponential;
            }
            parameters.softest_midi_velocity_mps * exponential
        }
    }

    pub(crate) fn catch_hammer(&mut self, string_position: f64) {
        if self.hammer_active {
            self.diagnostics.dissipated_energy_joules +=
                0.5 * self.hammer_parameters.mass_kg * self.hammer_velocity * self.hammer_velocity
                    + self.felt_energy(self.hammer_position - string_position);
        }
        self.hammer_active = false;
        self.hammer_position = string_position;
        self.hammer_velocity = 0.0;
        self.diagnostics.force_newtons = 0.0;
        self.diagnostics.compression_meters = 0.0;
        self.diagnostics.in_contact = false;
    }

    pub fn advance_hammer(
        &mut self,
        compression_before: f64,
        free_string_after: f64,
        compliance: f64,
    ) -> f64 {
        let h = self.step_seconds;
        let parameters = self.hammer_parameters;
        let mut force = 0.0;
        let free_compression = self.hammer_position + h * self.hammer_velocity - free_string_after;
        if self.hammer_active {
            force = parameters.solve_contact(
                compression_before,
                free_compression,
                compliance,
                h,
                self.felt_linear_n_per_m,
            );
            let midpoint_velocity = self.hammer_velocity - h * force / (2.0 * parameters.mass_kg);
            self.hammer_position += h * midpoint_velocity;
            self.hammer_velocity = 2.0 * midpoint_velocity - self.hammer_velocity;
            self.flight_seconds += h;
        }

        force
    }
    pub fn finish_contact(
        &mut self,
        compression_before: f64,
        string_after: f64,
        string_energy: f64,
        force: f64,
    ) {
        let h = self.step_seconds;
        let parameters = self.hammer_parameters;
        if self.hammer_active {
            let compression_after = self.hammer_position - string_after;
            let elastic = parameters.elastic_gradient(
                compression_before,
                compression_after,
                self.felt_linear_n_per_m,
            );
            let damping = parameters.damping_force(compression_before, compression_after, h);
            // Use the law's theoretical dissipation, not a balancing residual:
            // the finite bisection error stays visible in max_energy_error.
            let loss_force = if elastic + damping > 0.0 {
                damping
            } else {
                -elastic
            };
            self.diagnostics.dissipated_energy_joules +=
                (loss_force * (compression_after - compression_before)).max(0.0);
            self.diagnostics.force_newtons = force;
            self.diagnostics.compression_meters = compression_after.max(0.0);
            self.diagnostics.peak_force_newtons = self.diagnostics.peak_force_newtons.max(force);
            self.diagnostics.peak_compression_meters = self
                .diagnostics
                .peak_compression_meters
                .max(compression_after.max(0.0));
            if force > 0.0 {
                if !self.contacted {
                    self.diagnostics.contact_count =
                        self.diagnostics.contact_count.saturating_add(1);
                }
                self.contacted = true;
                self.diagnostics.contact_seconds += h;
            }
            self.diagnostics.in_contact = force > 0.0 && compression_after > 0.0;
            if (self.contacted && (force == 0.0 || compression_after <= 0.0))
                || self.flight_seconds >= 1.0
            {
                // One impact per event in #7. Removing the remaining hammer
                // and felt energy is explicitly accounted, never restored on
                // a subsequent contact. Detailed key-action/recollision is #15.
                self.catch_hammer(string_after);
            }
        } else {
            self.hammer_position = string_after;
        }

        self.diagnostics.hammer_velocity_mps = self.hammer_velocity;
        self.diagnostics.hammer_energy_joules =
            0.5 * parameters.mass_kg * self.hammer_velocity * self.hammer_velocity;
        self.diagnostics.string_energy_joules = string_energy;
        self.diagnostics.total_energy_joules = string_energy
            + self.diagnostics.hammer_energy_joules
            + self.felt_energy(self.diagnostics.compression_meters);
        let error = self.diagnostics.total_energy_joules
            + self.diagnostics.dissipated_energy_joules
            - self.diagnostics.input_energy_joules
            - self.diagnostics.tuning_work_joules
            - self.diagnostics.bridge_work_joules;
        let absolute_error = if error < 0.0 { -error } else { error };
        self.diagnostics.max_energy_error_joules =
            self.diagnostics.max_energy_error_joules.max(absolute_error);
    }
    pub fn reset(&mut self) {
        self.key_down = false;
        self.pedal_lift = 0.0;
        self.sostenuto_position = 0.0;
        self.caught_by_sostenuto = false;
        self.closing_speed = 40.0;
        self.damper_lift = if self.has_damper { 0.0 } else { 1.0 };
        self.hammer_active = false;
        self.contacted = false;
        self.hammer_position = 0.0;
        self.hammer_velocity = 0.0;
        self.flight_seconds = 0.0;
        self.diagnostics = HammerDiagnostics::default();
    }
}

impl RealtimeState {
    pub fn process_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        output: &mut [f32],
    ) -> Result<BlockReport, RenderError> {
        process_block(self, start, events, output)
    }
    pub(super) fn step_string(&mut self) -> f64 {
        self.move_damper();
        for _ in 0..HAMMER_SUBSTEPS {
            self.step();
        }
        let mut sum = 0.0;
        for i in 0..self.mode_count.min(MODE_CAPACITY) {
            sum += self.modes.velocity[i] * self.modes.output_weight[i];
        }
        sum * self.output_gain
    }

    /// Without a hammer force the modes are independent for the entire frame.
    /// Keep each mode in registers for the same four midpoint steps and retain
    /// the individual substep energy checks used by the coupled solver.
    fn free_frame<const ORDERED_LOSS: bool>(&mut self) -> f64 {
        self.move_damper();
        let h = self.action.step_seconds;
        let mass = self.action.hammer_parameters.modal_mass_kg;
        let mut energies = [0.0; HAMMER_SUBSTEPS];
        let mut losses = [0.0; HAMMER_SUBSTEPS];
        let mut modal_losses = [[0.0; MODE_CAPACITY]; HAMMER_SUBSTEPS];
        let count = self.mode_count.min(MODE_CAPACITY);
        let mut string_position = 0.0;
        let mut output = 0.0;
        for i in 0..count {
            let mut position = self.modes.position[i];
            let mut velocity = self.modes.velocity[i];
            for step in 0..HAMMER_SUBSTEPS {
                let midpoint = self.modes.velocity_scale[i] * velocity
                    + self.modes.position_scale[i] * position;
                position += h * midpoint;
                velocity = 2.0 * midpoint - velocity;
                energies[step] += 0.5
                    * (mass * velocity * velocity + self.modes.stiffness[i] * position * position);
                let loss = h * self.modes.damping[i] * midpoint * midpoint;
                if ORDERED_LOSS {
                    modal_losses[step][i] = loss;
                } else {
                    losses[step] += loss;
                }
            }
            self.modes.position[i] = position;
            self.modes.velocity[i] = velocity;
            string_position += self.modes.strike_weight[i] * position;
            output += self.modes.output_weight[i] * velocity;
        }
        self.action.hammer_position = string_position;
        let diagnostics = &mut self.action.diagnostics;
        for (step, energy) in energies.into_iter().enumerate() {
            // The C4 tracer accumulates each mode into its running total.
            // The octave's diagnostics have always reduced each substep first.
            if ORDERED_LOSS {
                for loss in modal_losses[step].iter().take(count) {
                    diagnostics.dissipated_energy_joules += loss;
                }
            } else {
                diagnostics.dissipated_energy_joules += losses[step];
            }
            let residual =
                energy + diagnostics.dissipated_energy_joules - diagnostics.input_energy_joules;
            let magnitude = if residual < 0.0 { -residual } else { residual };
            diagnostics.max_energy_error_joules =
                diagnostics.max_energy_error_joules.max(magnitude);
        }
        diagnostics.string_energy_joules = energies[HAMMER_SUBSTEPS - 1];
        diagnostics.total_energy_joules = diagnostics.string_energy_joules;
        output * self.output_gain
    }

    pub fn reset(&mut self) {
        self.modes.position.fill(0.0);
        self.modes.velocity.fill(0.0);
        self.modes.midpoint_velocity.fill(0.0);
        self.action.reset();
        self.set_damper_lift(0.0);
    }

    pub fn active_modes(&self) -> usize {
        (0..self.mode_count.min(MODE_CAPACITY))
            .filter(|&i| self.modes.position[i] != 0.0 || self.modes.velocity[i] != 0.0)
            .count()
    }

    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        self.action.validate_event(event)
    }

    fn apply_event(&mut self, event: PianoEvent) {
        if matches!(event.kind, PianoEventKind::Reset) {
            self.reset();
            return;
        }
        let position = if matches!(event.kind, PianoEventKind::NoteOn { .. }) {
            self.string_position()
        } else {
            0.0
        };
        self.action.apply_event(event, position);
    }

    fn move_damper(&mut self) {
        if self.action.move_damper() {
            self.set_damper_lift(self.action.damper_lift);
        }
    }

    fn set_damper_lift(&mut self, lift: f64) {
        let depth = 1.0 - lift;
        let h = self.action.step_seconds;
        self.compliance = 0.5 * h * h / self.action.hammer_parameters.mass_kg;
        for i in 0..self.mode_count.min(MODE_CAPACITY) {
            let resistance = self.modes.felt_resistance[i] * depth * depth;
            self.modes.damping[i] = self.modes.free_damping[i] + resistance;
            // Adding R to the midpoint impedance adds hR/(2m) to its denominator.
            let ratio = 1.0
                / (1.0
                    + self.modes.free_velocity_scale[i] * h * resistance
                        / (2.0 * self.action.hammer_parameters.modal_mass_kg));
            self.modes.velocity_scale[i] = self.modes.free_velocity_scale[i] * ratio;
            self.modes.position_scale[i] = self.modes.free_position_scale[i] * ratio;
            self.modes.force_scale[i] = self.modes.free_force_scale[i] * ratio;
            self.compliance += h * self.modes.strike_weight[i] * self.modes.force_scale[i];
        }
    }

    fn string_position(&self) -> f64 {
        (0..self.mode_count.min(MODE_CAPACITY))
            .map(|i| self.modes.strike_weight[i] * self.modes.position[i])
            .sum()
    }

    /// Coupled implicit-midpoint mechanical step, with a discrete gradient for
    /// the one-sided felt potential. The modal free motion and force
    /// compliance are affine, so only one scalar nonnegative force is solved.
    fn step(&mut self) {
        let h = self.action.step_seconds;
        let string_before = self.string_position();
        let compression_before = self.action.hammer_position - string_before;
        let mut free_string_after = 0.0;
        for i in 0..self.mode_count.min(MODE_CAPACITY) {
            self.modes.midpoint_velocity[i] = self.modes.velocity_scale[i] * self.modes.velocity[i]
                + self.modes.position_scale[i] * self.modes.position[i];
            free_string_after += self.modes.strike_weight[i]
                * (self.modes.position[i] + h * self.modes.midpoint_velocity[i]);
        }

        let force =
            self.action
                .advance_hammer(compression_before, free_string_after, self.compliance);
        let mut string_after = 0.0;
        let mut string_energy = 0.0;
        for i in 0..self.mode_count.min(MODE_CAPACITY) {
            let midpoint = self.modes.midpoint_velocity[i] + self.modes.force_scale[i] * force;
            self.modes.position[i] += h * midpoint;
            self.modes.velocity[i] = 2.0 * midpoint - self.modes.velocity[i];
            string_after += self.modes.strike_weight[i] * self.modes.position[i];
            string_energy += 0.5
                * (self.action.hammer_parameters.modal_mass_kg
                    * self.modes.velocity[i]
                    * self.modes.velocity[i]
                    + self.modes.stiffness[i] * self.modes.position[i] * self.modes.position[i]);
            self.action.diagnostics.dissipated_energy_joules +=
                h * self.modes.damping[i] * midpoint * midpoint;
        }

        self.action
            .finish_contact(compression_before, string_after, string_energy, force);
    }
}

impl RenderInstrument for RealtimeState {
    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        self.validate_event(event)
    }
    fn apply_event(&mut self, event: PianoEvent) {
        self.apply_event(event)
    }
    fn render_frame(&mut self) -> f64 {
        if self.action.hammer_active {
            self.step_string()
        } else {
            self.free_frame::<true>()
        }
    }
    fn key_down(&self) -> bool {
        self.action.key_down
    }
    fn reset(&mut self) {
        self.reset()
    }
}

// These persistent keys share global controls; a key's modal coordinates
// survive every release, pedal change and subsequent note-on until Reset.
pub const OCTAVE_KEY_COUNT: usize = 13;
pub struct KeyboardState {
    pub keys: [RealtimeState; OCTAVE_KEY_COUNT],
    pub sounded: [bool; OCTAVE_KEY_COUNT],
}

impl KeyboardState {
    pub fn process_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        output: &mut [f32],
    ) -> Result<BlockReport, RenderError> {
        process_block(self, start, events, output)
    }
    fn index(&self, note: u8) -> Option<usize> {
        let index = usize::from(note.checked_sub(self.keys.first()?.action.note)?);
        (index < OCTAVE_KEY_COUNT).then_some(index)
    }
}
impl RenderInstrument for KeyboardState {
    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        let key = match event.kind {
            PianoEventKind::SilentKeyDown { note }
            | PianoEventKind::NoteOn { note, .. }
            | PianoEventKind::NoteOff { note, .. } => self
                .index(note)
                .and_then(|i| self.keys.get(i))
                .ok_or(RenderError::UnsupportedNote(note))?,
            _ => self.keys.first().ok_or(RenderError::UnsupportedNote(0))?,
        };
        key.validate_event(event)
    }
    fn apply_event(&mut self, event: PianoEvent) {
        match event.kind {
            PianoEventKind::SilentKeyDown { note }
            | PianoEventKind::NoteOn { note, .. }
            | PianoEventKind::NoteOff { note, .. } => {
                if let Some(index) = self.index(note) {
                    self.keys[index].apply_event(event);
                    self.sounded[index] |= self.keys[index].action.hammer_active;
                }
            }
            PianoEventKind::UnaCorda { .. }
            | PianoEventKind::UnisonWidth { .. }
            | PianoEventKind::BoardCoupling { .. } => {}
            PianoEventKind::Reset => self.reset(),
            PianoEventKind::Sustain { .. } | PianoEventKind::Sostenuto { .. } => {
                for key in &mut self.keys {
                    key.apply_event(event);
                }
            }
        }
    }
    fn render_frame(&mut self) -> f64 {
        let mut sum = 0.0;
        for (key, sounded) in self.keys.iter_mut().zip(&self.sounded) {
            if *sounded {
                sum += if key.action.hammer_active {
                    key.step_string()
                } else {
                    key.free_frame::<false>()
                };
            } else {
                key.move_damper();
            }
        }
        sum
    }
    fn key_down(&self) -> bool {
        self.keys.iter().any(|key| key.action.key_down)
    }
    fn reset(&mut self) {
        for key in &mut self.keys {
            key.reset();
        }
        self.sounded.fill(false);
    }
}
