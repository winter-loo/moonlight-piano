use crate::realtime::{
    process_block, BlockReport, KeyAction, PianoEvent, PianoEventKind, RenderError,
    RenderInstrument, HAMMER_SUBSTEPS,
};
use moonlight_physics::soundboard::{BoardState, BridgePort, BridgeSpring, Mode};

pub(super) use moonlight_physics::unison::MAX_COUPLED_PARTIALS as COUPLED_MODE_CAPACITY;

#[path = "unison/storage.rs"]
mod storage;
pub use storage::{
    CaptureColumn, CaptureMode, Courses, DamperContact, DryCapture, Partial, Ray, StringGroup,
    CAPTURE_COLUMNS, CAPTURE_ROWS,
};

impl DryCapture {
    fn microphone_output(&mut self, velocities: impl Iterator<Item = f64>) -> [f64; 2] {
        let mut sources = [0.; CAPTURE_COLUMNS];
        for (mode, velocity) in self.modes.iter_mut().zip(velocities) {
            let difference = velocity - mode.previous_velocity;
            mode.previous_velocity = velocity;
            for (source, weight) in sources.iter_mut().zip(mode.shapes.iter()) {
                *source += difference * weight;
            }
        }
        let mut pressure = [0.; 2];
        for (column, source) in self.columns.iter_mut().zip(sources) {
            if let Some(slot) = column.history.get_mut(self.cursor) {
                *slot = source;
            }
            for row in &column.rays {
                for (output, ray) in pressure.iter_mut().zip(row) {
                    let delay = ray.delay as usize;
                    let alpha = ray.delay - delay as f64;
                    let recent = self.cursor.wrapping_sub(delay);
                    if let (Some(a), Some(b)) = (
                        column.history.get(recent & self.mask),
                        column.history.get(recent.wrapping_sub(1) & self.mask),
                    ) {
                        *output += ray.gain * (a + alpha * (b - a));
                    }
                }
            }
            match self.remaining {
                0 => {}
                1 => column.rays = column.targets,
                _ => {
                    for (ray, step) in column
                        .rays
                        .iter_mut()
                        .flatten()
                        .zip(column.increments.iter().flatten())
                    {
                        ray.delay += step.delay;
                        ray.gain += step.gain;
                    }
                }
            }
        }
        self.remaining = self.remaining.saturating_sub(1);
        self.cursor = (self.cursor + 1) & self.mask;
        // Retain the original float32 pressure readout, then apply a fixed digital trim.
        const PCM_PER_PRESSURE_UNIT: f32 = 3. / 32.;
        pressure.map(|sample| f64::from(sample as f32 * PCM_PER_PRESSURE_UNIT))
    }

    fn reset(&mut self) {
        self.cursor = 0;
        for mode in self.modes.iter_mut() {
            mode.previous_velocity = 0.0;
        }
        for column in self.columns.iter_mut() {
            column.history.fill(0.);
        }
    }
}

impl<const N: usize> BridgePort for StringGroup<N> {
    fn velocity_mps(&self) -> f64 {
        self.bridge_velocity
    }
    fn inverse_mass_per_kg(&self) -> f64 {
        self.bridge_inverse_mass
    }
    fn apply_impulse(&mut self, impulse_ns: f64) {
        self.bridge_velocity += impulse_ns * self.bridge_inverse_mass;
        for partial in self.partials.iter_mut() {
            partial
                .model
                .apply_bridge_impulse(partial.bridge_shape * impulse_ns);
        }
    }
}

impl DamperContact {
    fn clear(&mut self) -> bool {
        self.initial_energy = 0.0;
        self.remaining = 0;
        let changed = self.factor != 1.0;
        self.factor = 1.0;
        changed
    }

