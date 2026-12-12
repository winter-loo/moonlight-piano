//! Opt-in whole-instrument replacement for a native Rust host.
//!
//! Construct and drop both endpoints off the audio thread. Keep the controller
//! on one control thread and call only `process_stereo_block` on the callback.
//! Each endpoint has one owner. A route change requires a new session.
//! This adapter does not change the C ABI or in-place parameter automation.

use std::ptr;
use std::sync::atomic::{AtomicPtr, AtomicU8, Ordering};
use std::sync::Arc;

use moonlight_dsp::{
    BlockReport, CapturePose, FullKeyboardEngine, PianoEvent, PianoEventKind, ProcessError,
    MAX_BLOCK_FRAMES,
};
use moonlight_model::{parse_physical_keyboard, ModelError, KEYBOARD_PACK_MAX_BYTES};

/// Owned DSP state per slot, excluding allocator overhead. Two slots can coexist.
/// The controller retains at most two bounded source strings for exact reuse.
pub const MAX_ENGINE_BYTES: usize = 8 * 1024 * 1024;
pub const SCRATCH_BYTES: usize = MAX_BLOCK_FRAMES * 2 * std::mem::size_of::<f32>();

#[derive(Debug, Copy, Clone)]
pub struct KeyboardRoute {
    pub sample_rate_hz: u32,
    pub seed: u64,
    pub capture: Option<CapturePose>,
}

#[derive(Debug)]
pub enum LoadError {
    Busy,
    InvalidGain,
    InPlaceUpdateRequired,
    Model(ModelError),
    Engine(ProcessError),
    TooLarge,
}

#[derive(Debug, Copy, Clone, PartialEq, Eq)]
#[repr(u8)]
pub enum SwitchState {
    Idle,
    Queued,
    Fading,
    /// The old instrument awaits reclamation on the control thread.
    Applied,
    /// The replacement failed to render and awaits reclamation.
    Rejected,
}

struct Instrument {
    engine: FullKeyboardEngine,
    gain: f32,
    failure: Option<ProcessError>,
}

struct Selection {
    id: Box<str>,
    source: Box<str>,
    gain: f32,
}

impl Instrument {
    fn prepare(
        text: &str,
        route: KeyboardRoute,
        gain: f32,
        active: Option<&Selection>,
    ) -> Result<(Box<Self>, Selection), LoadError> {
        // The host measures each pack at this specific capture and supplies a
        // fixed trim to a common reference. Never amplify or follow live levels.
        if !(gain > 0.0 && gain <= 1.0) {
            return Err(LoadError::InvalidGain);
        }
        let pack = parse_physical_keyboard(text, route.sample_rate_hz).map_err(LoadError::Model)?;
        if active.is_some_and(|a| a.id.as_ref() == pack.instrument_id()) {
            return Err(LoadError::InPlaceUpdateRequired);
        }
        let engine = FullKeyboardEngine::new_with_capture(
            &pack,
            route.sample_rate_hz,
            route.seed,
            route.capture,
        )
        .map_err(LoadError::Engine)?;
        if engine.state_counts().state_bytes > MAX_ENGINE_BYTES {
            return Err(LoadError::TooLarge);
        }
        let identity = Selection {
            id: pack.instrument_id().into(),
            source: text.into(),
            gain,
        };
        Ok((
            Box::new(Self {
                engine,
                gain,
                failure: None,
            }),
            identity,
        ))
    }

    fn render(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        left: &mut [f32],
        right: &mut [f32],
    ) -> Result<BlockReport, ProcessError> {
        let report = self
            .engine
            .process_stereo_block(start, events, left, right)?;
        if self.gain != 1.0 {
            for sample in left.iter_mut().chain(right) {
                *sample *= self.gain;
            }
        }
        Ok(report)
    }
}

// The control thread publishes exactly one candidate. The renderer and
// cancellation compete for Queued via a single CAS. Only its winner takes
// the pointer. After a fade the renderer publishes one retired instrument,
// which only the controller can collect. Release/acquire on state publishes
// the pointer and all instrument data in either direction.
struct Exchange {
    state: AtomicU8,
    slot: AtomicPtr<Instrument>,
    ownership: std::marker::PhantomData<Box<Instrument>>,
}

