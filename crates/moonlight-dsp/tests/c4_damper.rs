use moonlight_dsp::{PianoEngine, PianoEvent, PianoEventKind};
use moonlight_model::{parse_model_pack, ModelPack};

const RATE: u32 = 48_000;
const MODEL: &str = include_str!("../../../fixtures/physical-c4/minimal-c4.mlpiano");
fn on() -> PianoEventKind {
    PianoEventKind::NoteOn {
        note: 60,
        velocity: 0.8,
    }
}
fn off(speed: f32) -> PianoEventKind {
    PianoEventKind::NoteOff {
        note: 60,
        release_velocity: speed,
    }
}
fn pedal(position: f32) -> PianoEventKind {
    PianoEventKind::Sustain { position }
}

fn render(
    pack: &ModelPack,
    events: &[(usize, PianoEventKind)],
    frames: usize,
) -> (Vec<f32>, PianoEngine) {
    let mut engine = PianoEngine::new(pack, RATE, 17).unwrap();
    let mut pcm = vec![0.0; frames];
    for (block, output) in pcm.chunks_mut(512).enumerate() {
        let start = 512 * block;
        let due: Vec<_> = events
            .iter()
            .filter(|(frame, _)| (start..start + output.len()).contains(frame))
            .map(|&(frame, kind)| PianoEvent {
                frame: frame as u64,
                kind,
            })
            .collect();
        engine.process_block(start as u64, &due, output).unwrap();
    }
    (pcm, engine)
}
fn power(pcm: &[f32]) -> f64 {
    pcm.iter().map(|&x| f64::from(x).powi(2)).sum::<f64>() / pcm.len() as f64
}

#[test]
fn contact_absorbs_high_partials_faster_and_half_pedal_interpolates() {
    let pack = parse_model_pack(MODEL, RATE).unwrap();
    let mut ratios = Vec::new();
    for mode in [0, 4] {
        let mut isolated = pack.clone();
        for m in &mut isolated.modes {
            m.amplitude = 0.0;
        }
        isolated.modes[mode].amplitude = 1.0;
        let tail_power = |lift| {
            let (pcm, engine) = render(
                &isolated,
                &[(0, on()), (1200, pedal(lift)), (2400, off(0.5))],
                9600,
            );
            assert!(engine.hammer_diagnostics().max_energy_error_joules < 1e-9);
            power(&pcm[8400..])
        };
        let closed = tail_power(0.0);
        let half = tail_power(0.5);
        let open = tail_power(1.0);
        assert!(closed > 0.0 && closed < half && half < open);
        ratios.push(closed / open);
    }
    assert!(
        ratios[1] < ratios[0] * 0.1,
        "closed/open partial powers {ratios:?}"
    );
}

#[test]
fn release_and_repedal_are_continuous_passive_and_preserve_tail_phase() {
    let pack = parse_model_pack(MODEL, RATE).unwrap();
    let release = 2400;
    let catch = 3360;
    let held = [(0, on())];
    let dry = [(0, on()), (release, off(0.6))];
    let captured = [(0, on()), (release, off(0.6)), (catch, pedal(1.0))];
    let (a, _) = render(&pack, &held, 12000);
    let (b, closed) = render(&pack, &dry, 12000);
    let (c, open) = render(&pack, &captured, 12000);
    let (_, before) = render(&pack, &dry, catch);
    assert_eq!(a[..release], b[..release]);
    assert_eq!(b[..catch], c[..catch]);
    // A reset, discontinuous gain or polarity flip breaks the first-sample continuity.
    assert!((a[release] - b[release]).abs() < 1e-7);
    assert!((b[catch] - c[catch]).abs() < 1e-6);
    assert!(power(&c[10000..]) > 10.0 * power(&b[10000..]));
    let d = open.hammer_diagnostics();
    assert_eq!(d.contact_count, 1);
    assert_eq!(
        d.input_energy_joules,
        closed.hammer_diagnostics().input_energy_joules
    );
    assert!(d.string_energy_joules < before.hammer_diagnostics().string_energy_joules);
    assert!(d.max_energy_error_joules < 1e-9);
    assert_eq!(open.damper_lift(), 1.0);
    let (_, slow) = render(&pack, &[(0, on()), (release, off(0.0))], release + 240);
    let (_, fast) = render(&pack, &[(0, on()), (release, off(1.0))], release + 240);
    assert!(slow.damper_lift() > fast.damper_lift() && fast.damper_lift() > 0.0);
}

#[test]
fn repeated_attack_depends_on_history_and_held_tail_survives_ten_seconds() {
    let pack = parse_model_pack(MODEL, RATE).unwrap();
    let events = [(0, on()), (2400, off(0.5)), (3500, on())];
    let (a, engine) = render(&pack, &events, 7000);
    let (b, _) = render(&pack, &events, 7000);
    assert_eq!(a, b);
    assert_eq!(engine.hammer_diagnostics().contact_count, 2);
    let (tail, _) = render(&pack, &events[..2], 7000);
    let residual: Vec<_> = a[3500..4524]
        .iter()
        .zip(&tail[3500..4524])
        .zip(&a[..1024])
        .map(|((&repeated, &tail), &first)| repeated - tail - first)
        .collect();
    assert!(power(&residual) > 1e-4 * power(&a[..1024]));
    let (long, _) = render(&pack, &[(0, on())], 11 * RATE as usize);
    let late = power(&long[10 * RATE as usize..]);
    assert!(late > 0.0 && late < power(&long[9 * RATE as usize..10 * RATE as usize]));
}

#[test]
fn invalid_pedal_rejects_the_entire_block_before_the_strike() {
    let pack = parse_model_pack(MODEL, RATE).unwrap();
    let mut engine = PianoEngine::new(&pack, RATE, 17).unwrap();
    for value in [f32::NAN, -0.1, 1.1, f32::INFINITY] {
        let mut pcm = [1.0; 128];
        let events = [
            PianoEvent {
                frame: 0,
                kind: on(),
            },
            PianoEvent {
                frame: 3,
                kind: pedal(value),
            },
        ];
        assert!(engine.process_block(0, &events, &mut pcm).is_err());
        assert!(pcm.iter().all(|sample| *sample == 0.0));
        assert_eq!(engine.hammer_diagnostics().input_energy_joules, 0.0);
        assert_eq!(engine.damper_lift(), 0.0);
    }
}