    fn advance(&mut self, action: &KeyAction, previous: f64, inverse_clearance: f64) -> bool {
        let lift = action.damper_lift;
        let moving = lift != previous;
        if !moving && self.initial_energy == 0.0 {
            return false;
        }
        let overlap = 1.0 - lift * inverse_clearance;
        if lift <= 0.0 || overlap <= 0.0 || action.pedal_lift <= 0.0 {
            return self.clear();
        }
        let energy = action.diagnostics.string_energy_joules;
        if self.initial_energy == 0.0 {
            // Only a closing damper settling on the pedal starts a contact.
            // Travel through the same height on the way to rest stays unchanged.
            if lift >= previous || lift != action.pedal_lift || energy <= 1.0e-28 {
                return false;
            }
            self.initial_energy = energy;
        }
        if !moving && self.remaining > 0 {
            self.remaining -= 1;
            return false;
        }
        self.remaining = self.interval.saturating_sub(1);

        // Approximate squared vibration amplitude by the energy ratio. As
        // motion falls below the gap, only the residual viscous loss remains.
        let gap = self.gap_ratio * (1.0 - overlap);
        let threshold = (self.initial_energy * gap * gap).max(1.0e-30);
        let relative = energy * overlap * overlap / threshold;
        let fraction = ((relative - 1.0) * 0.8).clamp(0.0, 1.0);
        let floor = overlap * overlap;
        let contact = floor + (1.0 - floor) * (1.0 + 0.45 * (1.0 - overlap)) * fraction;
        let factor = contact * (self.coverage + (1.0 - self.coverage) * floor * floor);
        let changed = self.factor != factor;
        self.factor = factor;
        changed
    }
}

impl<const N: usize> StringGroup<N> {
    fn counts(&self) -> (usize, usize, usize) {
        let mut active_strings = [false; N];
        let mut active = 0;
        let mut configured = 0;
        for p in self.partials.iter() {
            configured += N;
            for (i, energy) in p.model.coordinate_energies_j().into_iter().enumerate() {
                if energy > 0.0 {
                    active_strings[i / 2] = true;
                    active += 1;
                }
            }
        }
        (
            configured,
            active,
            active_strings.into_iter().filter(|active| *active).count(),
        )
    }
    fn position(&self) -> f64 {
        self.partials
            .iter()
            .map(|p| p.model.contact_position_m())
            .sum()
    }

    fn damping_at_lift(&self, lift: f64) -> impl Fn(f64) -> f64 {
        let depth = 1.0 - lift;
        let factor = self
            .damper_contact
            .as_ref()
            .map_or(1.0, |contact| contact.factor);
        let overlap = self
            .inverse_damper_clearance
            .map(|inverse| (1.0 - lift * inverse).max(0.0) * factor);
        move |rest_rate| match overlap {
            Some(overlap) => rest_rate * overlap,
            None => rest_rate * depth * depth,
        }
    }
    fn retune(&mut self, width: f64, lift: f64) -> f64 {
        let damping = self.damping_at_lift(lift);
        self.partials
            .iter_mut()
            .map(|p| p.model.set_width_and_damper(width, damping(p.damper_rate)))
            .sum()
    }
    fn free_frame<const BOARD: bool>(&mut self, action: &mut KeyAction) -> f64 {
        let mut energies = [0.0; HAMMER_SUBSTEPS];
        let mut losses = [0.0; HAMMER_SUBSTEPS];
        let mut position = 0.0;
        let mut output = 0.0;
        self.bridge_velocity = 0.0;
        #[cfg(target_arch = "x86_64")]
        let tail = {
            let mut pairs = self.partials.chunks_exact_mut(2);
            for pair in pairs.by_ref() {
                if let [a, b] = pair {
                    let work = a.model.free_pair_frame(&mut b.model);
                    for (step, (energy, loss)) in work.into_iter().enumerate() {
                        energies[step] += energy[0];
                        energies[step] += energy[1];
                        losses[step] += loss[0];
                        losses[step] += loss[1];
                    }
                    for p in [a, b] {
                        position += p.model.contact_position_m();
                        let velocity = p.model.bridge_velocity_mps();
                        output += p.radiation * velocity;
                        if BOARD {
                            self.bridge_velocity += p.bridge_shape * velocity;
                        }
                    }
                }
            }
            pairs.into_remainder()
        };
        #[cfg(not(target_arch = "x86_64"))]
        let tail = self.partials.as_mut();
        for p in tail {
            for step in 0..HAMMER_SUBSTEPS {
                let (energy, loss) = p.model.free_step();
                energies[step] += energy;
                losses[step] += loss;
            }
            position += p.model.contact_position_m();
            let velocity = p.model.bridge_velocity_mps();
            output += p.radiation * velocity;
            if BOARD {
                self.bridge_velocity += p.bridge_shape * velocity;
            }
        }
        for (energy, loss) in energies.into_iter().zip(losses) {
            action.diagnostics.dissipated_energy_joules += loss;
            action.finish_contact(0.0, position, energy, 0.0);
        }
        output
    }

