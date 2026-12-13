use moonlight_physics::longitudinal::{AxialPair, PairError, StringPair};

fn string() -> StringPair {
    StringPair {
        length_m: 1.95,
        linear_mass_kg_per_m: 0.059,
        axial_rigidity_n: 220_000.,
        lower_order: 3,
        transverse_hz: [[82.6; 2], [110.4; 2]],
        transverse_loss_per_s: 1.,
        axial_loss_per_s: 8.,
    }
}

#[test]
fn rejects_invalid_geometry_band_and_nonfinite_inputs() {
    let init = |s| AxialPair::new(s, 44_100, true, [[0.1, 0.0]; 2]).unwrap_err();
    for transverse_hz in [[[82., 85.], [110., 84.]], [[11_000.; 2], [12_000.; 2]]] {
        assert_eq!(
            init(StringPair {
                transverse_hz,
                ..string()
            }),
            PairError::Frequency
        );
    }
    for bad in [0., -1., f64::NAN, f64::INFINITY] {
        assert_eq!(
            init(StringPair {
                length_m: bad,
                ..string()
            }),
            PairError::Geometry
        );
        assert_eq!(
            init(StringPair {
                linear_mass_kg_per_m: bad,
                ..string()
            }),
            PairError::Geometry
        );
        assert_eq!(
            init(StringPair {
                axial_rigidity_n: bad,
                ..string()
            }),
            PairError::Geometry
        );
        assert_eq!(
            init(StringPair {
                transverse_hz: [[82., bad]; 2],
                ..string()
            }),
            PairError::Frequency
        );
    }
    assert_eq!(
        init(StringPair {
            axial_loss_per_s: -1.,
            ..string()
        }),
        PairError::Decay
    );
    assert_eq!(
        init(StringPair {
            transverse_loss_per_s: f64::NAN,
            ..string()
        }),
        PairError::Decay
    );
    assert_eq!(
        init(StringPair {
            lower_order: 0,
            ..string()
        }),
        PairError::Geometry
    );
    assert_eq!(
        init(StringPair {
            length_m: 0.05,
            axial_rigidity_n: 1e7,
            ..string()
        }),
        PairError::Frequency
    );
    assert_eq!(
        AxialPair::new(string(), 0, false, [[0.; 2]; 2]).unwrap_err(),
        PairError::SampleRate
    );
    assert_eq!(
        AxialPair::new(string(), 48000, true, [[0., f64::NAN]; 2]).unwrap_err(),
        PairError::InitialVelocity
    );
}

#[test]
fn transverse_and_strain_ledgers_close_with_bidirectional_exchange() {
    for rate in [8000, 44_100, 48_000, 96_000, 192_000] {
        for loss in [0., 1.] {
            let s = StringPair {
                transverse_hz: [[82.6, 82.8], [110.4, 110.7]],
                transverse_loss_per_s: loss,
                axial_loss_per_s: loss * 8.,
                ..string()
            };
            let mut pair = AxialPair::new(s, rate, true, [[0.1, 0.2], [-0.4, 0.1]]).unwrap();
            let initial = pair.energy_j();
            let mut loss_sum = 0.;
            let mut net = 0.;
            let (mut sent, mut received) = (false, false);
            for _ in 0..rate / 10 {
                let ledger = pair.step();
                assert!(ledger.axial_loss_j >= 0. && ledger.transverse_loss_j >= 0.);
                loss_sum += ledger.axial_loss_j + ledger.transverse_loss_j;
                net += ledger.transfer_to_strain_j - ledger.axial_loss_j;
                sent |= ledger.transfer_to_strain_j > 0.;
                received |= ledger.transfer_to_strain_j < 0.;
                assert!((pair.energy_j() + loss_sum - initial).abs() < 1e-8 * initial);
                assert!((pair.axial_and_strain_energy_j() - net).abs() < 1e-10 * initial);
            }
            assert!(sent && received);
            assert_eq!(loss_sum == 0., loss == 0.);
        }
    }
}

#[test]
fn no_axial_drive_from_silence_one_order_or_orthogonal_polarizations() {
    for (on, velocities) in [
        (true, [[0.; 2]; 2]),
        (false, [[0.2, 0.1]; 2]),
        (true, [[0.2, 0.1], [0., 0.]]),
        (true, [[0.2, 0.], [0., 0.2]]),
        (true, [[0.2, 0.2], [-0.2, 0.2]]),
    ] {
        let mut pair = AxialPair::new(string(), 44_100, on, velocities).unwrap();
        let mut peak = 0.0_f64;
        for _ in 0..4410 {
            pair.step();
            peak = peak.max(pair.axial_velocity_mps().abs());
        }
        assert!(peak < 1e-14, "axial velocity {peak} for {velocities:?}");
    }
}

#[test]
fn rotating_isotropic_polarizations_preserves_the_axial_signal() {
    let mut original = AxialPair::new(string(), 48_000, true, [[0.2, 0.]; 2]).unwrap();
    let mut rotated = AxialPair::new(string(), 48_000, true, [[0.12, 0.16]; 2]).unwrap();
    let mut error = 0.0_f64;
    let mut peak = 0.0_f64;
    for _ in 0..4800 {
        original.step();
        rotated.step();
        peak = peak.max(original.axial_velocity_mps().abs());
        error = error.max((rotated.axial_velocity_mps() - original.axial_velocity_mps()).abs());
    }
    assert!(peak > 0.);
    assert!(
        error < 1e-8 * peak,
        "relative rotation error {}",
        error / peak
    );
}