impl Exchange {
    fn state(&self) -> SwitchState {
        match self.state.load(Ordering::Acquire) {
            x if x == SwitchState::Queued as u8 => SwitchState::Queued,
            x if x == SwitchState::Fading as u8 => SwitchState::Fading,
            x if x == SwitchState::Applied as u8 => SwitchState::Applied,
            x if x == SwitchState::Rejected as u8 => SwitchState::Rejected,
            _ => SwitchState::Idle,
        }
    }

    fn publish(&self, instrument: Box<Instrument>, next: SwitchState) {
        self.slot
            .store(Box::into_raw(instrument), Ordering::Relaxed);
        self.state.store(next as u8, Ordering::Release);
    }

    fn claim(&self, next: SwitchState) -> Option<Box<Instrument>> {
        self.state
            .compare_exchange(
                SwitchState::Queued as u8,
                next as u8,
                Ordering::Acquire,
                Ordering::Relaxed,
            )
            .ok()?;
        self.take()
    }

    fn take(&self) -> Option<Box<Instrument>> {
        let raw = self.slot.swap(ptr::null_mut(), Ordering::Relaxed);
        if raw.is_null() {
            None
        } else {
            // SAFETY: publish uses Box::into_raw and transfers exclusive ownership.
            // A successful claim, an acquired retirement or exclusive shutdown
            // permits one owner to recover this value, clearing the slot first.
            Some(unsafe { Box::from_raw(raw) })
        }
    }
}

impl Drop for Exchange {
    fn drop(&mut self) {
        drop(self.take());
    }
}

pub struct KeyboardControl {
    exchange: Arc<Exchange>,
    route: KeyboardRoute,
    active: Selection,
    queued: Option<Selection>,
}

impl KeyboardControl {
    pub fn open(
        route: KeyboardRoute,
        text: &str,
        gain: f32,
    ) -> Result<(Self, KeyboardRenderer), LoadError> {
        let (current, active) = Instrument::prepare(text, route, gain, None)?;
        let exchange = Arc::new(Exchange {
            state: AtomicU8::new(SwitchState::Idle as u8),
            slot: AtomicPtr::new(ptr::null_mut()),
            ownership: std::marker::PhantomData,
        });
        let controller = Self {
            exchange: Arc::clone(&exchange),
            route,
            active,
            queued: None,
        };
        let renderer = KeyboardRenderer {
            exchange,
            current,
            incoming: None,
            scratch: vec![0.0; MAX_BLOCK_FRAMES * 2].into_boxed_slice(),
            fade_frames: (route.sample_rate_hz / 40).max(2),
            progress: 0,
            at_boundary: true,
            automated: false,
            last: [0.; 2],
            recovery: None,
        };
        Ok((controller, renderer))
    }

    pub fn state(&self) -> SwitchState {
        self.exchange.state()
    }

    /// Parse, validate, compile and publish on the controller. An identical
    /// pack and gain keep the existing vibrating state and return false.
    /// Same-instrument automation needs a state-preserving parameter path.
    pub fn prepare_and_queue(&mut self, text: &str, gain: f32) -> Result<bool, LoadError> {
        if self.state() != SwitchState::Idle {
            return Err(LoadError::Busy);
        }
        if text.len() > KEYBOARD_PACK_MAX_BYTES {
            return Err(LoadError::Model(ModelError::KeyboardPackTooLarge));
        }
        if text == self.active.source.as_ref() && gain == self.active.gain {
            return Ok(false);
        }
        let (prepared, identity) = Instrument::prepare(text, self.route, gain, Some(&self.active))?;
        self.queued = Some(identity);
        self.exchange.publish(prepared, SwitchState::Queued);
        Ok(true)
    }

    /// Cancel only while waiting for a phrase boundary. A running fade finishes.
    pub fn cancel(&mut self) -> bool {
        if let Some(candidate) = self.exchange.claim(SwitchState::Idle) {
            drop(candidate);
            self.queued = None;
            true
        } else {
            false
        }
    }