    fn frame<const BOARD: bool>(
        &mut self,
        action: &mut KeyAction,
        sounded: bool,
        width: f64,
        tuning_changed: bool,
    ) -> (f64, f64) {
        let previous_lift = action.damper_lift;
        let lift_changed = action.move_damper();
        let contact_changed = match (&mut self.damper_contact, self.inverse_damper_clearance) {
            (Some(contact), Some(inverse)) => contact.advance(action, previous_lift, inverse),
            _ => false,
        };
        if tuning_changed {
            action.diagnostics.tuning_work_joules += self.retune(width, action.damper_lift);
        } else if contact_changed
            || (lift_changed
                && self
                    .inverse_damper_clearance
                    .is_none_or(|inverse| previous_lift.min(action.damper_lift) * inverse < 1.0))
        {
            let damping = self.damping_at_lift(action.damper_lift);
            for p in self.partials.iter_mut() {
                p.model.set_damper_rate(damping(p.damper_rate));
            }
        }
        if !sounded {
            return (0.0, 0.0);
        }
        if !action.hammer_active {
            return (self.free_frame::<BOARD>(action), 0.0);
        }
        // Only extended bass keys need the larger stack buffer during contact.
        const SMALL: usize = 32;
        let contact = if self.partials.len() <= SMALL {
            self.hammer_frame::<SMALL>(action)
        } else {
            self.hammer_frame::<COUPLED_MODE_CAPACITY>(action)
        };
        let mut output = 0.0;
        self.bridge_velocity = 0.0;
        for p in self.partials.iter() {
            let velocity = p.model.bridge_velocity_mps();
            output += p.radiation * velocity;
            if BOARD {
                self.bridge_velocity += p.bridge_shape * velocity;
            }
        }
        (output, contact)
    }

    fn hammer_frame<const CAPACITY: usize>(&mut self, action: &mut KeyAction) -> f64 {
        let h = action.step_seconds;
        let mut contact = 0.0;
        for _ in 0..HAMMER_SUBSTEPS {
            let mut before = 0.0;
            let mut free_position = 0.0;
            let mut compliance = 0.5 * h * h / action.hammer_parameters.mass_kg;
            let mut motions: [_; CAPACITY] = core::array::from_fn(|_| None);
            for (slot, p) in motions.iter_mut().zip(self.partials.iter_mut()) {
                let motion = p.model.free_motion();
                before += motion.contact_position_before_m;
                free_position += motion.contact_position_after_m;
                compliance += motion.contact_compliance_m_per_n;
                *slot = Some(motion);
            }
            let compression = action.hammer_position - before;
            let force = action.advance_hammer(compression, free_position, compliance);
            contact += force;
            let mut energy = 0.0;
            let mut position = 0.0;
            for motion in motions.into_iter().flatten() {
                let work = motion.advance(force);
                position += work.contact_position_m;
                energy += work.stored_joules;
                action.diagnostics.dissipated_energy_joules +=
                    work.string_loss_joules + work.bridge_loss_joules;
            }
            action.finish_contact(compression, position, energy, force);
        }
        contact / HAMMER_SUBSTEPS as f64
    }

