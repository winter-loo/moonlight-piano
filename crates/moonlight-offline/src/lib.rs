//! Offline host, event parser, WAV writer, and deterministic acoustic report.

use std::error::Error;
use std::fmt::{Display, Formatter};
use std::fs;
use std::io::{BufWriter, Read, Write};
use std::path::{Path, PathBuf};
use std::time::Instant;

use moonlight_dsp::{
    BlockReport, CaptureLayout, CapturePose, KeyboardEngine, PianoEngine, PianoEvent,
    PianoEventKind, ProcessError,
};
use moonlight_model::{
    parse_model_pack, parse_physical_keyboard, parse_rigid_octave, ModelError, PhysicalKeyboard,
    KEYBOARD_MAGIC, KEYBOARD_PACKAGE_MAGIC, KEYBOARD_PACK_MAX_BYTES, OCTAVE_MAGIC,
};

#[derive(Debug, Clone, PartialEq)]
pub struct RenderConfig {
    pub sample_rate_hz: u32,
    pub block_size: usize,
    pub duration_seconds: f64,
    pub seed: u64,
    pub model_path: PathBuf,
    pub events_path: PathBuf,
    pub output_dir: PathBuf,
}

#[derive(Debug, Clone, PartialEq)]
pub struct RenderMetrics {
    pub sample_rate_hz: u32,
    pub frames: usize,
    pub peak: f64,
    pub rms: f64,
    pub pcm_fnv1a64: u64,
}

#[derive(Debug)]
pub enum OfflineError {
    Io(std::io::Error),
    Model(ModelError),
    Process(ProcessError),
    InvalidArgument(String),
    InvalidEvent { line: usize, reason: String },
}

impl Display for OfflineError {
    fn fmt(&self, formatter: &mut Formatter<'_>) -> std::fmt::Result {
        write!(formatter, "{self:?}")
    }
}

impl Error for OfflineError {}

impl From<std::io::Error> for OfflineError {
    fn from(value: std::io::Error) -> Self {
        Self::Io(value)
    }
}

impl From<ModelError> for OfflineError {
    fn from(value: ModelError) -> Self {
        Self::Model(value)
    }
}

impl From<ProcessError> for OfflineError {
    fn from(value: ProcessError) -> Self {
        Self::Process(value)
    }
}

pub fn parse_events(input: &str, total_frames: u64) -> Result<Vec<PianoEvent>, OfflineError> {
    let mut result = Vec::new();
    let mut previous_frame = None;
    for (index, raw) in input.lines().enumerate() {
        let line_number = index + 1;
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let fields: Vec<&str> = line.split(',').map(str::trim).collect();
        if fields.len() != 4 {
            return Err(OfflineError::InvalidEvent {
                line: line_number,
                reason: "expected frame,type,note,value".to_owned(),
            });
        }
        let frame = fields[0]
            .parse::<u64>()
            .map_err(|_| OfflineError::InvalidEvent {
                line: line_number,
                reason: "invalid frame".to_owned(),
            })?;
        if frame >= total_frames {
            return Err(OfflineError::InvalidEvent {
                line: line_number,
                reason: "event lies outside render duration".to_owned(),
            });
        }
        if previous_frame.is_some_and(|previous| frame < previous) {
            return Err(OfflineError::InvalidEvent {
                line: line_number,
                reason: "events must be ordered by frame".to_owned(),
            });
        }
        previous_frame = Some(frame);
        let note = fields[2]
            .parse::<u8>()
            .map_err(|_| OfflineError::InvalidEvent {
                line: line_number,
                reason: "invalid MIDI note".to_owned(),
            })?;
        let value = fields[3]
            .parse::<f32>()
            .map_err(|_| OfflineError::InvalidEvent {
                line: line_number,
                reason: "invalid event value".to_owned(),
            })?;
        let kind = match fields[1] {
            "silent_key_down" if value == 0.0 => PianoEventKind::SilentKeyDown { note },
            "note_on" => PianoEventKind::NoteOn {
                note,
                velocity: value,
            },
            "board_coupling" if (0.0..=1.0).contains(&value) => {
                PianoEventKind::BoardCoupling { amount: value }
            }
            "unison_width" if (0.0..=2.0).contains(&value) => {
                PianoEventKind::UnisonWidth { width: value }
            }
            "una_corda" if (0.0..=1.0).contains(&value) => {
                PianoEventKind::UnaCorda { position: value }
            }
            "sostenuto" if (0.0..=1.0).contains(&value) => {
                PianoEventKind::Sostenuto { position: value }
            }
            "sustain" if (0.0..=1.0).contains(&value) => {
                PianoEventKind::Sustain { position: value }
            }
            "note_off" => PianoEventKind::NoteOff {
                note,
                release_velocity: value,
            },
            other => {
                return Err(OfflineError::InvalidEvent {
                    line: line_number,
                    reason: format!("unsupported event type: {other}"),
                })
            }
        };
        result.push(PianoEvent { frame, kind });
    }
    if result.is_empty() {
        return Err(OfflineError::InvalidEvent {
            line: 0,
            reason: "at least one event is required".to_owned(),
        });
    }
    Ok(result)
}

