"""Compare generated pair frequencies with frozen dry calibration observations."""
import argparse
from hashlib import sha256
from itertools import combinations
import json
import math
from pathlib import Path
import runpy

import numpy as np

from . import bass_axial as axial, bass_combinations as recorded, bass_folding as folding


def closest_peak(samples, hz):
    # One second gives 1 Hz bins. Only a strict local maximum can be a match.
    y = np.abs(np.fft.rfft(samples * np.hanning(len(samples))))
    candidates = [i for i in range(math.ceil(hz-2), math.floor(hz+2)+1)
                  if y[i-1] < y[i] > y[i+1]]
    return min(candidates, key=lambda j: (abs(j-hz), -y[j]), default=None)


def trial(exe, p, rate):
    failures, runs = [], {}
    samples = {}
    for name, hz, route in (("base", rate, "aligned"), ("fine", 4*rate, "aligned"),
                            ("taps", rate, "substeps"), ("disabled", rate, "disabled"),
                            ("orthogonal", rate, "orthogonal")):
        v, ledger = axial.probe(exe, p, hz, .2, route)
        runs[name] = dict(velocitySha256=sha256(v).hexdigest(), diagnostics=ledger)
        samples[name] = v
        if (ledger["initialJ"] <= 0 or min(ledger["finalJ"], ledger["axialLossJ"], ledger["transverseLossJ"]) < 0
                or any(not 0 <= ledger[k] <= axial.ENERGY_LIMIT
                       for k in ("maxRelativeBalanceError", "maxAxialError", "maxTransverseError"))):
            failures.append(name + "/energy")
        if route in ("disabled", "orthogonal") and (np.any(v) or ledger["peakAxialMps"]):
            failures.append(name + "/control")
    base, fine, taps = (samples[k] for k in ("base", "fine", "taps"))
    if taps[3::4].tobytes() != base.tobytes():
        failures.append("tap-alignment")
    rms = axial.relative_rms(base, fine)
    if rms is None or not math.isfinite(rms) or rms > axial.RMS_LIMIT:
        failures.append("grid-error")
    spectral = {}
    for name in ("fine", "taps"):
        spectral[name] = {}
        for window in folding.WINDOWS:
            data = folding.decompose(samples[name], rate, window, p["targetsHz"])
            spectral[name][window] = data
            if data["identityRelativeL2"] > folding.TOLERANCE:
                failures.append(f"{name}/{window}/identity")
    prediction = p["targetsHz"]["sum"]
    peak = closest_peak(base, prediction)
    if peak is None:
        failures.append("no-sum-peak")
    return dict(rate=rate, runs=runs, relativeRms=rms, peakHz=peak,
                peakOffsetHz=peak-prediction if peak is not None else None, spectra=spectral, failures=failures)


def offsets(model, observed, model_first, recorded_first):
    if model is None:
        return dict(rawHz=None, normalizedHz=None, rawMatch=False, normalizedMatch=False)
    raw = model - observed
    normalized = model*recorded_first/model_first - observed
    return dict(rawHz=raw, normalizedHz=normalized, rawMatch=abs(raw) <= 2*recorded.BIN,
                normalizedMatch=abs(normalized) <= 2*recorded.BIN)


def compare(params, trials, report):
    note, order = params["note"], params["lowerOrder"]
    group = next(g for g in report["summary"]["groups"] if g["note"] == note
                 and g["order"] == order and g["kind"] == "sum")
    comparisons = []
    for w in report["windows"]:
        if w["note"] != note:
            continue
        line = next(row for row in w["lines"] if row["order"] == order and row["kind"] == "sum")
        if line["failures"]:
            continue
        parents = {int(i): v["centerHz"] for i, v in w["parents"].items()}
        alternatives = {f"{i}+{j}": parents[i]+parents[j] for i, j in combinations(sorted(parents), 2)
                        if j-i > 1}
        target = line["target"]
        alternate = recorded.nearest(target["centerHz"], alternatives) if alternatives else None
        first = parents[1]
        observed = target["peakHz"]
        comparisons.append(dict(velocity=w["velocity"], detector=w["detector"], shiftSeconds=w["shiftSeconds"],
                                measuredFirstHz=first, measuredSumHz=target["centerHz"], peakHz=observed,
                                otherSum=alternate, geometry=offsets(params["targetsHz"]["sum"], observed,
                                                                    params["pitchHz"], first),
                                modeled=[dict(rate=t["rate"], **offsets(t["peakHz"], observed,
                                                                      params["pitchHz"], first)) for t in trials]))
    def match(kind, field):
        if not group["followUp"]:
            return None
        if not comparisons or {t["rate"] for t in trials} != set(axial.RATES):
            return False
        if kind == "geometry":
            return all(c["geometry"][field] for c in comparisons)
        return all(result[field] for c in comparisons for result in c["modeled"])
    return dict(followUp=group["followUp"], rawMatch=match("modeled", "rawMatch"),
                normalizedMatch=match("modeled", "normalizedMatch"),
                predictedMatch=match("geometry", "rawMatch"), predictedNormalizedMatch=match("geometry", "normalizedMatch"),
                comparisons=comparisons)


