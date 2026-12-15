//! Versioned C boundary for the opt-in keyboard controller.
//! The public contract is in include/moonlight_keyboard_v1.h.
#![deny(unsafe_op_in_unsafe_fn)]

use crate::keyboard::{KeyboardControl, KeyboardRenderer, KeyboardRoute, LoadError, SwitchState};
use moonlight_dsp::{
    CaptureLayout, CapturePose, PianoEvent, PianoEventKind as Kind, ProcessError, MAX_BLOCK_FRAMES,
    MAX_EVENTS_PER_BLOCK,
};
use moonlight_model::{ModelError, KEYBOARD_PACK_MAX_BYTES};
use std::mem::size_of;
use std::ops::Range;
use std::slice;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(i32)]
pub enum Status {
    Ok = 0,
    Unchanged = 1,
    NotQueued = 2,
    NothingRetired = 3,
    Pointer = -1,
    PackLength = -2,
    Encoding = -3,
    Route = -4,
    Gain = -5,
    Model = -6,
    Checksum = -7,
    Incompatible = -8,
    Manifest = -9,
    Engine = -10,
    ResourceLimit = -11,
    Busy = -12,
    InPlaceRequired = -13,
    FrameCount = -14,
    EventCount = -15,
    Clock = -16,
    Offset = -17,
    Order = -18,
    Kind = -19,
    Note = -20,
    Value = -21,
    NonFiniteOutput = -22,
}

impl From<LoadError> for Status {
    fn from(error: LoadError) -> Self {
        match error {
            LoadError::Busy => Self::Busy,
            LoadError::InvalidGain => Self::Gain,
            LoadError::InPlaceUpdateRequired => Self::InPlaceRequired,
            LoadError::Model(ModelError::KeyboardPackTooLarge) => Self::PackLength,
            LoadError::Model(ModelError::PackageChecksumMismatch) => Self::Checksum,
            LoadError::Model(ModelError::IncompatibleKeyboardAbi) => Self::Incompatible,
            LoadError::Model(ModelError::InvalidPackageManifest) => Self::Manifest,
            LoadError::Model(_) => Self::Model,
            LoadError::Engine(_) => Self::Engine,
            LoadError::TooLarge => Self::ResourceLimit,
        }
    }
}

