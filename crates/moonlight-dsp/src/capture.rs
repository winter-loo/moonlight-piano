use crate::unison::{
    CaptureColumn, CaptureMode, DryCapture, Ray, BRIDGE_ZONES, CAPTURE_COLUMNS, CAPTURE_ROWS,
};
use crate::ProcessError;
use moonlight_physics::soundboard::BoardMode;
use std::f64::consts::{FRAC_1_SQRT_2, TAU};

#[derive(Debug, Copy, Clone, PartialEq)]
pub enum CaptureLayout {
    SpacedOmni,
    XyCardioid { aim_m: [f64; 3] },
}

#[derive(Debug, Copy, Clone, PartialEq)]
pub struct CapturePose {
    pub center_m: [f64; 3],
    pub layout: CaptureLayout,
}

impl CapturePose {
    pub fn named(placement: &str, layout: CaptureLayout) -> Option<Self> {
        let center_m = match placement {
            "performer" => [0.0, -0.55, 0.60],
            "inside" => [0.18, 0.05, 0.25],
            "audience" => [0.0, 2.0, 1.20],
            _ => return None,
        };
        Some(Self { center_m, layout })
    }
}

fn dot(a: [f64; 3], b: [f64; 3]) -> f64 {
    a.iter().zip(b).map(|(x, y)| x * y).sum()
}

fn unit(a: [f64; 3]) -> Result<[f64; 3], ProcessError> {
    let length = dot(a, a).sqrt();
    if !length.is_finite() || length == 0.0 {
        return Err(ProcessError::UnsupportedControl);
    }
    Ok(a.map(|v| v / length))
}

struct Capsule {
    location: [f64; 3],
    axis: Option<[f64; 3]>,
}

fn microphones(pose: CapturePose) -> Result<[Capsule; 2], ProcessError> {
    let center = pose.center_m;
    if !center.iter().all(|v| v.is_finite()) || dot(center, center) > 64.0 || center[2] < 0.05 {
        return Err(ProcessError::UnsupportedControl);
    }
    let signs = [-1.0, 1.0];
    match pose.layout {
        CaptureLayout::SpacedOmni => Ok(signs.map(|s| Capsule {
            location: [center[0] + s * 0.09, center[1], center[2]],
            axis: None,
        })),
        CaptureLayout::XyCardioid { aim_m } => {
            let forward = unit(std::array::from_fn(|i| aim_m[i] - center[i]))?;
            let lateral = if 1.0 - forward[0] * forward[0] < 1e-16 {
                1
            } else {
                0
            };
            let right = unit(std::array::from_fn(|i| {
                f64::from(i == lateral) - forward[lateral] * forward[i]
            }))?;
            Ok(signs.map(|s| Capsule {
                location: center,
                axis: Some(std::array::from_fn(|i| {
                    (forward[i] + s * right[i]) * FRAC_1_SQRT_2
                })),
            }))
        }
    }
}

type Paths = [[[Ray; 2]; CAPTURE_ROWS]; CAPTURE_COLUMNS];

fn paths(rate: u32, pose: CapturePose) -> Result<Paths, ProcessError> {
    let microphones = microphones(pose)?;
    let strength =
        f64::from(rate) * 1.2 * 1.30 * 0.16 / ((CAPTURE_COLUMNS * CAPTURE_ROWS) as f64 * TAU);
    Ok(std::array::from_fn(|ix| {
        let x = 1.30 * ((ix as f64 + 0.5) / CAPTURE_COLUMNS as f64 - 0.5);
        std::array::from_fn(|iy| {
            let y = 0.16 * ((iy as f64 + 0.5) / CAPTURE_ROWS as f64 - 0.5);
            std::array::from_fn(|channel| {
                let mic = &microphones[channel];
                let path = [x - mic.location[0], y - mic.location[1], -mic.location[2]];
                let distance = dot(path, path).sqrt();
                let directivity = mic.axis.map_or(1.0, |axis| {
                    (1.0 + (dot(path, axis) / distance).clamp(-1.0, 1.0)) * 0.5
                });
                Ray {
                    delay: f64::from(rate) * distance / 343.0,
                    gain: strength * directivity / distance,
                }
            })
        })
    }))
}