pub fn render_to_files(config: &RenderConfig) -> Result<RenderMetrics, OfflineError> {
    render_reference_files(config, ReferenceOutput::Pcm16)
}

#[derive(Debug, Copy, Clone, PartialEq, Eq)]
pub enum ReferenceOutput {
    Pcm16,
    Pcm16AndFloat32,
}

pub fn render_reference_files(
    config: &RenderConfig,
    output: ReferenceOutput,
) -> Result<RenderMetrics, OfflineError> {
    render_with_capture(config, output, None)
}

pub fn render_with_capture(
    config: &RenderConfig,
    output: ReferenceOutput,
    capture: Option<CapturePose>,
) -> Result<RenderMetrics, OfflineError> {
    render_capture_motion(config, output, capture, None)
}

#[derive(Clone, Copy, Debug)]
pub struct CaptureMotion {
    pub start: usize,
    pub stop: usize,
    pub target: CapturePose,
}

impl CaptureMotion {
    fn knots(self, initial: CapturePose) -> Result<Vec<(usize, CapturePose)>, OfflineError> {
        let mut path = Vec::new();
        if self.start > 0 {
            path.push((self.start, initial));
        }
        let mut frame = self.start;
        while frame < self.stop {
            // Use the WebAudio control quantum even when the offline host requests larger blocks.
            frame = (frame + 128).min(self.stop);
            let t = (frame - self.start) as f64 / (self.stop - self.start) as f64;
            let u = t * t * (3. - 2. * t);
            let point =
                |a: [f64; 3], b: [f64; 3]| std::array::from_fn(|i| a[i] + u * (b[i] - a[i]));
            let layout = match (initial.layout, self.target.layout) {
                (CaptureLayout::SpacedOmni, CaptureLayout::SpacedOmni) => CaptureLayout::SpacedOmni,
                (
                    CaptureLayout::XyCardioid { aim_m: a },
                    CaptureLayout::XyCardioid { aim_m: b },
                ) => CaptureLayout::XyCardioid { aim_m: point(a, b) },
                _ => {
                    return Err(OfflineError::InvalidArgument(
                        "motion requires one microphone layout".into(),
                    ))
                }
            };
            path.push((
                frame,
                CapturePose {
                    center_m: point(initial.center_m, self.target.center_m),
                    layout,
                },
            ));
        }
        Ok(path)
    }
}