    /// A successful collection destroys the one retired instrument here.
    pub fn collect(&mut self) -> Option<Result<(), ProcessError>> {
        let state = self.state();
        if !matches!(state, SwitchState::Applied | SwitchState::Rejected) {
            return None;
        }
        let retired = self.exchange.take()?;
        if let Some(candidate) = self.queued.take() {
            if state == SwitchState::Applied {
                self.active = candidate;
            }
        }
        self.exchange
            .state
            .store(SwitchState::Idle as u8, Ordering::Release);
        Some(match retired.failure {
            Some(error) => Err(error),
            None => Ok(()),
        })
    }
}

pub struct KeyboardRenderer {
    exchange: Arc<Exchange>,
    current: Box<Instrument>,
    incoming: Option<Box<Instrument>>,
    scratch: Box<[f32]>,
    fade_frames: u32,
    progress: u32,
    at_boundary: bool,
    automated: bool,
    last: [f32; 2],
    recovery: Option<([f32; 2], u32)>,
}

impl KeyboardRenderer {
    pub fn fade_frames(&self) -> u32 {
        self.fade_frames
    }

    fn reject(&mut self, error: ProcessError) {
        if let Some(mut rejected) = self.incoming.take() {
            rejected.failure = Some(error);
            self.exchange.publish(rejected, SwitchState::Rejected);
        }
        self.progress = 0;
    }

    fn recover(&mut self, left: &mut [f32], right: &mut [f32]) {
        // After a partial fade the failed engine can no longer supply samples.
        // Rejoin the healthy engine from the last emitted sample over 1 ms.
        if let Some((anchor, position)) = self.recovery.as_mut() {
            let length = self.fade_frames / 25;
            for (l, r) in left.iter_mut().zip(right) {
                let w = weight(*position, length);
                *l = mix(anchor[0], *l, w);
                *r = mix(anchor[1], *r, w);
                *position += 1;
                if *position == length {
                    self.recovery = None;
                    break;
                }
            }
        }
    }

    fn active_error(&mut self, error: &ProcessError, claimed: bool) {
        if matches!(error, ProcessError::NonFiniteOutput) {
            // DSP reset invalidates events accumulated by the other engine.
            self.reject(ProcessError::NonFiniteOutput);
            self.automated = false;
            self.at_boundary = true;
            self.recovery = None;
        } else if claimed {
            if let Some(waiting) = self.incoming.take() {
                self.exchange.publish(waiting, SwitchState::Queued);
            }
        }
    }

    fn replacement_error(&mut self, error: ProcessError, left: &mut [f32], right: &mut [f32]) {
        if self.progress > 0 {
            self.recovery = Some((self.last, 0));
        }
        self.reject(error);
        self.recover(left, right);
    }

    /// The next eligible block begins a 25 ms complementary cubic fade. Delay
    /// replacement while notes or pedals are held; persistent width/coupling
    /// automation requires an explicit Reset. No key is implicitly re-struck.
    pub fn process_stereo_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        left: &mut [f32],
        right: &mut [f32],
    ) -> Result<BlockReport, ProcessError> {
        let mut claimed = false;
        if self.at_boundary
            && self.incoming.is_none()
            && self.recovery.is_none()
            && self.exchange.state() == SwitchState::Queued
        {
            self.incoming = self.exchange.claim(SwitchState::Fading);
            claimed = self.incoming.is_some();
        }
        let report = match self.current.render(start, events, left, right) {
            Ok(report) => report,
            Err(error) => {
                self.active_error(&error, claimed);
                return Err(error);
            }
        };
        for event in events {
            match event.kind {
                PianoEventKind::UnisonWidth { .. } | PianoEventKind::BoardCoupling { .. } => {
                    self.automated = true
                }
                PianoEventKind::Reset => self.automated = false,
                _ => {}
            }
        }
        self.at_boundary = !report.key_down
            && !self.automated
            && self.current.engine.sustain_position() == 0.0
            && self.current.engine.sostenuto_position() == 0.0
            && self.current.engine.grand_shift_position() == 0.0;
        let Some(incoming) = self.incoming.as_mut() else {
            self.recover(left, right);
            return Ok(report);
        };
        // The successful current render has already checked both channel lengths.
        let (scratch_l, scratch_r) = self.scratch.split_at_mut(MAX_BLOCK_FRAMES);
        let frames = left.len();
        let next = match incoming.render(
            start,
            events,
            &mut scratch_l[..frames],
            &mut scratch_r[..frames],
        ) {
            Ok(next) => next,
            Err(error) => {
                self.replacement_error(error, left, right);
                return Ok(report);
            }
        };
        let blend_frames = frames.min((self.fade_frames - self.progress) as usize);
        for index in 0..blend_frames {
            let w = weight(self.progress, self.fade_frames);
            left[index] = mix(left[index], scratch_l[index], w);
            right[index] = mix(right[index], scratch_r[index], w);
            self.progress += 1;
        }
        if self.progress == self.fade_frames {
            left[blend_frames..].copy_from_slice(&scratch_l[blend_frames..frames]);
            right[blend_frames..].copy_from_slice(&scratch_r[blend_frames..frames]);
            if let Some(replacement) = self.incoming.take() {
                let old = std::mem::replace(&mut self.current, replacement);
                self.exchange.publish(old, SwitchState::Applied);
            }
            self.progress = 0;
            Ok(next)
        } else {
            self.last = [left[frames - 1], right[frames - 1]];
            Ok(report)
        }
    }
}

