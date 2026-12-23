//! Host-side measurements; clocks, allocation and serialization stay outside DSP.
mod cycle_trace;

use std::env;
use std::fs;
use std::hint::black_box;
use std::io::{BufWriter, Write};
use std::path::PathBuf;
use std::process::Command;
use std::time::Instant;

use moonlight_dsp::{
    BlockReport, FullKeyboardEngine, OctaveEngine, PianoEngine, PianoEvent, PianoEventKind,
    ProcessError, StateCounts,
};
use moonlight_model::{parse_model_pack, parse_physical_keyboard, parse_rigid_octave};

const MODEL: &str = include_str!("../../../fixtures/physical-c4/minimal-c4.mlpiano");
const FULL: &str = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
const BOARD: &str = include_str!("../../../fixtures/physical-octave/board-octave.mlpiano");
const UNISON: &str = include_str!("../../../fixtures/physical-octave/unison-octave.mlpiano");
const OCTAVE: &str = include_str!("../../../fixtures/physical-octave/middle-octave.mlpiano");

enum BenchEngine {
    C4(Box<PianoEngine>),
    Octave(Box<OctaveEngine>),
    Full(Box<FullKeyboardEngine>),
}
impl BenchEngine {
    fn process_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        output: &mut [f32],
        right: &mut [f32],
    ) -> Result<BlockReport, ProcessError> {
        match self {
            Self::C4(engine) => engine.process_block(start, events, output),
            Self::Full(engine) => engine.process_stereo_block(start, events, output, right),
            Self::Octave(engine) if !right.is_empty() => {
                engine.process_stereo_block(start, events, output, right)
            }
            Self::Octave(engine) => engine.process_block(start, events, output),
        }
    }
    fn state_counts(&self) -> StateCounts {
        match self {
            Self::C4(engine) => engine.state_counts(),
            Self::Octave(engine) => engine.state_counts(),
            Self::Full(engine) => engine.state_counts(),
        }
    }
}
const WARMUP: usize = 256;

fn quote(value: &str) -> String {
    let mut output = String::from("\"");
    for ch in value.chars() {
        match ch {
            '"' => output.push_str("\\\""),
            '\\' => output.push_str("\\\\"),
            ch if ch.is_control() => output.push_str(&format!("\\u{:04x}", ch as u32)),
            ch => output.push(ch),
        }
    }
    output.push('"');
    output
}

