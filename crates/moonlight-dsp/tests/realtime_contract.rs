//! Exercise the public render seam, not internal modal implementation details.
use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;
use std::hint::black_box;

use moonlight_dsp::{BasicPianoEngine, PianoEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_model_pack;

struct ObservedAllocator;
thread_local! {
    static WATCH: Cell<bool> = const { Cell::new(false) };
    static ALLOCS: Cell<usize> = const { Cell::new(0) };
    static FREES: Cell<usize> = const { Cell::new(0) };
    static DROPPED_BYTES: Cell<usize> = const { Cell::new(0) };
}

fn record(counter: &'static std::thread::LocalKey<Cell<usize>>) {
    if WATCH.try_with(Cell::get).unwrap_or(false) {
        let _ = counter.try_with(|value| value.set(value.get() + 1));
    }
}

// SAFETY: all operations forward their original pointer/layout to System;
// observation uses initialized, non-allocating TLS and never panics or unwinds.
unsafe impl GlobalAlloc for ObservedAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        record(&ALLOCS);
        unsafe { System.alloc(layout) }
    }
    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        record(&ALLOCS);
        unsafe { System.alloc_zeroed(layout) }
    }
    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        record(&FREES);
        if WATCH.try_with(Cell::get).unwrap_or(false) {
            let _ = DROPPED_BYTES.try_with(|n| n.set(n.get().wrapping_add(layout.size())));
        }
        unsafe { System.dealloc(pointer, layout) }
    }
    unsafe fn realloc(&self, pointer: *mut u8, layout: Layout, size: usize) -> *mut u8 {
        record(&ALLOCS);
        record(&FREES);
        unsafe { System.realloc(pointer, layout, size) }
    }
}

#[global_allocator]
static ALLOCATOR: ObservedAllocator = ObservedAllocator;

struct Watch;
impl Watch {
    fn start() -> Self {
        ALLOCS.with(|value| value.set(0));
        FREES.with(|value| value.set(0));
        DROPPED_BYTES.with(|value| value.set(0));
        WATCH.with(|value| value.set(true));
        Self
    }
    fn finish(self) -> (usize, usize) {
        drop(self);
        (ALLOCS.with(Cell::get), FREES.with(Cell::get))
    }
}
impl Drop for Watch {
    fn drop(&mut self) {
        WATCH.with(|value| value.set(false));
    }
}

fn engine(rate: u32) -> PianoEngine {
    let model = include_str!("../../../fixtures/physical-c4/minimal-c4.mlpiano");
    PianoEngine::new(&parse_model_pack(model, rate).unwrap(), rate, 17).unwrap()
}

fn note(frame: u64) -> PianoEvent {
    PianoEvent {
        frame,
        kind: PianoEventKind::NoteOn {
            note: 60,
            velocity: 0.4,
        },
    }
}

#[test]
fn observer_detects_allocation_and_deallocation_negative_control() {
    let layout = Layout::from_size_align(128, 8).unwrap();
    let watch = Watch::start();
    // SAFETY: nonzero valid layout; free only the allocation returned for it.
    unsafe {
        let pointer = std::alloc::alloc(black_box(layout));
        if !pointer.is_null() {
            pointer.write_volatile(42);
            std::alloc::dealloc(black_box(pointer), layout);
        }
    }
    let counts = watch.finish();
    assert!(counts.0 > 0 && counts.1 > 0, "observer did not see control");
}

