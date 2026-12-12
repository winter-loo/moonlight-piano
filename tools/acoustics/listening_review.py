"""Check one private paired study or report all eighteen §18.3 decisions."""

import argparse
from collections import Counter
import csv
from pathlib import Path

from .listening_blind import TASKS
from .listening_gain import file_hash
from .listening_interval import paired_interval
from .listening_midi import DEFAULT_OUTPUT
from .listening_protocol import MODES, PIANOS, preflight, read, require, template, write
from .listening_sessions import issue, seal, session_scores, sessions


def evaluate(root, choice, pins, registration):
    folder = root / "sessions"
    issued = read(folder / "issued.json", pins["issuedSha256"])
    sealed = read(folder / "sealed.json", pins["sealedSha256"])
    require(sealed["issuedSha256"] == pins["issuedSha256"]
            and issued["protocolSha256"] == pins["protocolSha256"], "wrong study or custody receipt")
    protocol = preflight(root, choice, pins["protocolSha256"], registration)
    for key in ("commit", "packSha256", "packId"):
        require(protocol["moonlight"][key] == pins[key], f"release identity mismatch: {key}")
    expected = {f"{label}/{mode}" for label, mode in sessions(protocol)}
    require(issued["keys"].keys() == sealed["files"].keys() == expected, "changed roster")
    outcomes = {mode: [] for mode in MODES}
    for label, mode in sessions(protocol):
        scores = session_scores(folder / label / mode, label, mode, protocol, issued, sealed)
        outcomes[mode].append(scores)
    rows = {}
    for name, task in protocol["tasks"].items():
        results = {}
        for mode, entries in outcomes.items():
            needed = task["repetitions"][mode]
            values = [e[name] for e in entries]
            missing = sum(needed - len(v) for v in values)
            if missing:
                results[mode] = dict(status="missing", missingPairs=missing, expectedPairs=needed * len(entries))
            else:
                results[mode] = paired_interval(values, task["margin"], task["confidence"])
        states = {result["status"] for result in results.values()}
        status = next(s for s in ("outside", "missing", "inconclusive", "within") if s in states)
        rows[name] = dict(status=status, preregistered=task, **results)
    panel = Counter(person["role"] for person in protocol["participants"].values())
    return dict(rows=rows, panel=dict(panel), minimumHeadcountsMet=panel["pianist"] >= 8 and panel["producer"] >= 3,
                moonlight=protocol["moonlight"], pianoteq=protocol["pianoteq"], identities=pins,
                pcmSha256=protocol["pcmSha256"],
                levelsSha256=protocol["levelsSha256"], midiManifestSha256=protocol["midiManifestSha256"])


def review(root, pins, registration=DEFAULT_OUTPUT):
    require(isinstance(pins, dict) and set(pins) <= set(PIANOS), "unexpected instrument")
    studies = {}
    for choice in PIANOS:
        try:
            studies[choice] = evaluate(root / choice, choice, pins[choice], registration)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, csv.Error) as error:
            studies[choice] = dict(rows={key: {"status": "missing"} for key in TASKS},
                                   error=f"{type(error).__name__}: {error}")
    series = Counter(v for s in studies.values() for v in s.get("pcmSha256", {}).values())
    for study in studies.values():
        if any(series[v] > 1 for v in study.get("pcmSha256", {}).values()):
            study["error"] = "fixed-gain series reused across instruments"
            for row in study["rows"].values():
                row["status"] = "missing"
    counts = Counter(r["status"] for s in studies.values() for r in s["rows"].values())
    return {
        "scope": "Paired scores only. Human, production and release gates require independent review.",
        "direction": "Moonlight minus Pianoteq",
        "studies": studies, "decisions": dict(counts),
        "allIntervalsWithin": counts["within"] == len(PIANOS) * len(TASKS),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="private study directory")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("template", "check", "issue", "seal"):
        stage = sub.add_parser(command)
        stage.add_argument("instrument", choices=PIANOS)
        if command in ("issue", "seal"):
            stage.add_argument("--pin", required=True, help="external protocol or issued SHA-256 respectively")
    report = sub.add_parser("review")
    report.add_argument("pins", type=Path)
    report.add_argument("--pin", required=True, help="SHA-256 of the independently frozen release manifest")
    report.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "review":
        output = review(args.root, read(args.pins, args.pin))
        output["releaseManifestSha256"] = args.pin
        write(args.output, output)
        print(output["decisions"])
        if not output["allIntervalsWithin"] or any(
                not s["minimumHeadcountsMet"] for s in output["studies"].values()):
            raise SystemExit(1)
        return
    choice = args.instrument
    folder = args.root / choice
    protocol = folder / "protocol.json"
    if args.command == "template":
        write(protocol, template(choice, folder / "series"))
    elif args.command == "check":
        pin = file_hash(protocol)
        preflight(folder, choice, pin)
        print("protocolSha256", pin)
    elif args.command == "issue":
        print("issuedSha256", issue(folder, choice, args.pin))
    else:
        print("sealedSha256", seal(folder, args.pin))


if __name__ == "__main__":
    main()