    fn strike_position(&mut self, action: &mut KeyAction, shift: Option<f32>) -> f64 {
        if let Some(shift) = shift {
            if action.hammer_active {
                action.catch_hammer(self.position());
            }
            for partial in self.partials.iter_mut() {
                partial.model.set_grand_shift(f64::from(shift));
            }
        }
        self.position()
    }

    fn reset(&mut self, width: f64) {
        self.bridge_velocity = 0.0;
        if let Some(contact) = &mut self.damper_contact {
            contact.clear();
        }
        for p in self.partials.iter_mut() {
            p.model.reset();
        }
        self.retune(width, 0.0);
    }
}

pub struct UnisonKey {
    pub action: KeyAction,
    pub group: Courses,
    pub gain: f64,
    pub sounded: bool,
    pub width: f64,
    pub target_width: f64,
    pub default_width: f64,
    pub shift_position: f32,
    pub applied_shift: f32,
}

impl UnisonKey {
    pub fn counts(&self) -> (usize, usize, usize) {
        match &self.group {
            Courses::Single(g) => g.counts(),
            Courses::Double(g) => g.counts(),
            Courses::Triple(g) => g.counts(),
        }
    }
    pub fn reset(&mut self) {
        self.action.reset();
        self.shift_position = 0.0;
        self.sounded = false;
        self.width = self.default_width;
        self.target_width = self.default_width;
        match &mut self.group {
            Courses::Single(group) => group.reset(self.width),
            Courses::Double(group) => group.reset(self.width),
            Courses::Triple(group) => group.reset(self.width),
        }
    }
    fn event(&mut self, event: PianoEvent) {
        let position = if matches!(event.kind, PianoEventKind::NoteOn { .. }) {
            let shift = (self.shift_position != self.applied_shift).then_some(self.shift_position);
            self.applied_shift = self.shift_position;
            match &mut self.group {
                Courses::Single(group) => group.position(),
                Courses::Double(group) => group.strike_position(&mut self.action, shift),
                Courses::Triple(group) => group.strike_position(&mut self.action, shift),
            }
        } else {
            0.0
        };
        self.action.apply_event(event, position);
        self.sounded |= self.action.hammer_active;
    }
    fn frame<const BOARD: bool>(&mut self) -> (f64, f64) {
        let changing = self.width != self.target_width;
        if changing {
            let increment = 50.0 * self.action.step_seconds * HAMMER_SUBSTEPS as f64;
            self.width = if self.width < self.target_width {
                (self.width + increment).min(self.target_width)
            } else {
                (self.width - increment).max(self.target_width)
            };
        }
        let (value, contact) = match &mut self.group {
            Courses::Single(group) => {
                group.frame::<BOARD>(&mut self.action, self.sounded, self.width, changing)
            }
            Courses::Double(group) => {
                group.frame::<BOARD>(&mut self.action, self.sounded, self.width, changing)
            }
            Courses::Triple(group) => {
                group.frame::<BOARD>(&mut self.action, self.sounded, self.width, changing)
            }
        };
        (self.gain * value, contact)
    }
}

