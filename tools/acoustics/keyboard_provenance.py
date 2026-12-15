"""Replay the rejected development-88-decay-v1 trial without trusting a pack's own labels."""
import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .compile_keyboard_decay import evaluate, fit
from .keyboard_decay import PACK_ID
from .keyboard_replay import ASSETS, BASE_PACK, ROOT, SOURCE, calibration, digest

EVIDENCE = ROOT / "docs/audio/evidence/full-keyboard"
CHAIN = EVIDENCE / "keyboard-decay-chain.zip"
CHAIN_SHA256 = "b54213605e6a6d39d226a3fad8643e558213120bcae1183ccaeb29d1247a2151"
RECEIPT_SHA256 = "c4efea034bb96ee0985cd82a64ebc9616e2f48de88a76ee0dec46c3224f53463"
MODEL = PACK_ID + ".mlpiano"
SHARED = ("fit.json", MODEL, "bundled.mlpiano")
GENERATOR = {"compile_keyboard_decay.py", "keyboard_decay.py", "keyboard_replay.py"}
REFERENCE = {"disklavier_scale.py", "disklavier.py", "disklavier_dynamics.py"}
CONTROL = {"keyboard_replay.py", "disklavier_scale.py", "disklavier_dynamics.py"}


def read_chain():
    data = CHAIN.read_bytes()
    if sha256(data).hexdigest() != CHAIN_SHA256:
        raise ValueError("unexpected frozen development archive")
    names = {*SHARED, "trial-v2.mlpiano", "scale.json", "control.json", "candidate.json", "comparison.json"}
    names.update("source/" + name + ".txt" for name in GENERATOR | REFERENCE)
    with ZipFile(BytesIO(data)) as archive:
        if Counter(archive.namelist()) != Counter(names):
            raise ValueError("missing, extra or duplicate evidence")
        files = {name: archive.read(name) for name in names}
    with ZipFile(EVIDENCE / "keyboard-decay-playback.zip") as playback:
        for name in SHARED:
            if (playback.namelist().count(name) != 1 or playback.getinfo(name).file_size != len(files[name])
                    or playback.read(name) != files[name]):
                raise ValueError(f"development playback differs at {name}")
    with ZipFile(EVIDENCE / "native-switch.zip") as native:
        name = "decay-v2.mlpiano"
        if native.namelist().count(name) != 1 or native.getinfo(name).file_size > 1 << 20:
            raise ValueError("missing, duplicated or oversized native switch package")
        files[name] = native.read(name)
        if sha256(files[name]).hexdigest() != "03b363792877fc95883871780b299f9c01dd5f4e3d10d1eed49c31a0d54ea155":
            raise ValueError("native switch package changed")
    return files


def check_registry(record, registry, roles):
    source, = (item for item in registry["sources"] if item["id"] == SOURCE)
    rights = source["permittedUse"]
    license_info = source["license"]
    if (source["status"] != "product-eligible" or rights["commercial"] is not True
            or rights["modelParameterFitting"] is not True or rights["runtimeDistribution"] is not False
            or rights["rawRedistribution"] is not False or license_info["spdx"] != "CC-BY-4.0"
            or license_info["evidenceAssetId"] != "license" or record["source"] != SOURCE
            or record["sourceUrl"] != source["origin"]["canonicalUrl"]
            or record["attribution"] != license_info["attribution"] or record["role"] != "calibration"):
        raise ValueError("unexpected source, attribution, role or permissions")
    expected = {}
    for name in ASSETS:
        asset, = (item for item in source["assets"] if item["id"] == name)
        role = "license-evidence" if name == "license" else "calibration"
        if asset["role"] != role or asset["commitPolicy"] != "never-commit":
            raise ValueError(f"unexpected asset policy for {name}")
        key = f"{SOURCE}:{name}"
        if (roles["calibration"].count(key) != int(name != "license")
                or any(key in roles[r] for r in ("developmentValidation", "crossPianoValidation"))):
            raise ValueError(f"unexpected split for {key}")
        expected[name] = asset["integrity"]["sha256"]
    if record["inputSha256"] != expected:
        raise ValueError("incomplete or unregistered inputs")


