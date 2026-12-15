"""Audit native dry recordings for all 88 notes without inventing an event clock."""
import argparse
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
import platform
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from scipy import signal
import soundfile as sf

from .analysis import AnalysisConfig, _db, _peak, _spectrum
from . import disklavier_dispersion
from .disklavier import RATE, ROOT, SOURCE as SCALE, selected_strikes, verified_source
from .disklavier_scale import NOTES, VELOCITIES


SOURCE = "qmul-disklavier-88"
KEYS = range(21, 109)
WINDOWS = {"body": (.60, 1.40), "short": (.56, .96), "later": (.95, 1.75)}
BACKGROUND = (.05, .35)
MARGIN = 12.
AMBIGUITY_DB = 6.
CONFIG = AnalysisConfig()


def check_inputs(registry, roles):
    sources = {s["id"]: s for s in registry["sources"]}
    for name, required in ((SOURCE, ("dry-88",)), (SCALE, ("dry-master", "dry-events"))):
        source = sources[name]
        rights = source["permittedUse"]
        assets = {a["id"]: a["role"] for a in source["assets"]}
        if (source["status"] != "product-eligible" or not rights["commercial"]
                or not rights["researchEvaluation"] or not rights["modelParameterFitting"]
                or source["license"]["evidenceAssetId"] != "license" or assets["license"] != "license-evidence"):
            raise ValueError("expected commercially eligible Disklavier sources and license records")
        for key in required:
            identity = f"{name}:{key}"
            if (assets[key] != "calibration" or roles["calibration"].count(identity) != 1
                    or any(identity in roles[role] for role in ("developmentValidation", "crossPianoValidation"))):
                raise ValueError("source must remain in calibration only")


def member_names(archive):
    names = {n: f"IS-v96-m{n}.wav" for n in KEYS}
    if sorted(archive.namelist()) != sorted(names.values()):
        raise ValueError("expected one registered WAV for each MIDI note 21–108")
    for info in archive.infolist():
        if info.compress_type != ZIP_DEFLATED or info.flag_bits & 1 or not 44 < info.file_size <= 353000:
            raise ValueError("unexpected compression, encryption or member size")
    return names


def decode(data):
    with sf.SoundFile(BytesIO(data)) as f:
        if (f.format, f.subtype, f.samplerate, f.channels, f.frames) != ("WAV", "PCM_16", RATE, 1, 4*RATE):
            raise ValueError("expected four seconds of mono 44.1 kHz PCM16")
        samples = f.read(dtype="int16")
    if len(samples) != 4*RATE:
        raise ValueError("truncated WAV")
    return samples


def excerpt(samples, times):
    return samples[round(times[0]*RATE):round(times[1]*RATE)]


def spectrum(samples):
    hz, amplitude = _spectrum(samples, RATE)
    return hz, amplitude * (4 / len(samples))


def peaks(samples, note, background):
    hz, amplitude = spectrum(samples)
    ceiling = .5 * RATE * CONFIG.guard_ratio
    strongest = float(amplitude[(hz >= 20.) & (hz < ceiling)].max())
    floor = strongest * 10**(CONFIG.peak_floor_db/20)
    nominal = 440 * 2**((note-69)/12)
    resolution = RATE / len(samples)
    bg_hz, bg = background
    result = []
    for n in range(1, CONFIG.max_partials+1):
        target = n * nominal
        if target >= ceiling:
            break
        radius = min(nominal*.4, target*.055)
        lo, hi = target-radius, min(target+radius, ceiling)
        background_peak = float(bg[(bg_hz >= lo) & (bg_hz <= hi)].max())
        minimum = max(floor, background_peak * 10**(MARGIN/20), 1e-12)
        found = _peak(hz, amplitude, target, radius, ceiling, minimum)
        item = dict(index=n, targetHz=target, floorDbfs=_db(minimum), status="weak-or-missing")
        if found and lo <= found["hz"] < hi:
            candidates = np.flatnonzero((hz >= lo) & (hz <= hi))
            indexes = signal.find_peaks(amplitude[candidates])[0]
            close = [k for k in candidates[indexes] if abs(hz[k]-found["hz"]) >= resolution
                     and amplitude[k] >= max(minimum, found["amplitude"] * 10**(-AMBIGUITY_DB/20))]
            item.update(status="ambiguous" if close else "measured", hz=found["hz"],
                        peakDbfs=_db(found["amplitude"]), otherPeakHz=[float(hz[i]) for i in close])
            if n == 1 and not close:
                cents = float(1200*np.log2(found["hz"]/nominal))
                if abs(cents) >= 50.:
                    item["status"] = "outside-key"
                else:
                    item["offsetCents"] = cents
        result.append(item)
    return dict(resolutionHz=resolution, partials=result)


