use moonlight_dsp::{OctaveEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_rigid_octave;
const MODEL: &str = include_str!("../../../fixtures/physical-octave/board-octave.mlpiano");
const RATE: u32 = 48000;

fn probe(coupled: bool, notes: &[u8]) -> Vec<[f64; 2]> {
    let mut pack = parse_rigid_octave(MODEL, RATE).unwrap();
    if !coupled {
        pack.board.as_mut().unwrap().port_resistance.fill(0.0);
    }
    let mut engine = OctaveEngine::new(&pack, RATE, 17).unwrap();
    let mut pcm = Vec::new();
    let mut max_residual = 0.0_f64;
    let mut peak_board = 0.0_f64;
    for start in (0..12288).step_by(128) {
        let mut events = Vec::new();
        for (note, at) in [(60, 17), (64, 2614), (67, 4809)] {
            if notes.contains(&note) && (start..start + 128).contains(&at) {
                events.push(PianoEvent {
                    frame: at,
                    kind: PianoEventKind::NoteOn {
                        note,
                        velocity: 0.78,
                    },
                });
            }
        }
        let mut l = [0.0; 128];
        let mut r = [0.0; 128];
        engine
            .process_stereo_block(start, &events, &mut l, &mut r)
            .unwrap();
        pcm.extend(
            l.into_iter()
                .zip(r)
                .map(|(l, r)| [f64::from(l), f64::from(r)]),
        );
        let d = engine.board_diagnostics().unwrap();
        max_residual = max_residual.max(d.system_balance_error_j.abs());
        peak_board = peak_board.max(d.energy_j);
    }
    println!("coupled={coupled} notes={notes:?} peak_board_j={peak_board:.6e} max_balance_error_j={max_residual:.6e}");
    assert_eq!(peak_board > 0.0, coupled);
    assert!(max_residual < 1e-11);
    pcm
}

#[test]
fn stateful_chord_differs_from_superposed_independent_strikes() {
    let mut residuals = Vec::new();
    for coupled in [false, true] {
        let chord = probe(coupled, &[60, 64, 67]);
        let singles = [60, 64, 67].map(|n| probe(coupled, &[n]));
        let mut residual = 0.0_f64;
        let mut stereo = 0.0_f64;
        for (i, frame) in chord.iter().enumerate() {
            stereo = stereo.max((frame[0] - frame[1]).abs());
            for (channel, sample) in frame.iter().enumerate() {
                let sum: f64 = singles.iter().map(|s| s[i][channel]).sum();
                residual += (sample - sum).powi(2);
            }
        }
        let rms = (residual / (chord.len() * 2) as f64).sqrt();
        println!(
            "coupled={coupled} chord_residual_rms={rms:.8e} stereo_peak_difference={stereo:.6e}"
        );
        assert_eq!(stereo > 0.0, coupled);
        residuals.push(rms);
    }
    assert!(residuals[0] < 1e-7 && residuals[1] > 20.0 * residuals[0]);
}
