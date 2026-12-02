use moonlight_physics::soundboard::{BoardError, BoardMode, Soundboard};
use moonlight_physics::unison::{Polarization, UnisonPartial};

const H: f64 = 1.0 / 48000.0;

fn modes() -> [BoardMode<2>; 3] {
    [
        (254.0, [0.93, 0.12], [0.9, 0.3]),
        (339.0, [0.18, -0.91], [-0.15, 0.95]),
        (480.0, [-0.43, 0.52], [-0.3, 0.41]),
    ]
    .map(|(frequency_hz, bridge_shapes, pickups)| BoardMode {
        mass_kg: 0.22,
        frequency_hz,
        t60_seconds: 2.2,
        bridge_shapes,
        pickups,
    })
}

fn strings_at(step: f64) -> UnisonPartial<2> {
    UnisonPartial::new(
        [0.22, 0.9].map(|weight| Polarization {
            frequency_hz: 261.625,
            t60_seconds: 3.0,
            mass_kg: 0.014,
            hammer_weight: weight,
            bridge_weight: weight,
        }),
        step,
        0.0,
    )
    .unwrap()
}

struct Probe {
    max_board_energy: f64,
    max_receiver_energy: f64,
    max_balance_error: f64,
    stereo_energy: [f64; 2],
}

fn run(struck: usize, resistance: f64) -> Probe {
    let mut board = Soundboard::new(&modes(), H, [resistance; 2]).unwrap();
    let mut strings = [strings_at(H), strings_at(H)];
    let initial = strings[struck].free_motion().advance(11.0);
    let mut loss = initial.string_loss_joules + initial.bridge_loss_joules;
    let mut probe = Probe {
        max_board_energy: 0.0,
        max_receiver_energy: 0.0,
        max_balance_error: 0.0,
        stereo_energy: [0.0; 2],
    };
    for _ in 0..24000 {
        let mut all_strings = 0.0;
        for (port, string) in strings.iter_mut().enumerate() {
            let x = board.couple(port, string).unwrap();
            assert!(x.loss_j >= 0.0);
            assert!((x.string_work_j + x.board_work_j + x.loss_j).abs() < 1e-16);
            loss += x.loss_j;
            let (stored, dissipated) = string.free_step();
            loss += dissipated;
            all_strings += stored;
            if port != struck {
                probe.max_receiver_energy = stored.max(probe.max_receiver_energy);
            }
        }
        loss += board.step();
        let board_j = board.mode_energies_j().sum::<f64>();
        probe.max_board_energy = board_j.max(probe.max_board_energy);
        let error = (board_j + all_strings + loss - initial.applied_joules).abs();
        probe.max_balance_error = error.max(probe.max_balance_error);
        for (sum, v) in probe
            .stereo_energy
            .iter_mut()
            .zip(board.stereo_velocity_mps())
        {
            *sum += H * v * v;
        }
    }
    board.reset();
    assert_eq!(board.mode_energies_j().sum::<f64>(), 0.0);
    assert_eq!(board.stereo_velocity_mps(), [0.0; 2]);
    probe
}

#[test]
fn reciprocal_board_transfers_work_to_an_unstruck_string_and_changes_stereo_by_port() {
    let left = run(0, 1.7);
    let right = run(1, 1.7);
    let bypass = run(0, 0.0);
    for p in [&left, &right] {
        assert!(p.max_receiver_energy > 1e-13 && p.max_board_energy > p.max_receiver_energy);
        assert!(p.max_balance_error < 1e-15);
    }
    assert!(left.stereo_energy[0] > 1.5 * left.stereo_energy[1]);
    assert!(right.stereo_energy[1] > 1.5 * right.stereo_energy[0]);
    assert_eq!(bypass.max_receiver_energy, 0.0);
    assert_eq!(bypass.max_board_energy, 0.0);
    assert_eq!(bypass.stereo_energy, [0.0; 2]);
    for (port, p) in [left, right].iter().enumerate() {
        println!("port={port} board_peak_j={:.6e} receiver_peak_j={:.6e} max_balance_error_j={:.6e} stereo_velocity_integrals={:?}",
            p.max_board_energy, p.max_receiver_energy, p.max_balance_error, p.stereo_energy);
    }
}

#[test]
fn board_validates_mode_data_supports_variable_order_and_rejects_unknown_ports() {
    let m = modes();
    for count in 1..=m.len() {
        let mut board = Soundboard::new(&m[..count], H, [0.5; 2]).unwrap();
        assert_eq!(board.mode_energies_j().len(), count);
        assert!(board.couple(2, &mut strings_at(H)).is_none());
    }
    assert!(matches!(
        Soundboard::<2>::new(&[], H, [0.0; 2]),
        Err(BoardError::EmptyBoard)
    ));
    assert!(matches!(
        Soundboard::new(&m, H, [f64::NAN; 2]),
        Err(BoardError::InvalidResistance)
    ));
    for invalid in [
        BoardMode {
            mass_kg: -1.0,
            ..m[0]
        },
        BoardMode {
            frequency_hz: 0.5 / H,
            ..m[0]
        },
        BoardMode {
            t60_seconds: f64::NAN,
            ..m[0]
        },
        BoardMode {
            bridge_shapes: [0.0, f64::INFINITY],
            ..m[0]
        },
    ] {
        assert!(matches!(
            Soundboard::new(&[invalid], H, [1.0; 2]),
            Err(BoardError::InvalidMode)
        ));
    }
}

#[test]
fn spring_and_damper_account_for_work_through_disconnect_and_reconnect() {
    for rate in [44_100.0, 48_000.0] {
        let step = 1.0 / rate;
        for resistance in [0.0, 0.75] {
            let mut board =
                Soundboard::with_elastic_ports(&modes(), step, [resistance; 2], [3_000.0, 1_000.0])
                    .unwrap();
            let mut driver = strings_at(step);
            driver.free_motion().advance(11.0);
            let mut returned_work = 0.0;
            let mut max_energy: f64 = 0.0;
            for frame in 0..8192 {
                let amount = match frame {
                    0..1024 => 1.0,
                    1024..2048 => (2048 - frame) as f64 / 1024.0,
                    2048..4096 => 0.0,
                    4096..5120 => (frame - 4096) as f64 / 1024.0,
                    _ => 1.0,
                };
                let old = board.port_energy_j();
                let impulse = board
                    .borrow_mut()
                    .couple_scaled(0, &mut driver, amount)
                    .unwrap();
                let energy = board.port_energy_j();
                max_energy = max_energy.max(energy);
                assert!(
                    (impulse.string_work_j + impulse.board_work_j + impulse.loss_j + energy - old)
                        .abs()
                        < 1e-16
                );
                assert!(impulse.loss_j >= 0.0);
                if resistance == 0.0 {
                    assert_eq!(impulse.loss_j, 0.0);
                }
                if amount == 0.0 {
                    assert_eq!(impulse.impulse_ns, 0.0);
                    assert_eq!(energy, old);
                }
                returned_work += impulse.string_work_j.max(0.0);
                driver.free_step();
                board.step();
            }
            assert!(max_energy > 0.0 && returned_work > 0.0);
            board.borrow_mut().reset();
            assert_eq!(board.port_energy_j(), 0.0);
        }
    }
    for bad in [-1.0, f64::NAN, f64::INFINITY] {
        assert!(matches!(
            Soundboard::with_elastic_ports(&modes(), H, [0.0; 2], [bad; 2]),
            Err(BoardError::InvalidStiffness)
        ));
    }
}
