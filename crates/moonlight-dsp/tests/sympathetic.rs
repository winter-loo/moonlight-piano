use moonlight_dsp::{OctaveEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_rigid_octave;

const MODEL: &str = include_str!("../../../fixtures/physical-octave/board-octave.mlpiano");
const RATE: u32 = 48000;

#[test]
fn full_keyboard_silent_c5_needs_the_bridge_and_never_receives_a_hammer_strike() {
    use moonlight_dsp::FullKeyboardEngine;
    use moonlight_model::parse_physical_keyboard;
    let model = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
    let pack = parse_physical_keyboard(model, RATE).unwrap();
    for connected in [false, true] {
        let mut engine = FullKeyboardEngine::new(&pack, RATE, 17).unwrap();
        let mut left = [0.0; 128];
        let mut right = [0.0; 128];
        let mut peak = 0.0_f64;
        for block in 0..32 {
            let frame = block * 128;
            let event = match block {
                0 => Some(PianoEventKind::BoardCoupling {
                    amount: if connected { 1.0 } else { 0.0 },
                }),
                1 => Some(PianoEventKind::SilentKeyDown { note: 72 }),
                16 => Some(PianoEventKind::NoteOn {
                    note: 60,
                    velocity: 0.78,
                }),
                _ => None,
            };
            let events = event.map(|kind| PianoEvent { frame, kind });
            engine
                .process_stereo_block(frame, events.as_slice(), &mut left, &mut right)
                .unwrap();
            let (lift, c5) = engine.key_diagnostics(72).unwrap();
            assert_eq!((c5.input_energy_joules, c5.contact_count), (0.0, 0));
            if block >= 16 {
                assert_eq!(lift, 1.0);
                assert!(engine.key_diagnostics(60).unwrap().1.input_energy_joules > 0.0);
            }
            if block < 16 || !connected {
                assert_eq!(c5.string_energy_joules, 0.0);
            }
            peak = peak.max(c5.string_energy_joules);
        }
        assert_eq!(peak > 0.0, connected);
    }
}

#[derive(Default, Debug)]
struct Observation {
    peak_receiver_j: f64,
    receiver_tail_mean_j: f64,
    max_system_error_j: f64,
}

fn observe(receiver: u8, held: bool, pedal: f32, connected: bool) -> Observation {
    let mut engine =
        OctaveEngine::new(&parse_rigid_octave(MODEL, RATE).unwrap(), RATE, 17).unwrap();
    let mut score = vec![
        PianoEvent {
            frame: 0,
            kind: PianoEventKind::BoardCoupling {
                amount: f32::from(connected as u8),
            },
        },
        PianoEvent {
            frame: 0,
            kind: PianoEventKind::Sustain { position: pedal },
        },
    ];
    if held {
        score.push(PianoEvent {
            frame: 0,
            kind: PianoEventKind::SilentKeyDown { note: receiver },
        });
    }
    score.extend([
        PianoEvent {
            frame: 2400,
            kind: PianoEventKind::NoteOn {
                note: 60,
                velocity: 0.78,
            },
        },
        PianoEvent {
            frame: 12000,
            kind: PianoEventKind::NoteOff {
                note: 60,
                release_velocity: 0.7,
            },
        },
    ]);
    let mut observation = Observation::default();
    let mut reads = 0;
    for start in (0..32768).step_by(256) {
        let end = start + 256;
        let events = &score
            [score.partition_point(|e| e.frame < start)..score.partition_point(|e| e.frame < end)];
        engine
            .process_block(start, events, &mut [0.0; 256])
            .unwrap();
        let (lift, key) = engine.key_diagnostics(receiver).unwrap();
        let board = engine.board_diagnostics().unwrap();
        assert_eq!((key.input_energy_joules, key.contact_count), (0.0, 0));
        if end <= 2400 {
            assert_eq!((key.string_energy_joules, board.energy_j), (0.0, 0.0));
        }
        if end > 2400 {
            assert!((lift - if held { 1.0 } else { f64::from(pedal) }).abs() < 1e-8);
        }
        observation.peak_receiver_j = observation.peak_receiver_j.max(key.string_energy_joules);
        observation.max_system_error_j = observation
            .max_system_error_j
            .max(board.system_balance_error_j.abs());
        if end >= 16384 {
            observation.receiver_tail_mean_j += key.string_energy_joules;
            reads += 1;
        }
    }
    observation.receiver_tail_mean_j /= f64::from(reads);
    println!(
        "receiver={receiver} silent_hold={held} pedal={pedal} coupled={connected} {observation:?}"
    );
    assert!(observation.max_system_error_j < 1e-11);
    observation
}

#[test]
fn a_silent_octave_key_absorbs_work_only_through_the_board_and_follows_its_damper() {
    let closed = observe(72, false, 0.0, true);
    let open = observe(72, true, 0.0, true);
    let disconnected = observe(72, true, 0.0, false);
    let other_note = observe(71, true, 0.0, true);
    let half = observe(72, false, 0.5, true);
    let full = observe(72, false, 1.0, true);
    assert_eq!(disconnected.peak_receiver_j, 0.0);
    assert!(open.receiver_tail_mean_j > closed.receiver_tail_mean_j);
    assert!(open.receiver_tail_mean_j > other_note.receiver_tail_mean_j);
    assert!(
        full.receiver_tail_mean_j > half.receiver_tail_mean_j
            && half.receiver_tail_mean_j > closed.receiver_tail_mean_j
    );
}

#[test]
fn flutter_over_a_held_chord_slews_the_undriven_dampers_without_resetting_the_board() {
    for rate in [44_100, 48_000] {
        let pack = parse_rigid_octave(MODEL, rate).unwrap();
        let mut piano = OctaveEngine::new(&pack, rate, 17).unwrap();
        let chord = [60, 64, 67].map(|note| PianoEvent {
            frame: 0,
            kind: PianoEventKind::NoteOn {
                note,
                velocity: 0.78,
            },
        });
        let mut block = [0.0; 512];
        piano.process_block(0, &chord, &mut block).unwrap();
        let mut history = chord.to_vec();
        let mut frame = block.len() as u64;
        let mut max_edge_delta = 0.0_f32;
        let mut largest_error = 0.0_f64;
        for target in [1.0_f32, 0.5, 0.0, 0.75, 0.25, 1.0] {
            let event = PianoEvent {
                frame,
                kind: PianoEventKind::Sustain { position: target },
            };
            let (old_lift, _) = piano.key_diagnostics(72).unwrap();
            let before = piano.board_diagnostics().unwrap();
            let mut a = [0.0];
            let mut b = [0.0];
            piano.process_block(frame, &[event], &mut a).unwrap();
            let mut reference = OctaveEngine::new(&pack, rate, 17).unwrap();
            reference
                .process_block(0, &history, &mut vec![0.0; frame as usize])
                .unwrap();
            reference.process_block(frame, &[], &mut b).unwrap();
            history.push(event);
            // Both arms have the same history up to the one sample compared here.
            max_edge_delta = max_edge_delta.max((a[0] - b[0]).abs());
            let (moving, _) = piano.key_diagnostics(72).unwrap();
            assert!(moving != old_lift && (moving - old_lift).abs() < 0.01);
            assert_eq!(
                (moving - old_lift).signum(),
                (f64::from(target) - old_lift).signum()
            );
            let after = piano.board_diagnostics().unwrap();
            assert!(before.energy_j > 0.0 && after.energy_j > 0.5 * before.energy_j);
            assert_eq!(piano.key_diagnostics(60).unwrap().0, 1.0);
            frame += 1;
            for _ in 0..6 {
                piano.process_block(frame, &[], &mut block).unwrap();
                frame += block.len() as u64;
            }
            let (lift, receiver) = piano.key_diagnostics(72).unwrap();
            assert_eq!(lift, f64::from(target));
            assert_eq!(
                (receiver.input_energy_joules, receiver.contact_count),
                (0.0, 0)
            );
            assert!(receiver.string_energy_joules > 0.0);
            largest_error = largest_error.max(
                piano
                    .board_diagnostics()
                    .unwrap()
                    .system_balance_error_j
                    .abs(),
            );
        }
        println!("rate={rate} max_one_frame_pedal_delay_delta={max_edge_delta:.8e} max_balance_error_j={largest_error:.8e}");
        assert!(max_edge_delta < 1.0 / 32767.0 && largest_error < 1e-11);
    }
}

#[test]
fn sostenuto_catches_held_keys_once_and_hands_their_dampers_back_to_sustain() {
    use PianoEventKind::*;
    let mut piano = OctaveEngine::new(&parse_rigid_octave(MODEL, RATE).unwrap(), RATE, 17).unwrap();
    let mut frame = 0;
    let mut step = |piano: &mut OctaveEngine, kinds: &[PianoEventKind]| {
        let events: Vec<_> = kinds
            .iter()
            .map(|&kind| PianoEvent { frame, kind })
            .collect();
        piano
            .process_block(frame, &events, &mut [0.0; 2048])
            .unwrap();
        frame += 2048;
    };
    let off = |note| NoteOff {
        note,
        release_velocity: 0.9,
    };
    step(
        &mut piano,
        &[
            Sustain { position: 1.0 },
            SilentKeyDown { note: 72 },
            NoteOn {
                note: 61,
                velocity: 0.6,
            },
        ],
    );
    step(
        &mut piano,
        &[
            Sostenuto { position: 0.5 },
            off(72),
            off(61),
            NoteOn {
                note: 64,
                velocity: 0.7,
            },
        ],
    );
    step(
        &mut piano,
        &[
            Sostenuto { position: 1.0 },
            off(64),
            Sustain { position: 0.25 },
        ],
    );
    let (silent_lift, silent) = piano.key_diagnostics(72).unwrap();
    assert_eq!((silent_lift, silent.input_energy_joules), (1.0, 0.0));
    assert_eq!(piano.key_diagnostics(61).unwrap().0, 1.0);
    assert_eq!(piano.key_diagnostics(64).unwrap().0, 0.25);
    assert_eq!(piano.key_diagnostics(65).unwrap().0, 0.25);
    step(&mut piano, &[Sostenuto { position: 0.49 }]);
    assert_eq!(piano.key_diagnostics(72).unwrap().0, 0.25);
    assert_eq!(piano.key_diagnostics(61).unwrap().0, 0.25);
    step(
        &mut piano,
        &[
            SilentKeyDown { note: 60 },
            Sostenuto { position: 1.0 },
            off(60),
        ],
    );
    assert_eq!(piano.key_diagnostics(60).unwrap().0, 1.0);
    step(&mut piano, &[Reset]);
    assert_eq!(piano.sostenuto_position(), 0.0);
    assert_eq!(piano.key_diagnostics(60).unwrap().0, 0.0);
}
