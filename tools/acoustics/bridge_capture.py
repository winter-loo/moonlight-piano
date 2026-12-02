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


def validate_source(velocity, rate, grid, center):
    if (velocity.ndim != 2 or velocity.shape[1] != 88 or not np.isfinite(velocity).all()
            or not math.isfinite(rate) or rate <= 0 or len(grid) != 2 or min(grid) < 1
            or np.shape(center) != (3,) or not all(map(math.isfinite, center)) or center[2] <= 0):
        raise ValueError("expected finite 88-port velocity, positive rate and grid, and microphones above the strip")


def source_columns(velocity, rate, nx):
    for ix in range(nx):
        fraction = (ix + 0.5) / nx
        x = WIDTH_M * (fraction - 0.5)
        port = fraction * 87
        lower = math.floor(port)
        mix = port - lower
        speed = (1 - mix) * velocity[:, lower].astype(np.float64) + mix * velocity[:, lower + 1].astype(np.float64)
        yield x, np.diff(speed, prepend=0.0) * rate


def dry_pressure(velocity, rate, center, grid=(22, 4), layout="spaced-omni", aim=None):
    """Baffled-strip Rayleigh quadrature in Pa with end-of-frame velocities in m/s."""
    validate_source(velocity, rate, grid, center)
    nx, ny = grid
    pressure = np.zeros((len(velocity), 2))
    cell_area = WIDTH_M * DEPTH_M / (nx * ny)
    strength = 1.2 * cell_area / (2 * math.pi)
    mics = microphone_pair(center, layout, aim)
    for x, acceleration in source_columns(velocity, rate, nx):
        for iy in range(ny):
            y = DEPTH_M * ((iy + 0.5) / ny - 0.5)
            for ch, (point, axis) in enumerate(mics):
                distance = math.dist((x, y, 0), point)
                travel = distance * rate / SPEED_MPS
                delay = math.floor(travel)
                remaining = len(velocity) - delay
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


def moving_pressure(velocity, rate, center, end_center, frames, grid=(22, 4),
                    layout="spaced-omni", aim=None, end_aim=None, orientation="rotate"):
    """Sample each arriving ray at the receiver position and orientation at reception."""
    validate_source(velocity, rate, grid, center)
    validate_source(velocity, rate, grid, end_center)
    start, stop = frames
    if start < 0 or stop <= start or stop >= len(velocity):
        raise ValueError("motion needs two ordered sample frames inside the trace")
    displacement = np.asarray(end_center) - center
    if 1.5 * np.linalg.norm(displacement) * rate >= SPEED_MPS * (stop - start):
        raise ValueError("peak receiver speed must remain below the speed of sound")
    first = microphone_pair(center, layout, aim)
    last = microphone_pair(end_center, layout, end_aim)
    samples = np.arange(len(velocity))
    t = np.clip((samples - start) / (stop - start), 0., 1.)
    u = t * t * (3. - 2. * t)
    centers = np.asarray(center) + u[:, None] * displacement
    axes = [None, None]
    if orientation not in ("rotate", "focus"):
        raise ValueError("orientation must be rotate or focus")
    if layout == "xy-cardioid" and orientation == "focus":
        initial = np.asarray((0., 0., 0.) if aim is None else aim)
        final = np.asarray((0., 0., 0.) if end_aim is None else end_aim)
        forward = initial + u[:, None] * (final - initial) - centers
        length = np.linalg.norm(forward, axis=1)
        if np.any(length == 0):
            raise ValueError("focus trajectory crosses the receiver")
        forward /= length[:, None]
        right = np.array([1., 0., 0.]) - forward[:, :1] * forward
        singular = np.linalg.norm(right, axis=1) < 1e-8
        right[singular] = np.array([0., 1., 0.]) - forward[singular, 1:2] * forward[singular]
        right /= np.linalg.norm(right, axis=1)[:, None]
        axes = [(forward - right) / math.sqrt(2), (forward + right) / math.sqrt(2)]
    elif layout == "xy-cardioid":
        from scipy.spatial.transform import Rotation, Slerp

        bases = []
        for (_, left), (_, right) in (first, last):
            bases.append(np.column_stack((left, right, np.cross(left, right))))
        rotations = Slerp([0., 1.], Rotation.from_matrix(bases))(u)
        axes = [rotations.apply(axis) for axis in ([1., 0., 0.], [0., 1., 0.])]
    points = [centers + (np.asarray(point) - center) for point, _ in first]
    nx, ny = grid
    strength = 1.2 * WIDTH_M * DEPTH_M / (nx * ny * 2 * math.pi)
    pressure = np.zeros((len(velocity), 2))
    # Include sample -1 (rest) so fractional arrivals at startup retain their leading tap.
    source_frames = np.arange(-1, len(velocity))
    for x, acceleration in source_columns(velocity, rate, nx):
        history = np.concatenate(([0.], acceleration))
        for iy in range(ny):
            y = DEPTH_M * ((iy + 0.5) / ny - 0.5)
            for channel, (point, axis) in enumerate(zip(points, axes)):
                path = np.array([x, y, 0.]) - point
                distance = np.linalg.norm(path, axis=1)
                scale = strength / distance
                if axis is not None:
                    incidence = np.einsum("ij,ij->i", path, axis) / distance
                    scale *= (1. + np.clip(incidence, -1., 1.)) * 0.5
                emitted = samples - distance * rate / SPEED_MPS
                pressure[:, channel] += scale * np.interp(emitted, source_frames, history, left=0.)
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
    parser.add_argument("--move-to", type=float, nargs=3, metavar=("X", "Y", "Z"), help="final receiver center in metres")
    parser.add_argument("--move-frames", type=int, nargs=2, metavar=("START", "STOP"), help="motion interval in receiver sample frames")
    parser.add_argument("--end-aim", type=float, nargs=3, metavar=("X", "Y", "Z"), help="final XY aim point (default: strip center)")
    parser.add_argument("--orientation", choices=("rotate", "focus"), default="rotate",
                        help="rotate the capsule pair or track the interpolated world-space aim point")
    parser.add_argument("--grid", type=int, nargs=2, default=(22, 4), metavar=("X", "Y"))
    args = parser.parse_args()
    center = args.center if args.center is not None else PAIR_CENTERS_M[args.placement]
    if (args.move_to is None) != (args.move_frames is None) or (args.end_aim is not None and args.move_to is None):
        parser.error("--move-to and --move-frames are required together for motion")
    velocity = read_trace(args.trace)
    if args.move_to is None:
        pressure = dry_pressure(velocity, args.rate, center, args.grid, args.layout, args.aim)
    else:
        pressure = moving_pressure(velocity, args.rate, center, args.move_to, args.move_frames,
                                   args.grid, args.layout, args.aim, args.end_aim, args.orientation)
    sf.write(args.output, pressure, args.rate, subtype="FLOAT")


if __name__ == "__main__":
    main()
