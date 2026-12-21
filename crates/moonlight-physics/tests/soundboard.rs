use moonlight_physics::soundboard::{BoardError, BoardMode, BridgePort, BridgeSpring, Soundboard};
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

fn strings() -> UnisonPartial<2> {
    UnisonPartial::new(
        [0.22, 0.9].map(|weight| Polarization {
            frequency_hz: 261.625,
            t60_seconds: 3.0,
            mass_kg: 0.014,
            hammer_weight: weight,
            bridge_weight: weight,
        }),
        H,
        0.0,
    )
    .unwrap()
}

#[test]
fn midpoint_reads_the_free_motion_after_port_impulses_without_changing_work() {
    let mut board = Soundboard::new(&modes(), H, [8.0; 2]).unwrap();
    let mut old = Soundboard::new(&modes(), H, [8.0; 2]).unwrap();
    let mut drivers = [strings(), strings()];
    let mut difference: f64 = 0.;
    for frame in 0..1024 {
        for (driver, panel) in drivers.iter_mut().zip([&mut board, &mut old]) {
            driver
                .free_motion()
                .advance(if frame < 48 { 23. } else { 0. });
            panel.couple(frame % 2, driver).unwrap();
        }
        let before = board.stereo_velocity_mps();
        let (loss, mid) = board.borrow_mut().step_with_midpoint_pickup();
        assert_eq!(loss, old.step());
        assert!(board.mode_velocities_mps().eq(old.mode_velocities_mps()));
        assert!(board.mode_energies_j().eq(old.mode_energies_j()));
        for ((left, right), v) in before.into_iter().zip(old.stereo_velocity_mps()).zip(mid) {
            assert!((v - (left + right) * 0.5).abs() < 1e-14);
            difference = difference.max((v - right).abs());
        }
    }
    assert!(difference > 1e-7);
    board.reset();
    assert_eq!(board.step_with_midpoint_pickup(), (0., [0.; 2]));
}

struct Probe {
    max_board_energy: f64,
    max_receiver_energy: f64,
    max_balance_error: f64,
    stereo_energy: [f64; 2],
}