pub struct UnisonKeyboard<'a> {
    pub keys: &'a mut [UnisonKey],
}
impl UnisonKeyboard<'_> {
    pub fn process_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        output: &mut [f32],
    ) -> Result<BlockReport, RenderError> {
        process_block(self, start, events, output)
    }
    fn index(&self, note: u8) -> Option<usize> {
        Some(usize::from(
            note.checked_sub(self.keys.first()?.action.note)?,
        ))
    }
}
impl RenderInstrument for UnisonKeyboard<'_> {
    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        if let PianoEventKind::UnaCorda { position } = event.kind {
            return if (0.0..=1.0).contains(&position) {
                Ok(())
            } else {
                Err(RenderError::InvalidPedalPosition)
            };
        }
        if let PianoEventKind::UnisonWidth { width } = event.kind {
            return if (0.0..=2.0).contains(&width) {
                Ok(())
            } else {
                Err(RenderError::UnsupportedControl)
            };
        }
        let key = match event.kind {
            PianoEventKind::SilentKeyDown { note }
            | PianoEventKind::NoteOn { note, .. }
            | PianoEventKind::NoteOff { note, .. } => self
                .index(note)
                .and_then(|i| self.keys.get(i))
                .ok_or(RenderError::UnsupportedNote(note))?,
            _ => self.keys.first().ok_or(RenderError::UnsupportedNote(0))?,
        };
        key.action.validate_event(event)
    }
    fn apply_event(&mut self, event: PianoEvent) {
        match event.kind {
            PianoEventKind::SilentKeyDown { note }
            | PianoEventKind::NoteOn { note, .. }
            | PianoEventKind::NoteOff { note, .. } => {
                if let Some(key) = self.index(note).and_then(|i| self.keys.get_mut(i)) {
                    key.event(event);
                }
            }
            PianoEventKind::UnisonWidth { width } => {
                for key in self.keys.iter_mut() {
                    key.target_width = f64::from(width);
                }
            }
            PianoEventKind::UnaCorda { position } => {
                for key in self.keys.iter_mut() {
                    key.shift_position = position;
                }
            }
            PianoEventKind::BoardCoupling { .. } => {}
            PianoEventKind::Reset => self.reset(),
            PianoEventKind::Sustain { .. } | PianoEventKind::Sostenuto { .. } => {
                for key in self.keys.iter_mut() {
                    key.event(event);
                }
            }
        }
    }
    fn render_frame(&mut self) -> f64 {
        self.keys.iter_mut().map(|key| key.frame::<false>().0).sum()
    }
    fn key_down(&self) -> bool {
        self.keys.iter().any(|key| key.action.key_down)
    }
    fn reset(&mut self) {
        for key in self.keys.iter_mut() {
            key.reset();
        }
    }
}

pub struct CouplingControl {
    pub amount: f64,
    pub target: f64,
    pub increment: f64,
}

/// Read-only projection of hammer reaction onto a damped radiating mode.
/// The mechanical integrator has already applied the complete contact impulse.
pub struct HammerRadiator<const P: usize> {
    pub projections: [f64; P],
    pub pickups: [f64; 2],
    pub pole: [f64; 2],
    pub loss_over_omega: f64,
    pub phase: [f64; 2],
    pub previous_velocity: f64,
    pub force: f64,
}

impl<const P: usize> HammerRadiator<P> {
    pub(super) fn pressure_step(&mut self) -> f64 {
        let [c, s] = self.pole;
        // The frame duration in the impulse F dt cancels the division by dt
        // in the acceleration readout. State is velocity scaled by rate.
        let a = self.phase[0] + self.force;
        let b = self.phase[1];
        self.force = 0.0;
        self.phase = [c * a - s * b, s * a + c * b];
        let velocity = self.phase[0] - self.loss_over_omega * self.phase[1];
        let pressure = velocity - self.previous_velocity;
        self.previous_velocity = velocity;
        pressure
    }
}

pub struct BoardKeyboard<'a, const P: usize = 13> {
    pub capture: Option<&'a mut DryCapture>,
    pub hammer_radiation: &'a mut [HammerRadiator<P>],
    pub strings: UnisonKeyboard<'a>,
    pub board: BoardState<P, &'a mut [Mode<P>]>,
    pub springs: Option<&'a mut [BridgeSpring; P]>,
    pub midpoint_pickup: bool,
    pub gain: f64,
    pub dissipated: &'a mut f64,
    pub coupling: &'a mut CouplingControl,
}