fn weight(position: u32, length: u32) -> f64 {
    let t = f64::from(position) / f64::from(length - 1);
    t * t * (3.0 - 2.0 * t)
}

fn mix(a: f32, b: f32, w: f64) -> f32 {
    ((1.0 - w) * f64::from(a) + w * f64::from(b)) as f32
}

#[cfg(test)]
mod tests {
    use super::*;

    fn partial_transition() -> (KeyboardControl, KeyboardRenderer) {
        let original = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let other = original.replace("development-88-v2", "alternate");
        let route = KeyboardRoute {
            sample_rate_hz: 48000,
            seed: 17,
            capture: None,
        };
        let (mut ctl, mut audio) = KeyboardControl::open(route, original, 1.).unwrap();
        ctl.prepare_and_queue(&other, 0.8).unwrap();
        audio
            .process_stereo_block(0, &[], &mut [0.; 32], &mut [0.; 32])
            .unwrap();
        assert_eq!(ctl.state(), SwitchState::Fading);
        (ctl, audio)
    }

    #[test]
    fn validation_errors_pause_but_an_active_dsp_reset_discards_the_incoming_state() {
        let (mut ctl, mut audio) = partial_transition();
        audio.active_error(&ProcessError::EmptyOutput, false);
        assert_eq!(audio.progress, 32);
        assert!(audio.incoming.is_some());
        audio.automated = true;
        audio.at_boundary = false;
        audio.active_error(&ProcessError::NonFiniteOutput, false);
        assert!(audio.incoming.is_none() && audio.at_boundary && !audio.automated);
        assert_eq!(audio.progress, 0);
        assert_eq!(ctl.state(), SwitchState::Rejected);
        assert!(matches!(
            ctl.collect(),
            Some(Err(ProcessError::NonFiniteOutput))
        ));
        assert_eq!(ctl.state(), SwitchState::Idle);
    }

    #[test]
    fn a_late_rejection_rejoins_the_old_signal_at_both_endpoints_across_blocks() {
        let (mut ctl, mut audio) = partial_transition();
        audio.last = [0.25, -0.25];
        let mut l = [-0.5; 56];
        let mut r = [0.5; 56];
        audio.replacement_error(ProcessError::NonFiniteOutput, &mut l[..11], &mut r[..11]);
        assert!(matches!(
            ctl.collect(),
            Some(Err(ProcessError::NonFiniteOutput))
        ));
        assert!(audio.incoming.is_none());
        audio.recover(&mut l[11..], &mut r[11..]);
        assert!(audio.recovery.is_none());
        assert_eq!([l[0], r[0]], [0.25, -0.25]);
        for i in 1..48 {
            assert!(l[i] < l[i - 1] && r[i] > r[i - 1]);
        }
        assert_eq!(l[47..], [-0.5; 9]);
        assert_eq!(r[47..], [0.5; 9]);
    }
}
