"""Compare piano-rim and rear-room pickups on a shared Teldex performance."""
import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path
import platform

import numpy as np
import scipy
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


def level_comparison(rim, rear):
    near_levels = stereo_levels(rim)
    far_levels = stereo_levels(rear)
    return dict(rim=near_levels, rear=far_levels,
                rearMinusRimRmsDb=far_levels["stereoRmsDbfs"] - near_levels["stereoRmsDbfs"])


def measure(raw):
    record = None
    if os.environ.get("MOONLIGHT_TELDEX_RECORD") == "1":
        record = json.loads(subprocess.check_output(
            ["node", ROOT / "scripts/acoustic-data-registry.mjs", "verify-teldex-record"]))
        registry = json.loads((ROOT / "data/acoustic/registry.json").read_bytes())
        entry = next(s for s in registry["sources"] if s["id"] == SOURCE)
        ids = {a["id"] for a in entry["assets"]} - {"license"}
        source, assets, paths = verified_source(raw, SOURCE, ids)
    else:
        source, assets, paths = verified_source(raw, SOURCE)
    near = np.column_stack([read_stem(paths[key]) for key in ("mic-10", "mic-11")])
    rear = np.column_stack([read_stem(paths[key]) for key in ("mic-05", "mic-06")])
    rows = []
    for start in (2, 4, 6):
        section = slice(start * RATE, (start + 2) * RATE)
        a, b = near[section], rear[section]
        central = level_comparison(a, b)
        edge = RATE // 10
        trimmed = []
        for side, core in (("start", slice(edge, None)), ("end", slice(None, -edge))):
            trimmed.append(dict(trimmedEdge=side, removedFrames=edge, **level_comparison(a[core], b[core])))
        channels = [compare_microphones(a[:, i], b[:, i], RATE, synchronized=True, max_delay_seconds=.04)
                    for i in range(2)]
        rows.append(dict(startSeconds=start, durationSeconds=2, **central,
                         edgeSensitivity=trimmed, sameSideWaveformComparisons=channels))
    analysis_files = ("teldex.py", "comparison.py", "analysis.py", "disklavier.py")
    return dict(source=SOURCE, role="calibration", attribution=source["license"]["attribution"],
                historicalLicenseVerification=record,
                sourceUrl=source["origin"]["canonicalUrl"],
                tools=dict(python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__,
                           soundfile=sf.__version__, libsndfile=sf.__libsndfile_version__),
                analysisSha256={name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                                for name in analysis_files},
                assetSha256={key: asset["integrity"]["sha256"] for key, asset in assets.items()},
                nativeRateHz=RATE, commonMasterFrames=MASTER_FRAMES, decodedFramesPerChannel=len(near),
                rimMicrophones=["10 U67 ORTF left", "11 U67 ORTF right"],
                rearMicrophones=["05 M50 surround left", "06 M50 surround right"],
                uncertainty="For level, mono fold and correlation, repeat each common window after removing "
                            "0.10 s from its start or its end. The spread measures window sensitivity in one "
                            "performance. Population uncertainty across rooms, pianos and performers is unknown.",
                interpretation="Same edited performance and common file clock. Levels retain the released "
                               "channel gains. Waveform lags include room, directivity and periodic ambiguity. "
                               "Microphone distances, preamp gains and physical propagation delay are unknown.",
                windows=rows)


def markdown(report):
    lines = ["# Teldex rim and rear-room capture", "", report["attribution"], "",
             "| Seconds | Rear minus rim RMS (dB) | Start / end trim (dB) | Rim / rear L–R correlation |",
             "| --- | ---: | ---: | ---: |"]
    for row in report["windows"]:
        first, last = (trim["rearMinusRimRmsDb"] for trim in row["edgeSensitivity"])
        start = row["startSeconds"]
        lines.append(f'| {start}–{start + row["durationSeconds"]} | {row["rearMinusRimRmsDb"]:.3f} | '
                     f'{first:.3f} / {last:.3f} | {row["rim"]["interchannelCorrelation"]:.3f} / '
                     f'{row["rear"]["interchannelCorrelation"]:.3f} |')
    lines.extend(["", report["uncertainty"], "", report["interpretation"], "",
                  f'[Artist’s master release]({report["sourceUrl"]})', ""])
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--output", type=Path, default=ROOT / "work/acoustic-analysis/reference-teldex.json")
    args = parser.parse_args()
    report = measure(args.raw)
    report["command"] = ["python", "-m", "tools.acoustics.teldex", "--raw", str(args.raw),
                         "--output", str(args.output)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8")
    summary = args.output.with_suffix(".md")
    if summary == args.output:
        summary = args.output.with_suffix(".summary.md")
    summary.write_text(markdown(report), encoding="utf8")