#[test]
fn state_bytes_cover_the_engine_and_all_owned_allocations() {
    use moonlight_dsp::{
        CaptureLayout, CapturePose, FullKeyboardEngine, KeyboardEngine, OctaveEngine,
    };
    use moonlight_model::{parse_physical_keyboard, parse_rigid_octave};

    fn observe<const P: usize>(engine: KeyboardEngine<P>) -> (usize, usize) {
        let bytes = std::mem::size_of_val(&engine);
        let reported = engine.state_counts().state_bytes;
        let watch = Watch::start();
        drop(black_box(engine));
        let (allocated, freed) = watch.finish();
        assert_eq!(allocated, 0);
        assert!(freed > 0);
        (reported, bytes + DROPPED_BYTES.with(Cell::get))
    }

    let mut measurements = Vec::new();
    for name in [
        include_str!("../../../fixtures/physical-octave/middle-octave.mlpiano"),
        include_str!("../../../fixtures/physical-octave/unison-octave.mlpiano"),
        include_str!("../../../fixtures/physical-octave/board-octave.mlpiano"),
    ] {
        let pack = parse_rigid_octave(name, 48_000).unwrap();
        measurements.push(observe(OctaveEngine::new(&pack, 48_000, 17).unwrap()));
    }
    for rate in [44_100, 48_000] {
        let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let pack = parse_physical_keyboard(text, rate).unwrap();
        let base = observe(FullKeyboardEngine::new(&pack, rate, 17).unwrap());
        let pose = CapturePose::named("audience", CaptureLayout::SpacedOmni);
        let capture = FullKeyboardEngine::new_with_capture(&pack, rate, 17, pose).unwrap();
        let filter = capture.capture_info().unwrap().1;
        let with_capture = observe(capture);
        assert_eq!(with_capture.1 - base.1, filter);
        measurements.extend([base, with_capture]);
    }
    println!("(reported, observed) bytes = {measurements:?}");
    for (reported, observed) in measurements {
        assert_eq!(reported, observed);
    }
}

#[test]
fn successful_and_rejected_renders_and_reset_do_not_allocate_or_free() {
    for rate in [44_100, 48_000] {
        let mut engine = engine(rate);
        let mut output = [0.0; 512];
        let watch = Watch::start();
        let first = engine.process_block(0, &[note(0)], &mut output);
        let controls = [
            PianoEvent {
                frame: 517,
                kind: PianoEventKind::NoteOff {
                    note: 60,
                    release_velocity: 0.7,
                },
            },
            PianoEvent {
                frame: 700,
                kind: PianoEventKind::Sustain { position: 0.55 },
            },
        ];
        let tail = engine.process_block(512, &controls, &mut output);
        let invalid = engine.process_block(1024, &[note(0)], &mut output);
        engine.reset();
        let counts = watch.finish();
        assert!(first.is_ok() && tail.is_ok() && invalid.is_err());
        assert_eq!(counts, (0, 0));
    }
}

#[test]
fn analytic_polyphony_render_and_release_do_not_allocate_or_free() {
    let mut engine = BasicPianoEngine::new(48_000).unwrap();
    let notes: Vec<_> = (21..53)
        .map(|note| PianoEvent {
            frame: 0,
            kind: PianoEventKind::NoteOn {
                note,
                velocity: 0.8,
            },
        })
        .collect();
    let release = PianoEvent {
        frame: 128,
        kind: PianoEventKind::NoteOff {
            note: 21,
            release_velocity: 0.5,
        },
    };
    let mut output = [0.0; 128];
    let mut right = [0.0; 128];
    let watch = Watch::start();
    let first = engine.process_stereo_block(0, &notes, &mut output, &mut right);
    let tail = engine.process_stereo_block(128, &[release], &mut output, &mut right);
    engine.reset();
    let counts = watch.finish();
    assert!(first.is_ok() && tail.is_ok());
    assert_eq!(counts, (0, 0));
}

#[test]
fn event_flood_is_rejected_before_rendering() {
    let mut engine = engine(48_000);
    let events = [note(0); 257];
    let mut output = [0.0; 128];
    assert!(engine.process_block(0, &events, &mut output).is_err());
    assert!(
        !engine.key_down(),
        "rejection must not apply partial events"
    );
}

#[test]
fn oversized_host_buffer_is_rejected() {
    let mut engine = engine(48_000);
    let mut output = vec![0.0; 16_385];
    assert!(engine.process_block(0, &[], &mut output).is_err());
}

#[test]
fn block_partition_does_not_change_pcm_or_event_timing() {
    let events = [note(43), note(317)];
    let mut whole = [0.0; 1024];
    engine(48_000)
        .process_block(0, &events, &mut whole)
        .unwrap();
    for size in [1, 64, 128, 256, 512] {
        let mut split_engine = engine(48_000);
        let mut split = [0.0; 1024];
        for (block, output) in split.chunks_mut(size).enumerate() {
            let start = (block * size) as u64;
            let end = start + output.len() as u64;
            let first = events.partition_point(|event| event.frame < start);
            let last = events.partition_point(|event| event.frame < end);
            split_engine
                .process_block(start, &events[first..last], output)
                .unwrap();
        }
        assert_eq!(whole, split);
    }
}