impl<const P: usize> BoardKeyboard<'_, P> {
    fn stereo_frame(&mut self) -> [f64; 2] {
        let control = &mut self.coupling;
        if control.amount < control.target {
            control.amount = (control.amount + control.increment).min(control.target);
        } else if control.amount > control.target {
            control.amount = (control.amount - control.increment).max(control.target);
        }
        let mut dry = 0.0;
        for (port, key) in self.strings.keys.iter_mut().enumerate() {
            let spring = self
                .springs
                .as_mut()
                .and_then(|springs| springs.get_mut(port));
            let exchange = match &mut key.group {
                Courses::Single(g) => self.board.couple_joint(port, g, control.amount, spring),
                Courses::Double(g) => self.board.couple_joint(port, g, control.amount, spring),
                Courses::Triple(g) => self.board.couple_joint(port, g, control.amount, spring),
            };
            if let Some(work) = exchange {
                key.sounded |= work.impulse_ns != 0.0;
                key.action.diagnostics.bridge_work_joules += work.string_work_j;
                *self.dissipated += work.loss_j;
            }
            let (sound, force) = key.frame::<true>();
            dry += sound;
            if force != 0.0 {
                for mode in self.hammer_radiation.iter_mut() {
                    if let Some(weight) = mode.projections.get(port) {
                        mode.force += weight * force;
                    }
                }
            }
        }
        if let Some(capture) = &mut self.capture {
            *self.dissipated += self.board.step();
            return capture.microphone_output(self.board.mode_velocities_mps());
        }
        let (loss, pickup) = if self.midpoint_pickup {
            self.board.step_with_midpoint_pickup()
        } else {
            (self.board.step(), self.board.stereo_velocity_mps())
        };
        *self.dissipated += loss;
        let mut stereo = pickup.map(|v| dry + self.gain * v);
        for mode in self.hammer_radiation.iter_mut() {
            let pressure = mode.pressure_step();
            for (out, weight) in stereo.iter_mut().zip(mode.pickups) {
                *out += pressure * weight;
            }
        }
        stereo
    }

    pub fn process_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        output: &mut [f32],
    ) -> Result<BlockReport, RenderError> {
        process_block(self, start, events, output)
    }

    pub fn process_stereo_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        left: &mut [f32],
        right: &mut [f32],
    ) -> Result<BlockReport, RenderError> {
        if left.len() != right.len() {
            return Err(RenderError::ChannelLengthMismatch);
        }
        let mut right = right.iter_mut();
        crate::realtime::process_frames(self, start, events, left, |instrument, l| {
            let [lv, rv] = instrument.stereo_frame();
            *l = lv as f32;
            if let Some(r) = right.next() {
                *r = rv as f32;
                return l.is_finite() && r.is_finite();
            }
            false
        })
    }
}

impl<const P: usize> RenderInstrument for BoardKeyboard<'_, P> {
    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        if let PianoEventKind::BoardCoupling { amount } = event.kind {
            return if (0.0..=1.0).contains(&amount) {
                Ok(())
            } else {
                Err(RenderError::UnsupportedControl)
            };
        }
        self.strings.validate_event(event)
    }
    fn apply_event(&mut self, event: PianoEvent) {
        if let PianoEventKind::BoardCoupling { amount } = event.kind {
            self.coupling.target = f64::from(amount);
        } else if matches!(event.kind, PianoEventKind::Reset) {
            self.reset();
        } else {
            self.strings.apply_event(event);
        }
    }
    fn render_frame(&mut self) -> f64 {
        let [l, r] = self.stereo_frame();
        0.5 * (l + r)
    }
    fn key_down(&self) -> bool {
        self.strings.key_down()
    }
    fn reset(&mut self) {
        self.strings.reset();
        self.board.reset();
        for mode in self.hammer_radiation.iter_mut() {
            mode.force = 0.0;
            mode.phase = [0.0; 2];
            mode.previous_velocity = 0.0;
        }
        if let Some(capture) = &mut self.capture {
            capture.reset();
        }
        if let Some(springs) = &mut self.springs {
            for spring in springs.iter_mut() {
                spring.reset();
            }
        }
        self.coupling.amount = 1.0;
        self.coupling.target = 1.0;
        *self.dissipated = 0.0;
    }
}