pub(crate) fn prepare<const P: usize>(
    modes: &[BoardMode<P>],
    rate: u32,
    pose: CapturePose,
) -> Result<DryCapture, ProcessError> {
    if P < 2 || modes.is_empty() || !(8_000..=192_000).contains(&rate) {
        return Err(ProcessError::UnsupportedControl);
    }
    // The farthest capsule and strip cell are below 9 m apart anywhere in the 8 m control sphere.
    let period = ((f64::from(rate) * 9.0 / 343.0).ceil() as usize + 2).next_power_of_two();
    let columns = paths(rate, pose)?
        .into_iter()
        .map(|rays| CaptureColumn {
            history: vec![0.0; period].into_boxed_slice(),
            rays,
            targets: rays,
            increments: [[Ray::default(); 2]; CAPTURE_ROWS],
        })
        .collect();
    let modes = modes
        .iter()
        .map(|mode| CaptureMode {
            previous_velocity: 0.,
            shapes: std::array::from_fn(|ix| {
                let port = (ix as f64 + 0.5) / CAPTURE_COLUMNS as f64 * (P - 1) as f64;
                let lower = port.floor() as usize;
                (1. - port.fract()) * mode.bridge_shapes[lower]
                    + port.fract() * mode.bridge_shapes[lower + 1]
            }),
        })
        .collect();
    let zone_shapes = std::array::from_fn(|zone| {
        let center = (zone as f64 + 0.5) / BRIDGE_ZONES as f64 * (CAPTURE_COLUMNS as f64 - 1.0);
        let sigma = (CAPTURE_COLUMNS as f64) / (BRIDGE_ZONES as f64 * 1.4);
        let mut weights = [0.0_f64; CAPTURE_COLUMNS];
        let mut sum = 0.0;
        for (ix, slot) in weights.iter_mut().enumerate() {
            let d = (ix as f64 - center) / sigma;
            let w = (-0.5 * d * d).exp();
            *slot = w;
            sum += w;
        }
        if sum > 0.0 {
            // Rayleigh surface-acceleration radiation scale complementing <790 Hz board modes across treble zones.
            let scale = (0.38 + 0.34 * (zone as f64 / (BRIDGE_ZONES - 1) as f64)) / sum;
            for slot in &mut weights {
                *slot *= scale;
            }
        }
        weights
    });
    Ok(DryCapture {
        modes,
        columns,
        zone_shapes,
        prev_zones: [0.0; BRIDGE_ZONES],
        mask: period - 1,
        cursor: 0,
        remaining: 0,
        rate,
        directional: matches!(pose.layout, CaptureLayout::XyCardioid { .. }),
    })
}

pub(crate) fn advance_to(
    capture: &mut DryCapture,
    pose: CapturePose,
    frames: u32,
) -> Result<(), ProcessError> {
    if frames == 0 || capture.directional != matches!(pose.layout, CaptureLayout::XyCardioid { .. })
    {
        return Err(ProcessError::UnsupportedControl);
    }
    let targets = paths(capture.rate, pose)?;
    let duration = f64::from(frames);
    // A retarded source time must advance while the receiver travels away from a cell.
    if capture
        .columns
        .iter()
        .zip(&targets)
        .any(|(column, target)| {
            column
                .rays
                .iter()
                .flatten()
                .zip(target.iter().flatten())
                .any(|(a, b)| (b.delay - a.delay).abs() >= duration)
        })
    {
        return Err(ProcessError::UnsupportedControl);
    }
    for (column, targets) in capture.columns.iter_mut().zip(targets) {
        for ((step, a), b) in column
            .increments
            .iter_mut()
            .flatten()
            .zip(column.rays.iter().flatten())
            .zip(targets.iter().flatten())
        {
            *step = Ray {
                delay: (b.delay - a.delay) / duration,
                gain: (b.gain - a.gain) / duration,
            };
        }
        column.targets = targets;
    }
    capture.remaining = frames;
    Ok(())
}
