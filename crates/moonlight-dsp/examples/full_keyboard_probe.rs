use moonlight_dsp::{FullKeyboardEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_physical_keyboard;
use std::error::Error;
use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::path::PathBuf;

const MODEL: &str = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");

fn main() -> Result<(), Box<dyn Error>> {
    let mut args = std::env::args().skip(1).peekable();
    let strike_trace = args.next_if(|arg| arg == "--strike-trace").is_some();
    let radiation_trace = args.next_if(|arg| arg == "--radiation-trace").is_some();
    let board_field = args.next_if(|arg| arg == "--board-field").is_some();
    let bridge_line = board_field || args.next_if(|arg| arg == "--bridge-line").is_some();
    if (strike_trace && radiation_trace) || ((strike_trace || radiation_trace) && bridge_line) {
        return Err("select one trace at a time".into());
    }
    let shift: f32 = if args.next_if(|arg| arg == "--grand-shift").is_some() {
        args.next()
            .ok_or("expected grand shift position")?
            .parse()?
    } else {
        0.0
    };
    let alternate_model = if args.peek().is_some_and(|arg| arg == "--model") {
        args.next();
        Some(fs::read_to_string(
            args.next().ok_or("expected model path")?,
        )?)
    } else {
        None
    };
    let rate: u32 = args.next().ok_or("expected sample rate")?.parse()?;
    let note: u8 = args.next().ok_or("expected MIDI note")?.parse()?;
    let velocity: u8 = args.next().ok_or("expected MIDI velocity")?.parse()?;
    let dir = PathBuf::from(args.next().ok_or("expected output directory")?);
    let band_rate: u32 = args.next().map(|s| s.parse()).transpose()?.unwrap_or(rate);
    if !(band_rate == rate || ([44100, 48000].contains(&band_rate) && rate == 4 * band_rate))
        || ![44100, 48000, 176400, 192000].contains(&rate)
        || !(21..=108).contains(&note)
        || !(1..=127).contains(&velocity)
        || args.next().is_some()
    {
        return Err("unsupported probe arguments".into());
    }
    fs::create_dir_all(&dir)?;
    let pack = parse_physical_keyboard(alternate_model.as_deref().unwrap_or(MODEL), band_rate)?;
    let key = &pack.keys()[usize::from(note - 21)];
    let target = key.target_pitch_hz();
    let partials = key.model.mode_count;
    let contact_only = key.contact_only_modes.len();
    let mut engine = FullKeyboardEngine::new(&pack, rate, 17)?;
    let coordinates = engine.state_counts().configured_modes;
    if rate != band_rate
        && FullKeyboardEngine::new(&pack, band_rate, 17)?
            .state_counts()
            .configured_modes
            != coordinates
    {
        return Err("matched reference retained a different number of coordinates".into());
    }
    let len = if radiation_trace {
        rate as usize / 8
    } else if rate > 48000 {
        rate as usize / 5
    } else {
        rate as usize
    };
    let events = [
        PianoEvent {
            frame: 0,
            kind: PianoEventKind::UnaCorda { position: shift },
        },
        PianoEvent {
            frame: 0,
            kind: PianoEventKind::NoteOn {
                note,
                velocity: f32::from(velocity) / 127.0,
            },
        },
        PianoEvent {
            frame: 3 * u64::from(rate) / 4,
            kind: PianoEventKind::NoteOff {
                note,
                release_velocity: 0.6,
            },
        },
    ];
    if strike_trace {
        let mut trace = BufWriter::new(File::create(dir.join("strike.csv"))?);
        writeln!(trace, "endFrame,forceN,stringEnergyJ,left,right")?;
        for frame in 0..u64::from(rate) / 50 {
            let mut left = [0.0];
            let mut right = [0.0];
            let strike = if frame == 0 { &events[..2] } else { &[] };
            engine.process_stereo_block(frame, strike, &mut left, &mut right)?;
            let d = engine.key_diagnostics(note).unwrap().1;
            writeln!(
                trace,
                "{},{},{},{},{}",
                frame + 1,
                d.force_newtons,
                d.string_energy_joules,
                left[0],
                right[0]
            )?;
        }
        trace.flush()?;
        return Ok(());
    }
    let mut output = BufWriter::new(File::create(dir.join("stereo.f32le"))?);
    let mut bridge = if bridge_line {
        Some(BufWriter::new(File::create(
            dir.join("bridge-velocity.f32le"),
        )?))
    } else {
        None
    };
    let mut left = [0.0; 256];
    let mut right = [0.0; 256];
    let mut mode_trace = if board_field || radiation_trace {
        Some(BufWriter::new(File::create(dir.join("board-modes.f64le"))?))
    } else {
        None
    };
    let mut max_error = 0.0_f64;
    let mut peak_string_j = 0.0_f64;
    let block_size = if bridge_line || radiation_trace {
        1
    } else {
        left.len()
    };
    for start in (0..len).step_by(block_size) {
        let n = block_size.min(len - start);
        let batch = &events[events.partition_point(|e| e.frame < start as u64)
            ..events.partition_point(|e| e.frame < (start + n) as u64)];
        engine.process_stereo_block(start as u64, batch, &mut left[..n], &mut right[..n])?;
        if let Some(trace) = &mut mode_trace {
            for velocity in engine
                .board_mode_velocities()
                .ok_or("missing board modes")?
            {
                trace.write_all(&velocity.to_le_bytes())?;
            }
        }
        if let Some(trace) = &mut bridge {
            for port_note in 21..=108 {
                let velocity = engine
                    .board_port_velocity_mps(port_note)
                    .ok_or("missing bridge port")?;
                trace.write_all(&(velocity as f32).to_le_bytes())?;
            }
        }
        for (l, r) in left[..n].iter().zip(&right[..n]) {
            output.write_all(&l.to_le_bytes())?;
            output.write_all(&r.to_le_bytes())?;
        }
        if (start + n) % left.len() == 0 || start + n == len {
            max_error = max_error.max(
                engine
                    .board_diagnostics()
                    .unwrap()
                    .system_balance_error_j
                    .abs(),
            );
            peak_string_j =
                peak_string_j.max(engine.key_diagnostics(note).unwrap().1.string_energy_joules);
        }
    }
    output.flush()?;
    if let Some(mut trace) = bridge {
        trace.flush()?;
    }
    if let Some(mut trace) = mode_trace {
        trace.flush()?;
    }
    let d = engine.key_diagnostics(note).unwrap().1;
    let report = format!("{{\"targetHz\":{target},\"nominalPartials\":{partials},\"contactOnlyPartials\":{contact_only},\"modelBandRateHz\":{band_rate},\"instrumentCoordinates\":{coordinates},\"inputJ\":{},\"peakStringJ\":{peak_string_j},\"finalStringJ\":{},\"maxSystemBalanceErrorJ\":{max_error},\"contacts\":{},\"hammerContactSeconds\":{},\"hammerPeakForceN\":{},\"hammerPeakCompressionM\":{}}}\n",
                          d.input_energy_joules, d.string_energy_joules, d.contact_count, d.contact_seconds,
                          d.peak_force_newtons, d.peak_compression_meters);
    fs::write(dir.join("mechanics.json"), report)?;
    Ok(())
}
