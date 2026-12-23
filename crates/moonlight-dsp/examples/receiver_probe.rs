//! Short dry driver / silent receiver pair. Neither pickup is used to infer string energy.
use moonlight_dsp::{FullKeyboardEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_physical_keyboard;
use std::error::Error;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::Path;

const RATE: u32 = 48_000;
const BLOCK: usize = 96;

fn write_partials(
    sink: &mut impl Write,
    engine: &FullKeyboardEngine,
    note: u8,
    total: f64,
) -> Result<(), Box<dyn Error>> {
    let values = engine
        .key_partial_energies_j(note)
        .ok_or("missing partial energies")?;
    let mut sum = 0.;
    for energy in values {
        if !energy.is_finite() || energy < 0. {
            return Err("invalid partial energy".into());
        }
        sum += energy;
        write!(sink, ",{energy}")?;
    }
    if !total.is_finite() || (sum - total).abs() > 1e-12 * total.max(1e-16) {
        return Err("partial energies do not sum to the key energy".into());
    }
    Ok(())
}

fn main() -> Result<(), Box<dyn Error>> {
    let mut args = std::env::args().skip(1);
    let model = args.next().ok_or("expected pack")?;
    let driver: u8 = args.next().ok_or("expected driver")?.parse()?;
    let receiver: u8 = args.next().ok_or("expected receiver")?.parse()?;
    let connected = match args.next().as_deref() {
        Some("connected") => true,
        Some("disconnected") => false,
        _ => return Err("expected connected or disconnected".into()),
    };
    let folder = args.next().ok_or("expected new output directory")?;
    let partials = match args.next().as_deref() {
        None => false,
        Some("--partials") => true,
        _ => return Err("expected --partials after the output directory".into()),
    };
    if driver == receiver
        || ![driver, receiver].iter().all(|n| (21..=108).contains(n))
        || args.next().is_some()
    {
        return Err("expected two distinct piano keys".into());
    }
    let pack = parse_physical_keyboard(&std::fs::read_to_string(model)?, RATE)?;
    let dir = Path::new(&folder);
    std::fs::create_dir(dir)?;
    for (name, lift) in [("rest", false), ("held", true)] {
        let mut engine = FullKeyboardEngine::new(&pack, RATE, 17)?;
        let mut audio = BufWriter::new(File::create(dir.join(format!("{name}.f32le")))?);
        let mut trace = BufWriter::new(File::create(dir.join(format!("{name}.csv")))?);
        let mut orders = if partials {
            let mut file = BufWriter::new(File::create(dir.join(format!("{name}-partials.csv")))?);
            write!(file, "endFrame")?;
            for (role, note) in [("driver", driver), ("receiver", receiver)] {
                let orders = engine
                    .key_partial_energies_j(note)
                    .ok_or("missing partial energies")?
                    .len();
                for order in 1..=orders {
                    write!(file, ",{role}H{order}J")?;
                }
            }
            writeln!(file)?;
            Some(file)
        } else {
            None
        };
        writeln!(
            trace,
            "endFrame,driverInputJ,driverJ,boardJ,receiverJ,receiverWorkJ,damperLift,systemErrorJ"
        )?;
        let (mut l, mut r) = ([0.; BLOCK], [0.; BLOCK]);
        for start in (0..RATE as usize * 3 / 2).step_by(BLOCK) {
            let kind = match start {
                0 => Some(PianoEventKind::BoardCoupling {
                    amount: if connected { 1.0 } else { 0.0 },
                }),
                960 if lift => Some(PianoEventKind::SilentKeyDown { note: receiver }),
                4800 => Some(PianoEventKind::NoteOn {
                    note: driver,
                    velocity: 96. / 127.,
                }),
                21600 => Some(PianoEventKind::NoteOff {
                    note: driver,
                    release_velocity: 64. / 127.,
                }),
                _ => None,
            };
            let frame = start as u64;
            let event = kind.map(|kind| PianoEvent { frame, kind });
            engine.process_stereo_block(frame, event.as_slice(), &mut l, &mut r)?;
            for (left, right) in l.into_iter().zip(r) {
                audio.write_all(&left.to_le_bytes())?;
                audio.write_all(&right.to_le_bytes())?;
            }
            let (_, struck) = engine.key_diagnostics(driver).ok_or("missing driver")?;
            let (height, silent) = engine.key_diagnostics(receiver).ok_or("missing receiver")?;
            let panel = engine.board_diagnostics().ok_or("missing board")?;
            if silent.input_energy_joules != 0.0 || silent.contact_count != 0 {
                return Err("receiver received a strike".into());
            }
            if let Some(file) = &mut orders {
                write!(file, "{}", start + BLOCK)?;
                write_partials(file, &engine, driver, struck.string_energy_joules)?;
                write_partials(file, &engine, receiver, silent.string_energy_joules)?;
                writeln!(file)?;
            }
            writeln!(
                trace,
                "{},{},{},{},{},{},{},{}",
                start + BLOCK,
                struck.input_energy_joules,
                struck.string_energy_joules,
                panel.energy_j,
                silent.string_energy_joules,
                silent.bridge_work_joules,
                height,
                panel.system_balance_error_j,
            )?;
        }
        if let Some(file) = &mut orders {
            file.flush()?;
        }
        trace.flush()?;
        audio.flush()?;
    }
    Ok(())
}
