"""Private preregistration for one §18.3 instrument, before any paired sessions."""

import hashlib
import json
import math
import re
from pathlib import Path

import numpy as np
import soundfile as sf

from .listening_blind import TASKS, fixed_gain_sources
from .listening_gain import file_hash
from .listening_midi import DEFAULT_OUTPUT


PIANOS = ("concert-grand", "studio-warm", "bright-upright")
MODES = ("playback", "playing")
METHOD = "paired-participant-median-sign-v1"
SETTINGS = ("tuning", "velocityMap", "pedalMap", "microphones", "room", "hostVersion")
CANDIDATE = ("packId", "packSha256", "commit", *SETTINGS)
REFERENCE = ("version", "instrument", "preset", "licenseRecord", *SETTINGS)


def require(ok, context):
    if not ok:
        raise ValueError(context)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def read(path: Path, expected):
    data = path.read_bytes()
    require(digest(data) == expected, f"changed file: {path.name}")
    return json.loads(data, object_pairs_hook=unique, parse_constant=reject_nonfinite)


def reject_nonfinite(token):
    raise ValueError(f"nonfinite number: {token}")


def write(path, obj):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def template(choice, series, registration=DEFAULT_OUTPUT):
    return {
        "instrument": choice,
        "moonlight": dict.fromkeys(CANDIDATE, ""),
        "pianoteq": dict.fromkeys(REFERENCE, ""),
        "moonlightArm": "",
        "levelsSha256": file_hash(series / "levels.json"),
        "midiManifestSha256": file_hash(registration / "manifest.json"),
        "dryCaptureComparison": "",
        "silentKeyEvidence": {"first": "", "second": ""},
        "playingProtocol": "",
        "participants": {},
        "tasks": {
            name: {
                "instructions": "", "scale": {"low": None, "high": None, "lowAnchor": "", "highAnchor": ""},
                "margin": None, "rationale": "", "repetitions": dict.fromkeys(MODES),
                "method": "", "confidence": None,
            }
            for name in TASKS
        },
    }


def validate_task(name, task):
    scale = task["scale"]
    low, high = scale["low"], scale["high"]
    require(number(low) and number(high) and low < high and math.isfinite(high - low), f"{name}: invalid scale")
    require(text(scale["lowAnchor"]) and text(scale["highAnchor"])
            and scale["lowAnchor"].strip() != scale["highAnchor"].strip(), f"{name}: distinct anchors required")
    require(text(task["instructions"]) and text(task["rationale"]), f"{name}: task and perceptual basis required")
    require(number(task["margin"]) and 0 < task["margin"] < high - low, f"{name}: uninformative margin")
    counts = task["repetitions"]
    require(set(counts) == set(MODES) and all(type(n) is int and n > 0 for n in counts.values()),
            f"{name}: positive playback and playing counts required")
    require(task["method"] == METHOD and number(task["confidence"]) and 0 < task["confidence"] < 1,
            f"{name}: unsupported uncertainty rule")


def validate_panel(panel):
    require(isinstance(panel, dict) and panel, "empty participant roster")
    require(len({i.casefold() for i in panel}) == len(panel), "colliding participant identifiers")
    for label, person in panel.items():
        require(re.fullmatch("[a-z0-9][a-z0-9_-]*", label), "use lowercase anonymous identifiers")
        require(person["role"] in ("pianist", "producer") and text(person["playbackDevice"]),
                f"{label}: missing role or playback device")
        if person["role"] == "pianist":
            require(text(person["controller"]) and text(person["pedal"]), f"{label}: missing playing equipment")
    require(any(p["role"] == "pianist" for p in panel.values()), "no paired players")


