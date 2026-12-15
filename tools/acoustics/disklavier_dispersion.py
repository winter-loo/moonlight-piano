"""Evaluate stiff-string dispersion on the measured orders of each dry key."""
from collections import Counter
from hashlib import sha256
from math import isfinite, log2, sqrt
from pathlib import Path

from scipy.stats import linregress


MIN_ORDERS = 4
MAX_B = .02
MIN_R2 = .95


def fit(points):
    """Fit (f_n/n)^2 = a + b n^2. Keep rejected fits visible."""
    if len(points) < MIN_ORDERS or points[0][0] != 1:
        raise ValueError("need the fundamental and four or more measured orders")
    indices = [n for n, _ in points]
    if indices != sorted(set(indices)) or any(not (isfinite(f) and f > 0) for _, f in points):
        raise ValueError("invalid ordered partial measurements")
    line = linregress([n*n for n in indices], [(f/n)**2 for n, f in points])
    a, b = float(line.intercept), float(line.slope)
    r2 = float(line.rvalue**2) if isfinite(line.rvalue) else None
    B = b/a if a > 0 else None
    reasons = []
    if B is None:
        reasons.append("nonpositive-intercept")
    elif not 0 < B <= MAX_B:
        reasons.append("dispersion-outside-range")
    if r2 is None or r2 < MIN_R2:
        reasons.append("weak-linear-fit")
    residuals = []
    for n, hz in points:
        squared = a + b*n*n
        cents = 1200*log2(n*sqrt(squared)/hz) if squared > 0 else None
        residuals.append(dict(index=n, measuredHz=hz, predictedMinusMeasuredCents=cents))
    errors = [abs(x["predictedMinusMeasuredCents"]) for x in residuals
              if x["predictedMinusMeasuredCents"] is not None]
    return dict(qualified=not reasons, reasons=reasons, interceptHz2=a, slopeHz2=b, B=B,
                rSquared=r2, residuals=residuals,
                maxAbsCents=max(errors) if len(errors) == len(points) else None)


def window(partials, rail_samples):
    points = [(p["index"], p["hz"]) for p in partials if p["status"] == "measured"]
    reasons = []
    if rail_samples:
        reasons.append("pcm-rail")
    if not points or points[0][0] != 1:
        reasons.append("unresolved-fundamental")
    if len(points) < MIN_ORDERS:
        reasons.append("insufficient-orders")
    original = None if reasons else fit(points)
    omissions = []
    if original and len(points) > MIN_ORDERS:
        for i in range(1, len(points)):
            reduced = fit(points[:i]+points[i+1:])
            omissions.append(dict(omitted=points[i][0], **reduced))
    return dict(orders=[n for n, _ in points],
                excluded=[dict(index=p["index"], status=p["status"]) for p in partials
                          if p["status"] != "measured"],
                qualified=bool(original and original["qualified"]),
                reasons=reasons if original is None else original["reasons"],
                fit=original, omissions=omissions,
                failedOmissions=sum(not item["qualified"] for item in omissions))


def analyze(row):
    windows = {label: window(w["partials"], row["railSamples"]) for label, w in row["windows"].items()}
    values = [w["fit"]["B"] for w in windows.values() if w["qualified"]]
    return dict(note=row["note"], memberSha256=row["memberSha256"], velocity=row["velocity"],
                exactScaleMatches=row.get("exactScaleMatches", []), windows=windows,
                allWindows=len(values) == 3, spanB=max(values)-min(values) if len(values) == 3 else None)


def summarize(rows):
    windows = {}
    for label in rows[0]["windows"]:
        results = [r["windows"][label] for r in rows]
        windows[label] = dict(
            qualified=sum(w["qualified"] for w in results),
            rejectionReasons=dict(Counter(reason for w in results for reason in w["reasons"])),
            omissionFits=sum(len(w["omissions"]) for w in results),
            failedOmissions=sum(w["failedOmissions"] for w in results),
            qualifiedWithFailedOmission=sum(w["qualified"] and w["failedOmissions"] > 0 for w in results),
        )
    return dict(keys=len(rows), allWindows=sum(r["allWindows"] for r in rows), windows=windows)


def report(source, source_digest):
    if source["source"] != "qmul-disklavier-88" or source["role"] != "calibration":
        raise ValueError("expected Disklavier calibration measurements")
    if ([r["note"] for r in source["rows"]] != list(range(21, 109))
            or any(set(r["windows"]) != {"body", "short", "later"} for r in source["rows"])):
        raise ValueError("incomplete keyboard or window grid")
    rows = [analyze(row) for row in source["rows"]]
    groups = {f"{lo}-{hi}": [r for r in rows if lo <= r["note"] <= hi]
              for lo, hi in ((21, 47), (48, 83), (84, 108))}
    groups["repeated"] = [r for r in rows if r["exactScaleMatches"]]
    groups["other"] = [r for r in rows if not r["exactScaleMatches"]]
    groups["all"] = rows
    metadata = {key: source[key] for key in (
        "source", "role", "attribution", "url", "inputSha256", "rateHz", "tools", "command", "uncertainty")}
    return dict(schemaVersion=1, **metadata, peakReportSha256=source_digest, peakMethod=source["method"],
                scripts={**source["scripts"], Path(__file__).name: sha256(Path(__file__).read_bytes()).hexdigest()},
                method=dict(regression="Unweighted (Hz/n)^2 versus n^2 for measured orders including n=1",
                            minimumOrders=MIN_ORDERS, maximumB=MAX_B, minimumRSquared=MIN_R2,
                            constraints="No rail hits. Strictly positive intercept and B. "
                                        "Drop one resolved upper order at a time if four or more remain.",
                            limitation="Equivalent dispersion only. Overlapping windows and omissions test "
                                       "sensitivity. No unique core, winding, length or tension estimate."),
                groups={name: summarize(group) if group else None for name, group in groups.items()}, rows=rows)


def markdown(data):
    lines = ["# Equivalent dispersion on dry Disklavier keys", "", data["attribution"], "",
             data["uncertainty"], "", data["method"]["limitation"], "",
             "Repeated and other pitches partition the same 88 keys as the register rows. "
             "A failed omission flags sensitivity without changing the primary decision.", "",
             "| Group | Keys | Body | Short | Later | All three |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for name, group in data["groups"].items():
        if group:
            counts = [str(group["windows"][k]["qualified"]) for k in ("body", "short", "later")]
            lines.append(f"| {name} | {group['keys']} | " + " | ".join(counts) + f" | {group['allWindows']} |")
    lines += ["", "The three columns give B or the rejection reason. Span is max B minus min B on "
              "keys with three qualifying windows. The last column pools omission fits across windows.", "",
              "| MIDI | Reused | Body | Short | Later | Span | Failed omissions / fits |",
              "| ---: | --- | --- | --- | --- | ---: | ---: |"]
    for r in data["rows"]:
        windows = [r["windows"][k] for k in ("body", "short", "later")]
        cells = [f"{w['fit']['B']:.6g}" if w["qualified"] else ", ".join(w["reasons"]) for w in windows]
        failed = sum(w["failedOmissions"] for w in windows)
        count = sum(len(w["omissions"]) for w in windows)
        span = f"{r['spanB']:.6g}" if r["allWindows"] else "—"
        reused = "yes" if r["exactScaleMatches"] else "no"
        lines.append(f"| {r['note']} | {reused} | " + " | ".join(cells) + f" | {span} | {failed} / {count} |")
    return "\n".join(lines)+"\n"
