use moonlight_dsp::{CaptureLayout, CapturePose, OctaveEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_rigid_octave;

const BOARD: &str = include_str!("../../../fixtures/physical-octave/board-octave.mlpiano");

#[test]
fn the_near_bass_pair_keeps_the_sustained_chord_below_full_scale() {
    let rate = 48_000;
    let model = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
    let pack = moonlight_model::parse_physical_keyboard(model, rate).unwrap();
    let pose = CapturePose {
        center_m: [-0.4, 0., 0.05],
        layout: CaptureLayout::SpacedOmni,
    };
    let mut keys =
        moonlight_dsp::FullKeyboardEngine::new_with_capture(&pack, rate, 17, Some(pose)).unwrap();
    let mut chord = vec![PianoEvent {
        frame: 0,
        kind: PianoEventKind::Sustain { position: 1. },
    }];
    chord.extend((21..=108).map(|note| PianoEvent {
        frame: 0,
        kind: PianoEventKind::NoteOn { note, velocity: 1. },
    }));
    // The largest observed peak occurs 236 ms after the strike.
    let mut left = vec![0.; 12_000];
    let mut right = left.clone();
    keys.process_stereo_block(0, &chord, &mut left, &mut right)
        .unwrap();
    for channel in [&left, &right] {
        assert_eq!(channel.iter().position(|&s| s != 0.), Some(8));
        assert!(channel.iter().all(|s| s.is_finite()));
        let peak = channel.iter().copied().map(f32::abs).fold(0., f32::max);
        assert!(peak > 0.01 && peak < 0.98, "peak={peak}");
    }
}

fn strike(frame: u64) -> PianoEvent {
    PianoEvent {
        frame,
        kind: PianoEventKind::NoteOn {
            note: 67,
            velocity: 0.78,
        },
    }
}

#[test]
fn capture_preserves_system_work_and_clears_propagation_history_on_reset() {
    let rate = 48_000;
    let pack = parse_rigid_octave(BOARD, rate).unwrap();
    for layout in [
        CaptureLayout::SpacedOmni,
        CaptureLayout::XyCardioid { aim_m: [0.; 3] },
    ] {
        let pose = CapturePose::named("audience", layout);
        let mut capture = OctaveEngine::new_with_capture(&pack, rate, 17, pose).unwrap();
        let mut normal = OctaveEngine::new(&pack, rate, 17).unwrap();
        let (delay, bytes) = capture.capture_info().unwrap();
        assert!(delay > 300 && bytes > 0);
        let mut left = [0.0; 1024];
        let mut right = left;
        capture
            .process_stereo_block(0, &[strike(0)], &mut left, &mut right)
            .unwrap();
        normal
            .process_block(0, &[strike(0)], &mut [0.; 1024])
            .unwrap();
        assert!(left[..delay].iter().all(|v| *v == 0.0));
        assert!(right[..delay].iter().all(|v| *v == 0.0));
        assert!(left[delay..].iter().any(|v| *v != 0.0));
        assert_ne!(left, right);
        assert_eq!(
            normal.board_diagnostics().unwrap().energy_j,
            capture.board_diagnostics().unwrap().energy_j
        );
        assert_eq!(
            normal.key_diagnostics(67).unwrap().1.string_energy_joules,
            capture.key_diagnostics(67).unwrap().1.string_energy_joules
        );
        let expected = (left, right);
        let reset = PianoEvent {
            frame: 1024,
            kind: PianoEventKind::Reset,
        };
        capture
            .process_stereo_block(1024, &[reset], &mut left[..128], &mut right[..128])
            .unwrap();
        assert!(left[..128].iter().chain(&right[..128]).all(|v| *v == 0.0));
        for (i, (l, r)) in left.chunks_mut(64).zip(right.chunks_mut(64)).enumerate() {
            let start = 1152 + 64 * i as u64;
            let hit = [strike(start)];
            capture
                .process_stereo_block(start, if i == 0 { &hit } else { &[] }, l, r)
                .unwrap();
        }
        assert_eq!((left, right), expected);
    }
}

#[test]
fn receiver_motion_reuses_source_history_and_preserves_the_vibrating_state() {
    let rate = 48_000;
    let pack = parse_rigid_octave(BOARD, rate).unwrap();
    let initial = CapturePose::named("inside", CaptureLayout::SpacedOmni).unwrap();
    let target = CapturePose::named("audience", CaptureLayout::SpacedOmni).unwrap();
    let mut moving = OctaveEngine::new_with_capture(&pack, rate, 17, Some(initial)).unwrap();
    let mut fixed = OctaveEngine::new_with_capture(&pack, rate, 17, Some(target)).unwrap();
    for engine in [&mut moving, &mut fixed] {
        engine
            .process_block(0, &[strike(0)], &mut [0.; 512])
            .unwrap();
    }
    let (before, bytes) = moving.capture_info().unwrap();
    assert!(moving.move_capture_to(target, 1).is_err());
    let wrong_layout = CapturePose {
        layout: CaptureLayout::XyCardioid { aim_m: [0.; 3] },
        ..target
    };
    assert!(moving.move_capture_to(wrong_layout, 512).is_err());
    assert_eq!(moving.capture_info(), Some((before, bytes)));
    moving.move_capture_to(target, 512).unwrap();
    let mut transit = [0.; 256];
    moving.process_block(512, &[], &mut transit).unwrap();
    let midway = moving.capture_info().unwrap().0;
    assert!(before < midway && midway < fixed.capture_info().unwrap().0);
    moving.process_block(768, &[], &mut transit).unwrap();
    fixed.process_block(512, &[], &mut [0.; 512]).unwrap();
    assert_eq!(moving.capture_info(), fixed.capture_info());
    let mut end = [0.; 128];
    let mut reference = end;
    moving.process_block(1024, &[], &mut end).unwrap();
    fixed.process_block(1024, &[], &mut reference).unwrap();
    assert_eq!(end, reference);
    assert!(end.iter().any(|v| *v != 0.));
    assert_eq!(
        moving.board_diagnostics().unwrap().energy_j,
        fixed.board_diagnostics().unwrap().energy_j
    );
}

#[test]
fn invalid_geometry_fails_before_rendering() {
    let pack = parse_rigid_octave(BOARD, 48_000).unwrap();
    for pose in [
        CapturePose {
            center_m: [0., 0., f64::NAN],
            layout: CaptureLayout::SpacedOmni,
        },
        CapturePose {
            center_m: [0., 0., 1.],
            layout: CaptureLayout::XyCardioid {
                aim_m: [0., 0., 1.],
            },
        },
    ] {
        assert!(OctaveEngine::new_with_capture(&pack, 48_000, 17, Some(pose)).is_err());
    }
}
