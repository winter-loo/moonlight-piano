use moonlight_dsp::{CaptureLayout, CapturePose, FullKeyboardEngine, MAX_BLOCK_FRAMES};
use moonlight_ffi::keyboard::{
    KeyboardControl, KeyboardRenderer, KeyboardRoute, LoadError, SwitchState, SCRATCH_BYTES,
};
use moonlight_ffi::{PianoEvent, PianoEventKind as Kind};
use moonlight_model::{
    encode_keyboard_package, parse_physical_keyboard, KeyboardOrigin, ModelError,
    KEYBOARD_PACK_MAX_BYTES,
};
use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

const PACK: &str = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
const START: u64 = (1 << 32) + 107;
const SEED: u64 = 17;

thread_local! {
    static COUNTS: Cell<Option<(usize,usize)>> = const {Cell::new(None)};
}
struct Observer;

// SAFETY: the allocator only counts operations in preinitialized thread-local
// storage. The original allocation and deallocation contracts pass to System.
unsafe impl GlobalAlloc for Observer {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let _ = COUNTS.try_with(|c| c.set(c.get().map(|(a, f)| (a.wrapping_add(1), f))));
        unsafe { System.alloc(layout) }
    }
    unsafe fn dealloc(&self, p: *mut u8, layout: Layout) {
        let _ = COUNTS.try_with(|c| c.set(c.get().map(|(a, f)| (a, f.wrapping_add(1)))));
        unsafe { System.dealloc(p, layout) }
    }
}
#[global_allocator]
static OBSERVER: Observer = Observer;

fn measure<T>(f: impl FnOnce() -> T) -> (T, (usize, usize)) {
    COUNTS.with(|c| c.set(Some((0, 0))));
    let result = f();
    let calls = COUNTS.with(|c| c.take().unwrap());
    (result, calls)
}

fn event(frame: u64, kind: Kind) -> PianoEvent {
    PianoEvent { frame, kind }
}
fn strike(frame: u64, note: u8) -> PianoEvent {
    event(
        frame,
        Kind::NoteOn {
            note,
            velocity: 0.8,
        },
    )
}
fn release(frame: u64, note: u8) -> PianoEvent {
    event(
        frame,
        Kind::NoteOff {
            note,
            release_velocity: 0.45,
        },
    )
}
fn route(rate: u32) -> KeyboardRoute {
    KeyboardRoute {
        sample_rate_hz: rate,
        seed: SEED,
        capture: None,
    }
}
fn reference(text: &str, route: KeyboardRoute) -> FullKeyboardEngine {
    let pack = parse_physical_keyboard(text, route.sample_rate_hz).unwrap();
    FullKeyboardEngine::new_with_capture(&pack, route.sample_rate_hz, route.seed, route.capture)
        .unwrap()
}
fn different_pack() -> String {
    let parameters = PACK
        .replace("\r\n", "\n")
        .replace(
            "instrument_id=development-88-v2",
            "instrument_id=switch-test-v1",
        )
        .replace("output_gain=0.011", "output_gain=0.008")
        .replace("board_output_gain=0.6", "board_output_gain=0.45");
    encode_keyboard_package(
        &parameters,
        48000,
        &KeyboardOrigin {
            voicing_id: "development".into(),
            capture_id: "dry-line".into(),
            generator: "test-v1".into(),
            source_license: "test-fixture".into(),
            provenance_sha256: "0".repeat(64),
        },
    )
    .unwrap()
}

fn render(
    renderer: &mut KeyboardRenderer,
    start: u64,
    events: &[PianoEvent],
    frames: usize,
) -> [Vec<f32>; 2] {
    let mut left = vec![0.; frames];
    let mut right = vec![0.; frames];
    let (report, heap) =
        measure(|| renderer.process_stereo_block(start, events, &mut left, &mut right));
    assert_eq!(heap, (0, 0));
    assert_eq!(report.unwrap().applied_events, events.len());
    [left, right]
}

fn control(
    engine: &mut FullKeyboardEngine,
    start: u64,
    events: &[PianoEvent],
    frames: usize,
) -> [Vec<f32>; 2] {
    let mut left = vec![0.; frames];
    let mut right = vec![0.; frames];
    engine
        .process_stereo_block(start, events, &mut left, &mut right)
        .unwrap();
    [left, right]
}

