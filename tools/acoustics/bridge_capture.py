"""Render dry stereo pressure from an 88-port soundboard velocity trace (bridge-line experiment)."""
import argparse
import math
from pathlib import Path

import numpy as np
import soundfile as sf


PAIR_CENTERS_M = {"performer": (0.0, -0.55, 0.60), "inside": (0.18, 0.05, 0.25),
                  "audience": (0.0, 2.0, 1.20)}
SPEED_MPS = 343.0
WIDTH_M = 1.30
DEPTH_M = 0.16
SPACING_M = 0.18


def microphone_pair(center, layout, aim):
    if layout == "spaced-omni":
        if aim is not None:
            raise ValueError("aim applies to directional microphones")
        return [((center[0] + offset, *center[1:]), None) for offset in (-SPACING_M / 2, SPACING_M / 2)]
    if layout != "xy-cardioid":
        raise ValueError("unknown stereo layout")
    forward = np.array((0, 0, 0) if aim is None else aim, dtype=float) - center
    length = np.linalg.norm(forward)
    if not math.isfinite(length) or length == 0:
        raise ValueError("aim must be a finite point distinct from the microphone center")
    forward /= length
    # The capsule plane contains the viewing direction and the keyboard's left-right axis.
    right = np.array([1., 0., 0.]) - forward[0] * forward
    if np.linalg.norm(right) < 1e-8:
        right = np.array([0., 1., 0.]) - forward[1] * forward
    right /= np.linalg.norm(right)
    return [(center, (forward + sign * right) / math.sqrt(2)) for sign in (-1, 1)]


def dry_pressure(velocity, rate, center, grid=(22, 4), layout="spaced-omni", aim=None):
    """Baffled-strip Rayleigh quadrature in Pa with end-of-frame velocities in m/s."""
    nx, ny = grid
    if (velocity.ndim != 2 or velocity.shape[1] != 88 or not np.isfinite(velocity).all()
            or rate <= 0 or nx < 1 or ny < 1 or not all(map(math.isfinite, center)) or center[2] <= 0):
        raise ValueError("expected finite 88-port velocity, positive rate and grid, and microphones above the strip")
    pressure = np.zeros((len(velocity), 2))
    cell_area = WIDTH_M * DEPTH_M / (nx * ny)
    strength = 1.2 * cell_area / (2 * math.pi)
    mics = microphone_pair(center, layout, aim)
    for ix in range(nx):
        fraction = (ix + 0.5) / nx
        x = WIDTH_M * (fraction - 0.5)
        port = fraction * 87
        lower = math.floor(port)
        mix = port - lower
        speed = (1 - mix) * velocity[:, lower].astype(np.float64) + mix * velocity[:, lower + 1].astype(np.float64)
        acceleration = np.diff(speed, prepend=0.0) * rate
        for iy in range(ny):
            y = DEPTH_M * ((iy + 0.5) / ny - 0.5)
            for ch, (point, axis) in enumerate(mics):
                distance = math.dist((x, y, 0), point)
                travel = distance * rate / SPEED_MPS
                delay = math.floor(travel)
                remaining = len(speed) - delay
                if remaining <= 0:
                    continue
                alpha = travel - delay
                scale = strength / distance
                if axis is not None:
                    incidence = (axis[0] * (x - point[0]) + axis[1] * (y - point[1]) - axis[2] * point[2]) / distance
                    scale *= (1 + np.clip(incidence, -1, 1)) / 2
                pressure[delay:, ch] += scale * (1 - alpha) * acceleration[:remaining]
                pressure[delay + 1:, ch] += scale * alpha * acceleration[:remaining - 1]
    return pressure


def read_trace(path):
    return np.fromfile(path, dtype="<f4").reshape(-1, 88)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, help="bridge-velocity.f32le from full_keyboard_probe --bridge-line")
    parser.add_argument("output", type=Path, help="stereo float WAV in Pa")
    parser.add_argument("--rate", type=int, choices=(44100, 48000), required=True)
    location = parser.add_mutually_exclusive_group(required=True)
    location.add_argument("--placement", choices=PAIR_CENTERS_M)
    location.add_argument("--center", type=float, nargs=3, metavar=("X", "Y", "Z"))
    parser.add_argument("--layout", choices=("spaced-omni", "xy-cardioid"), default="spaced-omni")
    parser.add_argument("--aim", type=float, nargs=3, metavar=("X", "Y", "Z"), help="XY aim point in metres (default: strip center)")
    parser.add_argument("--grid", type=int, nargs=2, default=(22, 4), metavar=("X", "Y"))
    args = parser.parse_args()
    center = args.center if args.center is not None else PAIR_CENTERS_M[args.placement]
    pressure = dry_pressure(read_trace(args.trace), args.rate, center, args.grid, args.layout, args.aim)
    sf.write(args.output, pressure, args.rate, subtype="FLOAT")


if __name__ == "__main__":
    main()