fn run(struck: usize, resistance: f64) -> Probe {
    let mut board = Soundboard::new(&modes(), H, [resistance; 2]).unwrap();
    let mut strings = [strings(), strings()];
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
fn resting_attachment_leaves_the_string_bank_asleep_until_it_exchanges_an_impulse() {
    struct Port {
        speed: f64,
        impulses: usize,
    }
    impl BridgePort for Port {
        fn velocity_mps(&self) -> f64 {
            self.speed
        }
        fn inverse_mass_per_kg(&self) -> f64 {
            1.0
        }
        fn apply_impulse(&mut self, impulse_ns: f64) {
            self.impulses += 1;
            self.speed += impulse_ns;
        }
    }
    let mut board = Soundboard::new(&modes(), H, [0.0; 2]).unwrap();
    let mut string = Port {
        speed: 0.0,
        impulses: 0,
    };
    let mut spring = BridgeSpring::new(50.0).unwrap();
    let at_rest = board
        .couple_joint(0, &mut string, 1.0, Some(&mut spring))
        .unwrap();
    assert_eq!(at_rest.impulse_ns, 0.0);
    assert_eq!(string.impulses, 0);
    string.speed = 1e-15;
    let moving = board
        .couple_joint(0, &mut string, 1.0, Some(&mut spring))
        .unwrap();
    assert_ne!(moving.impulse_ns, 0.0);
    assert_eq!(string.impulses, 1);
    assert!(spring.energy_j() > 0.0);
}

#[test]
fn elastic_bridge_accounts_for_stored_work_as_a_charged_port_disconnects_and_reconnects() {
    for resistance in [0.0, 1.7] {
        let mut board = Soundboard::new(&modes(), H, [resistance; 2]).unwrap();
        let mut string = strings();
        let mut spring = BridgeSpring::new(800.0).unwrap();
        let input = string.free_motion().advance(11.0);
        let mut loss = input.string_loss_joules + input.bridge_loss_joules;
        let mut peak_spring = 0.0_f64;
        for frame in 0..4096 {
            let amount = match frame {
                0..512 => 1.0,
                512..1024 => (1024 - frame) as f64 / 512.0,
                1024..2048 => 0.0,
                2048..2560 => (frame - 2048) as f64 / 512.0,
                _ => 1.0,
            };
            let before = spring.energy_j();
            let work = board
                .couple_joint(0, &mut string, amount, Some(&mut spring))
                .unwrap();
            let after = spring.energy_j();
            peak_spring = peak_spring.max(after);
            assert!(work.loss_j >= 0.0);
            assert!(
                (work.string_work_j + work.board_work_j + work.loss_j + (after - before)).abs()
                    < 1e-16
            );
            if amount == 0.0 {
                assert_eq!(work.impulse_ns, 0.0);
                assert_eq!(before, after);
            }
            let (energy, dissipation) = string.free_step();
            loss += work.loss_j + dissipation + board.step();
            let total = energy + after + board.mode_energies_j().sum::<f64>() + loss;
            assert!((total - input.applied_joules).abs() < 1e-15);
        }
        assert!(peak_spring > 0.0);
        spring.reset();
        assert_eq!(spring.energy_j(), 0.0);
    }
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
        assert!(board.couple(2, &mut strings()).is_none());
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
fn board_port_velocity_matches_a_pickup_with_the_same_mode_shapes() {
    let mut modes = modes();
    for mode in &mut modes {
        mode.pickups = mode.bridge_shapes;
    }
    let mut board = Soundboard::new(&modes, H, [0.5; 2]).unwrap();
    let mut string = strings();
    string.free_motion().advance(11.0);
    board.couple(0, &mut string).unwrap();
    board.step();
    let pickups = board.stereo_velocity_mps();
    assert_ne!(pickups, [0.0, 0.0]);
    assert_eq!(board.port_velocity_mps(0), Some(pickups[0]));
    assert_eq!(board.port_velocity_mps(1), Some(pickups[1]));
    assert_eq!(board.port_velocity_mps(2), None);
}

#[test]
fn each_full_board_port_uses_the_original_mode_order_and_reciprocal_weights() {
    let modes: Vec<_> = (0..212)
        .map(|i| BoardMode {
            mass_kg: 0.13 + 0.0004 * i as f64,
            frequency_hz: 54.0 + 31.0 * i as f64,
            t60_seconds: 0.82,
            bridge_shapes: std::array::from_fn(|p| {
                ((31 * i + 17 * p + i * p) % 193) as f64 / 96.0 - 1.0
            }),
            pickups: [0.31, -0.43],
        })
        .collect();
    let mut board = Soundboard::new(&modes, H, [1.3; 88]).unwrap();
    let mut velocity = vec![0.0; modes.len()];
    let mut strings = strings();
    strings.free_motion().advance(11.0);
    for port in 0..88 {
        let mut view = board.borrow_mut();
        let projection: f64 = modes
            .iter()
            .zip(&velocity)
            .map(|(m, v)| m.bridge_shapes[port] * v)
            .sum();
        assert_eq!(view.port_velocity_mps(port), Some(projection));
        let impulse = view.couple(port, &mut strings).unwrap().impulse_ns;
        assert_ne!(impulse, 0.0);
        for (m, v) in modes.iter().zip(&mut velocity) {
            *v += m.bridge_shapes[port] / m.mass_kg * impulse;
        }
        assert!(view.mode_velocities_mps().eq(velocity.iter().copied()));
        assert_eq!(view.mode_storage_bytes(), 212 * (9 + 2 * 88) * 8);
    }
    assert_eq!(board.port_velocity_mps(usize::MAX), None);
    board.step();
    board.borrow_mut().reset();
    assert!(board.mode_energies_j().all(|e| e == 0.0));
    assert_eq!(board.stereo_velocity_mps(), [0.0; 2]);
}
