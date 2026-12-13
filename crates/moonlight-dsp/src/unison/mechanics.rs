//! A separate stereo pickup for the key bed, backcheck, damper rail and pedals.
//! The force signals come from the action. No pickup state is fed back into it.

use crate::realtime::{KeyAction, PianoEventKind};

fn magnitude(value: f64) -> f64 {
    if value < 0.0 {
        -value
    } else {
        value
    }
}

#[derive(Default, Clone, Copy)]
struct Motion {
    displacement: f64,
    velocity: f64,
}

struct Resonance {
    cosine: f64,
    sine: f64,
    channels: [Motion; 2],
}

impl Resonance {
    fn new(rate: f64, frequency: f64, decay: f64) -> Self {
        // Cayley rotation with a strictly contracting radius. Decay is a nominal T60.
        let t = core::f64::consts::PI * frequency / rate;
        let radius = 1.0 - 6.907755278982137 / (rate * decay);
        Self {
            cosine: radius * (1.0 - t * t) / (1.0 + t * t),
            sine: radius * 2.0 * t / (1.0 + t * t),
            channels: [Motion::default(); 2],
        }
    }

    fn advance(&mut self, drive: [f64; 2], output: &mut [f64; 2]) {
        for ((state, force), sample) in self.channels.iter_mut().zip(drive).zip(output) {
            let v = state.velocity + force;
            let q = state.displacement;
            state.displacement = self.cosine * q + self.sine * v;
            state.velocity = self.cosine * v - self.sine * q;
            *sample += state.displacement;
        }
    }
}

struct Impact {
    body: Resonance,
    edge: Resonance,
    impulse: [f64; 2],
    friction: [f64; 2],
    fade: f64,
    tail: u32,
    remaining: u32,
}

impl Impact {
    fn new(rate: f64, body_hz: f64, edge_hz: f64, decay: f64) -> Self {
        Self {
            body: Resonance::new(rate, body_hz, decay),
            edge: Resonance::new(rate, edge_hz, 0.42 * decay),
            impulse: [0.; 2],
            friction: [0.; 2],
            fade: 1.0 - 28.0 / (rate * decay),
            tail: (4.5 * decay * rate) as u32,
            remaining: 0,
        }
    }

    fn excite(&mut self, pan: f64, speed: f64) {
        self.remaining = self.tail;
        for (input, weight) in self.impulse.iter_mut().zip([1.0 - pan, 1.0 + pan]) {
            *input += speed * weight;
        }
    }

    fn render(&mut self, grain: f64, wear: f64, output: &mut [f64; 2]) {
        if self.remaining == 0 {
            return;
        }
        let impulse = core::mem::take(&mut self.impulse);
        self.body.advance(impulse, output);
        let mut edge = [0.; 2];
        for ((noise, drive), input) in self.friction.iter_mut().zip(&mut edge).zip(impulse) {
            *noise = (*noise * self.fade + input).min(2.0);
            *drive = (0.12 + 0.55 * wear) * input + *noise * grain * (0.02 + 0.12 * wear);
        }
        self.edge.advance(edge, output);
        // An active pedal must not keep an idle backcheck ringing into denormals.
        self.remaining -= 1;
        if self.remaining == 0 {
            self.clear();
        }
    }

    fn clear(&mut self) {
        self.remaining = 0;
        self.body.channels = [Motion::default(); 2];
        self.edge.channels = [Motion::default(); 2];
        self.impulse = [0.; 2];
        self.friction = [0.; 2];
    }
}

#[derive(Default)]
struct Pedal {
    target: f64,
    position: f64,
}

impl Pedal {
    fn change(&mut self, value: f32, enabled: bool) -> f64 {
        let position = f64::from(value);
        let step = magnitude(position - self.target);
        self.target = position;
        if !enabled {
            self.position = position;
        }
        // The remaining travel estimates speed through a sequence of controller steps.
        step * magnitude(self.target - self.position)
    }
}

pub struct Mechanism {
    key: Impact,
    catch: Impact,
    felt: Impact,
    pedals: Impact,
    sustain: Pedal,
    sostenuto: Pedal,
    shift: Pedal,
    clearance: f64,
    seed: u32,
    random: u32,
    rate: f64,
    level: f64,
    target: f64,
    wear: f64,
}

