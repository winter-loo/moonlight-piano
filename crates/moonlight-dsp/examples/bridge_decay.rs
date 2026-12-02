//! Trace the board-side bridge velocity and stereo output during a held strike.
use moonlight_dsp::{FullKeyboardEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_physical_keyboard;
use std::error::Error;
use std::fs::File;
use std::io::{BufWriter, Write};

fn main() -> Result<(), Box<dyn Error>> {
    let mut args = std::env::args().skip(1);
    let pack_path = args.next().ok_or("expected pack path")?;
    let rate: u32 = args.next().ok_or("expected sample rate")?.parse()?;
    let note: u8 = args.next().ok_or("expected MIDI note")?.parse()?;
    let velocity: u8 = args.next().ok_or("expected MIDI velocity")?.parse()?;
    let output = args.next().ok_or("expected output path")?;
    if ![44100, 48000].contains(&rate)
        || !(21..=108).contains(&note)
        || !(1..=127).contains(&velocity)
        || args.next().is_some()
    {
        return Err("unsupported bridge trace arguments".into());
    }
    let pack = parse_physical_keyboard(&std::fs::read_to_string(pack_path)?, rate)?;
    let mut engine = FullKeyboardEngine::new(&pack, rate, 17)?;
    let strike = [PianoEvent {
        frame: 0,
        kind: PianoEventKind::NoteOn {
            note,
            velocity: f32::from(velocity) / 127.0,
        },
    }];
    let mut writer = BufWriter::new(File::create(output)?);
    for frame in 0..2 * u64::from(rate) {
        let mut left = [0.0];
        let mut right = [0.0];
        let events = if frame == 0 { &strike[..] } else { &[] };
        engine.process_stereo_block(frame, events, &mut left, &mut right)?;
        let port_velocity = engine
            .board_port_velocity_mps(note)
            .ok_or("missing board port")?;
        for sample in [port_velocity, f64::from(left[0]), f64::from(right[0])] {
            writer.write_all(&sample.to_le_bytes())?;
        }
    }
    writer.flush()?;
    Ok(())
}
