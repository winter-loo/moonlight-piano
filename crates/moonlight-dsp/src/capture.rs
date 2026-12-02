use crate::unison::{CaptureMode, DryCapture};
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

struct Arrival {
    lower_port: usize,
    mix: f64,
    channel: usize,
    delay: usize,
    fraction: f64,
    pressure_scale: f64,
}

pub(crate) fn prepare<const P: usize>(
    modes: &[BoardMode<P>],
    rate: u32,
    pose: CapturePose,
) -> Result<DryCapture, ProcessError> {
    if P < 2 || modes.is_empty() || !(8_000..=192_000).contains(&rate) {
        return Err(ProcessError::UnsupportedControl);
    }
    let microphones = microphones(pose)?;
    let mut arrivals = Vec::with_capacity(2 * 22 * 4);
    let mut first = usize::MAX;
    let mut last = 0;
    for ix in 0..22 {
        let fraction = (ix as f64 + 0.5) / 22.0;
        let port = fraction * (P - 1) as f64;
        let x = 1.30 * (fraction - 0.5);
        for iy in 0..4 {
            let y = 0.16 * ((iy as f64 + 0.5) / 4.0 - 0.5);
            for (channel, mic) in microphones.iter().enumerate() {
                let path = [x - mic.location[0], y - mic.location[1], -mic.location[2]];
                let distance = dot(path, path).sqrt();
                let travel = f64::from(rate) * distance / 343.0;
                let delay = travel.floor() as usize;
                first = first.min(delay);
                last = last.max(delay + 1);
                let directivity = mic.axis.map_or(1.0, |axis| {
                    (1.0 + (dot(path, axis) / distance).clamp(-1.0, 1.0)) * 0.5
                });
                let pressure_scale = f64::from(rate) * 1.2 * 1.30 * 0.16
                    / (22.0 * 4.0 * TAU * distance)
                    * directivity;
                arrivals.push(Arrival {
                    lower_port: port.floor() as usize,
                    mix: port.fract(),
                    channel,
                    delay,
                    fraction: travel.fract(),
                    pressure_scale,
                });
            }
        }
    }
    let period = last + 1;
    let modes = modes
        .iter()
        .map(|mode| {
            let mut taps = vec![[0.0; 2]; last - first + 1];
            for a in &arrivals {
                let lower = a.lower_port;
                let weight = a.pressure_scale
                    * ((1.0 - a.mix) * mode.bridge_shapes[lower]
                        + a.mix * mode.bridge_shapes[lower + 1]);
                taps[last - a.delay][a.channel] += (1.0 - a.fraction) * weight;
                taps[last - a.delay - 1][a.channel] += a.fraction * weight;
            }
            CaptureMode {
                previous_velocity: 0.0,
                history: vec![0.0; 2 * period].into_boxed_slice(),
                taps: taps.into_boxed_slice(),
            }
        })
        .collect();
    Ok(DryCapture {
        modes,
        period,
        cursor: 0,
    })
}
