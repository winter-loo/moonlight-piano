use moonlight_dsp::{OctaveEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_rigid_octave;

const BOARD: &str = include_str!("../../../fixtures/physical-octave/board-octave.mlpiano");

fn strike(frame: u64) -> PianoEvent {
    PianoEvent {
        frame,
        kind: PianoEventKind::NoteOn {
            note: 67,
            velocity: 0.76,
        },
    }
}

fn shift(frame: u64, position: f32) -> PianoEvent {
    PianoEvent {
        frame,
        kind: PianoEventKind::UnaCorda { position },
    }
}

#[test]
fn a_shift_inside_contact_is_latched_only_at_the_next_strike() {
    let pack = parse_rigid_octave(BOARD, 48000).unwrap();
    for position in [0.25, 0.5, 1.0] {
        let mut normal = OctaveEngine::new(&pack, 48000, 17).unwrap();
        let mut shifted = OctaveEngine::new(&pack, 48000, 17).unwrap();
        let mut reference = [0.0; 256];
        let mut actual = [0.0; 256];
        normal
            .process_block(0, &[strike(0)], &mut reference[..4])
            .unwrap();
        shifted
            .process_block(0, &[strike(0), shift(2, position)], &mut actual[..4])
            .unwrap();
        assert_eq!(reference[..4], actual[..4]);
        assert!(shifted.key_diagnostics(67).unwrap().1.in_contact);
        assert_eq!(shifted.grand_shift_position(), position);
        normal
            .process_block(4, &[strike(4)], &mut reference)
            .unwrap();
        shifted.process_block(4, &[strike(4)], &mut actual).unwrap();
        assert_ne!(reference, actual);
        assert!(
            shifted
                .board_diagnostics()
                .unwrap()
                .system_balance_error_j
                .abs()
                < 1e-11
        );

        let reset = PianoEvent {
            frame: 260,
            kind: PianoEventKind::Reset,
        };
        normal
            .process_block(260, &[reset, strike(260)], &mut reference)
            .unwrap();
        shifted
            .process_block(260, &[reset, strike(260)], &mut actual)
            .unwrap();
        assert_eq!(shifted.grand_shift_position(), 0.0);
        assert_eq!(actual, reference);
    }
}

#[test]
fn invalid_positions_reject_the_whole_batch_and_rigid_strings_reject_shift() {
    let pack = parse_rigid_octave(BOARD, 48000).unwrap();
    let mut engine = OctaveEngine::new(&pack, 48000, 17).unwrap();
    for bad in [f32::NAN, -0.1, 1.01] {
        assert!(engine
            .process_block(0, &[shift(0, 1.0), shift(1, bad)], &mut [0.0; 2])
            .is_err());
        assert_eq!(engine.grand_shift_position(), 0.0);
    }
    let rigid = include_str!("../../../fixtures/physical-octave/middle-octave.mlpiano");
    let pack = parse_rigid_octave(rigid, 48000).unwrap();
    let mut engine = OctaveEngine::new(&pack, 48000, 17).unwrap();
    assert!(engine
        .process_block(0, &[shift(0, 1.0)], &mut [0.0])
        .is_err());
}
