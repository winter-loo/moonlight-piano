use std::env;
use std::path::PathBuf;
use std::process::ExitCode;

use moonlight_dsp::{CaptureLayout, CapturePose};
use moonlight_offline::{
    render_capture_motion, CaptureMotion, OfflineError, ReferenceOutput, RenderConfig,
};

fn main() -> ExitCode {
    match parse_args(env::args().skip(1).collect()).and_then(|job| {
        let metrics = render_capture_motion(&job.config, job.output, job.capture, job.motion)?;
        println!(
            "rendered {} frames at {} Hz; peak={:.6}, rms={:.6}, pcm-fnv1a64={:016x}",
            metrics.frames, metrics.sample_rate_hz, metrics.peak, metrics.rms, metrics.pcm_fnv1a64
        );
        Ok(())
    }) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("moonlight-render: {error}");
            ExitCode::FAILURE
        }
    }
}

struct RenderJob {
    config: RenderConfig,
    output: ReferenceOutput,
    capture: Option<CapturePose>,
    motion: Option<CaptureMotion>,
}

fn parse_args(arguments: Vec<String>) -> Result<RenderJob, OfflineError> {
    let mut sample_rate_hz = 48_000_u32;
    let mut block_size = 128_usize;
    let mut duration_seconds = 6.0_f64;
    let mut seed = 0x4d4f4f4e_u64;
    let mut model_path = None;
    let mut events_path = None;
    let mut output_dir = None;
    let mut output = ReferenceOutput::Pcm16;
    let mut capture = None;
    let mut aim = None;
    let mut destination = None;
    let mut end_aim = None;
    let mut interval = None;
    let mut index = 0;
    while index < arguments.len() {
        let key = &arguments[index];
        index += 1;
        if key == "--float-reference" {
            output = ReferenceOutput::Pcm16AndFloat32;
            continue;
        }
        let value = arguments.get(index).ok_or_else(|| {
            moonlight_offline::OfflineError::InvalidArgument(format!("missing value for {key}"))
        })?;
        index += 1;
        match key.as_str() {
            "--capture" => {
                let (placement, layout) = value.split_once('/').ok_or_else(|| {
                    OfflineError::InvalidArgument("expected --capture PLACEMENT/LAYOUT".to_owned())
                })?;
                let layout = match layout {
                    "spaced-omni" => CaptureLayout::SpacedOmni,
                    "xy-cardioid" => CaptureLayout::XyCardioid { aim_m: [0.0; 3] },
                    _ => {
                        return Err(OfflineError::InvalidArgument(format!(
                            "unknown microphone layout: {layout}"
                        )))
                    }
                };
                capture = Some(if let Some(pose) = CapturePose::named(placement, layout) {
                    pose
                } else {
                    CapturePose {
                        center_m: coordinates(placement)?,
                        layout,
                    }
                });
            }
            "--move-to" => destination = Some(coordinates(value)?),
            "--end-aim" => end_aim = Some(coordinates(value)?),
            "--move-frames" => {
                let pair = value.split_once(',').and_then(|(start, stop)| {
                    Some((start.parse::<usize>().ok()?, stop.parse::<usize>().ok()?))
                });
                interval = Some(pair.ok_or_else(|| {
                    OfflineError::InvalidArgument("expected --move-frames START,STOP".into())
                })?);
            }
            "--capture-aim" => aim = Some(coordinates(value)?),
            "--sample-rate" => {
                sample_rate_hz = value.parse().map_err(|_| {
                    moonlight_offline::OfflineError::InvalidArgument(
                        "invalid --sample-rate".to_owned(),
                    )
                })?
            }
            "--block-size" => {
                block_size = value.parse().map_err(|_| {
                    moonlight_offline::OfflineError::InvalidArgument(
                        "invalid --block-size".to_owned(),
                    )
                })?
            }
            "--duration" => {
                duration_seconds = value.parse().map_err(|_| {
                    moonlight_offline::OfflineError::InvalidArgument(
                        "invalid --duration".to_owned(),
                    )
                })?
            }
            "--seed" => {
                seed = value.parse().map_err(|_| {
                    moonlight_offline::OfflineError::InvalidArgument("invalid --seed".to_owned())
                })?
            }
            "--model" => model_path = Some(PathBuf::from(value)),
            "--events" => events_path = Some(PathBuf::from(value)),
            "--output-dir" => output_dir = Some(PathBuf::from(value)),
            _ => {
                return Err(moonlight_offline::OfflineError::InvalidArgument(format!(
                    "unknown argument: {key}"
                )))
            }
        }
    }
    if let Some(point) = aim {
        match &mut capture {
            Some(CapturePose {
                layout: CaptureLayout::XyCardioid { aim_m },
                ..
            }) => *aim_m = point,
            _ => {
                return Err(OfflineError::InvalidArgument(
                    "--capture-aim requires an XY cardioid capture".to_owned(),
                ))
            }
        }
    }
    let motion = match (destination, interval, end_aim) {
        (None, None, None) => None,
        (Some(center_m), Some((start, stop)), final_aim) => {
            let pose = capture.ok_or_else(|| {
                OfflineError::InvalidArgument("microphone motion requires --capture".into())
            })?;
            let layout = match (pose.layout, final_aim) {
                (CaptureLayout::XyCardioid { aim_m }, point) => CaptureLayout::XyCardioid {
                    aim_m: point.unwrap_or(aim_m),
                },
                (layout, None) => layout,
                _ => {
                    return Err(OfflineError::InvalidArgument(
                        "--end-aim requires XY cardioids".into(),
                    ))
                }
            };
            Some(CaptureMotion {
                start,
                stop,
                target: CapturePose { center_m, layout },
            })
        }
        _ => {
            return Err(OfflineError::InvalidArgument(
                "--move-to and --move-frames are required together".into(),
            ))
        }
    };
    Ok(RenderJob {
        config: RenderConfig {
            sample_rate_hz,
            block_size,
            duration_seconds,
            seed,
            model_path: model_path.ok_or_else(|| {
                moonlight_offline::OfflineError::InvalidArgument("--model is required".to_owned())
            })?,
            events_path: events_path.ok_or_else(|| {
                moonlight_offline::OfflineError::InvalidArgument("--events is required".to_owned())
            })?,
            output_dir: output_dir.ok_or_else(|| {
                moonlight_offline::OfflineError::InvalidArgument(
                    "--output-dir is required".to_owned(),
                )
            })?,
        },
        output,
        capture,
        motion,
    })
}

fn coordinates(value: &str) -> Result<[f64; 3], OfflineError> {
    let mut parts = value.split(',');
    let error = || {
        OfflineError::InvalidArgument(format!(
            "expected three finite coordinates in metres: {value}"
        ))
    };
    let mut point = [0.0; 3];
    for v in &mut point {
        *v = parts
            .next()
            .and_then(|s| s.parse::<f64>().ok())
            .filter(|x| x.is_finite())
            .ok_or_else(error)?;
    }
    if parts.next().is_some() {
        return Err(error());
    }
    Ok(point)
}