pub fn render_capture_motion(
    config: &RenderConfig,
    output: ReferenceOutput,
    capture: Option<CapturePose>,
    motion: Option<CaptureMotion>,
) -> Result<RenderMetrics, OfflineError> {
    validate_config(config)?;
    let mut model_text = String::new();
    fs::File::open(&config.model_path)?
        .take(KEYBOARD_PACK_MAX_BYTES as u64 + 1)
        .read_to_string(&mut model_text)?;
    if model_text.len() > KEYBOARD_PACK_MAX_BYTES {
        return Err(OfflineError::InvalidArgument("model exceeds 1 MiB".into()));
    }
    let total_frames = (config.duration_seconds * config.sample_rate_hz as f64).round() as usize;
    if total_frames == 0 {
        return Err(OfflineError::InvalidArgument(
            "duration must render at least one sample frame".to_owned(),
        ));
    }
    let knots = if let Some(m) = motion {
        if m.start >= m.stop || m.stop >= total_frames {
            return Err(OfflineError::InvalidArgument(
                "motion requires ordered frames within the render".into(),
            ));
        }
        m.knots(capture.ok_or_else(|| {
            OfflineError::InvalidArgument("motion requires an initial microphone pose".into())
        })?)?
    } else {
        Vec::new()
    };
    let event_text = fs::read_to_string(&config.events_path)?;
    let events = parse_events(&event_text, total_frames as u64)?;
    let mut samples = vec![0.0_f32; total_frames];
    let header = model_text
        .lines()
        .map(str::trim)
        .find(|line| !line.is_empty() && !line.starts_with('#'));
    let mut channels = 1;
    let (id, manifest, prefix, elapsed) = if header == Some(OCTAVE_MAGIC) {
        let pack = parse_rigid_octave(&model_text, config.sample_rate_hz)?;
        let elapsed = render_keyboard(
            &pack,
            config,
            &events,
            &mut samples,
            &mut channels,
            capture,
            &knots,
        )?;
        (pack.instrument_id().to_owned(), None, "octave", elapsed)
    } else if matches!(header, Some(KEYBOARD_MAGIC | KEYBOARD_PACKAGE_MAGIC)) {
        let pack = parse_physical_keyboard(&model_text, config.sample_rate_hz)?;
        let elapsed = render_keyboard(
            &pack,
            config,
            &events,
            &mut samples,
            &mut channels,
            capture,
            &knots,
        )?;
        (
            pack.instrument_id().to_owned(),
            pack.manifest,
            "keyboard",
            elapsed,
        )
    } else {
        if capture.is_some() {
            return Err(OfflineError::Process(ProcessError::UnsupportedControl));
        }
        let pack = parse_model_pack(&model_text, config.sample_rate_hz)?;
        let mut engine = PianoEngine::new(&pack, config.sample_rate_hz, config.seed)?;
        let started = Instant::now();
        render_blocks(
            config.block_size,
            0,
            &events,
            &mut samples,
            |start, events, output| engine.process_block(start, events, output),
        )?;
        (pack.instrument_id, None, "c4", started.elapsed())
    };

    fs::create_dir_all(&config.output_dir)?;
    let wav_path = config.output_dir.join(format!("{prefix}-reference.wav"));
    let quantized = write_pcm16_wav(&wav_path, config.sample_rate_hz, channels, &samples)?;
    if output == ReferenceOutput::Pcm16AndFloat32 {
        let path = config.output_dir.join(format!("{prefix}-float.wav"));
        let mut file = BufWriter::new(fs::File::create(path)?);
        write_float_wav(&mut file, config.sample_rate_hz, channels, &samples)?;
        file.flush()?;
    }
    let metrics = calculate_metrics(config.sample_rate_hz, channels, &samples, &quantized);
    write_report(
        &config.output_dir.join(format!("{prefix}-report.json")),
        config,
        (&id, manifest.as_ref()),
        &metrics,
        output,
        capture,
        motion,
    )?;
    write_energy_csv(
        &config.output_dir.join(format!("{prefix}-energy.csv")),
        config.sample_rate_hz,
        channels,
        &samples,
    )?;
    write_timing_report(
        &config.output_dir.join(format!("{prefix}-timing.json")),
        &metrics,
        elapsed.as_secs_f64(),
    )?;
    Ok(metrics)
}

fn render_keyboard<const P: usize>(
    pack: &PhysicalKeyboard<P>,
    config: &RenderConfig,
    events: &[PianoEvent],
    samples: &mut Vec<f32>,
    channels: &mut u16,
    capture: Option<CapturePose>,
    knots: &[(usize, CapturePose)],
) -> Result<std::time::Duration, OfflineError> {
    let mut engine =
        KeyboardEngine::new_with_capture(pack, config.sample_rate_hz, config.seed, capture)?;
    let started = Instant::now();
    if pack.board.is_some() {
        *channels = 2;
        let mut right = vec![0.0; samples.len()];
        let mut from = 0;
        let mut pending = events;
        for knot in knots.iter().map(Some).chain(std::iter::once(None)) {
            let end = knot.map_or(samples.len(), |k| k.0);
            if let Some(&(_, pose)) = knot {
                engine.move_capture_to(pose, (end - from) as u32)?;
            }
            let count = pending.partition_point(|e| e.frame < end as u64);
            render_blocks(
                config.block_size,
                from,
                &pending[..count],
                &mut samples[from..end],
                |start, events, left| {
                    let first = start as usize;
                    engine.process_stereo_block(
                        start,
                        events,
                        left,
                        &mut right[first..first + left.len()],
                    )
                },
            )?;
            pending = &pending[count..];
            from = end;
        }
        *samples = std::mem::take(samples)
            .into_iter()
            .zip(right)
            .flat_map(|(l, r)| [l, r])
            .collect();
    } else {
        render_blocks(
            config.block_size,
            0,
            events,
            samples,
            |start, events, output| engine.process_block(start, events, output),
        )?;
    }
    Ok(started.elapsed())
}

