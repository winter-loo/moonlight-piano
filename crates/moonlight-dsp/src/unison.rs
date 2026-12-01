use crate::realtime::{
    process_block, BlockReport, KeyAction, PianoEvent, PianoEventKind, RenderError,
    RenderInstrument, HAMMER_SUBSTEPS, MODE_CAPACITY,
};
use moonlight_physics::unison::UnisonPartial;

pub struct Partial<const N: usize> {
    pub model: UnisonPartial<N>,
    pub radiation: f64,
    pub damper_rate: f64,
}

pub struct StringGroup<const N: usize> {
    pub partials: [Option<Partial<N>>; MODE_CAPACITY],
}

impl<const N: usize> StringGroup<N> {
    fn counts(&self) -> (usize, usize, usize) {
        let mut active_strings = [false; N];
        let mut active = 0;
        let mut configured = 0;
        for p in self.partials.iter().flatten() {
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
            .flatten()
            .map(|p| p.model.contact_position_m())
            .sum()
    }

    fn set_damper(&mut self, lift: f64) {
        let depth = 1.0 - lift;
        for p in self.partials.iter_mut().flatten() {
            p.model.set_damper_rate(p.damper_rate * depth * depth);
        }
    }

    fn frame(&mut self, action: &mut KeyAction, sounded: bool) -> f64 {
        if action.move_damper() {
            self.set_damper(action.damper_lift);
        }
        if !sounded {
            return 0.0;
        }
        let h = action.step_seconds;
        for _ in 0..HAMMER_SUBSTEPS {
            let compression = action.hammer_position - self.position();
            let mut free_position = 0.0;
            let mut compliance = 0.5 * h * h / action.hammer_parameters.mass_kg;
            let motions = self.partials.each_mut().map(|p| {
                p.as_mut().map(|p| {
                    let motion = p.model.free_motion();
                    free_position += motion.contact_position_after_m;
                    compliance += motion.contact_compliance_m_per_n;
                    motion
                })
            });
            let force = action.advance_hammer(compression, free_position, compliance);
            for motion in motions.into_iter().flatten() {
                let work = motion.advance(force);
                action.diagnostics.dissipated_energy_joules +=
                    work.string_loss_joules + work.bridge_loss_joules;
            }
            let energy = self
                .partials
                .iter()
                .flatten()
                .flat_map(|p| p.model.coordinate_energies_j())
                .sum();
            action.finish_contact(compression, self.position(), energy, force);
        }
        self.partials
            .iter()
            .flatten()
            .map(|p| p.radiation * p.model.bridge_velocity_mps())
            .sum()
    }

    fn reset(&mut self) {
        for p in self.partials.iter_mut().flatten() {
            p.model.reset();
        }
        self.set_damper(0.0);
    }
}

// The host allocates all 13 key slots together before playback. Keep each bank inline.
#[allow(clippy::large_enum_variant)]
pub enum Courses {
    Single(StringGroup<2>),
    Double(StringGroup<4>),
    Triple(StringGroup<6>),
}

pub struct UnisonKey {
    pub action: KeyAction,
    pub group: Courses,
    pub gain: f64,
    pub sounded: bool,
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
        self.sounded = false;
        match &mut self.group {
            Courses::Single(group) => group.reset(),
            Courses::Double(group) => group.reset(),
            Courses::Triple(group) => group.reset(),
        }
    }
    fn event(&mut self, event: PianoEvent) {
        let position = if matches!(event.kind, PianoEventKind::NoteOn { .. }) {
            match &self.group {
                Courses::Single(group) => group.position(),
                Courses::Double(group) => group.position(),
                Courses::Triple(group) => group.position(),
            }
        } else {
            0.0
        };
        self.action.apply_event(event, position);
        self.sounded |= self.action.hammer_active;
    }
    fn frame(&mut self) -> f64 {
        let value = match &mut self.group {
            Courses::Single(group) => group.frame(&mut self.action, self.sounded),
            Courses::Double(group) => group.frame(&mut self.action, self.sounded),
            Courses::Triple(group) => group.frame(&mut self.action, self.sounded),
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
}
impl RenderInstrument for UnisonKeyboard<'_> {
    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        let key = match event.kind {
            PianoEventKind::NoteOn { note, .. } | PianoEventKind::NoteOff { note, .. } => self
                .index(note)
                .and_then(|i| self.keys.get(i))
                .ok_or(RenderError::UnsupportedNote(note))?,
            _ => self.keys.first().ok_or(RenderError::UnsupportedNote(0))?,
        };
        key.action.validate_event(event)
    }
    fn apply_event(&mut self, event: PianoEvent) {
        match event.kind {
            PianoEventKind::NoteOn { note, .. } | PianoEventKind::NoteOff { note, .. } => {
                if let Some(key) = self.index(note).and_then(|i| self.keys.get_mut(i)) {
                    key.event(event);
                }
            }
            PianoEventKind::Reset => self.reset(),
            PianoEventKind::Sustain { .. } => {
                for key in self.keys.iter_mut() {
                    key.event(event);
                }
            }
        }
    }
    fn render_frame(&mut self) -> f64 {
        self.keys.iter_mut().map(UnisonKey::frame).sum()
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
