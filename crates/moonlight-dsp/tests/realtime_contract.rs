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

fn projected_hammer_pack(rate: u32) -> moonlight_model::PhysicalKeyboard<88> {
    let text = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
    let mut shape = ["0"; 88];
    shape[60 - 21] = "1";
    let row = format!(
        "hammer_radiation_mode=380,0.12,0.00018,-0.00009,{}",
        shape.join(",")
    );
    moonlight_model::parse_physical_keyboard(&format!("{text}\n{row}\n"), rate).unwrap()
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
        let with_hammer =
            observe(FullKeyboardEngine::new(&projected_hammer_pack(rate), rate, 17).unwrap());
        assert!(with_hammer.0 > base.0);
        measurements.extend([base, with_capture, with_hammer]);
    }
    println!("(reported, observed) bytes = {measurements:?}");
    for (reported, observed) in measurements {
        assert_eq!(reported, observed);
    }
}

#[test]
fn hammer_radiation_observes_contact_without_changing_mechanics_or_capture() {
    use moonlight_dsp::{CaptureLayout, CapturePose, FullKeyboardEngine};
    for rate in [44_100, 48_000] {
        let pack = projected_hammer_pack(rate);
        let mut dry = pack.clone();
        dry.board.as_mut().unwrap().hammer_radiation.clear();
        for pose in [
            None,
            CapturePose::named("performer", CaptureLayout::SpacedOmni),
        ] {
            let mut a = FullKeyboardEngine::new_with_capture(&dry, rate, 17, pose).unwrap();
            let mut b = FullKeyboardEngine::new_with_capture(&pack, rate, 17, pose).unwrap();
            let mut l = [0.; 512];
            let mut r = l;
            let mut u = l;
            let mut v = l;
            let events = [note(19)];
            a.process_stereo_block(0, &events, &mut l, &mut r).unwrap();
            let watch = Watch::start();
            let rendered = b.process_stereo_block(0, &events, &mut u, &mut v);
            let counters = watch.finish();
            rendered.unwrap();
            assert_eq!(counters, (0, 0));
            assert_eq!(a.key_diagnostics(60), b.key_diagnostics(60));
            assert!(a
                .board_mode_velocities()
                .unwrap()
                .eq(b.board_mode_velocities().unwrap()));
            if pose.is_some() {
                assert_eq!((l, r), (u, v));
            } else {
                assert_eq!(l[..19], u[..19]);
                assert_ne!(l, u);
                for i in 0..l.len() {
                    assert!((u[i] - l[i] + 2.0 * (v[i] - r[i])).abs() < 1e-8);
                }
            }
        }
    }
}

#[test]
fn midpoint_is_a_stereo_readout_and_leaves_capture_and_mechanics_alone() {
    use moonlight_dsp::{CaptureLayout, CapturePose, FullKeyboardEngine};
    for rate in [44_100, 48_000] {
        let original = projected_hammer_pack(rate);
        let mut shifted = original.clone();
        shifted.board.as_mut().unwrap().midpoint_pickup = true;
        for pose in [
            None,
            CapturePose::named("performer", CaptureLayout::SpacedOmni),
        ] {
            let create = |pack| FullKeyboardEngine::new_with_capture(pack, rate, 17, pose).unwrap();
            let (mut a, mut b) = (create(&original), create(&shifted));
            let (mut l, mut r, mut u, mut v) = ([0.; 256], [0.; 256], [0.; 256], [0.; 256]);
            let events = [note(17)];
            a.process_stereo_block(0, &events, &mut l, &mut r).unwrap();
            let watch = Watch::start();
            let rendered = b.process_stereo_block(0, &events, &mut u, &mut v);
            let counters = watch.finish();
            rendered.unwrap();
            assert_eq!(counters, (0, 0));
            assert_eq!(a.key_diagnostics(60), b.key_diagnostics(60));
            assert_eq!(
                a.board_diagnostics().unwrap().dissipated_j,
                b.board_diagnostics().unwrap().dissipated_j
            );
            assert!(a
                .board_mode_velocities()
                .unwrap()
                .eq(b.board_mode_velocities().unwrap()));
            if pose.is_some() {
                assert_eq!((l, r), (u, v));
            } else {
                assert_eq!(l[..17], u[..17]);
                assert_ne!(l, u);
                assert_ne!(r, v);
            }
        }
    }
}

