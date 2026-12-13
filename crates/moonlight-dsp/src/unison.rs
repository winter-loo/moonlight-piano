use crate::realtime::{
    process_block, BlockReport, KeyAction, PianoEvent, PianoEventKind, RenderError,
    RenderInstrument, HAMMER_SUBSTEPS, MODE_CAPACITY,
};
use moonlight_physics::soundboard::{BoardState, BridgePort, BridgeSpring, Mode};

#[path = "unison/mechanics.rs"]
mod mechanics;
#[path = "unison/storage.rs"]
mod storage;
pub use mechanics::Mechanism;
pub use storage::{
    CaptureColumn, CaptureMode, Courses, DryCapture, Partial, Ray, StringGroup, CAPTURE_COLUMNS,
    CAPTURE_ROWS,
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
        let overlap = self
            .inverse_damper_clearance
            .map(|inverse| (1.0 - lift * inverse).max(0.0));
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
        for p in self.partials.iter_mut() {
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
    ) -> f64 {
        let previous_lift = action.damper_lift;
        let lift_changed = action.move_damper();
        if tuning_changed {
            action.diagnostics.tuning_work_joules += self.retune(width, action.damper_lift);
        } else if lift_changed
            && self
                .inverse_damper_clearance
                .is_none_or(|inverse| previous_lift.min(action.damper_lift) * inverse < 1.0)
        {
            let damping = self.damping_at_lift(action.damper_lift);
            for p in self.partials.iter_mut() {
                p.model.set_damper_rate(damping(p.damper_rate));
            }
        }
        if !sounded {
            return 0.0;
        }
        if !action.hammer_active {
            return self.free_frame::<BOARD>(action);
        }
        let h = action.step_seconds;
        for _ in 0..HAMMER_SUBSTEPS {
            let mut before = 0.0;
            let mut free_position = 0.0;
            let mut compliance = 0.5 * h * h / action.hammer_parameters.mass_kg;
            let mut motions: [_; MODE_CAPACITY] = core::array::from_fn(|_| None);
            for (slot, p) in motions.iter_mut().zip(self.partials.iter_mut()) {
                let motion = p.model.free_motion();
                before += motion.contact_position_before_m;
                free_position += motion.contact_position_after_m;
                compliance += motion.contact_compliance_m_per_n;
                *slot = Some(motion);
            }
            let compression = action.hammer_position - before;
            let force = action.advance_hammer(compression, free_position, compliance);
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
        let mut output = 0.0;
        self.bridge_velocity = 0.0;
        for p in self.partials.iter() {
            let velocity = p.model.bridge_velocity_mps();
            output += p.radiation * velocity;
            if BOARD {
                self.bridge_velocity += p.bridge_shape * velocity;
            }
        }
        output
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
        for p in self.partials.iter_mut() {
            p.model.reset();
        }
        self.retune(width, 0.0);
    }
}

/// MIDI-equivalent return travel. Only unheld frames after backcheck count.
pub(crate) struct KeyReturn {
    elapsed: u32,
    full: u32,
}

impl KeyReturn {
    pub(crate) fn new(full: u32) -> Self {
        Self {
            elapsed: full,
            full,
        }
    }

    fn depress(&mut self) -> f64 {
        let u = f64::from(self.elapsed) / f64::from(self.full);
        self.elapsed = 0;
        u * (2.0 - u)
    }
}

pub struct UnisonKey {
    pub action: KeyAction,
    pub(crate) key_return: Option<KeyReturn>,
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
        if let Some(travel) = &mut self.key_return {
            travel.elapsed = travel.full;
        }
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
    fn event(&mut self, mut event: PianoEvent) {
        let mut available = 1.0;
        if let Some(travel) = &mut self.key_return {
            if let PianoEventKind::NoteOn { note, velocity } = event.kind {
                if velocity <= 0.0 {
                    event.kind = PianoEventKind::NoteOff {
                        note,
                        release_velocity: 0.0,
                    };
                }
            }
            match event.kind {
                PianoEventKind::SilentKeyDown { .. } => travel.elapsed = 0,
                PianoEventKind::NoteOff { .. } if !self.action.key_down => return,
                PianoEventKind::NoteOn { .. } => {
                    available = travel.depress();
                    if available == 0.0 {
                        // No new stroke: preserve a flying hammer and its original string weights.
                        self.action.key_down = true;
                        return;
                    }
                }
                _ => {}
            }
        }
        if let PianoEventKind::NoteOn { velocity, .. } = event.kind {
            let shift = (self.shift_position != self.applied_shift).then_some(self.shift_position);
            self.applied_shift = self.shift_position;
            let position = match &mut self.group {
                Courses::Single(group) => group.position(),
                Courses::Double(group) => group.strike_position(&mut self.action, shift),
                Courses::Triple(group) => group.strike_position(&mut self.action, shift),
            };
            self.action.strike(velocity, position, available);
        } else {
            self.action.apply_event(event, 0.0);
        }
        self.sounded |= self.action.hammer_active;
    }
    fn frame<const BOARD: bool>(&mut self) -> f64 {
        if let Some(travel) = &mut self.key_return {
            if !self.action.key_down && !self.action.hammer_active && travel.elapsed < travel.full {
                travel.elapsed += 1;
            }
        }
        let changing = self.width != self.target_width;
        if changing {
            let increment = 50.0 * self.action.step_seconds * HAMMER_SUBSTEPS as f64;
            self.width = if self.width < self.target_width {
                (self.width + increment).min(self.target_width)
            } else {
                (self.width - increment).max(self.target_width)
            };
        }
        let value = match &mut self.group {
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
        self.gain * value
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

    fn key_event(&mut self, note: u8, event: PianoEvent, mechanism: Option<&mut Mechanism>) {
        let Some(key) = self.index(note).and_then(|i| self.keys.get_mut(i)) else {
            return;
        };
        let before = key.action.diagnostics.input_energy_joules;
        let pressed = key.action.key_down;
        key.event(event);
        if let Some(m) = mechanism.filter(|m| m.enabled()) {
            if key.action.diagnostics.input_energy_joules > before {
                m.key_motion(note, key.action.diagnostics.initial_velocity_mps, 0.);
            } else if pressed && !key.action.key_down {
                m.key_motion(note, 0., key.action.closing_speed / 80.);
            }
        }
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
                self.key_event(note, event, None);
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
            PianoEventKind::BoardCoupling { .. }
            | PianoEventKind::MechanicalLevel { .. }
            | PianoEventKind::MechanicalWear { .. } => {}
            PianoEventKind::Reset => self.reset(),
            PianoEventKind::Sustain { .. } | PianoEventKind::Sostenuto { .. } => {
                for key in self.keys.iter_mut() {
                    key.event(event);
                }
            }
        }
    }
    fn render_frame(&mut self) -> f64 {
        self.keys.iter_mut().map(UnisonKey::frame::<false>).sum()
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

pub struct BoardKeyboard<'a, const P: usize = 13> {
    pub capture: Option<&'a mut DryCapture>,
    pub mechanism: Option<&'a mut Mechanism>,
    pub strings: UnisonKeyboard<'a>,
    pub board: BoardState<P, &'a mut [Mode<P>]>,
    pub springs: Option<&'a mut [BridgeSpring; P]>,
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
        let mut mechanism = self.mechanism.as_deref_mut().filter(|m| m.enabled());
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
            if let Some(m) = &mut mechanism {
                let lift = key.action.damper_lift;
                let flying = key.action.hammer_active;
                let speed = key.action.hammer_velocity;
                dry += key.frame::<true>();
                m.observe(&key.action, lift, flying, speed);
            } else {
                dry += key.frame::<true>();
            }
        }
        *self.dissipated += self.board.step();
        let mut audio = if let Some(capture) = &mut self.capture {
            capture.microphone_output(self.board.mode_velocities_mps())
        } else {
            self.board
                .stereo_velocity_mps()
                .map(|v| dry + self.gain * v)
        };
        if let Some(m) = mechanism {
            m.mix(&mut audio);
        }
        audio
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
        if let PianoEventKind::MechanicalLevel { amount }
        | PianoEventKind::MechanicalWear { amount } = event.kind
        {
            return if self.mechanism.is_some() && (0.0..=1.0).contains(&amount) {
                Ok(())
            } else {
                Err(RenderError::UnsupportedControl)
            };
        }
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
        match event.kind {
            PianoEventKind::BoardCoupling { amount } => self.coupling.target = f64::from(amount),
            PianoEventKind::Reset => self.reset(),
            PianoEventKind::NoteOn { note, .. } | PianoEventKind::NoteOff { note, .. } => {
                self.strings
                    .key_event(note, event, self.mechanism.as_deref_mut());
            }
            _ => {
                if let Some(m) = &mut self.mechanism {
                    m.control(event.kind);
                }
                self.strings.apply_event(event);
            }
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
        if let Some(m) = &mut self.mechanism {
            m.reset();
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
