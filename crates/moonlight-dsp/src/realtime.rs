//! Allocation-free render closure. Also compiled independently without std by CI.
//! Host-owned event/output slices are borrowed, never queued or retained.
#![forbid(unsafe_code)]

pub const MODE_CAPACITY: usize = 16;
pub const MAX_BLOCK_FRAMES: usize = 16_384;
pub const MAX_EVENTS_PER_BLOCK: usize = 256;
pub const HAMMER_SUBSTEPS: usize = 4;
const CONTACT_ITERATIONS: usize = 32;

#[cfg(all(test, target_arch = "x86_64"))]
#[path = "../tests/support/contact_identity.rs"]
mod contact_identity;

#[cfg(all(test, target_arch = "x86_64"))]
#[path = "../tests/support/free_projection.rs"]
mod free_projection;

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
    pub max_energy_error_joules: f64,
    pub contact_count: u32,
    pub in_contact: bool,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum PianoEventKind {
    NoteOn { note: u8, velocity: f32 },
    NoteOff { note: u8, release_velocity: f32 },
    Sustain { position: f32 },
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
    EmptyOutput,
    BlockTooLarge,
    TooManyEvents,
    EventOutsideBlock { frame: u64, start: u64, end: u64 },
    EventsOutOfOrder,
    UnsupportedNote(u8),
    InvalidVelocity,
    InvalidPedalPosition,
    NonFiniteOutput,
}

#[derive(Debug, Clone, Copy, Default)]
pub struct ModeState {
    pub mass: f64,
    pub stiffness: f64,
    pub damping: f64,
    pub free_damping: f64,
    pub felt_resistance: f64,
    pub free_scales: [f64; 3],
    pub strike_weight: f64,
    pub output_weight: f64,
    pub velocity_scale: f64,
    pub position_scale: f64,
    pub force_scale: f64,
    pub position: f64,
    pub velocity: f64,
    pub midpoint_velocity: f64,
}

impl ModeState {
    fn free_midpoint(&self) -> f64 {
        self.velocity_scale * self.velocity + self.position_scale * self.position
    }

    fn advance(&mut self, h: f64, midpoint: f64) -> f64 {
        self.position += h * midpoint;
        self.velocity = 2.0 * midpoint - self.velocity;
        0.5 * (self.mass * self.velocity * self.velocity
            + self.stiffness * self.position * self.position)
    }
}

pub struct RealtimeState {
    pub note: u8,
    pub output_gain: f64,
    pub mode_count: usize,
    pub modes: [ModeState; MODE_CAPACITY],
    pub key_down: bool,
    pub pedal_lift: f64,
    pub damper_lift: f64,
    pub closing_speed: f64,
    pub hammer_parameters: HammerParameters,
    pub velocity_log_ratio: f64,
    pub step_seconds: f64,
    pub compliance: f64,
    pub hammer_position: f64,
    pub hammer_velocity: f64,
    pub hammer_active: bool,
    pub contacted: bool,
    pub flight_seconds: f64,
    pub diagnostics: HammerDiagnostics,
}

// Keep the portable bisection in step and the x86-64 fallback in solve_contact.
// Moving both into the same helper changes the generated WebAssembly loop.
macro_rules! serial_contact {
    ($state:ident, $before:ident, $free:ident, $high:ident) => {{
        let mut low = 0.0;
        let mut high = $high;
        for _ in 0..CONTACT_ITERATIONS {
            let middle = 0.5 * (low + high);
            let after = $free - $state.compliance * middle;
            if middle < $state.contact_force($before, after).max(0.0) {
                low = middle;
            } else {
                high = middle;
            }
        }
        0.5 * (low + high)
    }};
}

