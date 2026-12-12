use moonlight_dsp::{
    CaptureLayout, CapturePose, FullKeyboardEngine, OctaveEngine, PianoEvent, PianoEventKind::*,
};
use moonlight_model::{parse_physical_keyboard, parse_rigid_octave};

const PACK: &str = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");

fn engine(rate: u32, seed: u64, capture: bool) -> FullKeyboardEngine {
    let pack = parse_physical_keyboard(PACK, rate).unwrap();
    let pose = capture.then(|| CapturePose::named("audience", CaptureLayout::SpacedOmni).unwrap());
    FullKeyboardEngine::new_with_capture(&pack, rate, seed, pose).unwrap()
}

fn event(frame: u64, kind: moonlight_dsp::PianoEventKind) -> PianoEvent {
    PianoEvent { frame, kind }
}

fn render(
    piano: &mut FullKeyboardEngine,
    events: &[PianoEvent],
    frames: usize,
    block: usize,
) -> Vec<[f32; 2]> {
    let mut result = Vec::with_capacity(frames);
    let mut first = 0;
    for start in (0..frames).step_by(block) {
        let end = (start + block).min(frames);
        let stop = events.partition_point(|e| e.frame < end as u64);
        let mut left = vec![0.; end - start];
        let mut right = left.clone();
        piano
            .process_stereo_block(start as u64, &events[first..stop], &mut left, &mut right)
            .unwrap();
        result.extend(left.into_iter().zip(right).map(|(l, r)| [l, r]));
        first = stop;
    }
    assert_eq!(first, events.len());
    result
}

fn power(audio: &[[f32; 2]]) -> f64 {
    audio.iter().flatten().map(|&v| f64::from(v).powi(2)).sum()
}

#[test]
fn key_and_pedal_sounds_leave_every_string_and_board_unchanged() {
    for (rate, capture) in [(44100, false), (48000, true)] {
        let events = [
            event(0, MechanicalLevel { amount: 1. }),
            event(0, MechanicalWear { amount: 0.8 }),
            event(50, UnaCorda { position: 0.65 }),
            event(
                92,
                NoteOn {
                    note: 36,
                    velocity: 0.8,
                },
            ),
            event(
                116,
                NoteOn {
                    note: 72,
                    velocity: 0.65,
                },
            ),
            event(160, Sostenuto { position: 1. }),
            event(
                304,
                NoteOff {
                    note: 36,
                    release_velocity: 1.,
                },
            ),
            event(356, Sustain { position: 0.5 }),
            event(503, Sostenuto { position: 0. }),
            event(
                534,
                NoteOff {
                    note: 72,
                    release_velocity: 0.2,
                },
            ),
            event(862, Sustain { position: 0. }),
        ];
        let mut wet = engine(rate, 17, capture);
        let mut dry = engine(rate, 17, capture);
        let mut muted = events;
        muted[0].kind = MechanicalLevel { amount: 0. };
        let a = render(&mut wet, &events, 1024, 64);
        let b = render(&mut dry, &events[2..], 1024, 512);
        assert_ne!(a, b);
        assert_eq!(b, render(&mut engine(rate, 17, capture), &muted, 1024, 177));
        assert_eq!(
            a,
            render(&mut engine(rate, 17, capture), &events, 1024, 511)
        );
        for note in 21..=108 {
            assert_eq!(wet.key_diagnostics(note), dry.key_diagnostics(note));
        }
        let x = wet.board_diagnostics().unwrap();
        let y = dry.board_diagnostics().unwrap();
        assert_eq!(x.energy_j, y.energy_j);
        assert_eq!(x.spring_energy_j, y.spring_energy_j);
        assert_eq!(x.dissipated_j, y.dissipated_j);
        assert_eq!(x.string_work_j, y.string_work_j);
        assert_eq!(x.system_balance_error_j, y.system_balance_error_j);
        for (sample, reference) in a.iter().flatten().zip(b.iter().flatten()) {
            assert!((sample - reference).abs() <= 0.0200001);
        }
    }
}

#[test]
fn the_backcheck_follows_hammer_flight_and_a_blocked_repeat_adds_no_impact() {
    let strike = |velocity| NoteOn { note: 60, velocity };
    let pack = parse_physical_keyboard(&format!("{PACK}\nkey_return_ms=120\n"), 48000).unwrap();
    let run = |velocity, enable_at| {
        let events = [
            event(0, strike(velocity)),
            event(enable_at, MechanicalLevel { amount: 1. }),
            event(650, strike(1.)),
        ];
        let mut wet = FullKeyboardEngine::new(&pack, 48000, 17).unwrap();
        let mut dry = FullKeyboardEngine::new(&pack, 48000, 17).unwrap();
        let a = render(&mut wet, &events, 1024, 128);
        let b = render(&mut dry, &events[..1], 1024, 64);
        assert_eq!(wet.key_diagnostics(60), dry.key_diagnostics(60));
        a.iter()
            .zip(&b)
            .map(|(x, y)| [x[0] - y[0], x[1] - y[1]])
            .collect::<Vec<_>>()
    };
    // The launch was muted, and the key stays down through the second command.
    let slow = run(0.3, 1);
    let fast = run(0.9, 1);
    let onset = |pcm: &[[f32; 2]]| pcm.iter().position(|x| *x != [0.; 2]).unwrap();
    assert!(onset(&fast) > 1 && onset(&fast) < onset(&slow));
    assert!(power(&fast) > power(&slow));
    assert_eq!(power(&run(0.9, 600)), 0.);
}