def overlap(mono, take):
    """Search only the six-second score cell for the complete four-second excerpt."""
    if take.shape != (6*RATE, 2) or len(mono) != 4*RATE:
        raise ValueError("incomplete overlap comparison")
    power = float(mono @ mono)
    if not power:
        raise ValueError("silent excerpt cannot establish waveform reuse")
    results = {}
    for name, channel in zip(("left", "right", "mean"), (take[:, 0], take[:, 1], take.mean(axis=1))):
        dots = signal.correlate(channel, mono, mode="valid", method="fft")
        energy = np.concatenate(([0.], np.cumsum(channel**2)))
        denom = np.sqrt(power * np.maximum(0., energy[len(mono):] - energy[:-len(mono)]))
        similarities = np.divide(dots, denom, out=np.zeros_like(dots), where=denom > 0)
        if not np.any(denom > 0):
            results[name] = None
            continue
        offset = int(np.argmax(similarities))
        segment = channel[offset:offset+len(mono)]
        residual = mono - segment
        quantized = np.clip(np.rint(segment*32768), -32768, 32767)
        results[name] = dict(cosine=float(np.clip(similarities[offset], -1., 1.)),
                             offsetFromCommandFrames=offset-2*RATE, rmsDifference=float(np.sqrt(np.mean(residual**2))),
                             maxDifferenceLsb=float(np.max(abs(residual))*32768),
                             differentPcm16Samples=int(np.count_nonzero(quantized != mono*32768)))
    return results


def analyze(midi, raw):
    pcm = decode(raw)
    audio = pcm.astype(np.float64)/32768
    background = spectrum(excerpt(audio, BACKGROUND))
    windows = {label: peaks(excerpt(audio, times), midi, background) for label, times in WINDOWS.items()}
    cents = [w["partials"][0]["offsetCents"] for w in windows.values() if "offsetCents" in w["partials"][0]]
    return dict(note=midi, memberSha256=sha256(raw).hexdigest(), velocity=None, holdSeconds=None,
                nominalHz=440*2**((midi-69)/12), peak=float(np.max(abs(audio))),
                railSamples=int(np.count_nonzero((pcm == -32768) | (pcm == 32767))),
                peakFrame=int(np.argmax(abs(audio))), windows=windows,
                fundamentalRangeCents=[min(cents), max(cents)] if len(cents) >= 2 else None)


def register_summary(rows):
    output = []
    for low, high in ((21, 47), (48, 83), (84, 108), (21, 108)):
        group = [r for r in rows if low <= r["note"] <= high]
        statuses = {name: dict(Counter(r["windows"][name]["partials"][0]["status"] for r in group))
                    for name in WINDOWS}
        output.append(dict(low=low, high=high, count=len(group), fundamental=statuses,
                           railSamples=sum(r["railSamples"] for r in group),
                           complete=sum(all("offsetCents" in w["partials"][0] for w in r["windows"].values())
                                        for r in group)))
    return output


def measure(raw_root):
    directory = ROOT/"data/acoustic"
    check_inputs(json.loads((directory/"registry.json").read_bytes()),
                 json.loads((directory/"development-splits.json").read_bytes())["roles"])
    source, assets, paths = verified_source(raw_root/SOURCE, SOURCE)
    _, controls, scale = verified_source(raw_root/SCALE, SCALE, {"dry-master", "dry-events", "license"})
    if assets["license"]["integrity"] != controls["license"]["integrity"]:
        raise ValueError("expected the same deposit license")
    strikes = {v: selected_strikes(scale["dry-events"], False, v, NOTES) for v in VELOCITIES}
    rows = []
    with ZipFile(paths["dry-88"]) as archive, sf.SoundFile(scale["dry-master"]) as master:
        if (master.format, master.subtype, master.samplerate, master.channels) != ("AIFF", "PCM_24", RATE, 2):
            raise ValueError("unexpected isolated scale format")
        for midi, member in member_names(archive).items():
            raw = archive.read(member)
            row = analyze(midi, raw)
            row["member"] = member
            if midi in NOTES:
                audio = decode(raw).astype(np.float64)/32768
                row["overlaps"] = {}
                for v in VELOCITIES:
                    event = strikes[v][midi, 0]
                    master.seek(round((event["keyOnSeconds"]-2)*RATE))
                    row["overlaps"][str(v)] = overlap(audio, master.read(6*RATE, always_2d=True))
                row["exactScaleMatches"] = [
                    dict(velocity=int(v), channel=channel, offsetFrames=entry["offsetFromCommandFrames"])
                    for v, channels in row["overlaps"].items() for channel, entry in channels.items()
                    if entry is not None and entry["differentPcm16Samples"] == 0]
            rows.append(row)
    return dict(schemaVersion=1, source=SOURCE, role="calibration", attribution=source["license"]["attribution"],
                url=source["origin"]["canonicalUrl"], inputSha256={a["id"]: a["integrity"]["sha256"]
                    for a in (*assets.values(), *controls.values())}, referenceScale=SCALE, rateHz=RATE, channels=1,
                framesPerNote=4*RATE, encoding="PCM_16",
                tools=dict(python=platform.python_version(), numpy=np.__version__, scipy=version("scipy"),
                           mido=version("mido"), soundfile=sf.__version__, libsndfile=sf.__libsndfile_version__),
                scripts={name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                         for name in ("disklavier_keys.py", "analysis.py", "disklavier.py", "disklavier_scale.py",
                                      "disklavier_dynamics.py")},
                method=dict(windowsFromFileStart=WINDOWS, background=BACKGROUND, peakFloorDb=CONFIG.peak_floor_db,
                            minimumOverBackgroundDb=MARGIN, ambiguityWithinDb=AMBIGUITY_DB,
                            guardRatio=CONFIG.guard_ratio, maxPartials=CONFIG.max_partials,
                            spectralSearch="Periodic Hann. Interpolated log peak within min(0.4 f0, 0.055 n f0) "
                                           "of n times the A440 equal-temperament frequency. A second qualifying "
                                           "peak at least 1/windowSeconds away marks ambiguity. A fundamental "
                                           "outside ±50 cents is retained without attributing it to that key.",
                            duplicateSearch="Maximum cosine similarity of the entire clip at integer sample shifts "
                                            "within the six-second MIDI cell. Left, right and arithmetic mean at "
                                            "original gain. PCM16 comparison uses nearest-even rounding."),
                uncertainty="One mono clip per pitch. No 88-note command clock. The v96 filename conflicts with "
                            "the published mezzo-forte description. Velocity, release and microphone are unknown. "
                            "Nearby modes may be unresolved. Window ranges are sensitivity checks only.",
                registers=register_summary(rows), rows=rows)