#[test]
fn octave_polyphony_controls_and_rejected_batches_are_allocation_free() {
    for (model, strings, modes) in [
        (
            include_str!("../../../fixtures/physical-octave/middle-octave.mlpiano"),
            13,
            104,
        ),
        (
            include_str!("../../../fixtures/physical-octave/unison-octave.mlpiano"),
            33,
            528,
        ),
        (
            include_str!("../../../fixtures/physical-octave/board-octave.mlpiano"),
            33,
            538,
        ),
    ] {
        let pack = moonlight_model::parse_rigid_octave(model, 48_000).unwrap();
        let mut engine = moonlight_dsp::OctaveEngine::new(&pack, 48_000, 17).unwrap();
        let mut output = [0.0; 128];
        let mut events = [note(0); 13];
        for (index, event) in events.iter_mut().enumerate() {
            event.kind = PianoEventKind::NoteOn {
                note: 60 + index as u8,
                velocity: 0.65,
            };
        }
        let controls = [
            PianoEvent {
                frame: 128,
                kind: PianoEventKind::Sustain { position: 0.4 },
            },
            PianoEvent {
                frame: 140,
                kind: PianoEventKind::NoteOff {
                    note: 72,
                    release_velocity: 0.8,
                },
            },
        ];
        let invalid = [
            PianoEvent {
                frame: 256,
                kind: PianoEventKind::Reset,
            },
            PianoEvent {
                frame: 257,
                kind: PianoEventKind::NoteOn {
                    note: 59,
                    velocity: 0.5,
                },
            },
        ];
        let watch = Watch::start();
        let play = engine.process_block(0, &events, &mut output);
        let pedal = engine.process_block(128, &controls, &mut output);
        let reject = engine.process_block(256, &invalid, &mut output);
        let held = engine.state_counts();
        let zero = output.iter().all(|x| *x == 0.0);
        let reset = engine.process_block(256, &invalid[..1], &mut output);
        let counts = watch.finish();
        assert!(play.is_ok() && pedal.is_ok() && reject.is_err() && reset.is_ok());
        assert!(zero && output.iter().all(|x| *x == 0.0));
        assert_eq!(held.active_strings, strings);
        assert_eq!(held.configured_modes, modes);
        assert_eq!(engine.state_counts().active_strings, 0);
        assert_eq!(counts, (0, 0));
    }
}

#[test]
fn mechanical_controls_and_a_full_keyboard_burst_do_not_allocate() {
    use PianoEventKind::*;
    let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
    let mut events = vec![
        PianoEvent {
            frame: 0,
            kind: MechanicalLevel { amount: 1.0 },
        },
        PianoEvent {
            frame: 0,
            kind: MechanicalWear { amount: 1.0 },
        },
    ];
    events.extend((21..=108).map(|note| PianoEvent {
        frame: 1040,
        kind: NoteOn {
            note,
            velocity: 1.0,
        },
    }));
    events.extend((0..166).map(|i| PianoEvent {
        frame: 1041 + i,
        kind: Sustain {
            position: (i % 2) as f32,
        },
    }));
    assert_eq!(events.len(), moonlight_dsp::MAX_EVENTS_PER_BLOCK);
    for rate in [44100, 48000] {
        let pack = moonlight_model::parse_physical_keyboard(text, rate).unwrap();
        let mut enabled = moonlight_dsp::FullKeyboardEngine::new(&pack, rate, 17).unwrap();
        let mut muted = moonlight_dsp::FullKeyboardEngine::new(&pack, rate, 17).unwrap();
        let mut left = [0.; 1280];
        let mut right = left;
        let mut dry_l = left;
        let mut dry_r = left;
        let watch = Watch::start();
        let on = enabled.process_stereo_block(0, &events, &mut left, &mut right);
        let off = muted.process_stereo_block(0, &events[2..], &mut dry_l, &mut dry_r);
        let counts = enabled.state_counts();
        let counters = watch.finish();
        assert_eq!(counters, (0, 0));
        assert_eq!(on.unwrap().applied_events, events.len());
        assert!(off.unwrap().key_down);
        assert_eq!(counts.active_strings, 221);
        let mut peak = 0.0_f32;
        for (sample, dry) in left.iter().chain(&right).zip(dry_l.iter().chain(&dry_r)) {
            assert!(sample.is_finite());
            peak = peak.max((sample - dry).abs());
        }
        assert!(peak > 0.0 && peak <= 0.0200001, "{rate} {peak}");
        println!(
            "rate={rate} mechanical peak delta={peak} engine bytes={}",
            counts.state_bytes
        );
    }
}

