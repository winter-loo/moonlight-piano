"""Measure the response to three fixed strike velocities, independently of output gain."""
import argparse
import json
from pathlib import Path
from statistics import mean

from .attack_trial import NOTES, SHIFTS_MS, VELOCITIES


def intervals(rows):
    result = []
    for i, shift in enumerate(SHIFTS_MS):
        def contrast(note, velocity, key):
            def level(v):
                return rows[note, v][key]["values"][i]["bodyDb"]
            return level(velocity)-level(96)

        notes = sorted({n for n, _ in rows})
        values = []
        for n in notes:
            strikes = [rows[n, v]["trial"]["values"][i]["bodyDb"] for v in VELOCITIES]
            errors = []
            for velocity in (49, 80):
                source = contrast(n, velocity, "reference")
                render = contrast(n, velocity, "trial")
                errors.append(dict(velocity=velocity, recordedDb=source, modelDb=render,
                                   errorDb=render-source))
            values.append(dict(note=n, intervals=errors, minStepDb=min(b-a for a, b in zip(strikes, strikes[1:]))))
        mae = [mean(abs(r["intervals"][j]["errorDb"]) for r in values) for j in (0, 1)]
        signed = [mean(r["intervals"][j]["errorDb"] for r in values) for j in (0, 1)]
        result.append(dict(shiftMs=shift, meanAbsoluteDb=mae, signedMeanDb=signed,
                           minStepDb=min(r["minStepDb"] for r in values), notes=values))
    return result


def response(report):
    if list(report["shiftsMs"]) != list(SHIFTS_MS):
        raise ValueError("unexpected window shifts")
    samples = {}
    for group, notes in NOTES.items():
        entries = report["groups"][group]["rows"]
        rows = {(r["midiNote"], r["velocity"]): r for r in entries}
        if len(rows) != len(entries) or set(rows) != {(n, v) for n in notes for v in VELOCITIES}:
            raise ValueError("missing or duplicate strike")
        samples[group] = intervals(rows)
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Three-velocity --trial report from attack_trial")
    args = parser.parse_args()
    print(json.dumps(response(json.loads(args.report.read_bytes())), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
