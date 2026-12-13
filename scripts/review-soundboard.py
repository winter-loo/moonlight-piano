"""Render the identical octave score through a connected and disconnected bridge."""
import argparse
import array
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import wave


ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "fixtures/physical-octave/board-octave.mlpiano"
SCORE = MODEL.with_name("gestures.events.csv")


def stereo(path, rate, duration):
    with wave.open(str(path), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getnframes()) != (2, 2, rate, round(duration*rate)):
            raise ValueError("unexpected stereo PCM16 format or frame count")
        pcm = array.array("h", audio.readframes(audio.getnframes()))
        if sys.byteorder != "little":
            pcm.byteswap()
    return pcm


def rms(values, count):
    return math.sqrt(sum(v*v for v in values) / count) / 32767


def render(output, renderer, rate, connected):
    directory = output / str(rate) / ("connected" if connected else "disconnected")
    events = [f"0,board_coupling,0,{int(connected)}"]
    for line in SCORE.read_text().splitlines():
        if line and not line.startswith("#"):
            frame, payload = line.split(",", 1)
            events.append(f"{round(int(frame)*rate/48000)},{payload}")
    return bounce(directory, renderer, rate, 5, events)


def bounce(directory, renderer, rate, duration, events):
    directory.mkdir(parents=True, exist_ok=True)
    csv = directory / "gestures.events.csv"
    csv.write_text("\n".join(events) + "\n", encoding="utf8")
    subprocess.run([str(renderer), "--model", str(MODEL), "--events", str(csv),
                    "--sample-rate", str(rate), "--duration", str(duration), "--block-size", "128",
                    "--seed", "17", "--output-dir", str(directory)], check=True)
    wav = directory / "octave-reference.wav"
    pcm = stereo(wav, rate, duration)
    side = rms(((l-r)/2 for l, r in zip(pcm[::2], pcm[1::2])), len(pcm)//2)
    return pcm, {
        "sha256": hashlib.sha256(wav.read_bytes()).hexdigest(),
        "stereoSideRms": side,
        "peak": max(map(abs, pcm)) / 32767,
        "rms": rms(pcm, len(pcm)),
    }


def review_resonance(output, renderer, rate, preset):
    def render_gesture(name, gesture):
        driver, receiver = gesture.get("driverNote", preset["driverNote"]), preset["receiverNote"]
        events = [(preset["strikeSeconds"], "note_on", driver, preset["velocity"]),
                  (preset["releaseSeconds"], "note_off", driver, preset["releaseVelocity"])]
        if gesture["hold"]:
            down = "note_on" if "receiverVelocity" in gesture else "silent_key_down"
            events.extend([(preset["silentDownSeconds"], down, receiver, gesture.get("receiverVelocity", 0)),
                           (gesture.get("silentUpSeconds", preset["silentUpSeconds"]), "note_off", receiver, 0.5)])
        events.extend((t, "sostenuto", 0, position) for t, position in gesture.get("latch", []))
        events.extend((t, "una_corda", 0, position) for t, position in gesture.get("shift", []))
        events.extend((t, "sustain", 0, position) for t, position in gesture["pedal"])
        score = [f"{round(t*rate)},{kind},{note},{v}" for t, kind, note, v in sorted(events, key=lambda e: e[0])]
        return bounce(output/str(rate)/name, renderer, rate, preset["durationSeconds"], score)

    observations = {}
    tails = {}
    dry_pcm = None
    for name in ["damped", *(key for key in preset["gestures"] if key != "damped")]:
        gesture = preset["gestures"][name]
        pcm, metrics = render_gesture(name, gesture)
        # The same key has already been released in every arm. All scripted flutter
        # movements have finished, and the common final pedal-up has not happened.
        if name == "damped":
            dry_pcm = pcm
        tail = pcm[2*round(0.75*rate):2*round(1.45*rate)]
        metrics["tailRms"] = rms(tail, len(tail))
        metrics["peakDifferenceFromDampedPcm16Steps"] = max(abs(a-b) for a,b in zip(pcm,dry_pcm))
        metrics["differenceFromDampedRms"] = rms((a-b for a,b in zip(pcm,dry_pcm)),len(pcm))
        observations[name] = metrics
        if name == "threePedals":
            metrics["withoutController"] = {}
            for field, controller in [("pedal", "sustain"), ("latch", "sostenuto"), ("shift", "unaCorda")]:
                comparison, control = render_gesture(f"{name}-without-{controller}", {**gesture, field: []})
                peak_delta = max(abs(a-b) for a,b in zip(pcm, comparison))
                if peak_delta == 0:
                    raise ValueError(f"{controller} had no effect on the three-pedal score at {rate} Hz")
                metrics["withoutController"][controller] = {"sha256": control["sha256"], "peakDifferencePcm16Steps": peak_delta}
        tails[name] = tail
    for name, tail in tails.items():
        delta = rms((a-b for a,b in zip(tail,tails["damped"])),len(tail))
        observations[name]["tailDifferenceFromDampedRms"] = delta
    if observations["silentHold"]["tailDifferenceFromDampedRms"] == 0:
        raise ValueError(f"Silent hold vanished in the PCM16 release tail at {rate} Hz")
    if not all(0 < obs["peak"] < 1 for obs in observations.values()):
        raise ValueError("silent or clipped pedal gesture")
    if observations["sostenuto"]["sha256"] != observations["silentHold"]["sha256"]:
        raise ValueError("Sostenuto did not preserve the silently held receiver through release")
    distinct = [obs["sha256"] for name, obs in observations.items() if name != "sostenuto"]
    if len(set(distinct)) != len(distinct):
        raise ValueError("two pedal gestures have identical stereo output")
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"work/board-review")
    output = parser.parse_args().output.resolve()
    subprocess.run(["cargo", "build", "--release", "-p", "moonlight-offline"], cwd=ROOT, check=True)
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT/"target")).resolve()
    renderer = target/"release"/("moonlight-render.exe" if sys.platform == "win32" else "moonlight-render")
    report = {"modelSha256": hashlib.sha256(MODEL.read_text().encode()).hexdigest(),
              "eventScoreSha256": hashlib.sha256(SCORE.read_text().encode()).hexdigest(), "rates": {}}
    gesture_file = ROOT/"lib/audio/resonance-gestures.json"
    gestures = json.loads(gesture_file.read_text(encoding="utf8"))
    resonance = {"modelSha256":report["modelSha256"], "gestureSha256":hashlib.sha256(gesture_file.read_text().encode()).hexdigest(),
                 "tailWindowSeconds":[0.75,1.45], "rates":{}}
    for rate in (44100, 48000):
        resonance["rates"][str(rate)] = review_resonance(output/"resonance", renderer, rate, gestures)
        wet, on = render(output, renderer, rate, True)
        dry, off = render(output, renderer, rate, False)
        delta = rms((x-y for x, y in zip(wet, dry)), len(wet))
        if not (off["stereoSideRms"] == 0 and on["stereoSideRms"] > 0 and delta > 0 and 0 < max(on["peak"],off["peak"]) < 1):
            raise ValueError(f"bridge comparison failed at {rate} Hz")
        report["rates"][str(rate)] = {"connected": on, "disconnected": off, "differenceRms": delta}
    (output / "resonance-review.json").write_text(json.dumps(resonance, indent=2) + "\n", encoding="utf8")
    (output / "board-review.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