def markdown(report):
    lines = ["# Dry Disklavier keyboard coverage", "", report["attribution"], "", report["uncertainty"], "",
             "All excerpts are calibration material. Overlapping pitches were already exposed on the isolated "
             "scale. The table shows signed fundamental offsets from A440 equal temperament in cents at three "
             "file-relative windows. A missing or ambiguous observation keeps its status.", "",
             "| MIDI | 0.60–1.40 s | 0.56–0.96 s | 0.95–1.75 s | Rail samples | Closest scale waveform |",
             "| ---: | ---: | ---: | ---: | ---: | --- |"]
    for row in report["rows"]:
        values = []
        for name in WINDOWS:
            peak = row["windows"][name]["partials"][0]
            values.append(f"{peak['offsetCents']:+.2f}" if "offsetCents" in peak else peak["status"])
        matches = [(entry["cosine"], v, ch) for v, channels in row.get("overlaps", {}).items()
                   for ch, entry in channels.items() if entry is not None]
        description = "—"
        if matches:
            cosine, velocity, channel = max(matches)
            exact = row["overlaps"][velocity][channel]["differentPcm16Samples"] == 0
            description = f"v{velocity} {channel} ({cosine:.7f})" + (" exact PCM16" if exact else "")
        lines.append(f"| {row['note']} | " + " | ".join(values) + f" | {row['railSamples']} | {description} |")
    lines.extend(["", "The closest waveform column names the isolated-scale comparison. It leaves the velocity "
                  "of an excerpt unknown. The JSON preserves every velocity, channel, integer shift, residual, "
                  "individual peak and register count. No independent holdout or perceptual test was used.", ""])
    return "\n".join(lines)


def write_report(path, data, format_text):
    payload = (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)+"\n").encode()
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(payload)
    path.with_suffix(".md").write_bytes(format_text(data).encode())
    return sha256(payload).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=Path("work/acoustic-data/raw"))
    parser.add_argument("--output", type=Path, default=Path("work/acoustic-analysis/reference-disklavier-keys.json"))
    parser.add_argument("--dispersion-output", type=Path, help="also check equivalent stiffness across all three windows")
    args = parser.parse_args()
    if args.dispersion_output and (args.dispersion_output.suffix != ".json"
            or args.dispersion_output.resolve() == args.output.resolve().with_suffix(".json")):
        parser.error("use a separate JSON path for dispersion")
    data = measure(args.raw_root)
    data["command"] = ["python", "-m", "tools.acoustics.disklavier_keys",
                       "--raw-root", args.raw_root.as_posix(), "--output", args.output.as_posix()]
    if args.dispersion_output:
        data["command"].extend(["--dispersion-output", args.dispersion_output.as_posix()])
    digest = write_report(args.output, data, markdown)
    if args.dispersion_output:
        estimates = disklavier_dispersion.report(data, digest)
        write_report(args.dispersion_output, estimates, disklavier_dispersion.markdown)


if __name__ == "__main__":
    main()