impl RealtimeState {
    pub fn process_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        output: &mut [f32],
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
            self.validate_event(*event)?;
        }
        let mut events = events.iter().peekable();
        let mut applied_events = 0;
        for (offset, sample) in output.iter_mut().enumerate() {
            let frame = start + offset as u64;
            while events.peek().is_some_and(|event| event.frame == frame) {
                if let Some(event) = events.next() {
                    self.apply_event(*event);
                    applied_events += 1;
                }
            }
            self.move_damper();
            if self.hammer_active {
                for _ in 0..HAMMER_SUBSTEPS {
                    self.step();
                }
            } else {
                self.free_frame();
            }
            let mut sum = 0.0;
            for mode in self.modes.iter().take(self.mode_count) {
                sum += mode.velocity * mode.output_weight;
            }
            let rendered = (sum * self.output_gain) as f32;
            if !rendered.is_finite() {
                self.reset();
                return Err(RenderError::NonFiniteOutput);
            }
            *sample = rendered;
        }
        Ok(BlockReport {
            start_frame: start,
            rendered_frames: output.len(),
            applied_events,
            key_down: self.key_down,
        })
    }

    pub fn reset(&mut self) {
        for mode in &mut self.modes {
            mode.position = 0.0;
            mode.velocity = 0.0;
            mode.midpoint_velocity = 0.0;
        }
        self.key_down = false;
        self.pedal_lift = 0.0;
        self.closing_speed = 40.0;
        self.set_damper_lift(0.0);
        self.hammer_active = false;
        self.contacted = false;
        self.hammer_position = 0.0;
        self.hammer_velocity = 0.0;
        self.flight_seconds = 0.0;
        self.diagnostics = HammerDiagnostics::default();
    }

    pub fn active_modes(&self) -> usize {
        self.modes
            .iter()
            .take(self.mode_count)
            .filter(|mode| mode.position != 0.0 || mode.velocity != 0.0)
            .count()
    }

    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        let (note, velocity) = match event.kind {
            PianoEventKind::NoteOn { note, velocity } => (note, velocity),
            PianoEventKind::NoteOff {
                note,
                release_velocity,
            } => (note, release_velocity),
            PianoEventKind::Reset => return Ok(()),
            PianoEventKind::Sustain { position } => {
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

    fn apply_event(&mut self, event: PianoEvent) {
        match event.kind {
            PianoEventKind::NoteOn { velocity, .. } => {
                self.strike(f64::from(velocity).clamp(0.0, 1.0));
            }
            PianoEventKind::NoteOff {
                release_velocity, ..
            } => {
                self.key_down = false;
                self.closing_speed = 20.0 + 60.0 * f64::from(release_velocity).clamp(0.0, 1.0);
            }
            PianoEventKind::Reset => self.reset(),
            PianoEventKind::Sustain { position } => self.pedal_lift = f64::from(position),
        }
    }

    fn move_damper(&mut self) {
        let target = if self.key_down { 1.0 } else { self.pedal_lift };
        if self.damper_lift == target {
            return;
        }
        let frame_seconds = self.step_seconds * HAMMER_SUBSTEPS as f64;
        let lift = if target > self.damper_lift {
            (self.damper_lift + 160.0 * frame_seconds).min(target)
        } else {
            (self.damper_lift - self.closing_speed * frame_seconds).max(target)
        };
        self.set_damper_lift(lift);
    }

    fn set_damper_lift(&mut self, lift: f64) {
        self.damper_lift = lift;
        let depth = 1.0 - lift;
        let h = self.step_seconds;
        self.compliance = 0.5 * h * h / self.hammer_parameters.mass_kg;
        for mode in self.modes.iter_mut().take(self.mode_count) {
            let resistance = mode.felt_resistance * depth * depth;
            mode.damping = mode.free_damping + resistance;
            // Adding R to the midpoint impedance adds hR/(2m) to its denominator.
            let ratio = 1.0 / (1.0 + mode.free_scales[0] * h * resistance / (2.0 * mode.mass));
            mode.velocity_scale = mode.free_scales[0] * ratio;
            mode.position_scale = mode.free_scales[1] * ratio;
            mode.force_scale = mode.free_scales[2] * ratio;
            self.compliance += h * mode.strike_weight * mode.force_scale;
        }
    }

    fn string_position(&self) -> f64 {
        self.modes
            .iter()
            .take(self.mode_count)
            .map(|mode| mode.strike_weight * mode.position)
            .sum()
    }

    fn felt_energy(&self, compression: f64) -> f64 {
        let squared = compression.max(0.0) * compression.max(0.0);
        0.25 * self.hammer_parameters.stiffness_newtons_per_cubic_meter * squared * squared
    }

    fn strike(&mut self, velocity: f64) {
        // Replacing a still-flying hammer is an explicit passive backcheck, not
        // an impulse to or reset of the already moving modal string.
        let string_position = self.string_position();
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

    fn catch_hammer(&mut self, string_position: f64) {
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

    /// With the hammer caught, each mode can advance independently until the
    /// next event. Reduce losses in substep order to preserve the contact path's
    /// rounding and the per-substep energy residuals.
    #[cfg_attr(target_arch = "x86_64", inline(never))]
    fn free_frame(&mut self) {
        let h = self.step_seconds;
        let mut energies = [0.0; HAMMER_SUBSTEPS];
        let mut losses = [[0.0; MODE_CAPACITY]; HAMMER_SUBSTEPS];
        let count = self.mode_count.min(MODE_CAPACITY);
        #[cfg(target_arch = "x86_64")]
        let first_scalar = {
            // Keep both recurrences independent and add their energies in modal order.
            for pair_index in 0..count / 2 {
                let i = 2 * pair_index;
                let [left, right] = &mut self.modes[i..i + 2] else {
                    continue;
                };
                for step in 0..HAMMER_SUBSTEPS {
                    let a = left.free_midpoint();
                    let b = right.free_midpoint();
                    let left_energy = left.advance(h, a);
                    let right_energy = right.advance(h, b);
                    energies[step] += left_energy;
                    energies[step] += right_energy;
                    losses[step][i] = h * left.damping * a * a;
                    losses[step][i + 1] = h * right.damping * b * b;
                }
            }
            count - count % 2
        };
        #[cfg(not(target_arch = "x86_64"))]
        let first_scalar = 0;
        for i in first_scalar..count {
            let mode = &mut self.modes[i];
            for step in 0..HAMMER_SUBSTEPS {
                let midpoint = mode.free_midpoint();
                energies[step] += mode.advance(h, midpoint);
                losses[step][i] = h * mode.damping * midpoint * midpoint;
            }
        }
        for (energy, step) in energies.into_iter().zip(losses.iter()) {
            for loss in step.iter().take(count) {
                self.diagnostics.dissipated_energy_joules += loss;
            }
            self.record_energy(energy);
        }
        self.hammer_position = self.string_position();
    }

    /// Coupled implicit-midpoint mechanical step, with a discrete gradient for
    /// the one-sided quartic felt potential. The modal free motion and force
    /// compliance are affine, so only one scalar nonnegative force is solved.
    fn step(&mut self) {
        let h = self.step_seconds;
        let parameters = self.hammer_parameters;
        let string_before = self.string_position();
        let compression_before = self.hammer_position - string_before;
        let mut free_string_after = 0.0;
        for mode in self.modes.iter_mut().take(self.mode_count) {
            mode.midpoint_velocity = mode.free_midpoint();
            free_string_after += mode.strike_weight * (mode.position + h * mode.midpoint_velocity);
        }

        let mut force = 0.0;
        let free_compression = self.hammer_position + h * self.hammer_velocity - free_string_after;
        if self.hammer_active {
            // Compression decreases with force, so the free-motion force
            // bounds the root and gives the least compression to test.
            #[cfg(target_arch = "x86_64")]
            {
                force = self.solve_contact(compression_before, free_compression);
            }
            #[cfg(not(target_arch = "x86_64"))]
            {
                let high = self
                    .contact_force(compression_before, free_compression)
                    .max(0.0);
                force = serial_contact!(self, compression_before, free_compression, high);
            }
            let midpoint_velocity = self.hammer_velocity - h * force / (2.0 * parameters.mass_kg);
            self.hammer_position += h * midpoint_velocity;
            self.hammer_velocity = 2.0 * midpoint_velocity - self.hammer_velocity;
            self.flight_seconds += h;
        }

        let mut string_after = 0.0;
        let mut string_energy = 0.0;
        for mode in self.modes.iter_mut().take(self.mode_count) {
            let midpoint = mode.midpoint_velocity + mode.force_scale * force;
            string_energy += mode.advance(h, midpoint);
            string_after += mode.strike_weight * mode.position;
            self.diagnostics.dissipated_energy_joules += h * mode.damping * midpoint * midpoint;
        }

        if self.hammer_active {
            let compression_after = self.hammer_position - string_after;
            let elastic = self.elastic_gradient(compression_before, compression_after);
            let damping = self.damping_force(compression_before, compression_after);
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

        self.record_energy(string_energy);
    }

    fn record_energy(&mut self, string_energy: f64) {
        self.diagnostics.hammer_velocity_mps = self.hammer_velocity;
        self.diagnostics.hammer_energy_joules =
            0.5 * self.hammer_parameters.mass_kg * self.hammer_velocity * self.hammer_velocity;
        self.diagnostics.string_energy_joules = string_energy;
        self.diagnostics.total_energy_joules = string_energy
            + self.diagnostics.hammer_energy_joules
            + self.felt_energy(self.diagnostics.compression_meters);
        let error = self.diagnostics.total_energy_joules
            + self.diagnostics.dissipated_energy_joules
            - self.diagnostics.input_energy_joules;
        let absolute_error = if error < 0.0 { -error } else { error };
        self.diagnostics.max_energy_error_joules =
            self.diagnostics.max_energy_error_joules.max(absolute_error);
    }

    #[cfg(target_arch = "x86_64")]
    fn solve_contact(&self, before: f64, free: f64) -> f64 {
        let high = self.contact_force(before, free).max(0.0);
        if CONTACT_ITERATIONS % 2 == 0 && before >= 0.0 && free - self.compliance * high >= 0.0 {
            return self.solve_compressed(before, free, high);
        }
        serial_contact!(self, before, free, high)
    }

    #[cfg(target_arch = "x86_64")]
    fn solve_compressed(&self, before: f64, free: f64, mut high: f64) -> f64 {
        let mut low = 0.0;
        let higher = |force: f64| {
            let after = free - self.compliance * force;
            let elastic = self.compressed_gradient(before, after);
            let damping = self.compressed_damping(before, after);
            // A negative candidate cannot raise a nonnegative lower bound.
            force < elastic + damping
        };
        for _ in 0..CONTACT_ITERATIONS / 2 {
            // Evaluate both possible second comparisons while the first is
            // pending. Form each midpoint from the same rounded endpoints.
            let middle = 0.5 * (low + high);
            let left = 0.5 * (low + middle);
            let right = 0.5 * (middle + high);
            let first = higher(middle);
            let second = (!first & higher(left)) | (first & higher(right));
            let split = if first { right } else { left };
            if first {
                low = middle;
            } else {
                high = middle;
            }
            if second {
                low = split;
            } else {
                high = split;
            }
        }
        0.5 * (low + high)
    }

    fn contact_force(&self, before: f64, after: f64) -> f64 {
        self.elastic_gradient(before, after) + self.damping_force(before, after)
    }

    fn elastic_gradient(&self, before: f64, after: f64) -> f64 {
        let a = before.max(0.0);
        let b = after.max(0.0);
        let coefficient = 0.25 * self.hammer_parameters.stiffness_newtons_per_cubic_meter;
        if before >= 0.0 && after >= 0.0 {
            self.compressed_gradient(a, b)
        } else if a > 0.0 {
            coefficient * a * a * a * (a / (before - after))
        } else if b > 0.0 {
            coefficient * b * b * b * (b / (after - before))
        } else {
            0.0
        }
    }

    fn compressed_gradient(&self, a: f64, b: f64) -> f64 {
        // Factored quartic divided difference, also valid when a == b.
        let coefficient = 0.25 * self.hammer_parameters.stiffness_newtons_per_cubic_meter;
        coefficient * (a + b) * (a * a + b * b)
    }

    fn damping_force(&self, before: f64, after: f64) -> f64 {
        self.compressed_damping(before.max(0.0), after.max(0.0))
    }

    fn compressed_damping(&self, a: f64, b: f64) -> f64 {
        // Integral mean of C*delta^2 over the compression change. This is a
        // nonnegative secant times relative velocity, and is monotone in b.
        self.hammer_parameters
            .damping_newton_seconds_per_cubic_meter
            * (b - a)
            * (b * b + a * b + a * a)
            / (3.0 * self.step_seconds)
    }
}
