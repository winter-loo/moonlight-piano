//! Emit little-endian f64 axial velocities at frame ends, with a JSON energy ledger on stderr.
use moonlight_physics::longitudinal::{AxialPair, StringPair};
use std::io::{self, Write};

fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [rate, length, mu, ea, f3, f4, speed, route] = args.as_slice() else {
        return Err("expected RATE LENGTH MU EA F3 F4 SPEED aligned|disabled|orthogonal".into());
    };
    let number = |s: &str| s.parse::<f64>().map_err(|e| e.to_string());
    let rate: u32 = rate.parse().map_err(|_| "invalid rate")?;
    let speed = number(speed)?;
    if !speed.is_finite() || speed <= 0.0 {
        return Err("expected a finite positive speed".into());
    }
    let (coupled, upper) = match route.as_str() {
        "aligned" => (true, [speed, 0.0]),
        "disabled" => (false, [speed, 0.0]),
        "orthogonal" => (true, [0.0, speed]),
        _ => return Err("unknown coupling control".into()),
    };
    let string = StringPair {
        length_m: number(length)?,
        linear_mass_kg_per_m: number(mu)?,
        axial_rigidity_n: number(ea)?,
        lower_order: 3,
        transverse_hz: [[number(f3)?; 2], [number(f4)?; 2]],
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
        let step = pair.step();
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
        peak = peak.max(velocity.abs());
        worst = worst.max(error);
        output
            .write_all(&velocity.to_le_bytes())
            .map_err(|e| e.to_string())?;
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
