"""Apply one anchor-derived playback gain per instrument to the paired MIDI series."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import tempfile

import numpy as np
import soundfile as sf

from .listening_midi import DEFAULT_OUTPUT
from .loudness import integrated_loudness


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def measure_anchor(path, target):
    samples, rate = sf.read(path, always_2d=True)
    if rate not in (44100, 48000) or samples.shape[1] not in (1, 2) or not np.isfinite(samples).all():
        raise ValueError(f"unsupported anchor format or invalid sample: {path}")
    measurement = integrated_loudness(samples, rate)
    original = measurement["integratedLufs"]
    if original is None:
        raise ValueError(f"unmeasurable anchor: {path}: {measurement['lufsReason']}")
    gain_db = target - original
    # Absolute gating can change block membership after a gain change.
    for _ in range(12):
        multiplier = 10 ** (gain_db / 20)
        playback = (samples * multiplier).astype(np.float32).astype(np.float64)
        adjusted = integrated_loudness(playback, rate)["integratedLufs"]
        if adjusted is None:
            break
        if abs(adjusted - target) <= 0.01:
            return dict(rate=rate, channels=samples.shape[1], inputSha256=file_hash(path),
                        meter=measurement, targetLufs=target, gainDb=gain_db, gainLinear=multiplier,
                        adjustedAnchorLufs=adjusted)
        gain_db += target - adjusted
    raise ValueError(f"anchor misses meter target after fixed gain: {path}")


def write_stimulus(source, destination, entry, calibration):
    gain = calibration["gainLinear"]
    with sf.SoundFile(source) as recording:
        rate = recording.samplerate
        frames = (entry["durationMs"] * rate + 500) // 1000
        if (rate, recording.channels, len(recording)) != (calibration["rate"], calibration["channels"], frames):
            raise ValueError(f"rate, channels or registered duration mismatch: {source}")
        pcm_bits = {"PCM_16": 16, "PCM_24": 24, "PCM_32": 32}
        bits = pcm_bits.get(recording.subtype)
        if bits is None and recording.subtype not in ("FLOAT", "DOUBLE"):
            raise ValueError(f"expected linear PCM or floating-point audio: {source}")
        positive_rail = 1 - 2 ** (1 - bits) if bits else 1
        input_peak = output_peak = 0.0
        with sf.SoundFile(destination, "w", rate, recording.channels, subtype="FLOAT") as output:
            for block in recording.blocks(blocksize=65536, always_2d=True):
                if not np.isfinite(block).all() or np.min(block) <= -1 or np.max(block) >= positive_rail:
                    raise ValueError(f"nonfinite or full-scale input: {source}")
                input_peak = max(input_peak, float(np.max(np.abs(block))))
                adjusted = (block * gain).astype(np.float32)
                output_peak = max(output_peak, float(np.max(np.abs(adjusted))))
                if output_peak >= 1:
                    raise ValueError(f"fixed gain reaches full scale: {source}")
                output.write(adjusted)
    return dict(stimulus=entry["file"], midiSha256=entry["sha256"], frames=frames,
                inputSha256=file_hash(source), outputSha256=file_hash(destination),
                inputSamplePeak=input_peak, outputSamplePeak=output_peak)


def prepare(first, second, output, target, *, registration=DEFAULT_OUTPUT):
    if not math.isfinite(target) or not -70 < target < 0:
        raise ValueError("target must be a finite loudness between -70 and 0 LUFS")
    if output.exists():
        raise FileExistsError(output)
    manifest_path = registration / "manifest.json"
    entries = json.loads(manifest_path.read_bytes())["files"]
    inputs = (first, second)
    calibrations = [measure_anchor(root / "gain-anchor.wav", target) for root in inputs]
    if (calibrations[0]["rate"], calibrations[0]["channels"]) != (calibrations[1]["rate"], calibrations[1]["channels"]):
        raise ValueError("both arms must have the same sample rate and channel layout")
    report = dict(midiManifestSha256=file_hash(manifest_path), arms={})
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "series"
        for label, root, calibration in zip(("first", "second"), inputs, calibrations):
            dest = stage / label
            dest.mkdir(parents=True)
            results = []
            for entry in entries:
                name = Path(entry["file"]).with_suffix(".wav").name
                row = write_stimulus(root / name, dest / name, entry, calibration)
                if name == "gain-anchor.wav" and row["inputSha256"] != calibration["inputSha256"]:
                    raise ValueError("anchor changed during calibration")
                results.append(row)
            report["arms"][label] = dict(calibration=calibration, files=results)
        (stage / "levels.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8")
        stage.rename(output)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("--target-lufs", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.first, args.second, args.output, args.target_lufs)