def audio_digest(path, rate, channels, frames, *, allow_silence):
    pcm = hashlib.sha256()
    audible = False
    with sf.SoundFile(path) as source:
        require((source.samplerate, source.channels, len(source), source.subtype)
                == (rate, channels, frames, "FLOAT"), f"incorrect fixed-gain format: {path.name}")
        for block in source.blocks(blocksize=65536, dtype="float32", always_2d=True):
            require(np.isfinite(block).all() and np.max(np.abs(block)) < 1, "invalid fixed-gain samples")
            audible |= bool(np.any(block))
            block[block == 0] = 0.
            pcm.update(block.astype("<f4", copy=False).tobytes())
    require(audible or allow_silence, f"silent stimulus: {path.name}")
    return pcm.hexdigest()


def validate_levels(protocol, series, registration):
    manifest = read(registration / "manifest.json", protocol["midiManifestSha256"])
    clips = {"gain-anchor.mid", *(clip + ".mid" for group in TASKS.values() for clip in group)}
    require(len(manifest["files"]) == len(clips) and {e["file"] for e in manifest["files"]} == clips,
            "wrong or duplicate MIDI stimuli")
    for entry in manifest["files"]:
        require(file_hash(registration / entry["file"]) == entry["sha256"], "changed MIDI stimulus")
    records, (rate, channels), data = fixed_gain_sources(series, registration)
    require(digest(data) == protocol["levelsSha256"], "changed level calibration")
    arms = json.loads(data, object_pairs_hook=unique, parse_constant=reject_nonfinite)["arms"]
    require(set(arms) == {"first", "second"} and rate in (44100, 48000) and channels in (1, 2),
            "invalid recording format")
    signals = {"first": {}, "second": {}}
    for arm in ("first", "second"):
        group = arms[arm]
        calibration = group["calibration"]
        target = calibration["targetLufs"]
        gain = calibration["gainLinear"]
        require(all(number(calibration[k]) for k in ("gainDb", "gainLinear", "targetLufs", "adjustedAnchorLufs"))
                and -70 < target < 0 and target == arms["first"]["calibration"]["targetLufs"]
                and abs(calibration["adjustedAnchorLufs"] - target) <= .01
                and gain > 0 and math.isclose(20 * math.log10(gain), calibration["gainDb"], abs_tol=1e-10),
                f"{arm}: inconsistent fixed gain or target")
        for name, row in records[arm].items():
            path = series / arm / Path(name).with_suffix(".wav")
            require(file_hash(path) == row["outputSha256"], f"{arm}: changed fixed-gain clip {name}")
            receiver_only = name == "resonance-receiver-only.mid"
            pcm = audio_digest(path, rate, channels, row["frames"], allow_silence=receiver_only)
            if not receiver_only:
                signals[arm][name] = pcm
                if arm == "second":
                    require(signals["first"][name] != pcm, f"identical signals in both arms: {name}")
    return {arm: digest(json.dumps(files, sort_keys=True).encode()) for arm, files in signals.items()}


def preflight(root, choice, pin, registration=DEFAULT_OUTPUT):
    require(choice in PIANOS, "unknown instrument")
    protocol = read(root / "protocol.json", pin)
    require(protocol["instrument"] == choice and protocol["moonlightArm"] in ("first", "second"),
            "wrong instrument or missing arm assignment")
    for label, keys in (("moonlight", CANDIDATE), ("pianoteq", REFERENCE)):
        require(all(text(protocol[label][k]) for k in keys), f"{label}: incomplete settings")
    require(re.fullmatch("[0-9a-f]{40}", protocol["moonlight"]["commit"])
            and re.fullmatch("[0-9a-f]{64}", protocol["moonlight"]["packSha256"]), "invalid candidate identity")
    require(text(protocol["dryCaptureComparison"]) and text(protocol["playingProtocol"]),
            "missing capture comparison or paired playing procedure")
    require(all(text(protocol["silentKeyEvidence"][arm]) for arm in ("first", "second")),
            "document damper lift and absence of an audible strike on both arms")
    require(set(protocol["tasks"]) == set(TASKS), "exactly six tasks required")
    for name, task in protocol["tasks"].items():
        validate_task(name, task)
    validate_panel(protocol["participants"])
    fingerprints = validate_levels(protocol, root / "series", registration)
    return dict(protocol, pcmSha256=fingerprints)
