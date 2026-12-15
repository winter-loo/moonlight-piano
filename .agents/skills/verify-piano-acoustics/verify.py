"""Exercise the shipping offline renderer with isolated event files."""
import array
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import wave

fixture = Path("fixtures/physical-c4")
model = fixture / "minimal-c4.mlpiano"
events = fixture / "c4.events.csv"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(*cmd):
    return subprocess.check_output(cmd, text=True, encoding="utf8").strip()


def doctor():
    require(Path("Cargo.toml").is_file() and shutil.which("cargo"), "Run at repo root with Cargo")
    version = read("rustc", "--version")
    require(version.startswith("rustc 1.82.0 "), version)
    require("note=60" in model.read_text(encoding="utf8"), "Expected C4")
    rows = [s for s in events.read_text(encoding="utf8").splitlines() if not s.startswith("#")]
    require(rows == ["2400,note_on,60,0.82", "48000,note_off,60,0.50"], "Review changed fixture")
    return dict(revision=read("git", "rev-parse", "HEAD"), rust=version,
                status=read("git", "status", "--short"))


def rms(samples):
    return math.sqrt(sum(x*x for x in samples)/len(samples))/32767


def inspect(folder):
    report = json.loads((folder/"c4-report.json").read_bytes())
    with wave.open(str(folder/"c4-reference.wav")) as wav:
        require(wav.getparams()[:4] == (1, 2, 48000, 288000), "Unexpected WAV layout")
        raw = wav.readframes(288000)
    pcm = array.array("h", raw)
    if sys.byteorder != "little":
        pcm.byteswap()
    require(len(pcm) == 288000 and not any(pcm[:2400]), "Truncated or premature audio")
    require(0 < report["peak"] < 1 and 0 < report["rms"] < 1, "Invalid level")
    require(abs(rms(pcm)-report["rms"]) < 0.00004, "PCM/report disagreement")
    checksum = 0xcbf29ce484222325
    for byte in raw:
        checksum = ((checksum ^ byte)*0x100000001b3) & 0xffffffffffffffff
    require(report["pcmFnv1a64"] == f"{checksum:016x}", "PCM checksum mismatch")
    with (folder/"c4-energy.csv").open() as f:
        windows = list(csv.DictReader(f))
    require(len(windows) == 60 and all(math.isfinite(float(w["rms"])) for w in windows), "Bad decay series")
    return dict(attack=rms(pcm[2400:12000]), held=rms(pcm[24000:48000]),
                tail=rms(pcm[-24000:]), sha256=hashlib.sha256(raw).hexdigest())


def run():
    info = doctor()
    print(info, flush=True)
    if sys.argv[1:] == ["doctor"]:
        return
    require(not sys.argv[1:], "Expected no args or doctor")
    root = Path("work/verification")
    root.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="acoustics-", dir=root)).resolve()
    print(out, flush=True)
    (out/"source.json").write_text(json.dumps(info))
    shutil.copyfile(model, out/model.name)
    with tempfile.TemporaryDirectory(prefix="moonlight-build-") as target, (out/"commands.log").open("w") as log:
        def execute(*args):
            print(json.dumps(args), file=log, flush=True)
            subprocess.run(args, env=dict(os.environ, CARGO_TARGET_DIR=target), check=True,
                           stdout=log, stderr=subprocess.STDOUT)
        execute("cargo", "build", "-p", "moonlight-offline", "--bin", "moonlight-render")
        exe = Path(target)/"debug"/("moonlight-render.exe" if os.name == "nt" else "moonlight-render")
        results = {}
        for name in ("a", "b", "soft"):
            input_file = out/(name+".csv")
            data = events.read_bytes()
            input_file.write_bytes(data.replace(b"0.82", b"0.40") if name == "soft" else data)
            execute(str(exe), "--model", str(out/model.name), "--events", str(input_file),
                    "--sample-rate", "48000", "--block-size", "128", "--seed", "1297043278",
                    "--duration", "6", "--output-dir", str(out/name))
            results[name] = inspect(out/name)
        (out/"metrics.json").write_text(json.dumps(results, indent=2))
        for file in ("c4-reference.wav", "c4-report.json", "c4-energy.csv"):
            require((out/"a"/file).read_bytes() == (out/"b"/file).read_bytes(), file)
        require(results["a"]["attack"] > results["soft"]["attack"] > 0, "Velocity response")
        for case in results.values():
            require(case["held"] > case["tail"], "Release tail")
        execute("cargo", "test", "--release", "-p", "moonlight-dsp", "--test", "realtime_contract")
    print("PASS", results)


if __name__ == "__main__":
    run()