impl From<ProcessError> for Status {
    fn from(error: ProcessError) -> Self {
        match error {
            ProcessError::ChannelLengthMismatch
            | ProcessError::EmptyOutput
            | ProcessError::BlockTooLarge => Self::FrameCount,
            ProcessError::TooManyEvents => Self::EventCount,
            ProcessError::EventOutsideBlock { .. } => Self::Offset,
            ProcessError::EventsOutOfOrder => Self::Order,
            ProcessError::UnsupportedNote(_) => Self::Note,
            ProcessError::InvalidVelocity
            | ProcessError::InvalidPedalPosition
            | ProcessError::UnsupportedControl => Self::Value,
            ProcessError::NonFiniteOutput => Self::NonFiniteOutput,
            ProcessError::InvalidModel(_) | ProcessError::InvalidHammerParameters => Self::Engine,
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Event {
    pub frame_offset: u32,
    pub kind: u32,
    pub note: u32,
    pub value: f32,
}

impl Event {
    fn decode(self) -> Result<Kind, Status> {
        let note = self.note;
        let value = self.value;
        if !(1..=9).contains(&self.kind) {
            return Err(Status::Kind);
        }
        if matches!(self.kind, 1 | 2 | 7) {
            if !(21..=108).contains(&note) {
                return Err(Status::Note);
            }
        } else if note != 0 && !(self.kind == 3 && note == 60) {
            return Err(Status::Note);
        }
        let upper = match self.kind {
            3 | 7 => 0.0,
            5 => 2.0,
            _ => 1.0,
        };
        if !(0.0..=upper).contains(&value) {
            return Err(Status::Value);
        }
        let note = note as u8;
        Ok(match self.kind {
            1 => Kind::NoteOn {
                note,
                velocity: value,
            },
            2 => Kind::NoteOff {
                note,
                release_velocity: value,
            },
            3 => Kind::Reset,
            4 => Kind::Sustain { position: value },
            5 => Kind::UnisonWidth { width: value },
            6 => Kind::BoardCoupling { amount: value },
            7 => Kind::SilentKeyDown { note },
            8 => Kind::Sostenuto { position: value },
            9 => Kind::UnaCorda { position: value },
            _ => return Err(Status::Kind),
        })
    }
}

/// Opaque to C. During concurrent use only borrow the field owned by the
/// current thread. An &mut Session would alias the other thread's field.
pub struct Session {
    control: KeyboardControl,
    audio: Audio,
}

struct Audio {
    renderer: KeyboardRenderer,
    scratch: [PianoEvent; MAX_EVENTS_PER_BLOCK],
}

impl Audio {
    fn render(
        &mut self,
        start: u64,
        input: &[Event],
        left: &mut [f32],
        right: &mut [f32],
    ) -> Status {
        if start.checked_add(left.len() as u64).is_none() {
            return Status::Clock;
        }
        let mut previous = 0;
        for (raw, dest) in input.iter().zip(&mut self.scratch) {
            if raw.frame_offset as usize >= left.len() {
                return Status::Offset;
            }
            if raw.frame_offset < previous {
                return Status::Order;
            }
            previous = raw.frame_offset;
            let kind = match raw.decode() {
                Ok(kind) => kind,
                Err(status) => return status,
            };
            *dest = PianoEvent {
                frame: start + u64::from(raw.frame_offset),
                kind,
            };
        }
        match self
            .renderer
            .process_stereo_block(start, &self.scratch[..input.len()], left, right)
        {
            Ok(_) => Status::Ok,
            Err(error) => error.into(),
        }
    }
}

fn span<T>(pointer: *const T, count: usize) -> Option<Range<usize>> {
    if pointer.is_null() || !pointer.is_aligned() {
        return None;
    }
    let bytes = count.checked_mul(size_of::<T>())?;
    let start = pointer as usize;
    Some(start..start.checked_add(bytes)?)
}

fn overlaps(a: &Range<usize>, b: &Range<usize>) -> bool {
    a.start < b.end && b.start < a.end
}

// SAFETY: bytes must be readable for len initialized bytes on structural success.
unsafe fn with_pack(
    bytes: *const u8,
    len: usize,
    excluded: Range<usize>,
    use_pack: impl FnOnce(&str) -> Status,
) -> Status {
    if !(1..=KEYBOARD_PACK_MAX_BYTES).contains(&len) {
        return Status::PackLength;
    }
    let Some(data) = span(bytes, len) else {
        return Status::Pointer;
    };
    if overlaps(&excluded, &data) {
        return Status::Pointer;
    }
    // SAFETY: checked length, address arithmetic and disjoint borrowed range.
    let raw = unsafe { slice::from_raw_parts(bytes, len) };
    match std::str::from_utf8(raw) {
        Ok(text) if !raw.contains(&0) => use_pack(text),
        _ => Status::Encoding,
    }
}

fn route(rate: u32, seed: u64, capture: u32) -> Option<KeyboardRoute> {
    let max_rate = if capture == 0 { 384_000 } else { 192_000 };
    if !(8_000..=max_rate).contains(&rate) {
        return None;
    }
    let pose = if capture == 0 {
        None
    } else {
        let position = match capture {
            1 | 4 => "performer",
            2 | 5 => "inside",
            3 | 6 => "audience",
            _ => return None,
        };
        let layout = if capture <= 3 {
            CaptureLayout::SpacedOmni
        } else {
            CaptureLayout::XyCardioid { aim_m: [0.0; 3] }
        };
        Some(CapturePose::named(position, layout)?)
    };
    Some(KeyboardRoute {
        sample_rate_hz: rate,
        seed,
        capture: pose,
    })
}

/// # Safety
/// Supply a writable output slot and readable pack bytes. On success the
/// caller owns the returned session until a single close after callback stop.
#[no_mangle]
pub unsafe extern "C" fn moonlight_keyboard_v1_open(
    rate: u32,
    seed: u64,
    capture: u32,
    bytes: *const u8,
    len: usize,
    gain: f32,
    out: *mut *mut Session,
) -> Status {
    let Some(slot) = span(out, 1) else {
        return Status::Pointer;
    };
    let Some(route) = route(rate, seed, capture) else {
        return Status::Route;
    };
    let open = |text: &str| {
        let (control, renderer) = match KeyboardControl::open(route, text, gain) {
            Ok(endpoints) => endpoints,
            Err(error) => return error.into(),
        };
        let audio = Audio {
            renderer,
            scratch: [PianoEvent {
                frame: 0,
                kind: Kind::Reset,
            }; MAX_EVENTS_PER_BLOCK],
        };
        // SAFETY: the output slot is writable and disjoint from text.
        unsafe { out.write(Box::into_raw(Box::new(Session { control, audio }))) };
        Status::Ok
    };
    // SAFETY: the caller supplies readable pack bytes.
    unsafe { with_pack(bytes, len, slot, open) }
}

/// # Safety
/// Call only on the control owner with a live handle and readable pack bytes.
#[no_mangle]
pub unsafe extern "C" fn moonlight_keyboard_v1_prepare(
    session: *mut Session,
    bytes: *const u8,
    len: usize,
    gain: f32,
) -> Status {
    let Some(handle) = span(session, 1) else {
        return Status::Pointer;
    };
    let prepare = |text: &str| {
        // SAFETY: only the control field is borrowed, disjoint from the pack.
        let control = unsafe { &mut (*session).control };
        match control.prepare_and_queue(text, gain) {
            Ok(true) => Status::Ok,
            Ok(false) => Status::Unchanged,
            Err(error) => error.into(),
        }
    };
    // SAFETY: the caller supplies readable pack bytes.
    unsafe { with_pack(bytes, len, handle, prepare) }
}

/// # Safety
/// Call only on the control owner with a live handle.
#[no_mangle]
pub unsafe extern "C" fn moonlight_keyboard_v1_state(session: *const Session) -> i32 {
    if span(session, 1).is_none() {
        return Status::Pointer as i32;
    }
    // SAFETY: the audio thread never borrows this field.
    match unsafe { (*session).control.state() } {
        SwitchState::Idle => 0,
        SwitchState::Queued => 1,
        SwitchState::Fading => 2,
        SwitchState::Applied => 3,
        SwitchState::Rejected => 4,
    }
}

/// # Safety
/// Call only on the control owner with a live handle.
#[no_mangle]
pub unsafe extern "C" fn moonlight_keyboard_v1_cancel(session: *mut Session) -> Status {
    if span(session, 1).is_none() {
        return Status::Pointer;
    }
    // SAFETY: the audio thread never borrows this field.
    if unsafe { (*session).control.cancel() } {
        Status::Ok
    } else {
        Status::NotQueued
    }
}

/// # Safety
/// Call only on the control owner with a live handle.
#[no_mangle]
pub unsafe extern "C" fn moonlight_keyboard_v1_collect(session: *mut Session) -> Status {
    if span(session, 1).is_none() {
        return Status::Pointer;
    }
    // SAFETY: the audio thread never borrows this field.
    match unsafe { (*session).control.collect() } {
        Some(Ok(())) => Status::Ok,
        Some(Err(error)) => error.into(),
        None => Status::NothingRetired,
    }
}

/// # Safety
/// One callback owner, a live handle, readable initialized events (or null
/// for zero events) and two exclusive writable arrays of frame_count floats.
/// All borrowed buffers must be disjoint and live for the entire call.
#[no_mangle]
pub unsafe extern "C" fn moonlight_keyboard_v1_render(
    session: *mut Session,
    start: u64,
    frame_count: u32,
    events: *const Event,
    event_count: u32,
    left: *mut f32,
    right: *mut f32,
) -> Status {
    let frames = frame_count as usize;
    let count = event_count as usize;
    if !(1..=MAX_BLOCK_FRAMES).contains(&frames) {
        return Status::FrameCount;
    }
    if count > MAX_EVENTS_PER_BLOCK {
        return Status::EventCount;
    }
    let (Some(handle), Some(l), Some(r)) =
        (span(session, 1), span(left, frames), span(right, frames))
    else {
        return Status::Pointer;
    };
    if overlaps(&l, &r) || overlaps(&handle, &l) || overlaps(&handle, &r) {
        return Status::Pointer;
    }
    let input = if count == 0 {
        &[]
    } else {
        let Some(data) = span(events, count) else {
            return Status::Pointer;
        };
        if overlaps(&handle, &data) || overlaps(&l, &data) || overlaps(&r, &data) {
            return Status::Pointer;
        }
        // SAFETY: the caller initialized count events. Preflight proves bounds
        // and disjointness from the mutable buffers and session.
        unsafe { slice::from_raw_parts(events, count) }
    };
    // SAFETY: two distinct writable spans. Initialize the C output storage
    // before borrowing it as f32 slices, including on malformed event batches.
    let (left, right, audio) = unsafe {
        left.write_bytes(0, frames);
        right.write_bytes(0, frames);
        (
            slice::from_raw_parts_mut(left, frames),
            slice::from_raw_parts_mut(right, frames),
            &mut (*session).audio,
        )
    };
    let status = audio.render(start, input, left, right);
    if status != Status::Ok {
        left.fill(0.0);
        right.fill(0.0);
    }
    status
}

/// # Safety
/// Stop and join the callback first, then pass the live handle exactly once
/// from the control thread. A null handle is a no-op.
#[no_mangle]
pub unsafe extern "C" fn moonlight_keyboard_v1_close(session: *mut Session) -> Status {
    if session.is_null() {
        return Status::Ok;
    }
    if span(session, 1).is_none() {
        return Status::Pointer;
    }
    // SAFETY: the unique handle from open is being returned after all use.
    drop(unsafe { Box::from_raw(session) });
    Status::Ok
}
