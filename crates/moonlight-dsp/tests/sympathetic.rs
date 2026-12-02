use moonlight_dsp::{OctaveEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_rigid_octave;

const MODEL: &str = include_str!("../../../fixtures/physical-octave/board-octave.mlpiano");
const RATE: u32 = 48000;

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
