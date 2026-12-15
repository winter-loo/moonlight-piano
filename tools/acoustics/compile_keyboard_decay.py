"""Compile and test a development-only loss correction for the 88-key instrument."""
import argparse
import json
from pathlib import Path

from .keyboard_decay import ALIGNMENTS, FIT, PACK_ID, compare, compile_pack, measurements
from .keyboard_replay import BASE_PACK, ROOT, SOURCE, calibration, digest, replay, write_report


def write_pack(path, text):
    data = text.encode("ascii")
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"{path.name} differs from this trial, select a new output directory")
    else:
        path.write_bytes(data)


def fit(folder, reference, control):
    base = folder / "bundled.mlpiano"
    if digest(base) != control["identity"]["pack"]:
        raise ValueError("baseline measurements refer to another instrument")
    original = measurements(reference, control)
    parameters, report = compile_pack(base.read_text(encoding="ascii"), original)
    path = folder / (PACK_ID + ".mlpiano")
    write_pack(path, parameters)
    report.update(
        schemaVersion=1, compiler="keyboard-decay-v1",
        modelSha256=digest(path), baselineSha256=digest(base),
        source=reference["source"], sourceUrl=reference["sourceUrl"], attribution=reference["attribution"],
        role=reference["role"], inputSha256=reference["inputSha256"],
        referenceSha256=digest(folder / "scale.json"), controlSha256=digest(folder / "control.json"),
        generatorSha256={name: digest(Path(__file__).with_name(name)) for name in
                         ("compile_keyboard_decay.py", "keyboard_decay.py", "keyboard_replay.py")},
        calibrationStrikes=FIT, renderer=control["identity"]["renderer"],
        quantity="Additional fundamental loss in dB/s, common multiplier for all mode decay times on a key.",
        uncertainty="Key ranges span three attack landmarks at ±5 and ±25 ms separately, including zero. "
                    "Repeated takes are unavailable. These are timing sensitivities, not confidence bounds.",
        limitations="Equivalent parameter only. Losses in the string, bridge, board, microphone and room "
                    "cannot be separated by this fit. Calibration split only.")
    write_report(folder / "fit.json", report)
    return path, original


def markdown(reference, results):
    verdict = "passed" if results["passed"] else "failed"
    lines = ["# Development keyboard decay trial", "", reference["attribution"], "",
             f"The internal calibration check **{verdict}**. All 63 recordings were previously inspected.",
             f"Both arms use {results['fixedGainDb']:+.6f} dB from the original C4/80 early hold.",
             "Each pair below shows original → fitted mean absolute error. Decay uses the early hold as zero. "
             "Centroid error uses the absolute natural logarithm of the modeled to measured ratio.",
             "", "The fit uses 16 anchor strikes. The check uses 32 other strikes through MIDI 84. "
             "The upper group contains the remaining 15. Narrow and wide pool three attack detectors "
             "at the center and ±5 or ±25 ms respectively. The three sets overlap.",
             "", "| Group | Alignment | Window | N | Level (dB) | Decay (dB) | Log centroid | Reversals |",
             "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for group in results["groups"]:
        for window, row in group["windows"].items():
            def pair(metric, spec=".4f"):
                return " → ".join(format(row[arm][metric], spec) for arm in ("before", "after"))
            lines.append(f"| {group['group']} | {group['sensitivity']} | {window} | {row['before']['count']} "
                         f"| {pair('levelMaeDb')} | {pair('decayMaeDb')} "
                         f"| {pair('centroidLogMae')} | {pair('reversals', 'd')} |")
    if results["failures"]:
        lines.extend(["", "## Failed checks", ""])
        lines.extend("- " + reason for reason in results["failures"])
    lines.extend(["", "## Model identity", "",
                  f"Trial SHA-256 `{results['candidate']}`", "",
                  f"Baseline SHA-256 `{results['baseline']}`", "",
                  "See fit.json for the 88 coefficients, timing sensitivity and source provenance. "
                  "comparison.json retains signed outliers and all reversed steps. "
                  "No independent holdout or perceptual acceptance was performed.", ""])
    return "\n".join(lines)


def evaluate(folder, reference, control, original, candidate, path):
    expected = dict(control["identity"], pack=digest(path))
    if candidate["identity"] != expected:
        raise ValueError("candidate changed the model identity, render settings or estimator unexpectedly")
    results = compare(original, measurements(reference, candidate))
    results.update(baseline=control["identity"]["pack"], candidate=digest(path),
                   fitSha256=digest(folder / "fit.json"), trialSha256=digest(folder / "candidate.json"),
                   alignments=ALIGNMENTS)
    write_report(folder / "comparison.json", results)
    (folder / "comparison.md").write_bytes(markdown(reference, results).encode())
    return results


def run(raw, renderer, folder):
    folder.mkdir(parents=True, exist_ok=True)
    reference = calibration(raw)
    base = folder / "bundled.mlpiano"
    write_pack(base, BASE_PACK.read_text(encoding="ascii"))
    write_report(folder / "scale.json", reference)
    control = replay(renderer, base, folder / "control.json")
    path, original = fit(folder, reference, control)
    candidate = replay(renderer, path, folder / "candidate.json")
    return evaluate(folder, reference, control, original, candidate, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", required=True, type=Path)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "work/acoustic-analysis/keyboard-decay")
    args = parser.parse_args()
    result = run(args.raw, args.renderer, args.output_dir)
    print(args.output_dir / "comparison.md")
    if not result["passed"]:
        raise SystemExit("Calibration guards failed. See comparison.json before using this pack.")