def pack_parameters(scale, anchors):
    pack = scale["model"](anchors).encode("ascii")
    if anchors is None and pack != axial.GENERATOR.with_name("full-keyboard.mlpiano").read_bytes():
        raise ValueError("default pack changed")
    tuning = None
    stiffness = {}
    for line in pack.decode("ascii").splitlines():
        if line.startswith("unloaded_tuning_cents="):
            tuning = [float(c) for c in line.split("=")[1].split(",")]
        elif line.startswith("string="):
            fields = line.split("=")[1].split(",")
            stiffness[int(fields[0])] = float(fields[2])
    if tuning is None or len(tuning) != 88 or set(stiffness) != set(range(21, 109)):
        raise ValueError("incomplete scale")
    return sha256(pack).hexdigest(), tuning, stiffness


def experiment(exe, scale, report, anchors, unloaded):
    pack_hash, offsets_cents, fitted = pack_parameters(scale, anchors)
    model = []
    for note in recorded.NOTES:
        for order in recorded.ORDERS:
            params = axial.parameters(scale, note, order)
            if unloaded:
                cents = (note-69)*100 + offsets_cents[note-21]
                params["pitchHz"] = 440 * 2**(cents/1200)
            if anchors is not None:
                params["dispersion"] = fitted[note]
            pitch, b = params["pitchHz"], params["dispersion"]
            low, high = (n * pitch * math.sqrt((1 + b*n*n)/(1 + b)) for n in (order, order+1))
            params.update(lowHz=low, highHz=high)
            params["targetsHz"].update(sum=low+high, difference=high-low)
            trials = [trial(exe, params, rate) for rate in axial.RATES]
            model.append(dict(parameters=params, trials=trials, **compare(params, trials, report)))
    return dict(packSha256=pack_hash, experiments=model, unloaded=unloaded, measuredB=anchors is not None,
                checksFailed=sum(bool(t["failures"]) for x in model for t in x["trials"]),
                nonMatchingCandidates=sum(x["rawMatch"] is False for x in model))


def measure(exe, raw):
    report = recorded.measure(raw)
    scale = runpy.run_path(str(axial.GENERATOR))
    path = axial.GENERATOR.with_name("disklavier-dispersion.json")
    calibration = json.loads(path.read_bytes())
    if calibration["measurementSha256"] != recorded.FIT:
        raise ValueError("dispersion anchors refer to different recordings")
    anchors = {int(key): b for key, b in calibration["anchors"].items()}
    cells = [experiment(exe, scale, report, profile, unloaded)
             for profile in (None, anchors) for unloaded in (False, True)]
    return dict(schemaVersion=2, cells=cells, speedMps=.2, matchingToleranceHz=2*recorded.BIN,
                checksFailed=sum(c["checksFailed"] for c in cells),
                nonMatchingCandidates=sum(c["nonMatchingCandidates"] for c in cells),
                recorded=report, probeSha256=sha256(exe.read_bytes()).hexdigest(),
                sourceSha256={p.name: sha256(p.read_bytes()).hexdigest() for p in
                              (path, axial.GENERATOR, Path(__file__), Path(axial.__file__), Path(folding.__file__))})


def markdown(result):
    lines = [recorded.markdown(result["recorded"]), "## Isolated model checks", "",
             "A match requires every passing recorded window at both rates. "
             "Pitch normalization and the geometric prediction are separate diagnostics. "
             "Velocity 80 on MIDI 24 supplied a dispersion anchor. MIDI 28 is interpolated.", "",
             "| First partial | Dispersion | MIDI | Pair | Raw peak | Normalized peak | Raw prediction | "
             "Normalized prediction | Worst raw peak error (Hz) |",
             "| --- | --- | ---: | --- | --- | --- | --- | --- | ---: |"]
    for cell in result["cells"]:
        for entry in cell["experiments"]:
            if not entry["followUp"]:
                continue
            p = entry["parameters"]
            n = p["lowerOrder"]
            errors = [m["rawHz"] for c in entry["comparisons"] for m in c["modeled"]]
            worst = f"{max(map(abs, errors)):.3f}" if errors and None not in errors else "unavailable"
            flags = ["yes" if entry[k] else "no" for k in
                     ("rawMatch", "normalizedMatch", "predictedMatch", "predictedNormalizedMatch")]
            lines.append(f"| {'unloaded' if cell['unloaded'] else 'nominal'} | "
                         f"{'anchors' if cell['measuredB'] else 'geometry'} | {p['note']} | {n}, {n+1} | "
                         + " | ".join(flags) + f" | {worst} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--probe", type=Path, required=True)
    cli.add_argument("--raw", type=Path, default=recorded.ROOT / "work/acoustic-data/raw" / recorded.SOURCE)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    if args.output.suffix != ".json":
        cli.error("expected .json output")
    result = measure(args.probe.resolve(strict=True), args.raw)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes((json.dumps(result, indent=2, allow_nan=False)+"\n").encode())
    args.output.with_suffix(".md").write_bytes(markdown(result).encode())
    print("Numerical cases with failures", result["checksFailed"])
    print("Follow-up groups outside raw tolerance", result["nonMatchingCandidates"])
    raise SystemExit(int(bool(result["checksFailed"] or result["nonMatchingCandidates"])))