fn render_blocks(
    block_size: usize,
    first_frame: usize,
    events: &[PianoEvent],
    samples: &mut [f32],
    mut process: impl FnMut(u64, &[PianoEvent], &mut [f32]) -> Result<BlockReport, ProcessError>,
) -> Result<(), ProcessError> {
    let mut frame = 0_usize;
    let mut event_cursor = 0_usize;
    while frame < samples.len() {
        let end = (frame + block_size).min(samples.len());
        let first_event = event_cursor;
        while event_cursor < events.len() && events[event_cursor].frame < (first_frame + end) as u64
        {
            event_cursor += 1;
        }
        process(
            (first_frame + frame) as u64,
            &events[first_event..event_cursor],
            &mut samples[frame..end],
        )?;
        frame = end;
    }
    Ok(())
}

fn validate_config(config: &RenderConfig) -> Result<(), OfflineError> {
    if !(8_000..=384_000).contains(&config.sample_rate_hz) {
        return Err(OfflineError::InvalidArgument(
            "sample rate must be between 8000 and 384000 Hz".to_owned(),
        ));
    }
    if config.block_size == 0 || config.block_size > 16_384 {
        return Err(OfflineError::InvalidArgument(
            "block size must be between 1 and 16384 frames".to_owned(),
        ));
    }
    if !config.duration_seconds.is_finite()
        || config.duration_seconds <= 0.0
        || config.duration_seconds > 120.0
    {
        return Err(OfflineError::InvalidArgument(
            "duration must be finite and in (0, 120] seconds".to_owned(),
        ));
    }
    Ok(())
}

#[derive(Clone, Copy)]
enum WaveEncoding {
    Pcm16,
    Float32,
}

fn write_wav_header(
    file: &mut impl Write,
    rate: u32,
    channels: u16,
    frames: u32,
    encoding: WaveEncoding,
) -> std::io::Result<()> {
    let (format, sample_bytes, format_size, extra) = match encoding {
        WaveEncoding::Pcm16 => (1u16, 2u16, 16u32, 0u32),
        WaveEncoding::Float32 => (3, 4, 18, 14),
    };
    let stride = sample_bytes * channels;
    let data_bytes = frames * u32::from(stride);
    file.write_all(b"RIFF")?;
    file.write_all(&(36 + extra + data_bytes).to_le_bytes())?;
    file.write_all(b"WAVEfmt ")?;
    file.write_all(&format_size.to_le_bytes())?;
    file.write_all(&format.to_le_bytes())?;
    file.write_all(&channels.to_le_bytes())?;
    file.write_all(&rate.to_le_bytes())?;
    file.write_all(&(rate * u32::from(stride)).to_le_bytes())?;
    file.write_all(&stride.to_le_bytes())?;
    file.write_all(&(8 * sample_bytes).to_le_bytes())?;
    if matches!(encoding, WaveEncoding::Float32) {
        file.write_all(&0u16.to_le_bytes())?;
        file.write_all(b"fact")?;
        file.write_all(&4u32.to_le_bytes())?;
        file.write_all(&frames.to_le_bytes())?;
    }
    file.write_all(b"data")?;
    file.write_all(&data_bytes.to_le_bytes())
}

fn write_float_wav(
    file: &mut impl Write,
    rate: u32,
    channels: u16,
    samples: &[f32],
) -> std::io::Result<()> {
    let frames = samples.len() as u32 / u32::from(channels);
    write_wav_header(file, rate, channels, frames, WaveEncoding::Float32)?;
    for sample in samples {
        file.write_all(&sample.to_le_bytes())?;
    }
    Ok(())
}