#[test]
fn failed_preparations_cancellation_and_exact_reuse_preserve_playing_state() {
    let route = route(48000);
    let mut original = reference(PACK, route);
    let ((mut ctl, mut audio), opening) =
        measure(|| KeyboardControl::open(route, PACK, 1.).unwrap());
    assert!(opening.0 > 0);
    let events = [strike(START, 60)];
    assert_eq!(
        render(&mut audio, START, &events, 128),
        control(&mut original, START, &events, 128)
    );
    let replacement = different_pack();
    let broken = replacement.replace("output_gain=0.008", "output_gain=0.007");
    assert!(matches!(
        ctl.prepare_and_queue(&broken, 1.),
        Err(LoadError::Model(ModelError::PackageChecksumMismatch))
    ));
    assert!(matches!(
        ctl.prepare_and_queue(&"x".repeat(KEYBOARD_PACK_MAX_BYTES + 1), 1.),
        Err(LoadError::Model(ModelError::KeyboardPackTooLarge))
    ));
    assert!(matches!(
        ctl.prepare_and_queue("invalid", 1.),
        Err(LoadError::Model(_))
    ));
    for trim in [0., -1., f32::NAN, f32::INFINITY, 1.1] {
        assert!(matches!(
            ctl.prepare_and_queue(&replacement, trim),
            Err(LoadError::InvalidGain)
        ));
    }
    assert!(!ctl.prepare_and_queue(PACK, 1.).unwrap());
    assert_eq!(ctl.state(), SwitchState::Idle);
    assert!(ctl.prepare_and_queue(&replacement, 1.).unwrap());
    let sounding = render(&mut audio, START + 128, &[], 128);
    assert!(sounding[0].iter().any(|x| *x != 0.));
    assert_eq!(sounding, control(&mut original, START + 128, &[], 128));
    assert_eq!(ctl.state(), SwitchState::Queued);
    let (canceled, heap) = measure(|| ctl.cancel());
    assert!(canceled && heap.1 > 88);
    assert!(!ctl.cancel());
    assert_eq!(ctl.state(), SwitchState::Idle);
    assert_eq!(
        render(&mut audio, START + 256, &[], 128),
        control(&mut original, START + 256, &[], 128)
    );
}

#[test]
fn trim_or_parameter_changes_cannot_replace_ringing_strings() {
    let r = route(48000);
    let (mut ctl, mut audio) = KeyboardControl::open(r, PACK, 1.).unwrap();
    let mut reference = reference(PACK, r);
    let initial = [strike(START, 60), release(START + 95, 60)];
    assert_eq!(
        render(&mut audio, START, &initial, 128),
        control(&mut reference, START, &initial, 128)
    );
    for (text, gain) in [
        (PACK.to_owned(), 0.9),
        (PACK.replace("output_gain=0.011", "output_gain=0.008"), 1.),
    ] {
        assert!(matches!(
            ctl.prepare_and_queue(&text, gain),
            Err(LoadError::InPlaceUpdateRequired)
        ));
    }
    let ringing = render(&mut audio, START + 128, &[], 1280);
    assert_eq!(ringing, control(&mut reference, START + 128, &[], 1280));
    assert!(ringing[0][1200..].iter().any(|x| *x != 0.));
    assert_eq!(ctl.state(), SwitchState::Idle);
}

#[test]
fn sample_exact_dual_render_and_off_callback_retirement() {
    assert_eq!(SCRATCH_BYTES, 2 * MAX_BLOCK_FRAMES * 4);
    for rate in [44_100, 48_000] {
        let route = route(rate);
        let replacement = different_pack();
        let mut old = reference(PACK, route);
        let mut new = reference(&replacement, route);
        let (mut ctl, mut audio) = KeyboardControl::open(route, PACK, 0.75).unwrap();
        let initial = [strike(START, 60), release(START + 95, 60)];
        let mut baseline = control(&mut old, START, &initial, 128);
        for x in baseline.iter_mut().flatten() {
            *x *= 0.75;
        }
        assert_eq!(render(&mut audio, START, &initial, 128), baseline);
        let pack = replacement.clone();
        let mut ctl = std::thread::spawn(move || {
            assert!(ctl.prepare_and_queue(&pack, 0.875).unwrap());
            ctl
        })
        .join()
        .unwrap();
        let duration = audio.fade_frames() as usize;
        assert_eq!(duration, rate as usize / 40);
        let mut offset = 0usize;
        let mut phases = vec![64, 137, duration - 202, 64, 128];
        if rate == 48_000 {
            phases = vec![512, 256, duration - 768, 64];
        }
        let mut has_tail = false;
        let mut has_new = false;
        for frames in phases {
            let start = START + 128 + offset as u64;
            let events = if offset == 0 {
                vec![
                    strike(start, 72),
                    event(start + 13, Kind::Sustain { position: 0.62 }),
                ]
            } else {
                vec![]
            };
            let previous = control(&mut old, start, &events, frames);
            let candidate = control(&mut new, start, &events, frames);
            let mixed = render(&mut audio, start, &events, frames);
            for c in 0..2 {
                for i in 0..frames {
                    let p = (offset + i).min(duration - 1) as f64 / (duration - 1) as f64;
                    let w = p * p * (3. - 2. * p);
                    let a = f64::from(previous[c][i] * 0.75);
                    let b = f64::from(candidate[c][i] * 0.875);
                    let expected = ((1. - w) * a + w * b) as f32;
                    assert_eq!(mixed[c][i], expected, "frame {}", offset + i);
                    has_tail |= offset + i == 0 && a != 0.;
                    has_new |= offset + i >= duration && b != 0.;
                }
            }
            offset += frames;
            assert!(!ctl.cancel());
            let (attempt, heap) = measure(|| ctl.prepare_and_queue("not even parsed", 1.));
            assert!(matches!(attempt, Err(LoadError::Busy)));
            assert_eq!(heap, (0, 0));
            if offset < duration {
                assert_eq!(ctl.state(), SwitchState::Fading);
                assert!(ctl.collect().is_none());
            } else {
                assert_eq!(ctl.state(), SwitchState::Applied);
            }
        }
        assert!(has_tail && has_new);
        let (status, heap) = measure(|| ctl.collect());
        assert!(matches!(status, Some(Ok(()))));
        assert!(heap.1 > 88);
        assert!(ctl.collect().is_none());
        assert_eq!(ctl.state(), SwitchState::Idle);
        assert!(!ctl.prepare_and_queue(&replacement, 0.875).unwrap());
        assert!(ctl.prepare_and_queue(PACK, 0.75).unwrap());
        assert!(ctl.cancel());
    }
}