fn percentile(sorted: &[f64], quantile: f64) -> f64 {
    let rank = (quantile * sorted.len() as f64).ceil() as usize;
    sorted[rank.clamp(1, sorted.len()) - 1]
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut mode = String::from("smoke");
    let mut blocks = 2048_usize;
    let mut scene = String::from("c4-restrike-tail-v1");
    let mut device = String::from("unidentified-host");
    let mut output_path = None;
    let mut trace_path = None;
    let mut cycle_path = None;
    let mut seen = std::collections::HashSet::new();
    let mut args = env::args().skip(1);
    while let Some(key) = args.next() {
        if !seen.insert(key.clone()) {
            return Err(format!("duplicate option {key}").into());
        }
        let value = args.next().ok_or("each option requires a value")?;
        match key.as_str() {
            "--mode" => mode = value,
            "--scene"
                if matches!(
                    value.as_str(),
                    "c4-damper-gestures-v1"
                        | "c4-restrike-tail-v1"
                        | "rigid-octave-chords-v1"
                        | "unison-octave-chords-v1"
                        | "board-octave-chords-v1"
                        | "octave-resonance-pedals-v1"
                        | "full-keyboard-pedals-v1"
                ) =>
            {
                scene = value
            }
            "--blocks" => blocks = value.parse()?,
            "--device-id" => device = value,
            "--trace" => trace_path = Some(PathBuf::from(value)),
            "--windows-cycle-trace" => cycle_path = Some(PathBuf::from(value)),
            "--output" => output_path = Some(PathBuf::from(value)),
            _ => return Err(format!("unknown option {key}").into()),
        }
    }
    if !matches!(mode.as_str(), "smoke" | "dedicated") || !(16..=1_000_000).contains(&blocks) {
        return Err("mode must be smoke/dedicated; blocks must be 16..1000000".into());
    }
    if mode == "dedicated" && (blocks < 100_000 || device == "unidentified-host") {
        return Err("dedicated runs require >=100000 blocks and a --device-id".into());
    }
    if cycle_path.is_some() && (cycle_path == trace_path || cycle_path == output_path) {
        return Err("trace and report need distinct paths".into());
    }
    let mut cycles = cycle_path
        .as_deref()
        .map(|p| cycle_trace::CycleTrace::new(p, blocks))
        .transpose()?;
    let cpu = fs::read_to_string("/proc/cpuinfo")
        .ok()
        .and_then(|text| {
            text.lines()
                .find(|line| line.starts_with("model name"))
                .map(str::to_owned)
        })
        .unwrap_or_else(|| env::var("PROCESSOR_IDENTIFIER").unwrap_or_else(|_| device.clone()));
    let compiler = Command::new("rustc").arg("-Vv").output()?;
    if !compiler.status.success() {
        return Err("rustc metadata unavailable".into());
    }
    let compiler = String::from_utf8(compiler.stdout)?;
    let binary_bytes = fs::metadata(env::current_exe()?)?.len();
    let resonance = scene == "octave-resonance-pedals-v1";
    let full = scene == "full-keyboard-pedals-v1";
    let stereo = full || resonance || scene == "board-octave-chords-v1";
    let octave = resonance
        || matches!(
            scene.as_str(),
            "rigid-octave-chords-v1" | "unison-octave-chords-v1" | "board-octave-chords-v1"
        );
    let model = match scene.as_str() {
        "full-keyboard-pedals-v1" => FULL,
        "board-octave-chords-v1" | "octave-resonance-pedals-v1" => BOARD,
        "unison-octave-chords-v1" => UNISON,
        "rigid-octave-chords-v1" => OCTAVE,
        _ => MODEL,
    };
    if trace_path.is_some() && trace_path == output_path {
        return Err("trace and report need distinct paths".into());
    }
    let mut trace = trace_path
        .map(fs::File::create)
        .transpose()?
        .map(BufWriter::new);
    if let Some(file) = &mut trace {
        writeln!(file, "sampleRateHz,blockFrames,block,deadlineRatio")?;
    }
    let mut cases = Vec::new();
    for sample_rate in [44_100_u32, 48_000] {
        for block_size in [64_usize, 128, 256, 512] {
            let mut engine = if full {
                BenchEngine::Full(Box::new(FullKeyboardEngine::new(
                    &parse_physical_keyboard(model, sample_rate)?,
                    sample_rate,
                    17,
                )?))
            } else if octave {
                BenchEngine::Octave(Box::new(OctaveEngine::new(
                    &parse_rigid_octave(model, sample_rate)?,
                    sample_rate,
                    17,
                )?))
            } else {
                BenchEngine::C4(Box::new(PianoEngine::new(
                    &parse_model_pack(model, sample_rate)?,
                    sample_rate,
                    17,
                )?))
            };
            let mut samples = vec![0.0_f32; block_size];
            let mut right = vec![0.0_f32; if stereo { block_size } else { 0 }];
            let mut ratios = vec![0.0_f64; blocks];
            let mut max_modes = 0;
            let mut checksum = 0_u64;
            for block in 0..WARMUP + blocks {
                let start = (block * block_size) as u64;
                let reset = PianoEvent {
                    frame: start,
                    kind: PianoEventKind::Reset,
                };
                let note = PianoEvent {
                    frame: start,
                    kind: PianoEventKind::NoteOn {
                        note: 60,
                        velocity: 0.4,
                    },
                };
                let release = PianoEvent {
                    frame: start,
                    kind: PianoEventKind::NoteOff {
                        note: 60,
                        release_velocity: 0.7,
                    },
                };
                let pedal = |position| PianoEvent {
                    frame: start,
                    kind: PianoEventKind::Sustain { position },
                };
                let chord: [PianoEvent; 13];
                let burst: [PianoEvent; 89];
                let events: &[PianoEvent] = if full {
                    match block % 64 {
                        0 | 30 => {
                            burst = std::array::from_fn(|i| {
                                if i == 0 {
                                    pedal(1.0)
                                } else {
                                    PianoEvent {
                                        frame: start + ((i - 1) / 11) as u64,
                                        kind: PianoEventKind::NoteOn {
                                            note: 20 + i as u8,
                                            velocity: 0.65,
                                        },
                                    }
                                }
                            });
                            &burst
                        }
                        16 | 44 => {
                            burst = std::array::from_fn(|i| {
                                if i == 0 {
                                    pedal(0.5)
                                } else {
                                    PianoEvent {
                                        frame: start,
                                        kind: PianoEventKind::NoteOff {
                                            note: 20 + i as u8,
                                            release_velocity: 0.6,
                                        },
                                    }
                                }
                            });
                            &burst
                        }
                        24 | 48 => &[pedal(0.0)],
                        _ => &[],
                    }
                } else if octave {
                    match block % 64 {
                        0 | 30 => {
                            chord = std::array::from_fn(|i| PianoEvent {
                                frame: start,
                                kind: if resonance && i == 12 {
                                    PianoEventKind::SilentKeyDown { note: 72 }
                                } else {
                                    PianoEventKind::NoteOn {
                                        note: 60 + i as u8,
                                        velocity: 0.7,
                                    }
                                },
                            });
                            &chord
                        }
                        16 | 44 => {
                            chord = std::array::from_fn(|i| PianoEvent {
                                frame: start,
                                kind: PianoEventKind::NoteOff {
                                    note: 60 + i as u8,
                                    release_velocity: 0.7,
                                },
                            });
                            &chord
                        }
                        12 | 36 | 42 if resonance => &[pedal(1.0)],
                        32 | 39 | 46 if resonance => &[pedal(0.1)],
                        17 => &[pedal(0.5)],
                        24 => &[pedal(1.0)],
                        48 => &[pedal(0.0)],
                        _ => &[],
                    }
                } else if scene == "c4-damper-gestures-v1" {
                    match block % 32 {
                        0 => std::slice::from_ref(&note),
                        5 => std::slice::from_ref(&release),
                        7 => &[pedal(0.55)],
                        10 => &[pedal(1.0)],
                        15 => std::slice::from_ref(&note),
                        21 => &[release, pedal(0.0)],
                        _ => &[],
                    }
                } else if block % 32 == 0 {
                    &[reset, note]
                } else {
                    &[]
                };
                let before_cycles = if cycles.is_some() {
                    cycle_trace::thread_cycles()?
                } else {
                    0
                };
                let clock = Instant::now();
                let result = engine.process_block(
                    start,
                    black_box(events),
                    black_box(&mut samples),
                    black_box(&mut right),
                );
                let elapsed = clock.elapsed().as_secs_f64();
                if let Some(trace) = &mut cycles {
                    let after_cycles = cycle_trace::thread_cycles()?;
                    if block >= WARMUP {
                        trace.record(block - WARMUP, before_cycles, after_cycles)?;
                    }
                }
                result?;
                // Ensure output remains observable without timing serialization.
                checksum = checksum.wrapping_add(black_box(samples[0]).to_bits() as u64);
                if let Some(r) = right.first() {
                    checksum = checksum.wrapping_add(black_box(*r).to_bits() as u64);
                }
                if block >= WARMUP {
                    ratios[block - WARMUP] = elapsed * sample_rate as f64 / block_size as f64;
                    max_modes = max_modes.max(engine.state_counts().active_modes);
                }
            }
            if ratios
                .iter()
                .any(|ratio| !ratio.is_finite() || *ratio < 0.0)
            {
                return Err("invalid clock observation".into());
            }
            if let Some(file) = &mut trace {
                for (index, ratio) in ratios.iter().enumerate() {
                    writeln!(
                        file,
                        "{sample_rate},{block_size},{},{ratio:.9}",
                        WARMUP + index
                    )?;
                }
            }
            if let Some(trace) = &mut cycles {
                trace.write_case(sample_rate, block_size, &ratios)?;
            }
            ratios.sort_by(f64::total_cmp);
            let state = engine.state_counts();
            cases.push(format!(
                concat!(
                    "{{\"sampleRateHz\":{},\"blockFrames\":{},\"observations\":{},",
                    "\"p50\":{:.9},\"p99\":{:.9},\"p9999\":{:.9},\"max\":{:.9},",
                    "\"deadlineMisses\":{},\"activeModesPeak\":{},\"configuredModes\":{},",
                    "\"activeStrings\":{},\"stateBytes\":{},\"outputBytes\":{},",
                    "\"measurementBufferBytes\":{},\"checksum\":{}}}"
                ),
                sample_rate,
                block_size,
                blocks,
                percentile(&ratios, 0.5),
                percentile(&ratios, 0.99),
                percentile(&ratios, 0.9999),
                ratios[ratios.len() - 1],
                ratios.iter().filter(|ratio| **ratio >= 1.0).count(),
                max_modes,
                state.configured_modes,
                state.active_strings,
                state.state_bytes,
                (samples.len() + right.len()) * std::mem::size_of::<f32>(),
                ratios.len() * std::mem::size_of::<f64>(),
                checksum,
            ));
        }
    }
    if let Some(file) = &mut trace {
        file.flush()?;
    }
    let report = format!(
        concat!(
            "{{\n\"schemaVersion\":1,\"mode\":{},\"deviceId\":{},",
            "\"cpu\":{},\"architecture\":{},\"os\":{},\"compiler\":{},",
            "\"kernel\":\"scalar-f64\",\"scene\":{},",
            "\"sourceRevision\":{},\"warmupBlocks\":{},\"binaryBytes\":{},",
            "\"modelBytes\":{},\"modelFingerprint\":{},\"tailResolutionSufficient\":{},",
            "\"timingIncludesClockOverhead\":true,\"thermalCertification\":false,",
            "\"threadCycleTrace\":{},\"cycleTraceBufferBytes\":{},",
            "\"cases\":[{}]\n}}\n"
        ),
        quote(&mode),
        quote(&device),
        quote(&cpu),
        quote(env::consts::ARCH),
        quote(env::consts::OS),
        quote(compiler.trim()),
        quote(&scene),
        quote(&env::var("MOONLIGHT_SOURCE_REVISION").unwrap_or_else(|_| "unknown".into())),
        WARMUP,
        binary_bytes,
        model.len(),
        quote(&format!("{:016x}", fingerprint(model.as_bytes()))),
        blocks >= 100_000,
        cycles.is_some(),
        if cycles.is_some() {
            blocks * std::mem::size_of::<u64>()
        } else {
            0
        },
        cases.join(",\n"),
    );
    if let Some(path) = output_path {
        if let Some(parent) = path
            .parent()
            .filter(|parent| !parent.as_os_str().is_empty())
        {
            fs::create_dir_all(parent)?;
        }
        fs::write(path, &report)?;
    }
    print!("{report}");
    Ok(())
}

fn fingerprint(bytes: &[u8]) -> u64 {
    bytes.iter().fold(0xcbf29ce484222325_u64, |hash, byte| {
        (hash ^ *byte as u64).wrapping_mul(0x100000001b3)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nearest_rank_percentiles_use_real_observations() {
        let sorted = [0.1, 0.2, 0.3, 0.4];
        assert_eq!(percentile(&sorted, 0.5), 0.2);
        assert_eq!(percentile(&sorted, 0.99), 0.4);
        assert_eq!(percentile(&sorted, 0.9999), 0.4);
    }

    #[test]
    fn metadata_is_json_escaped() {
        assert_eq!(quote("a\n\"b"), "\"a\\u000a\\\"b\"");
    }
}
