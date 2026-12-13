use moonlight_dsp::{FullKeyboardEngine, PianoEvent, PianoEventKind::*};
use moonlight_model::parse_physical_keyboard;

const PACK: &str = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");

fn engine(rate: u32, return_ms: Option<f64>) -> FullKeyboardEngine {
    let text = match return_ms {
        Some(ms) => format!("{PACK}\nkey_return_ms={ms}\n"),
        None => PACK.into(),
    };
    let pack = parse_physical_keyboard(&text, rate).unwrap();
    FullKeyboardEngine::new(&pack, rate, 17).unwrap()
}

fn strike(frame: u64, note: u8) -> PianoEvent {
    PianoEvent {
        frame,
        kind: NoteOn {
            note,
            velocity: 0.8,
        },
    }
}

fn release(frame: u64, note: u8) -> PianoEvent {
    PianoEvent {
        frame,
        kind: NoteOff {
            note,
            release_velocity: 0.9,
        },
    }
}

#[test]
fn return_is_per_key_and_independent_of_damper_or_pedal() {
    for rate in [44100, 48000] {
        let mut model = engine(rate, Some(10.0));
        let mut base = engine(rate, None);
        let gap = u64::from(rate) / 200;
        let mut events = vec![PianoEvent {
            frame: 0,
            kind: Sustain { position: 1.0 },
        }];
        for note in [21, 60, 108] {
            events.push(PianoEvent {
                frame: 0,
                kind: SilentKeyDown { note },
            });
        }
        events.extend([release(1, 21), release(1, 108), release(1 + gap / 2, 60)]);
        events.extend([21, 60, 67, 108].map(|note| strike(1 + gap, note)));
        let mut samples = vec![0.; gap as usize + 2];
        for engine in [&mut model, &mut base] {
            engine.process_block(0, &events, &mut samples).unwrap();
        }
        for (note, available) in [(21, gap), (60, gap - gap / 2), (67, 1000), (108, gap)] {
            let u = (available as f64 / (f64::from(rate) * 0.010)).min(1.);
            let expected = u * (2.0 - u);
            let actual = model.key_diagnostics(note).unwrap().1;
            let fresh = base.key_diagnostics(note).unwrap().1;
            assert!(fresh.initial_velocity_mps > 0.);
            assert!(
                (actual.initial_velocity_mps / fresh.initial_velocity_mps - expected).abs() < 1e-12
            );
            assert!(
                (actual.input_energy_joules / fresh.input_energy_joules - expected.powi(2)).abs()
                    < 1e-12
            );
        }
    }
}

#[test]
fn an_overlap_or_unchecked_rebound_cannot_recouple_or_cut_an_active_hammer() {
    let mut reference = engine(48000, Some(120.));
    let mut repeated = engine(48000, Some(120.));
    let touch = [
        strike(0, 60),
        PianoEvent {
            frame: 1,
            kind: UnaCorda { position: 1. },
        },
    ];
    let mut expected = [0.; 4];
    let mut actual = expected;
    reference.process_block(0, &touch, &mut expected).unwrap();
    repeated.process_block(0, &touch, &mut actual).unwrap();
    assert!(repeated.key_diagnostics(60).unwrap().1.in_contact);
    let mut expected = [0.; 256];
    let mut actual = expected;
    let command = [strike(4, 60), release(6, 60), strike(7, 60)];
    let quiet = [
        release(6, 60),
        PianoEvent {
            frame: 7,
            kind: SilentKeyDown { note: 60 },
        },
    ];
    reference.process_block(4, &quiet, &mut expected).unwrap();
    let report = repeated.process_block(4, &command, &mut actual).unwrap();
    assert!(report.key_down);
    assert_eq!(expected, actual);
    let diag = repeated.key_diagnostics(60).unwrap().1;
    assert_eq!(diag.contact_count, 1);
    assert_eq!(diag, reference.key_diagnostics(60).unwrap().1);
}

#[test]
fn incomplete_return_survives_block_boundaries_and_rejected_batches_until_reset() {
    let mut engine = engine(48000, Some(120.));
    let mut original = [0.; 256];
    engine
        .process_block(0, &[strike(0, 60)], &mut original)
        .unwrap();
    let first = engine.key_diagnostics(60).unwrap().1;
    assert_eq!(first.contact_count, 1);
    assert!(!first.in_contact);
    let mut audio = [0.; 256];
    let bad = [
        PianoEvent {
            frame: 257,
            kind: Reset,
        },
        release(256, 60),
    ];
    assert!(engine.process_block(256, &bad, &mut audio).is_err());
    assert_eq!(engine.key_diagnostics(60).unwrap().1, first);
    assert!(audio.iter().all(|&s| s == 0.));
    let zero = PianoEvent {
        frame: 256,
        kind: NoteOn {
            note: 60,
            velocity: 0.,
        },
    };
    let open = engine
        .process_block(256, &[zero, release(400, 60)], &mut audio)
        .unwrap();
    assert!(!open.key_down);
    engine
        .process_block(512, &[strike(512, 60)], &mut audio)
        .unwrap();
    let second = engine.key_diagnostics(60).unwrap().1;
    let u = 256.0 / 5760.0;
    assert!(
        (second.initial_velocity_mps / first.initial_velocity_mps - u * (2.0 - u)).abs() < 1e-12
    );
    assert_eq!(second.contact_count, 2);
    assert!(
        engine
            .board_diagnostics()
            .unwrap()
            .system_balance_error_j
            .abs()
            < 1e-10
    );
    engine
        .process_block(
            768,
            &[
                PianoEvent {
                    frame: 768,
                    kind: Reset,
                },
                strike(768, 60),
            ],
            &mut audio,
        )
        .unwrap();
    assert_eq!(audio, original);
    assert_eq!(engine.key_diagnostics(60).unwrap().1, first);
}

#[test]
fn release_velocity_changes_landing_and_tail_without_changing_rearming_time() {
    let mut captures = Vec::new();
    for velocity in [16.0 / 127.0, 112.0 / 127.0] {
        let mut engine = engine(48000, Some(20.));
        let mut attack = [0.; 512];
        engine
            .process_block(0, &[strike(0, 60)], &mut attack)
            .unwrap();
        let mut tail = [0.; 512];
        let off = PianoEvent {
            frame: 512,
            kind: NoteOff {
                note: 60,
                release_velocity: velocity,
            },
        };
        engine.process_block(512, &[off], &mut tail).unwrap();
        let lift = engine.key_diagnostics(60).unwrap().0;
        engine
            .process_block(1024, &[strike(1024, 60)], &mut [0.; 1])
            .unwrap();
        let repeated = engine.key_diagnostics(60).unwrap().1;
        captures.push((attack, tail, lift, repeated.initial_velocity_mps));
    }
    let [slow, fast] = captures.as_slice() else {
        unreachable!()
    };
    assert_eq!(slow.0, fast.0);
    assert_ne!(slow.1, fast.1);
    assert!(slow.2 > fast.2);
    assert!(slow.3 > 0.0);
    assert_eq!(slow.3, fast.3);
}