#[test]
fn returning_keyboard_bounds_extreme_repetitions_without_allocating() {
    let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
    let model = format!("{text}\nkey_return_ms=120\n");
    let batch = |frame, kind: fn(u8) -> PianoEventKind| {
        (21..=108)
            .map(|note| PianoEvent {
                frame,
                kind: kind(note),
            })
            .collect::<Vec<_>>()
    };
    let down = batch(0, |note| PianoEventKind::SilentKeyDown { note });
    let open = batch(128, |note| PianoEventKind::NoteOff {
        note,
        release_velocity: 1.0,
    });
    let mut burst = batch(256, |note| PianoEventKind::NoteOn {
        note,
        velocity: 1.0,
    });
    burst.extend(batch(257, |note| PianoEventKind::NoteOn {
        note,
        velocity: 1.0,
    }));
    let off = batch(384, |note| PianoEventKind::NoteOff {
        note,
        release_velocity: 0.0,
    });
    for rate in [44_100, 48_000] {
        let pack = moonlight_model::parse_physical_keyboard(&model, rate).unwrap();
        let mut engine = moonlight_dsp::FullKeyboardEngine::new(&pack, rate, 17).unwrap();
        let mut left = [0.; 128];
        let mut right = left;
        let watch = Watch::start();
        let held = engine.process_stereo_block(0, &down, &mut left, &mut right);
        let released = engine.process_stereo_block(128, &open, &mut left, &mut right);
        let repeated = engine.process_stereo_block(256, &burst, &mut left, &mut right);
        let tail = engine.process_stereo_block(384, &off, &mut left, &mut right);
        let counters = watch.finish();
        assert_eq!(counters, (0, 0));
        assert!(held.unwrap().key_down);
        assert!(!released.unwrap().key_down);
        assert_eq!(repeated.unwrap().applied_events, 176);
        assert!(!tail.unwrap().key_down);
        assert!(left.iter().chain(&right).all(|v| v.is_finite()));
        for note in 21..=108 {
            let d = engine.key_diagnostics(note).unwrap().1;
            assert_eq!(d.contact_count, 1, "MIDI {note}");
            assert!(d.initial_velocity_mps > 0. && d.initial_velocity_mps < 1.);
        }
        assert!(
            engine
                .board_diagnostics()
                .unwrap()
                .system_balance_error_j
                .abs()
                < 1e-10
        );
    }
}

#[test]
fn full_velocity_pedal_chord_leaves_room_for_the_mechanical_pickup() {
    let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
    for rate in [44_100, 48_000] {
        let pack = moonlight_model::parse_physical_keyboard(text, rate).unwrap();
        for spread in [0, 8] {
            let mut engine = moonlight_dsp::FullKeyboardEngine::new(&pack, rate, 17).unwrap();
            let mut chord = vec![PianoEvent {
                frame: 0,
                kind: PianoEventKind::Sustain { position: 1.0 },
            }];
            chord.extend((21..=108).map(|note| PianoEvent {
                frame: u64::from(note - 21) * spread / 88,
                kind: PianoEventKind::NoteOn {
                    note,
                    velocity: 1.0,
                },
            }));
            let mut left = [0.; 256];
            let mut right = left;
            let watch = Watch::start();
            let strike = engine.process_stereo_block(0, &chord, &mut left, &mut right);
            let counters = watch.finish();
            assert_eq!(strike.unwrap().applied_events, chord.len());
            assert_eq!(counters, (0, 0));
            assert_eq!(engine.state_counts().active_strings, 221);
            assert!(left.iter().chain(&right).all(|sample| sample.is_finite()));
            let peak = left
                .into_iter()
                .chain(right)
                .map(f32::abs)
                .fold(0., f32::max);
            assert!(
                peak > 0. && peak < 0.98,
                "rate={rate} spread={spread} peak={peak}"
            );
        }
    }
}

