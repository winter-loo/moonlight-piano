"""Measure the registered isolated bass-string axial experiment (#14)."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import runpy
from statistics import median
import subprocess

import numpy as np


GENERATOR = Path(__file__).resolve().parents[2] / "fixtures/physical-keyboard/generate.py"
RATES = (44100, 48000)
SPEEDS = (.1, .2)
SMALL = (.0001, .0002)
ENERGY_LIMIT = 1e-8
RMS_LIMIT = .05
DOUBLING_LIMIT = .01
DIAGNOSTICS = ("initialJ", "finalJ", "dissipatedJ", "maxRelativeBalanceError", "peakAxialMps", "axialHz",
               "axialLossJ", "transverseLossJ", "transferJ", "maxAxialError", "maxTransverseError")


def parameters(scale, note, lower_order=3):
    g = scale["string_geometry"](note)
    pitch = scale["stretch_and_pitch"](note)[1]
    # Match the keyboard compiler. The specified pitch is the first stiff partial.
    low, high = (n * pitch * math.sqrt((1 + g.dispersion * n*n)/(1 + g.dispersion))
                 for n in (lower_order, lower_order+1))
    return dict(note=note, lowerOrder=lower_order, lengthM=g.length_m, linearMassKgPerM=g.linear_mass_kg_per_m,
                axialRigidityN=g.axial_rigidity_n, dispersion=g.dispersion, pitchHz=pitch,
                lowHz=low, highHz=high,
                targetsHz=dict(sum=low+high, difference=high-low, axial=g.axial_fundamental_hz))


def probe(executable, p, rate, speed, route):
    inputs = (rate, p["lengthM"], p["linearMassKgPerM"], p["axialRigidityN"], p["lowHz"], p["highHz"],
              speed, route, p["lowerOrder"])
    result = subprocess.run([executable, *map(str, inputs)], capture_output=True, check=False)
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace")[:400]
        raise ValueError(f"probe exit {result.returncode}: {message}")
    count = 4*rate if route == "substeps" else rate
    if len(result.stdout) != 8*count:
        raise ValueError(f"expected {count} little-endian doubles, received {len(result.stdout)} bytes")
    samples = np.frombuffer(result.stdout, dtype="<f8")
    diagnostics = json.loads(result.stderr)
    if not isinstance(diagnostics, dict) or any(
        type(diagnostics.get(k)) not in (float, int) or not math.isfinite(diagnostics[k]) for k in DIAGNOSTICS
    ):
        raise ValueError("missing or nonfinite energy, peak or frequency diagnostic")
    if not np.isfinite(samples).all():
        raise ValueError("nonfinite axial velocity")
    return samples, {k: diagnostics[k] for k in DIAGNOSTICS}


def project(samples, targets):
    """One second of frame-end samples, using a periodic Hann at exact frequencies."""
    n = len(samples)
    window = np.hanning(n + 1)[:-1]
    weighted = samples * window
    phase = (-2j * np.pi / n) * np.arange(1, n+1)
    scale = 2 / window.sum()
    return {key: float(scale * abs(np.sum(weighted * np.exp(phase * hz)))) for key, hz in targets.items()}


def relative_rms(coarse, fine):
    if len(fine) != 4 * len(coarse):
        raise ValueError("expected a 4x finer grid")
    at_frame_ends = fine[3::4]
    denominator = np.mean(at_frame_ends**2)
    return math.sqrt(np.mean((coarse - at_frame_ends)**2)/denominator) if denominator > 0 else None


def measure_note(executable, p, rate):
    failures, runs, comparisons = [], [], []

    def run(hz, speed, route="aligned"):
        row = dict(rate=hz, speedMps=speed, route=route)
        runs.append(row)
        label = f"{hz}/{speed}/{route}"
        try:
            samples, diagnostic = probe(executable, p, hz, speed, route)
            with np.errstate(over="raise", invalid="raise", divide="raise"):
                levels = project(samples, p["targetsHz"])
            peak = float(np.max(np.abs(samples)))
            row.update(diagnostics=diagnostic, velocitySha256=sha256(samples).hexdigest(),
                       peakSampleMps=peak, projectionsMps=levels)
            initial = diagnostic["initialJ"]
            final = diagnostic["finalJ"]
            loss = diagnostic["dissipatedJ"]
            closure = (final + loss - initial)/initial if initial > 0 else None
            row["finalRelativeBalanceError"] = closure if closure is not None and math.isfinite(closure) else None
            if (row["finalRelativeBalanceError"] is None or abs(closure) > ENERGY_LIMIT
                    or min(final, loss) < 0 or not 0 <= diagnostic["maxRelativeBalanceError"] <= ENERGY_LIMIT):
                failures.append(label + "/energy")
            if (min(diagnostic["axialLossJ"], diagnostic["transverseLossJ"]) < 0
                    or not math.isclose(diagnostic["axialLossJ"] + diagnostic["transverseLossJ"], loss, rel_tol=1e-12)
                    or any(not 0 <= diagnostic[k] <= ENERGY_LIMIT for k in ("maxAxialError", "maxTransverseError"))):
                failures.append(label + "/exchange")
            if not math.isclose(diagnostic["peakAxialMps"], peak, rel_tol=1e-12):
                failures.append(label + "/peak")
            if not math.isclose(diagnostic["axialHz"], p["targetsHz"]["axial"], rel_tol=1e-12):
                failures.append(label + "/axial-frequency")
            if route == "aligned":
                for name in ("sum", "difference"):
                    if levels[name] <= 0:
                        failures.append(label + "/" + name)
            elif peak != 0 or diagnostic["peakAxialMps"] != 0:
                failures.append(label + "/control-motion")
            return samples
        except (ValueError, ArithmeticError) as error:
            row["error"] = str(error)
            failures.append(label + "/invalid-probe")
            return None

    for speed in SPEEDS:
        coarse, fine = run(rate, speed), run(4*rate, speed)
        error = None
        if coarse is not None and fine is not None:
            with np.errstate(over="ignore", invalid="ignore"):
                value = relative_rms(coarse, fine)
            if value is not None and math.isfinite(value):
                error = value
        del coarse, fine
        if error is None or error > RMS_LIMIT:
            failures.append(f"{speed}/relative-rms")
        comparisons.append(dict(speedMps=speed, relativeRms=error))
    for route in ("disabled", "orthogonal"):
        run(rate, .2, route)
    for speed in SMALL:
        run(rate, speed)
    ratios = {}
    for name in ("sum", "difference"):
        low, high = [r.get("projectionsMps", {}).get(name) for r in runs[-2:]]
        ratio = high/low if low and high is not None else None
        if ratio is None or not math.isfinite(ratio) or not 4*(1-DOUBLING_LIMIT) <= ratio <= 4*(1+DOUBLING_LIMIT):
            failures.append("small-velocity-doubling/" + name)
        ratios[name] = ratio if ratio is not None and math.isfinite(ratio) else None
    return dict(**p, rate=rate, runs=runs, comparisons=comparisons, doublingRatios=ratios, failures=failures)


def summarize(cases, rate):
    subset = [c for c in cases if c["rate"] == rate]
    errors = [(r["relativeRms"], c["note"], r["speedMps"]) for c in subset for r in c["comparisons"]]
    valid = [e for e in errors if e[0] is not None]
    worst = max(valid) if valid else None
    balances = [r["diagnostics"]["maxRelativeBalanceError"] for c in subset for r in c["runs"] if "diagnostics" in r]
    return dict(rate=rate, comparisons=len(errors), unavailable=len(errors)-len(valid),
                overLimit=sum(v > RMS_LIMIT for v, _, _ in valid),
                medianRelativeRms=median(v for v, _, _ in valid) if valid else None,
                worst=dict(relativeRms=worst[0], note=worst[1], speedMps=worst[2]) if worst else None,
                maxRelativeBalanceError=max(balances, default=None),
                failedNotes=[c["note"] for c in subset if c["failures"]])


def measure(executable):
    executable = executable.resolve(strict=True)
    probe_hash = sha256(executable.read_bytes()).hexdigest()
    generator_hash = sha256(GENERATOR.read_bytes()).hexdigest()
    scale = runpy.run_path(str(GENERATOR))
    cases = [measure_note(executable, parameters(scale, note), rate) for rate in RATES for note in range(21, 52)]
    failures = [f"{c['note']}/{c['rate']}/{failure}" for c in cases for failure in c["failures"]]
    if probe_hash != sha256(executable.read_bytes()).hexdigest() or generator_hash != sha256(GENERATOR.read_bytes()).hexdigest():
        failures.append("probe-or-generator-changed")
    return dict(schemaVersion=2, probeSha256=probe_hash, generatorSha256=generator_hash,
                analysisSha256=sha256(Path(__file__).read_bytes()).hexdigest(), numpy=np.__version__,
                seconds=1, stepsPerFrame=4, fineRateFactor=4, energyLimit=ENERGY_LIMIT, relativeRmsLimit=RMS_LIMIT,
                doublingRelativeLimit=DOUBLING_LIMIT, projection="periodic Hann, 2/sum(window), frame ends",
                alignment="fine[3::4], full duration, reference RMS denominator",
                summary=[summarize(cases, rate) for rate in RATES], cases=cases, failures=failures, passed=not failures)


def markdown(report):
    verdict = "passed" if report["passed"] else "failed"
    lines = ["# Isolated axial-mode experiment", "", f"The registered engineering checks **{verdict}**.", "",
             "Each comparison uses the full second of axial velocity and the matching frame ends of the 4× grid.",
             "Each base rate covers 31 notes at 0.1 and 0.2 m/s. The error is normalized by the fine-grid RMS.", "",
             "| Hz | Comparisons | Above 5% | Missing | Median | Worst | MIDI | Speed (m/s) | Max energy error |",
             "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    def fmt(value, style):
        return "—" if value is None else format(value, style)
    for r in report["summary"]:
        worst = r["worst"] or {}
        lines.append(f"| {r['rate']} | {r['comparisons']} | {r['overLimit']} | {r['unavailable']} | "
                     f"{fmt(r['medianRelativeRms'], '.4%')} | {fmt(worst.get('relativeRms'), '.4%')} | "
                     f"{worst.get('note', '—')} | {worst.get('speedMps', '—')} | "
                     f"{fmt(r['maxRelativeBalanceError'], '.3g')} |")
    lines += ["", "The JSON retains each run, energy diagnostics, Hann projections in m/s, control measurements, "
              "small-amplitude ratios and every relative error.",
              "Grid agreement alone cannot establish alias safety, audibility or real-time performance.", ""]
    if report["failures"]:
        lines += ["## Failed checks", "", *["- " + item for item in report["failures"]], ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix != ".json":
        parser.error("expected a .json output path")
    report = measure(args.probe)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes((json.dumps(report, indent=2, allow_nan=False) + "\n").encode())
    args.output.with_suffix(".md").write_bytes(markdown(report).encode())
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