impl Mechanism {
    pub fn new(rate: u32, seed: u64, clearance: f64) -> Self {
        let rate = f64::from(rate);
        let seed = ((seed as u32) ^ (seed >> 32) as u32).max(1);
        Self {
            key: Impact::new(rate, 183., 842., 0.054),
            catch: Impact::new(rate, 738., 2270., 0.026),
            felt: Impact::new(rate, 321., 1190., 0.038),
            pedals: Impact::new(rate, 91., 484., 0.088),
            sustain: Pedal::default(),
            sostenuto: Pedal::default(),
            shift: Pedal::default(),
            clearance,
            seed,
            random: seed,
            rate,
            level: 0.0,
            target: 0.0,
            wear: 0.0,
        }
    }

    pub fn enabled(&self) -> bool {
        self.level > 0.0 || self.target > 0.0
    }

    pub fn control(&mut self, kind: PianoEventKind) {
        let active = self.enabled();
        let (strength, pan) = match kind {
            PianoEventKind::MechanicalLevel { amount } => {
                self.target = f64::from(amount);
                if !self.enabled() {
                    self.silence();
                    for pedal in [&mut self.sustain, &mut self.sostenuto, &mut self.shift] {
                        pedal.position = pedal.target;
                    }
                }
                return;
            }
            PianoEventKind::MechanicalWear { amount } => {
                self.wear = f64::from(amount);
                return;
            }
            PianoEventKind::Sustain { position } => (self.sustain.change(position, active), 0.08),
            PianoEventKind::Sostenuto { position } => {
                (self.sostenuto.change(position, active), 0.0)
            }
            PianoEventKind::UnaCorda { position } => (self.shift.change(position, active), -0.08),
            _ => return,
        };
        if strength > 0.0 {
            self.pedals.excite(pan, 0.16 * strength);
        }
    }

    fn pan(note: u8) -> f64 {
        (f64::from(note) - 64.5) / 128.0
    }

    pub fn key_motion(&mut self, note: u8, hammer_speed: f64, release: f64) {
        self.key
            .excite(Self::pan(note), 0.065 * hammer_speed + 0.075 * release);
    }

    pub fn observe(&mut self, key: &KeyAction, previous_lift: f64, flying: bool, speed: f64) {
        if flying && !key.hammer_active {
            self.catch
                .excite(Self::pan(key.note), 0.038 * magnitude(speed));
        }
        let landed = if self.clearance > 0.0 {
            previous_lift >= self.clearance && key.damper_lift < self.clearance
        } else {
            previous_lift > 0.0 && key.damper_lift == 0.0
        };
        if key.has_damper && landed {
            let closing = (previous_lift - key.damper_lift) * self.rate;
            self.felt.excite(Self::pan(key.note), 0.00025 * closing);
        }
    }

    fn silence(&mut self) {
        self.key.clear();
        self.catch.clear();
        self.felt.clear();
        self.pedals.clear();
    }

    pub fn reset(&mut self) {
        self.silence();
        self.random = self.seed;
        self.level = 0.;
        self.target = 0.;
        self.wear = 0.;
        self.sustain = Pedal::default();
        self.sostenuto = Pedal::default();
        self.shift = Pedal::default();
    }

    pub fn mix(&mut self, audio: &mut [f64; 2]) {
        let step = 50.0 / self.rate;
        self.level = if self.target > self.level {
            (self.level + step).min(self.target)
        } else {
            (self.level - step).max(self.target)
        };
        for pedal in [&mut self.sustain, &mut self.sostenuto, &mut self.shift] {
            pedal.position += (pedal.target - pedal.position) * (100.0 / self.rate);
            if self.level == 0.0 || magnitude(pedal.target - pedal.position) < 1.0e-12 {
                pedal.position = pedal.target;
            }
        }
        if (self.key.remaining | self.catch.remaining | self.felt.remaining | self.pedals.remaining)
            == 0
        {
            return;
        }
        if self.level == 0.0 {
            self.silence();
            return;
        }
        self.random ^= self.random << 13;
        self.random ^= self.random >> 17;
        self.random ^= self.random << 5;
        let grain = f64::from(self.random as i32) / 2147483648.0;
        let mut output = [0.; 2];
        for body in [
            &mut self.key,
            &mut self.catch,
            &mut self.felt,
            &mut self.pedals,
        ] {
            body.render(grain, self.wear, &mut output);
        }
        for (sample, extra) in audio.iter_mut().zip(output) {
            *sample += 0.02 * self.level * extra / (1.0 + magnitude(extra));
        }
    }
}
