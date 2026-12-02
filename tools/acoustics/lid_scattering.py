"""First-order Kirchhoff scattering from a finite rigid piano lid (offline direct field)."""
import argparse
import math
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve
import soundfile as sf

from .bridge_capture import (DEPTH_M, WIDTH_M, SPEED_MPS, dry_pressure,
                             microphone_pair, read_trace, source_columns)


def panel_cells(corner, edge_u, edge_v, subdivisions):
    corner, u, v = (np.asarray(vector, dtype=float) for vector in (corner, edge_u, edge_v))
    normal = np.cross(u, v)
    area = np.linalg.norm(normal)
    if not np.isfinite([*corner, *u, *v, area]).all() or area <= 0 or min(subdivisions) < 1:
        raise ValueError("expected a finite panel of positive area and a positive grid")
    nu, nv = subdivisions
    a, b = np.meshgrid((np.arange(nu)+0.5)/nu, (np.arange(nv)+0.5)/nv, indexing="ij")
    return corner + a.reshape(-1, 1)*u + b.reshape(-1, 1)*v, normal/area, area/(nu*nv)


def scattered_paths(source, receiver, axis, panel):
    """Return path lengths and pressure/pressure-derivative weights for a unit monopole."""
    cells, normal, area = panel
    source_side = np.dot(source - cells[0], normal)
    receiver_side = np.dot(receiver - cells[0], normal)
    if abs(source_side) < 1e-9 or abs(receiver_side) < 1e-9:
        raise ValueError("this surface quadrature requires source and receiver off the panel plane")
    incoming = np.linalg.norm(cells - source, axis=1)
    rays = cells - receiver
    outgoing = np.linalg.norm(rays, axis=1)
    cosine = math.copysign(1., source_side) * receiver_side / outgoing
    weight = area * cosine / (2 * math.pi * incoming * outgoing)
    if axis is not None:
        incidence = (rays @ axis) / outgoing
        weight *= (1.+np.clip(incidence, -1., 1.))*0.5
    return incoming + outgoing, weight/outgoing, weight/SPEED_MPS


def path_kernel(lengths, pressure, derivative, rate):
    """Fractionally delayed monopole and causal second-order backward pressure derivative."""
    travel = lengths * rate / SPEED_MPS
    delay = travel.astype(np.intp)
    alpha = travel - delay
    size = int(delay.max()) + 2
    def tapped(weights):
        return (np.bincount(delay, weights * (1.-alpha), minlength=size)
                + np.bincount(delay+1, weights * alpha, minlength=size))
    return np.pad(tapped(pressure), (0, 2)) + np.convolve(tapped(derivative), rate*np.array([1.5, -2., 0.5]))


def lid_pressure(velocity, rate, center, *, angle_degrees, subdivisions=(64, 72),
                 layout="spaced-omni", aim=None):
    """Bridge-strip direct pressure plus the first-scattered contribution from an authored rectangle."""
    direct = dry_pressure(velocity, rate, center, layout=layout, aim=aim)
    if angle_degrees is None:
        return direct
    if not math.isfinite(angle_degrees) or not 0 <= angle_degrees <= 90:
        raise ValueError("expected a lid angle between zero and 90 degrees")
    angle = math.radians(angle_degrees)
    # Dimensions are authored controls. The hinge runs along the tail direction.
    panel = panel_cells((-.75, -.55, .18), (1.45*math.cos(angle), 0, 1.45*math.sin(angle)),
                        (0, 1.65, 0), subdivisions)
    capsules = microphone_pair(center, layout, aim)
    scale = 1.2 * WIDTH_M * DEPTH_M / (22*4*2*math.pi)
    for x, acceleration in source_columns(velocity, rate, 22):
        active = np.flatnonzero(acceleration)
        if active.size == 0:
            continue
        onset = active[0]
        for channel, (point, axis) in enumerate(capsules):
            paths = [scattered_paths(np.array([x, DEPTH_M*((j+0.5)/4.-0.5), 0]), np.asarray(point), axis, panel)
                     for j in range(4)]
            kernel = path_kernel(*(np.concatenate(component) for component in zip(*paths)), rate)
            taps = np.flatnonzero(kernel)
            if taps.size and onset + taps[0] < len(acceleration):
                first = onset + taps[0]
                tail = fftconvolve(acceleration[onset:], kernel[taps[0]:])
                direct[first:, channel] += scale * tail[:len(acceleration)-first]
    return direct


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rate", required=True, type=int, choices=(44100,48000))
    parser.add_argument("--center", required=True, nargs=3, type=float)
    parser.add_argument("--angle", type=float, help="lid rotation in degrees; omit for lid removed")
    parser.add_argument("--grid", type=int, nargs=2, default=(64,72))
    parser.add_argument("--layout", choices=("spaced-omni","xy-cardioid"), default="spaced-omni")
    parser.add_argument("--aim", type=float, nargs=3)
    args = parser.parse_args()
    pressure = lid_pressure(read_trace(args.trace), args.rate, args.center, angle_degrees=args.angle,
                            subdivisions=args.grid, layout=args.layout, aim=args.aim)
    sf.write(args.output, pressure, args.rate, subtype="FLOAT")


if __name__ == "__main__":
    main()