def check_scripts(files, record, scale, control):
    hashes = {}
    for names, declared in ((GENERATOR, record["generatorSha256"]), (REFERENCE, scale["analysisSha256"]),
                            (CONTROL, control["identity"]["analysis"])):
        if set(declared) != names:
            raise ValueError("incorrect compiler or estimator inventory")
        for name in sorted(names):
            saved = files["source/" + name + ".txt"]
            if sha256(saved).hexdigest() != declared[name]:
                raise ValueError(f"historical source digest differs for {name}")
            # Preserve the original hash first. Only the checked-out source comparison allows Git EOLs.
            canonical = saved.replace(b"\r\n", b"\n")
            if Path(__file__).with_name(name).read_bytes().replace(b"\r\n", b"\n") != canonical:
                raise ValueError(f"current replay source differs for {name}")
            hashes[name] = dict(original=declared[name], lf=sha256(canonical).hexdigest(),
                                crlfLines=saved.count(b"\r\n"))
    return hashes


def audit_delta(baseline, parameters, keys):
    """Allow a new instrument ID and only the reported decay column of 88 string rows."""
    if baseline != BASE_PACK.read_bytes():
        raise ValueError("unrecognized development baseline")
    lines = baseline.decode("ascii").splitlines(keepends=True)
    lines[1] = "instrument_id=" + PACK_ID + "\n"
    rows = [i for i, line in enumerate(lines) if line.startswith("string=")]
    changed = []
    for note, i, key in zip(range(21, 109), rows, keys, strict=True):
        fields = lines[i][7:].split(",")
        if note != key["note"] or note != int(fields[0]) or float(fields[3]) != key["originalScale"]:
            raise ValueError(f"unexpected string at {note}")
        if key["fittedScale"] != key["originalScale"]:
            changed.append(note)
            fields[3] = format(key["fittedScale"], ".15g")
            lines[i] = "string=" + ",".join(fields)
    if "".join(lines).encode("ascii") != parameters:
        raise ValueError("bytes outside the declared decay change")
    return changed


def replay_trial(folder, files, record, scale, control):
    for name in ("scale.json", "control.json", "candidate.json", "bundled.mlpiano"):
        (folder / name).write_bytes(files[name])
    model, original = fit(folder, scale, control)
    rebuilt = json.loads((folder / "fit.json").read_bytes())
    # The two generator inventories have already been compared at source level.
    if (model.read_bytes() != files[MODEL]
            or rebuilt != dict(record, generatorSha256=rebuilt["generatorSha256"])):
        raise ValueError("replayed model or calibration record differs")
    (folder / "fit.json").write_bytes(files["fit.json"])
    result = evaluate(folder, scale, control, original, json.loads(files["candidate.json"]), model)
    if (folder / "comparison.json").read_bytes() != files["comparison.json"]:
        raise ValueError("acoustic comparison did not reproduce")
    return result


def verify_package(folder, files, verifier, name, voicing):
    package = folder / name
    package.write_bytes(files[package.name])
    result = subprocess.run([verifier.resolve(), package, folder / MODEL, folder / "fit.json",
                             "CC-BY-4.0", "keyboard-decay-v1", voicing, "dry-line"],
                            check=True, stdout=subprocess.PIPE)
    report = json.loads(result.stdout)
    magic, checksum, rest = files[package.name].split(b"\n", 2)
    body = sha256(magic + b"\n" + rest).hexdigest()
    if (checksum != b"sha256=" + body.encode() or report["packageBodySha256"] != body
            or report["packageSha256"] != digest(package) or report["provenanceSha256"] != digest(folder / "fit.json")
            or report["parameterSha256"] != digest(folder / MODEL) or report["ratesHz"] != [44100, 48000]
            or report["instrumentId"] != PACK_ID or report["stringCount"] != 221 or report["boardModes"] != 14
            or report["nativeAbi"] != 1 or report["wasmAbi"] != 8):
        raise ValueError("native verifier disagrees with the frozen V2 trial")
    return dict(report, voicingId=voicing, captureId="dry-line", generator="keyboard-decay-v1")