fn write_pcm16_wav(
    path: &Path,
    sample_rate_hz: u32,
    channels: u16,
    samples: &[f32],
) -> Result<Vec<i16>, OfflineError> {
    let quantized: Vec<i16> = samples
        .iter()
        .map(|sample| (sample.clamp(-1.0, 1.0) * i16::MAX as f32).round() as i16)
        .collect();
    let frames = samples.len() as u32 / u32::from(channels);
    let mut file = BufWriter::new(fs::File::create(path)?);
    write_wav_header(
        &mut file,
        sample_rate_hz,
        channels,
        frames,
        WaveEncoding::Pcm16,
    )?;
    for sample in &quantized {
        file.write_all(&sample.to_le_bytes())?;
    }
    file.flush()?;
    Ok(quantized)
}

fn calculate_metrics(
    sample_rate_hz: u32,
    channels: u16,
    samples: &[f32],
    quantized: &[i16],
) -> RenderMetrics {
    let peak = samples
        .iter()
        .map(|sample| sample.abs() as f64)
        .fold(0.0, f64::max);
    let mean_square = samples
        .iter()
        .map(|sample| {
            let sample = *sample as f64;
            sample * sample
        })
        .sum::<f64>()
        / samples.len() as f64;
    let mut hash = 0xcbf29ce484222325_u64;
    for sample in quantized {
        for byte in sample.to_le_bytes() {
            hash ^= byte as u64;
            hash = hash.wrapping_mul(0x100000001b3);
        }
    }
    RenderMetrics {
        sample_rate_hz,
        frames: samples.len() / usize::from(channels),
        peak,
        rms: mean_square.sqrt(),
        pcm_fnv1a64: hash,
    }
}

fn write_report(
    path: &Path,
    config: &RenderConfig,
    (instrument_id, manifest): (&str, Option<&moonlight_model::KeyboardManifest>),
    metrics: &RenderMetrics,
    output: ReferenceOutput,
    capture: Option<CapturePose>,
    motion: Option<CaptureMotion>,
) -> Result<(), OfflineError> {
    let package = manifest.map_or_else(String::new, |pack| {
        format!(
            "  \"package\":{{\"schema\":2,\"sha256\":\"{}\",\"provenanceSha256\":\"{}\"}},\n",
            pack.sha256, pack.origin.provenance_sha256
        )
    });
    let metadata = capture.map_or_else(String::new, |pose| {
        let layout = match pose.layout {
            CaptureLayout::SpacedOmni => String::from("\"layout\":\"spaced-omni\""),
            CaptureLayout::XyCardioid { aim_m } => {
                format!("\"layout\":\"xy-cardioid\",\"aimM\":{aim_m:?}")
            }
        };
        format!(
            "  \"capture\":{{{layout},\"centerM\":{:?},\"units\":\"FS\",\"pcmPerModeledPa\":{}}},\n",
            pose.center_m, moonlight_dsp::PCM_PER_PRESSURE_UNIT
        )
    });
    let motion_metadata = motion.map_or_else(String::new, |m| {
        let aim = match m.target.layout {
            CaptureLayout::SpacedOmni => String::new(),
            CaptureLayout::XyCardioid { aim_m } => format!(",\"endAimM\":{aim_m:?}"),
        };
        format!("  \"captureMotion\":{{\"startFrame\":{},\"stopFrame\":{},\"endCenterM\":{:?}{aim},\"controlFrames\":128}},\n", m.start, m.stop, m.target.center_m)
    });
    let json = format!(
        concat!(
            "{{\n",
            "  \"schemaVersion\": 1,\n",
            "  \"instrumentId\": \"{}\",\n",
            "  \"sampleRateHz\": {},\n",
            "  \"blockSize\": {},\n",
            "  \"requestedDurationSeconds\": {:.9},\n",
            "  \"renderedDurationSeconds\": {:.9},\n",
            "  \"seed\": {},\n",
            "  \"frames\": {},\n",
            "  \"peak\": {:.12},\n",
            "  \"rms\": {:.12},\n",
            "  \"floatReferenceWritten\": {},\n",
            "{}{}{}",
            "  \"pcmFnv1a64\": \"{:016x}\"\n",
            "}}\n"
        ),
        escape_json(instrument_id),
        metrics.sample_rate_hz,
        config.block_size,
        config.duration_seconds,
        rendered_audio_seconds(metrics.frames, metrics.sample_rate_hz),
        config.seed,
        metrics.frames,
        metrics.peak,
        metrics.rms,
        output == ReferenceOutput::Pcm16AndFloat32,
        package,
        metadata,
        motion_metadata,
        metrics.pcm_fnv1a64,
    );
    fs::write(path, json)?;
    Ok(())
}

