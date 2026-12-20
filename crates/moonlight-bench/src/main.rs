//! Host-side measurements; clocks, allocation and serialization stay outside DSP.
mod cycle_trace;

use std::env;
use std::fs;
use std::hint::black_box;
use std::path::PathBuf;
use std::process::Command;
use std::time::Instant;

use moonlight_dsp::{PianoEngine, PianoEvent, PianoEventKind};
use moonlight_model::parse_model_pack;

const MODEL: &str = include_str!("../../../fixtures/physical-c4/minimal-c4.mlpiano");
const WARMUP: usize = 256;
const RESTRIKE_INTERVAL: usize = 32;

#[derive(Default)]
struct Phase {
    count: usize,
    misses: usize,
    peak: f64,
    peak_block: usize,
}

fn phases(ratios: &[f64]) -> [Phase; 3] {
    let mut groups: [Phase; 3] = Default::default();
    for (index, &ratio) in ratios.iter().enumerate() {
        let offset = (WARMUP + index) % RESTRIKE_INTERVAL;
        let group = &mut groups[offset.min(2)];
        if group.count == 0 || ratio > group.peak {
            group.peak = ratio;
            group.peak_block = index;
        }
        group.count += 1;
        group.misses += usize::from(ratio >= 1.0);
    }
    groups
}

fn phase_report(ratios: &[f64]) -> String {
    ["strike", "second", "later"]
        .into_iter()
        .zip(phases(ratios))
        .map(|(name, group)| {
            format!(
                r#""{name}":{{"observations":{},"deadlineMisses":{},"max":{},"peakBlock":{}}}"#,
                group.count, group.misses, group.peak, group.peak_block
            )
        })
        .collect::<Vec<_>>()
        .join(",")
}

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
    let mut damper_scene = false;
    let mut device = String::from("unidentified-host");
    let mut output_path = None;
    let mut trace_path = None;
    let mut seen = std::collections::HashSet::new();
    let mut args = env::args().skip(1);
    while let Some(key) = args.next() {
        if !seen.insert(key.clone()) {
            return Err(format!("duplicate option {key}").into());
        }
        let value = args.next().ok_or("each option requires a value")?;
        match key.as_str() {
            "--mode" => mode = value,
            "--scene" if value == "c4-damper-gestures-v1" => damper_scene = true,
            "--scene" if value == "c4-restrike-tail-v1" => damper_scene = false,
            "--blocks" => blocks = value.parse()?,
            "--device-id" => device = value,
            "--windows-cycle-trace" => trace_path = Some(PathBuf::from(value)),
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
    if trace_path.is_some() && trace_path == output_path {
        return Err("trace and report need distinct paths".into());
    }
    let mut trace = trace_path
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
    let mut cases = Vec::new();
    for sample_rate in [44_100_u32, 48_000] {
        for block_size in [64_usize, 128, 256, 512] {
            let pack = parse_model_pack(MODEL, sample_rate)?;
            let mut engine = PianoEngine::new(&pack, sample_rate, 17)?;
            let mut samples = vec![0.0_f32; block_size];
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
                let events: &[PianoEvent] = if damper_scene {
                    match block % 32 {
                        0 => std::slice::from_ref(&note),
                        5 => std::slice::from_ref(&release),
                        7 => &[pedal(0.55)],
                        10 => &[pedal(1.0)],
                        15 => std::slice::from_ref(&note),
                        21 => &[release, pedal(0.0)],
                        _ => &[],
                    }
                } else if block % RESTRIKE_INTERVAL == 0 {
                    &[reset, note]
                } else {
                    &[]
                };
                let before_cycles = if trace.is_some() {
                    cycle_trace::thread_cycles()?
                } else {
                    0
                };
                let clock = Instant::now();
                let result =
                    engine.process_block(start, black_box(events), black_box(&mut samples));
                let elapsed = clock.elapsed().as_secs_f64();
                if let Some(trace) = &mut trace {
                    let after_cycles = cycle_trace::thread_cycles()?;
                    if block >= WARMUP {
                        trace.record(block - WARMUP, before_cycles, after_cycles)?;
                    }
                }
                result?;
                // Ensure output remains observable without timing serialization.
                checksum = checksum.wrapping_add(black_box(samples[0]).to_bits() as u64);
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
            if let Some(trace) = &mut trace {
                trace.write_case(sample_rate, block_size, &ratios)?;
            }
            let by_phase = if damper_scene {
                String::new()
            } else {
                format!(r#""byPhase":{{{}}},"#, phase_report(&ratios))
            };
            ratios.sort_by(f64::total_cmp);
            let state = engine.state_counts();
            cases.push(format!(
                concat!(
                    "{{\"sampleRateHz\":{},\"blockFrames\":{},\"observations\":{},",
                    "\"p50\":{},\"p99\":{},\"p9999\":{},\"max\":{},",
                    "{}",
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
                by_phase,
                ratios.iter().filter(|ratio| **ratio >= 1.0).count(),
                max_modes,
                state.configured_modes,
                state.active_strings,
                state.state_bytes,
                samples.len() * std::mem::size_of::<f32>(),
                ratios.len() * std::mem::size_of::<f64>(),
                checksum,
            ));
        }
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
        quote(if damper_scene {
            "c4-damper-gestures-v1"
        } else {
            "c4-restrike-tail-v1"
        }),
        quote(&env::var("MOONLIGHT_SOURCE_REVISION").unwrap_or_else(|_| "unknown".into())),
        WARMUP,
        binary_bytes,
        MODEL.len(),
        quote(&format!("{:016x}", fingerprint(MODEL.as_bytes()))),
        blocks >= 100_000,
        trace.is_some(),
        if trace.is_some() {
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
    fn phases_preserve_partial_cycles_and_the_first_peak() {
        let mut ratios = [0.0; 33];
        ratios[0] = 1.0;
        ratios[1] = 0.9999999999;
        ratios[2] = 1.2;
        ratios[31] = 1.2;
        ratios[32] = 1.4;
        let [strike, second, later] = phases(&ratios);
        assert_eq!((strike.count, strike.misses, strike.peak_block), (2, 2, 32));
        assert_eq!((second.count, second.misses, second.peak_block), (1, 0, 1));
        assert_eq!((later.count, later.misses, later.peak_block), (30, 2, 2));
        assert_eq!(later.peak, 1.2);
    }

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