#[test]
fn each_pedal_moves_without_a_note_and_a_duplicate_target_adds_nothing() {
    for kind in [
        Sustain { position: 1. },
        Sostenuto { position: 1. },
        UnaCorda { position: 1. },
    ] {
        let events = [
            event(0, MechanicalLevel { amount: 1. }),
            event(256, kind),
            event(321, kind),
        ];
        let a = render(&mut engine(48000, 10, false), &events, 640, 128);
        assert_eq!(power(&a[..256]), 0.);
        assert!(power(&a[256..]) > 0.);
        assert_eq!(
            a,
            render(&mut engine(48000, 10, false), &events[..2], 640, 640)
        );
        let mut wear = vec![event(0, MechanicalWear { amount: 1. })];
        wear.extend(events);
        let b = render(&mut engine(48000, 10, false), &wear, 640, 64);
        assert_ne!(a, b);
        assert_ne!(a, render(&mut engine(48000, 11, false), &events, 640, 64));
    }
}

#[test]
fn a_key_release_drives_the_rail_and_only_a_landing_damper_makes_a_second_impact() {
    let trial = |note, velocity| {
        let events = [
            event(0, MechanicalLevel { amount: 1. }),
            event(0, SilentKeyDown { note }),
            event(
                1000,
                NoteOff {
                    note,
                    release_velocity: velocity,
                },
            ),
        ];
        let audio = render(&mut engine(48000, 17, false), &events, 1600, 128);
        assert_eq!(power(&audio[..1000]), 0.);
        audio
    };
    let slow = trial(60, 0.);
    let fast = trial(60, 1.);
    assert!(power(&fast[1000..1100]) > power(&slow[1000..1100]));
    // At 80 lifts/s the damper traverses the free quarter in 150 frames.
    let free = trial(108, 1.);
    let mono = |pair: &[f32; 2]| f64::from(pair[0] + pair[1]);
    let delta = |a: usize, b: usize| {
        (a..b)
            .map(|i| (mono(&fast[i]) - mono(&free[i])).abs())
            .fold(0., f64::max)
    };
    assert!(delta(1000, 1148) < 0.00003);
    assert!(delta(1153, 1220) > 0.0001);
}

#[test]
fn invalid_controls_are_atomic_and_reset_clears_the_resonators_and_seed() {
    let mut piano = engine(44100, 12, false);
    let pulse = [
        event(0, MechanicalLevel { amount: 1. }),
        event(18, UnaCorda { position: 1. }),
    ];
    let reference = render(&mut piano, &pulse, 128, 128);
    for bad in [
        MechanicalWear { amount: f32::NAN },
        MechanicalLevel { amount: -0.1 },
        MechanicalLevel { amount: 1.01 },
    ] {
        let mut invalid = [1.; 64];
        let batch = [event(128, Sustain { position: 1. }), event(129, bad)];
        assert!(piano.process_block(128, &batch, &mut invalid).is_err());
        assert_eq!(invalid, [0.; 64]);
        assert_eq!(piano.sustain_position(), 0.);
    }
    let mut silence = [1.; 128];
    piano
        .process_block(
            128,
            &[event(128, Reset), event(129, Sustain { position: 1. })],
            &mut silence,
        )
        .unwrap();
    assert_eq!(silence, [0.; 128]);
    let mut second = vec![event(0, Reset)];
    second.extend(pulse);
    assert_eq!(render(&mut piano, &second, 128, 64), reference);
    let text = include_str!("../../../fixtures/physical-octave/board-octave.mlpiano");
    let pack = parse_rigid_octave(text, 44100).unwrap();
    let mut octave = OctaveEngine::new(&pack, 44100, 17).unwrap();
    assert!(octave.process_block(0, &pulse, &mut silence).is_err());
}

#[test]
fn cancelling_level_in_the_same_frame_leaves_no_queued_impact() {
    let events = [
        event(0, MechanicalLevel { amount: 1. }),
        event(0, UnaCorda { position: 1. }),
        event(0, MechanicalLevel { amount: 0. }),
        event(256, MechanicalLevel { amount: 1. }),
    ];
    let audio = render(&mut engine(48000, 17, false), &events, 640, 64);
    assert_eq!(power(&audio), 0.);
}

#[test]
fn muting_in_motion_fades_to_silence_without_replaying_a_stale_pedal() {
    let trial = |position, unmute| {
        let events = [
            event(0, MechanicalLevel { amount: 1. }),
            event(980, Sustain { position: 1. }),
            event(1140, MechanicalLevel { amount: 0. }),
            event(2180, Sustain { position }),
            event(unmute, MechanicalLevel { amount: 1. }),
        ];
        render(&mut engine(48000, 33, false), &events, 2800, 64)
    };
    let after_landing = trial(0., 2570);
    assert!(power(&after_landing[1140..1500]) > 0.);
    assert_eq!(power(&after_landing[2110..]), 0.);

    // The rail falls 0.25 at 40 lifts/s before contact, 300 frames after pedal up.
    let before_landing = trial(0., 2240);
    assert_eq!(power(&before_landing[2110..2479]), 0.);
    assert!(power(&before_landing[2479..]) > 0.);
    let at_clearance = trial(0.75, 2240);
    assert_eq!(power(&at_clearance[2110..]), 0.);
}
