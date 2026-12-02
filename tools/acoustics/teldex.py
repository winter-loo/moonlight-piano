"""Compare piano-rim and rear-room pickups on a shared Teldex performance."""
import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from .comparison import compare_microphones
from .disklavier import ROOT, verified_source


SOURCE = "ishizaka-teldex-microphones"
RATE = 96000
MASTER_FRAMES = 143807971


def read_stem(path):
    with sf.SoundFile(path) as stream:
        if (stream.format, stream.subtype, stream.samplerate, stream.channels, len(stream)) != (
                "FLAC", "PCM_24", RATE, 1, MASTER_FRAMES):
            raise ValueError(f"unexpected master header: {path}")
        samples = stream.read(8 * RATE, dtype="float64")
    if len(samples) != 8 * RATE or not np.isfinite(samples).all():
        raise ValueError(f"incomplete eight-second observation: {path}")
    return samples


def stereo_levels(stereo):
    power = np.mean(stereo**2, axis=0)
    mono_power = np.mean(stereo.mean(axis=1)**2)
    if np.any(power <= 0) or np.any(np.std(stereo, axis=0) == 0):
        raise ValueError("unresolved stereo level or correlation")
    return dict(channelRmsDbfs=(10 * np.log10(power)).tolist(),
                stereoRmsDbfs=float(10 * np.log10(power.mean())),
                monoFoldSilent=bool(mono_power == 0),
                monoFoldRelativePowerDb=float(10 * np.log10(mono_power / power.mean())) if mono_power > 0 else None,
                interchannelCorrelation=float(np.corrcoef(stereo.T)[0, 1]))


def measure(raw):
    source, assets, paths = verified_source(raw, SOURCE)
    near = np.column_stack([read_stem(paths[key]) for key in ("mic-10", "mic-11")])
    rear = np.column_stack([read_stem(paths[key]) for key in ("mic-05", "mic-06")])
    rows = []
    for start in (2, 4, 6):
        section = slice(start * RATE, (start + 2) * RATE)
        a, b = near[section], rear[section]
        rim, room = stereo_levels(a), stereo_levels(b)
        channels = [compare_microphones(a[:, i], b[:, i], RATE, synchronized=True, max_delay_seconds=.04)
                    for i in range(2)]
        rows.append(dict(startSeconds=start, durationSeconds=2, rim=rim, rear=room,
                         rearMinusRimRmsDb=room["stereoRmsDbfs"] - rim["stereoRmsDbfs"],
                         sameSideWaveformComparisons=channels))
    return dict(source=SOURCE, role="calibration", attribution=source["license"]["attribution"],
                assetSha256={key: asset["integrity"]["sha256"] for key, asset in assets.items()},
                nativeRateHz=RATE, commonMasterFrames=MASTER_FRAMES, decodedFramesPerChannel=len(near),
                rimMicrophones=["10 U67 ORTF left", "11 U67 ORTF right"],
                rearMicrophones=["05 M50 surround left", "06 M50 surround right"],
                interpretation="Same edited performance and common file clock. Levels retain the released "
                               "channel gains. Waveform lags include room, directivity and periodic ambiguity. "
                               "Microphone distances, preamp gains and physical propagation delay are unknown.",
                windows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--output", type=Path, default=ROOT / "work/acoustic-analysis/reference-teldex.json")
    args = parser.parse_args()
    report = measure(args.raw)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8")
