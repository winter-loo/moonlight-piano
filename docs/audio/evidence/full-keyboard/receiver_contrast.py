"""Measure the synthetic keyboard's receiver contrast. Run from the repository root."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
import soundfile as sf

PACK = Path("fixtures/physical-keyboard/full-keyboard.mlpiano")
ANALYZER = "32b2b66b5b7333117012d11aebfd053f3bbe4755:tools/acoustics/receiver.py"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def render(exe, folder, rate, driver, receiver, connected, held):
    path = folder / f"{rate}-{driver}-{receiver}-{int(connected)}-{int(held)}"
    path.mkdir()
    score = path / "score.csv"
    lines = [f"0,board_coupling,0,{int(connected)}", "0,sustain,0,0"]
    if held:
        lines.append(f"{rate//50},silent_key_down,{receiver},0")
    lines.extend([f"{rate//10},note_on,{driver},0.78", f"{rate*35//100},note_off,{driver},0.7"])
    score.write_bytes(("\n".join(lines)+"\n").encode("ascii"))
    subprocess.run([exe, "--model", PACK, "--events", score, "--float-reference",
                    "--duration", "1.5", "--sample-rate", str(rate), "--block-size", "128",
                    "--seed", "17", "--output-dir", path], check=True, stdout=subprocess.DEVNULL)
    wav = path / "keyboard-float.wav"
    audio, actual_rate = sf.read(wav, always_2d=True)
    if actual_rate != rate or audio.shape != (rate*3//2, 2) or not np.isfinite(audio).all():
        raise ValueError("invalid stereo render")
    return audio, dict(events=lines, scoreSha256=digest(score), floatWavSha256=digest(wav))


def measure(analyzer, exe, folder, rate, driver, receiver, connected):
    args = exe, folder, rate, driver, receiver, connected
    dry, a = render(*args, False)
    held, b = render(*args, True)
    if not np.any(dry) or not np.any(held):
        raise ValueError("silent driver")
    if not connected and not np.array_equal(held, dry):
        raise ValueError("disconnected keys changed output")
    target = 440 * 2 ** ((receiver - 69) / 12)
    window = rate, target, .75, 1.45, .45*rate
    levels = analyzer.receiver_windows(held, dry, *window)
    residual = analyzer.receiver_windows(held - dry, None, *window)
    rows = []
    for ref, delta in zip(levels["windows"], residual["windows"], strict=True):
        rows.append(dict(shiftMs=ref["shiftMs"], restingDbfs=ref["reference"]["pooledDbfs"],
                         heldDbfs=ref["changed"]["pooledDbfs"], levelChangeDb=ref["differenceDb"],
                         residualDbfs=delta["changed"]["pooledDbfs"]))
    return dict(rate=rate, driver=driver, receiver=receiver, connected=connected, targetHz=target,
                resting=a, held=b, identicalSamples=np.array_equal(dry, held), windows=rows)


def main(exe, output):
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        source = folder / "receiver.py"
        source.write_bytes(subprocess.check_output(["git", "show", ANALYZER]))
        spec = importlib.util.spec_from_file_location("receiver", source)
        analyzer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(analyzer)
        results = dict(role="synthetic-development", packSha256=digest(PACK),
                       rendererSha256=digest(exe), analyzer=ANALYZER, analyzerSha256=digest(source),
                       scriptSha256=sha256(Path(__file__).read_text(encoding="utf8").encode()).hexdigest(),
                       cases=[])
        for rate in (44100, 48000):
            for driver, receiver, connected in [(60, 72, False), (60, 72, True), (48, 60, True), (55, 74, True)]:
                case = measure(analyzer, exe, folder, rate, driver, receiver, connected)
                print(rate, driver, receiver, connected, case["windows"][1], flush=True)
                results["cases"].append(case)
        with output.open("x", encoding="utf8", newline="\n") as f:
            json.dump(results, f, indent=2, allow_nan=False)
            f.write("\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