#[test]
fn persistent_controls_defer_without_losing_a_silent_key_or_pedal() {
    let mut route = route(48000);
    route.capture = CapturePose::named("inside", CaptureLayout::SpacedOmni);
    let (mut ctl, mut audio) = KeyboardControl::open(route, PACK, 1.).unwrap();
    let mut old = reference(PACK, route);
    let mut start = START;
    for (i, kind) in [
        Kind::SilentKeyDown { note: 72 },
        Kind::Sustain { position: 0.25 },
        Kind::NoteOff {
            note: 72,
            release_velocity: 0.5,
        },
        Kind::Sostenuto { position: 1.0 },
        Kind::Sustain { position: 0.0 },
        Kind::UnaCorda { position: 0.7 },
        Kind::Sostenuto { position: 0.0 },
        Kind::BoardCoupling { amount: 0.5 },
        Kind::UnaCorda { position: 0.0 },
        Kind::UnisonWidth { width: 0.9 },
        Kind::Reset,
    ]
    .into_iter()
    .enumerate()
    {
        let events = [event(start, kind)];
        assert_eq!(
            render(&mut audio, start, &events, 4),
            control(&mut old, start, &events, 4)
        );
        if i == 0 {
            assert!(ctl.prepare_and_queue(&different_pack(), 1.).unwrap());
        }
        assert_eq!(ctl.state(), SwitchState::Queued);
        start += 4;
    }
    let mut left = [0.; 4];
    let mut right = [0.; 4];
    let (result, heap) =
        measure(|| audio.process_stereo_block(start, &[strike(start, 109)], &mut left, &mut right));
    assert!(result.is_err());
    assert_eq!(heap, (0, 0));
    assert_eq!(ctl.state(), SwitchState::Queued);
    render(&mut audio, start, &[strike(start, 60)], 8);
    assert_eq!(ctl.state(), SwitchState::Fading);
    assert!(!ctl.cancel());
    assert!(ctl.collect().is_none());
}

#[test]
fn cancellation_and_callback_claim_have_one_owner() {
    use std::sync::Barrier;

    let replacement = different_pack();
    for _ in 0..4 {
        let (mut ctl, mut audio) = KeyboardControl::open(route(48000), PACK, 1.).unwrap();
        assert!(ctl.prepare_and_queue(&replacement, 1.).unwrap());
        let gate = Barrier::new(2);
        let canceled = std::thread::scope(|scope| {
            let owner = scope.spawn(|| {
                gate.wait();
                ctl.cancel()
            });
            gate.wait();
            render(&mut audio, START, &[strike(START, 60)], 4);
            owner.join().unwrap()
        });
        if canceled {
            assert_eq!(ctl.state(), SwitchState::Idle);
            assert!(ctl.prepare_and_queue(&replacement, 1.).unwrap());
            assert!(ctl.cancel());
        } else {
            assert_eq!(ctl.state(), SwitchState::Fading);
            assert!(!ctl.cancel());
            assert!(ctl.collect().is_none());
        }
    }
}
