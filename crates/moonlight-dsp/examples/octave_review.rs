use std::error::Error;
use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::path::PathBuf;

use moonlight_dsp::{OctaveEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_rigid_octave;

const MODEL: &str = include_str!("../../../fixtures/physical-octave/middle-octave.mlpiano");

fn strike(
    engine: &mut OctaveEngine,
    note: u8,
    velocity: u8,
    frames: usize,
    output: &mut impl Write,
) -> Result<(), Box<dyn Error>> {
    let events = [
        PianoEvent {
            frame: 0,
            kind: PianoEventKind::Reset,
        },
        PianoEvent {
            frame: 0,
            kind: PianoEventKind::NoteOn {
                note,
                velocity: f32::from(velocity) / 127.0,
            },
        },
    ];
    let mut block = [0.0; 128];
    let mut written = 0;
    while written < frames {
        let length = block.len().min(frames - written);
        engine.process_block(
            written as u64,
            if written == 0 { &events } else { &[] },
            &mut block[..length],
        )?;
        for sample in &block[..length] {
            output.write_all(&sample.to_le_bytes())?;
        }
        written += length;
    }
    Ok(())
}

fn main() -> Result<(), Box<dyn Error>> {
    let mut args = std::env::args_os().skip(1);
    let root = PathBuf::from(args.next().ok_or("expected output directory")?);
    if args.next().is_some() {
        return Err("expected only output directory".into());
    }
    for rate in [44100, 48000, 176400, 192000] {
        let dir = root.join(rate.to_string());
        fs::create_dir_all(&dir)?;
        let pack = parse_rigid_octave(MODEL, rate)?;
        let mut engine = OctaveEngine::new(&pack, rate, 17)?;
        for key in pack.keys() {
            let note = key.model.note;
            let mut held = BufWriter::new(File::create(dir.join(format!("held-{note}.f32le")))?);
            let frames = if rate <= 48000 {
                2 * rate as usize
            } else {
                rate as usize / 2
            };
            strike(&mut engine, note, 127, frames, &mut held)?;
            held.flush()?;
            if rate <= 48000 {
                let mut ladder =
                    BufWriter::new(File::create(dir.join(format!("velocity-{note}.f32le")))?);
                for velocity in 1..=127 {
                    strike(&mut engine, note, velocity, rate as usize / 2, &mut ladder)?;
                }
                ladder.flush()?;
            }
        }
    }
    Ok(())
}