def audit(verifier, raw=None, renderer=None):
    subprocess.run(["node", ROOT / "scripts/acoustic-data-registry.mjs", "validate"],
                   cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    files = read_chain()
    record, scale, control = (json.loads(files[name]) for name in ("fit.json", "scale.json", "control.json"))
    data = ROOT / "data/acoustic"
    registry = data / "registry.json"
    splits = data / "development-splits.json"
    check_registry(record, json.loads(registry.read_bytes()), json.loads(splits.read_bytes())["roles"])
    scripts = check_scripts(files, record, scale, control)
    changed = audit_delta(files["bundled.mlpiano"], files[MODEL], record["keys"])
    if renderer is not None and digest(renderer) != record["renderer"]:
        raise ValueError("historical renderer digest differs")
    if raw is not None:
        measured = json.loads(json.dumps(calibration(raw), allow_nan=False))
        if measured != dict(scale, analysisSha256=measured["analysisSha256"], tools=measured["tools"]):
            raise ValueError("raw calibration measurements differ")
    with TemporaryDirectory() as path:
        folder = Path(path)
        result = replay_trial(folder, files, record, scale, control)
        package = verify_package(folder, files, verifier, "trial-v2.mlpiano", "development")
        native = verify_package(folder, files, verifier, "decay-v2.mlpiano", "decay-v1")
    return dict(schemaVersion=1, evidenceSha256=CHAIN_SHA256, package=package, nativeSwitchPackage=native,
                role=record["role"],
                source=SOURCE, sourceUrl=record["sourceUrl"], attribution=record["attribution"],
                license="CC-BY-4.0", inputSha256=record["inputSha256"], scripts=scripts,
                registrySha256=digest(registry), splitsSha256=digest(splits),
                licensePolicySha256=digest(data / "license-policy.json"),
                records={k: sha256(files[k]).hexdigest() for k in (
                    "bundled.mlpiano", "scale.json", "control.json", "candidate.json", "comparison.json")},
                rendererSha256=record["renderer"], rendererBytesChecked=renderer is not None,
                rawRemeasured=raw is not None, keysChecked=len(record["keys"]), changedDecayNotes=changed,
                calibrationStrikes=len(record["calibrationStrikes"]), comparisonStrikes=len(control["strikes"]),
                calibrationPassed=result["passed"], failures=result["failures"], releaseApproved=False)


def check_receipt(report):
    data = (EVIDENCE / "keyboard-decay-provenance.json").read_bytes()
    if sha256(data).hexdigest() != RECEIPT_SHA256:
        raise ValueError("historical receipt changed")
    saved = json.loads(data)
    # The original machine had raw inputs and a binary. Today's registry may also cover new sources.
    local = ("rawRemeasured", "rendererBytesChecked", "registrySha256", "splitsSha256", "licensePolicySha256")
    if saved != dict(report, **{name: saved[name] for name in local}):
        raise ValueError("committed receipt differs from the reproduced trial")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verifier", type=Path, required=True, help="locally built verify_keyboard executable")
    parser.add_argument("--raw", type=Path, help="remeasure the three registered source files")
    parser.add_argument("--renderer", type=Path, help="hash the historical executable without running it")
    parser.add_argument("--check-receipt", action="store_true", help="also compare the committed historical result")
    args = parser.parse_args()
    report = audit(args.verifier, args.raw, args.renderer)
    if args.check_receipt:
        check_receipt(report)
    print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