fn write_energy_csv(
    path: &Path,
    sample_rate_hz: u32,
    channels: u16,
    samples: &[f32],
) -> Result<(), OfflineError> {
    let window_frames = (sample_rate_hz as usize / 10).max(1);
    let mut output = String::from("time_seconds,rms,dbfs\n");
    for (index, window) in samples
        .chunks(window_frames * usize::from(channels))
        .enumerate()
    {
        let mean_square = window
            .iter()
            .map(|sample| {
                let value = *sample as f64;
                value * value
            })
            .sum::<f64>()
            / window.len() as f64;
        let rms = mean_square.sqrt();
        let dbfs = if rms > 0.0 {
            20.0 * rms.log10()
        } else {
            -300.0
        };
        output.push_str(&format!(
            "{:.6},{:.12},{:.6}\n",
            index as f64 * window_frames as f64 / sample_rate_hz as f64,
            rms,
            dbfs
        ));
    }
    fs::write(path, output)?;
    Ok(())
}

fn rendered_audio_seconds(frames: usize, sample_rate_hz: u32) -> f64 {
    frames as f64 / sample_rate_hz as f64
}

fn write_timing_report(
    path: &Path,
    metrics: &RenderMetrics,
    render_seconds: f64,
) -> Result<(), OfflineError> {
    let audio_seconds = rendered_audio_seconds(metrics.frames, metrics.sample_rate_hz);
    let realtime_ratio = render_seconds / audio_seconds;
    let json = format!(
        concat!(
            "{{\n",
            "  \"schemaVersion\": 1,\n",
            "  \"renderSeconds\": {:.9},\n",
            "  \"audioSeconds\": {:.9},\n",
            "  \"realtimeRatio\": {:.9}\n",
            "}}\n"
        ),
        render_seconds, audio_seconds, realtime_ratio
    );
    fs::write(path, json)?;
    Ok(())
}

fn escape_json(value: &str) -> String {
    value.replace('\\', "\\\\").replace('"', "\\\"")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn float_reference_preserves_sub_pcm16_stereo_and_headroom() {
        let samples = [1e-8f32, -1e-8, 1.25, -1.25];
        let mut wav = Vec::new();
        write_float_wav(&mut wav, 48_000, 2, &samples).unwrap();
        assert_eq!(&wav[..4], b"RIFF");
        assert_eq!(
            u32::from_le_bytes(wav[4..8].try_into().unwrap()) as usize,
            wav.len() - 8
        );
        assert_eq!(&wav[38..42], b"fact");
        assert_eq!(u32::from_le_bytes(wav[46..50].try_into().unwrap()), 2);
        assert_eq!(&wav[50..54], b"data");
        assert_eq!(
            &wav[58..],
            samples
                .into_iter()
                .flat_map(f32::to_le_bytes)
                .collect::<Vec<_>>()
        );
    }

    #[test]
    fn parses_timestamped_events() {
        let events = parse_events(
            "0,note_on,60,0.8\n48000,note_off,60,0.5\n48020,sustain,0,0.65\n",
            96_000,
        )
        .unwrap();
        assert_eq!(events.len(), 3);
        assert_eq!(events[2].kind, PianoEventKind::Sustain { position: 0.65 });
        assert_eq!(events[1].frame, 48_000);
    }

    #[test]
    fn rendered_audio_duration_comes_from_frames() {
        assert_eq!(rendered_audio_seconds(1, 8_000), 0.000125);
        assert_eq!(rendered_audio_seconds(288_000, 48_000), 6.0);
    }

    #[test]
    fn rejects_out_of_range_and_unordered_events() {
        assert!(parse_events("100,note_on,60,0.8\n", 100).is_err());
        assert!(parse_events("10,note_on,60,0.8\n5,note_off,60,0.5\n", 100).is_err());
    }
}
