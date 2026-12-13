//! Emit little-endian f64 axial velocities at frame ends, with a JSON energy ledger on stderr.
use moonlight_physics::longitudinal::{AxialPair, StringPair};
use std::io::{self, Write};

fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [rate, length, mu, ea, low, high, speed, route, tail @ ..] = args.as_slice() else {
        return Err(
            "expected RATE LENGTH MU EA LOW HIGH SPEED aligned|disabled|orthogonal|substeps [LOWER_ORDER]".into(),
        );
    };
    let lower_order = match tail {
        [] => 3,
        [order] => order.parse().map_err(|_| "invalid lower order")?,
        _ => return Err("unexpected extra fields".into()),
    };
    let number = |s: &str| s.parse::<f64>().map_err(|e| e.to_string());
    let rate: u32 = rate.parse().map_err(|_| "invalid rate")?;
    let speed = number(speed)?;
    if !speed.is_finite() || speed <= 0.0 {
        return Err("expected a finite positive speed".into());
    }
    let (coupled, upper) = match route.as_str() {
        "aligned" | "substeps" => (true, [speed, 0.0]),
        "disabled" => (false, [speed, 0.0]),
        "orthogonal" => (true, [0.0, speed]),
        _ => return Err("unknown coupling control".into()),
    };
    let string = StringPair {
        length_m: number(length)?,
        linear_mass_kg_per_m: number(mu)?,
        axial_rigidity_n: number(ea)?,
        lower_order,
        transverse_hz: [[number(low)?; 2], [number(high)?; 2]],
        transverse_loss_per_s: 1.0,
        axial_loss_per_s: 8.0,
    };
    let mut pair = AxialPair::new(string, rate, coupled, [[speed, 0.0], upper])
        .map_err(|e| format!("{e:?}"))?;
    let initial = pair.energy_j();
    if initial <= 0.0 {
        return Err("need positive initial energy".into());
    }
    let (mut axial_loss, mut transverse_loss, mut transfer) = (0.0, 0.0, 0.0);
    let (mut axial_error, mut transverse_error) = (0.0_f64, 0.0_f64);
    let mut peak = 0.0_f64;
    let mut worst = 0.0_f64;
    let mut output = io::BufWriter::new(io::stdout().lock());
    for _ in 0..rate {
        let (step, taps) = pair.step_with_taps();
        let velocity = pair.axial_velocity_mps();
        axial_loss += step.axial_loss_j;
        transverse_loss += step.transverse_loss_j;
        transfer += step.transfer_to_strain_j;
        let total = pair.energy_j();
        let axial = pair.axial_and_strain_energy_j();
        let error = (total + transverse_loss + axial_loss - initial).abs() / initial;
        let a = (axial + axial_loss - transfer).abs() / initial;
        let t = (total - axial + transverse_loss + transfer - initial).abs() / initial;
        if ![velocity, error, a, t].iter().all(|x| x.is_finite()) {
            return Err("nonfinite observation".into());
        }
        axial_error = axial_error.max(a);
        transverse_error = transverse_error.max(t);
        worst = worst.max(error);
        let samples = if route == "substeps" {
            &taps[..]
        } else {
            std::slice::from_ref(&velocity)
        };
        for sample in samples {
            if !sample.is_finite() {
                return Err("nonfinite substep".into());
            }
            peak = peak.max(sample.abs());
            output
                .write_all(&sample.to_le_bytes())
                .map_err(|e| e.to_string())?;
        }
    }
    output.flush().map_err(|e| e.to_string())?;
    eprintln!(
        r#"{{"initialJ":{initial},"finalJ":{},"dissipatedJ":{},"maxRelativeBalanceError":{worst},"peakAxialMps":{peak},"axialHz":{},"axialLossJ":{axial_loss},"transverseLossJ":{transverse_loss},"transferJ":{transfer},"maxAxialError":{axial_error},"maxTransverseError":{transverse_error}}}"#,
        pair.energy_j(),
        axial_loss + transverse_loss,
        pair.axial_frequency_hz()
    );
    Ok(())
}
