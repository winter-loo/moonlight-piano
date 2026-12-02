"""Measure synchronous C4 key impact, bridge acceleration and binaural pressure."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import struct
import zlib

import numpy as np

from .disklavier import ROOT, verified_source

SOURCE = "plath-concert-grand-c4"
RATE = 50_000
TAKES = ("0000", "0001", "0002")
WINDOWS = {"background": (-0.27, -0.15), "early": (0.10, 0.25), "late": (1.80, 2.00)}
COLUMNS = "Time [s];Kistler 9722A500 [N];PCB 352C23 [m/s^2];HSU 3.2 left [Pa];HSU 3.2 right [Pa]"


def member(path):
    raw = path.read_bytes()
    signature, _, flags, method, _, _, crc, compressed, size, name_size, extra_size = struct.unpack_from(
        "<I5H3I2H", raw)
    start = 30 + name_size + extra_size
    name = raw[30:30+name_size].decode("ascii")
    if (signature != 0x04034B50 or flags & 9 or method != 8 or name != path.stem
            or compressed != len(raw)-start or size > 20_000_000):
        raise ValueError(f"unexpected ZIP member header in {path.name}")
    stream = zlib.decompressobj(-15)
    plain = stream.decompress(raw[start:], size + 1)
    if len(plain) != size or not stream.eof or stream.unused_data or zlib.crc32(plain) != crc:
        raise ValueError(f"incomplete or corrupt member {name}")
    return plain


def measure_take(take, paths):
    header = member(paths[f"c4-{take}-txt"]).decode("utf8")
    if any(value not in header for value in ("50.0 kHz", "262144 [4 channels each]", "286.72 ms",
                                              "Kistler 9722A500", "PCB 352C23", "HSU 3.2 left", "HSU 3.2 right")):
        raise ValueError("inconsistent instrument header")
    csv = io.BytesIO(member(paths[f"c4-{take}-csv"]))
    if csv.readline().decode("ascii").strip() != COLUMNS:
        raise ValueError("unrecognized measurement channels or units")
    data = np.loadtxt(csv, delimiter=";")
    expected = (np.arange(262144) - 14336) / RATE
    if (data.shape != (262144, 5) or not np.isfinite(data).all()
            or not np.allclose(data[:, 0], expected, rtol=0, atol=1e-9)):
        raise ValueError("inconsistent samples or time grid")
    times = data[:, 0]
    means = {}
    for name, (start, stop) in WINDOWS.items():
        values = data[(times >= start) & (times < stop), 2:]
        means[name] = np.mean(values**2, axis=0)
    changes = 10*np.log10(means["late"]/means["early"])
    impulse_window = (times >= -.030) & (times < .030)
    peak = np.argmax(np.abs(data[impulse_window, 1]))
    return dict(take=take, timebaseHz=RATE, frames=len(times),
                peakAbsoluteKeyImpactN=float(abs(data[impulse_window, 1][peak])),
                keyImpactPeakTimeSeconds=float(times[impulse_window][peak]),
                rmsByWindow={k: np.sqrt(v).tolist() for k, v in means.items()},
                lateMinusEarlyDb=changes.tolist())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT/"work/acoustic-data/raw"/SOURCE)
    parser.add_argument("--output", type=Path, default=ROOT/"work/acoustic-analysis/reference-plath-c4.json")
    args = parser.parse_args()
    source, assets, paths = verified_source(args.raw, SOURCE)
    report = dict(source=SOURCE, attribution=source["license"]["attribution"],
                  deposit=source["origin"]["canonicalUrl"], role="calibration", midiNote=60,
                  timeOrigin="source acquisition trigger", rmsChannels=["bridge m/s^2", "left Pa", "right Pa"],
                  rmsWindowsSeconds=WINDOWS, peakKeyImpactWindowSeconds=[-.030, .030],
                  inputSha256={k:a["integrity"]["sha256"] for k,a in assets.items()},
                  scriptSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  rows=[measure_take(take, paths) for take in TAKES])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