#[test]
fn eighty_eight_key_pedal_burst_retains_every_string_without_callback_allocations() {
    let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
    let resistive = text
        .lines()
        .filter(|line| !line.starts_with("board_port_stiffness_n_per_m="))
        .collect::<Vec<_>>()
        .join("\n");
    for (rate, model) in [
        (44_100, text),
        (48_000, text),
        (44_100, resistive.as_str()),
        (48_000, resistive.as_str()),
    ] {
        let pack = moonlight_model::parse_physical_keyboard(model, rate).unwrap();
        let expected_strings: usize = pack.keys().iter().map(|k| k.courses.len()).sum();
        let mut engine = moonlight_dsp::FullKeyboardEngine::new(&pack, rate, 17).unwrap();
        let high = moonlight_dsp::FullKeyboardEngine::new(&pack, 4 * rate, 17).unwrap();
        assert_eq!(
            high.state_counts().configured_modes,
            engine.state_counts().configured_modes
        );
        drop(high);
        let mut chord = vec![PianoEvent {
            frame: 0,
            kind: PianoEventKind::Sustain { position: 1.0 },
        }];
        for note in 21..=108 {
            chord.push(PianoEvent {
                frame: u64::from((note - 21) / 11),
                kind: PianoEventKind::NoteOn {
                    note,
                    velocity: 0.65,
                },
            });
        }
        let release = (21..=108)
            .map(|note| PianoEvent {
                frame: 128,
                kind: PianoEventKind::NoteOff {
                    note,
                    release_velocity: 0.6,
                },
            })
            .collect::<Vec<_>>();
        let mut left = [0.0; 128];
        let mut right = [0.0; 128];
        let watch = Watch::start();
        let strike = engine.process_stereo_block(0, &chord, &mut left, &mut right);
        let peak_strike = left
            .iter()
            .chain(&right)
            .copied()
            .map(f32::abs)
            .fold(0.0_f32, f32::max);
        let active = engine.state_counts();
        let off = engine.process_stereo_block(128, &release, &mut left, &mut right);
        let peak_release = left
            .iter()
            .chain(&right)
            .copied()
            .map(f32::abs)
            .fold(0.0_f32, f32::max);
        let peak = peak_strike.max(peak_release);
        let rang = left.iter().zip(right).any(|(l, r)| *l != r);
        let before = engine.board_diagnostics().unwrap();
        let reset = PianoEvent {
            frame: 256,
            kind: PianoEventKind::Reset,
        };
        let invalid = PianoEvent {
            frame: 257,
            kind: PianoEventKind::SilentKeyDown { note: 109 },
        };
        let rejected = engine.process_stereo_block(256, &[reset, invalid], &mut left, &mut right);
        let after = engine.board_diagnostics().unwrap();
        let cleared = engine.process_stereo_block(256, &[reset], &mut left, &mut right);
        let cleared_count = engine.state_counts();
        let counters = watch.finish();
        assert!(strike.is_ok() && off.is_ok() && rejected.is_err() && cleared.is_ok());
        assert!(peak > 0.0 && peak < 1.0);
        assert_eq!(active.active_strings, expected_strings);
        assert_eq!(counters, (0, 0));
        assert_eq!(cleared_count.active_strings, 0);
        assert_eq!(before.energy_j, after.energy_j);
        assert_eq!(before.spring_energy_j, after.spring_energy_j);
        assert_eq!(before.spring_energy_j > 0.0, model == text);
        assert_eq!(engine.board_diagnostics().unwrap().spring_energy_j, 0.0);
        assert!(before.energy_j > 0.0 && before.system_balance_error_j.abs() < 1e-10 && rang);
        assert!(left.into_iter().chain(right).all(|s| s == 0.0));
        assert_eq!(engine.key_diagnostics(108).unwrap().0, 1.0);
        assert_eq!(engine.key_diagnostics(21).unwrap().0, 0.0);
        println!(
            "rate={rate} strings={expected_strings} peak={peak:.6} coordinates={} bytes={} balance_j={:.3e}",
            active.configured_modes, active.state_bytes, before.system_balance_error_j
        );
    }
}
