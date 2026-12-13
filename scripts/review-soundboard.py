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


def stereo(path, rate):
    with wave.open(str(path), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getnframes()) != (2, 2, rate, 5*rate):
            raise ValueError("expected five seconds of stereo PCM16")
        pcm = array.array("h", audio.readframes(audio.getnframes()))
        if sys.byteorder != "little":
            pcm.byteswap()
    return pcm


def rms(values, count):
    return math.sqrt(sum(v*v for v in values) / count) / 32767


def render(output, renderer, rate, connected):
    directory = output / str(rate) / ("connected" if connected else "disconnected")
    directory.mkdir(parents=True, exist_ok=True)
    events = [f"0,board_coupling,0,{int(connected)}"]
    for line in SCORE.read_text().splitlines():
        if line and not line.startswith("#"):
            frame, payload = line.split(",", 1)
            events.append(f"{round(int(frame)*rate/48000)},{payload}")
    csv = directory / "gestures.events.csv"
    csv.write_text("\n".join(events) + "\n", encoding="utf8")
    subprocess.run([str(renderer), "--model", str(MODEL), "--events", str(csv),
                    "--sample-rate", str(rate), "--duration", "5", "--block-size", "128",
                    "--seed", "17", "--output-dir", str(directory)], check=True)
    wav = directory / "octave-reference.wav"
    pcm = stereo(wav, rate)
    side = rms(((l-r)/2 for l, r in zip(pcm[::2], pcm[1::2])), len(pcm)//2)
    return pcm, {
        "sha256": hashlib.sha256(wav.read_bytes()).hexdigest(),
        "stereoSideRms": side,
        "peak": max(map(abs, pcm)) / 32767,
        "rms": rms(pcm, len(pcm)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"work/board-review")
    output = parser.parse_args().output.resolve()
    subprocess.run(["cargo", "build", "--release", "-p", "moonlight-offline"], cwd=ROOT, check=True)
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT/"target")).resolve()
    renderer = target/"release"/("moonlight-render.exe" if sys.platform == "win32" else "moonlight-render")
    report = {"modelSha256": hashlib.sha256(MODEL.read_text().encode()).hexdigest(),
              "eventScoreSha256": hashlib.sha256(SCORE.read_text().encode()).hexdigest(), "rates": {}}
    for rate in (44100, 48000):
        wet, on = render(output, renderer, rate, True)
        dry, off = render(output, renderer, rate, False)
        delta = rms((x-y for x, y in zip(wet, dry)), len(wet))
        if not (off["stereoSideRms"] == 0 and on["stereoSideRms"] > 0 and delta > 0 and 0 < max(on["peak"],off["peak"]) < 1):
            raise ValueError(f"bridge comparison failed at {rate} Hz")
        report["rates"][str(rate)] = {"connected": on, "disconnected": off, "differenceRms": delta}
    (output / "board-review.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