#[test]
fn hammer_radiation_handles_silent_keys_restrike_reset_and_block_boundaries() {
    use moonlight_dsp::FullKeyboardEngine;
    let pack = projected_hammer_pack(48_000);
    let events = [
        PianoEvent {
            frame: 0,
            kind: PianoEventKind::SilentKeyDown { note: 60 },
        },
        note(65),
        note(124),
        PianoEvent {
            frame: 321,
            kind: PianoEventKind::Reset,
        },
        PianoEvent {
            frame: 321,
            kind: PianoEventKind::SilentKeyDown { note: 60 },
        },
        note(386),
    ];
    let play = |block| {
        let mut engine = FullKeyboardEngine::new(&pack, 48_000, 17).unwrap();
        let mut samples = [0.0; 600];
        for (index, output) in samples.chunks_mut(block).enumerate() {
            let start = (index * block) as u64;
            let from = events.partition_point(|e| e.frame < start);
            let to = events.partition_point(|e| e.frame < start + output.len() as u64);
            engine
                .process_block(start, &events[from..to], output)
                .unwrap();
        }
        samples
    };
    let x = play(600);
    assert_eq!(x, play(37));
    assert_eq!(x[..65], [0.; 65]);
    assert!(x[65..124].iter().any(|s| *s != 0.0));
    assert_eq!(x[..124], x[321..445]);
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
fn returning_damper_and_repedal_reuse_the_compiled_state() {
    let model = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
    let model = format!("{model}\ndamper_return=60,0.06,0.87\nhammer_velocity_lift=60,8,8\n");
    let score = [
        // At 48 kHz a lift takes 300 frames. Clear the damper before striking.
        PianoEvent {
            frame: 0,
            kind: PianoEventKind::Sustain { position: 1.0 },
        },
        PianoEvent {
            frame: 320,
            kind: PianoEventKind::NoteOn {
                note: 60,
                velocity: 0.63,
            },
        },
        PianoEvent {
            frame: 384,
            kind: PianoEventKind::Sustain { position: 0.5 },
        },
        PianoEvent {
            frame: 640,
            kind: PianoEventKind::NoteOff {
                note: 60,
                release_velocity: 0.8,
            },
        },
        PianoEvent {
            frame: 1536,
            kind: PianoEventKind::Sustain { position: 1.0 },
        },
        PianoEvent {
            frame: 1920,
            kind: PianoEventKind::Sustain { position: 0.4 },
        },
        PianoEvent {
            frame: 2560,
            kind: PianoEventKind::Reset,
        },
    ];
    let render = |row: &str| {
        let pack =
            moonlight_model::parse_physical_keyboard(&format!("{model}{row}"), 48_000).unwrap();
        let mut engine = moonlight_dsp::FullKeyboardEngine::new(&pack, 48_000, 17).unwrap();
        let mut left = [0.0; 2688];
        let mut right = [0.0; 2688];
        let watch = Watch::start();
        let rendered = engine.process_stereo_block(0, &score, &mut left, &mut right);
        let counters = watch.finish();
        rendered.unwrap();
        assert_eq!(counters, (0, 0));
        for channel in [&left, &right] {
            assert!(channel.iter().all(|x| x.is_finite()));
            assert!(channel[2400..2560].iter().any(|x| *x != 0.0));
            assert!(channel[2560..].iter().all(|x| *x == 0.0));
        }
        [left, right]
    };
    let control = render("");
    assert_eq!(control, render("secondary_damper_ratio=60,1\n"));
    let transverse = render("secondary_damper_ratio=60,0.35\n");
    for (before, after) in control.iter().zip(&transverse) {
        assert!(before[320..640].iter().any(|x| *x != 0.0));
        assert_eq!(&before[..640], &after[..640]);
        assert_ne!(&before[1920..2560], &after[1920..2560]);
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
    let stiffness = (0..88)
        .map(|i| (70 + 3 * i).to_string())
        .collect::<Vec<_>>()
        .join(",");
    let loaded = format!(
        "{resistive}\nboard_port_stiffness_profile_n_per_m={stiffness}\nboard_slope_limit=4\nboard_pickup=midpoint-velocity-v1\n"
    );
    let mut orders = ["16"; 88];
    orders[..12].fill("32");
    orders[0] = "96";
    orders[15] = "64";
    orders[33] = "33";
    let extended = format!(
        "{loaded}{}partial_counts={}\nlow_order_loss_db_per_s={}\n",
        "partial=0.35,0.1\n".repeat(80),
        orders.join(","),
        ["18"; 88].join(","),
    );
    for (rate, model) in [
        (44_100, text),
        (48_000, text),
        (44_100, resistive.as_str()),
        (48_000, resistive.as_str()),
        (44_100, loaded.as_str()),
        (48_000, loaded.as_str()),
        (44_100, extended.as_str()),
        (48_000, extended.as_str()),
    ] {
        let pack = moonlight_model::parse_physical_keyboard(model, rate).unwrap();
        let expected_strings: usize = pack.keys().iter().map(|k| k.courses.len()).sum();
        let mut engine = moonlight_dsp::FullKeyboardEngine::new(&pack, rate, 17).unwrap();
        let string_modes: usize = pack
            .keys()
            .iter()
            .map(|k| 2 * k.courses.len() * (k.model.mode_count + k.contact_only_modes.len()))
            .sum();
        assert_eq!(
            engine.state_counts().configured_modes,
            string_modes + pack.board.as_ref().unwrap().modes.len()
        );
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
        assert_eq!(before.spring_energy_j > 0.0, model != resistive);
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
