"""Private custody of paired sessions. Keep all organizer files off participant machines."""

from collections import Counter
from fractions import Fraction
from pathlib import Path
import csv
import io
import re
import tempfile

from .listening_blind import TASKS, prepare
from .listening_gain import file_hash
from .listening_midi import DEFAULT_OUTPUT
from .listening_protocol import MODES, digest, preflight, read, require, text, write


def sessions(protocol):
    for label, person in protocol["participants"].items():
        for mode in MODES if person["role"] == "pianist" else ("playback",):
            yield label, mode


def counts(protocol, mode):
    return {name: task["repetitions"][mode] for name, task in protocol["tasks"].items()}


def issue(root, choice, protocol_pin, registration=DEFAULT_OUTPUT):
    protocol = preflight(root, choice, protocol_pin, registration)
    dest = root / "sessions"
    if dest.exists():
        raise FileExistsError(dest)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "sessions"
        keys = {}
        for label, mode in sessions(protocol):
            folder = stage / label / mode
            prepare(root / "series", root / "protocol.json", folder, counts(protocol, mode),
                    registration=registration, listener=label, playing=mode == "playing")
            path = folder / "organizer" / "key.json"
            pin = file_hash(path)
            key = read(path, pin)
            require(key["preregistrationSha256"] == protocol_pin
                    and key["levelsSha256"] == protocol["levelsSha256"], "inputs changed during issue")
            keys[f"{label}/{mode}"] = pin
        write(stage / "issued.json", {"protocolSha256": protocol_pin, "keys": keys})
        stage.rename(dest)
    return file_hash(dest / "issued.json")


def seal(root, issued_pin):
    """Freeze raw files without opening any allocation key or parsing a response."""
    folder = root / "sessions"
    issued = read(folder / "issued.json", issued_pin)
    protocol = read(root / "protocol.json", issued["protocolSha256"])
    files = {}
    for label, mode in sessions(protocol):
        require(re.fullmatch("[a-z0-9][a-z0-9_-]*", label), "invalid roster label")
        name = f"{label}/{mode}"
        files[name] = {}
        for path in ("participant/responses.csv", "observation.json"):
            source = folder / name / path
            files[name][path] = file_hash(source) if source.is_file() else None
    require(files.keys() == issued["keys"].keys(), "issuance differs from roster")
    path = folder / "sealed.json"
    write(path, {"issuedSha256": issued_pin, "files": files})
    return file_hash(path)


def validate_delivery(folder, mode, order, key, protocol):
    expected = counts(protocol, mode)
    require(Counter(row["behavior"] for row in order) == expected, "incorrect repetitions")
    first = Counter()
    seen = set()
    for row, pair in zip(order, key["trials"], strict=True):
        trial, name = row["trial"], row["behavior"]
        require(re.fullmatch("[0-9a-f]{24}-trial-[0-9]+", trial) and trial == pair["trial"]
                and trial not in seen, "wrong or repeated trial")
        seen.add(trial)
        require({pair["A"], pair["B"]} == {"first", "second"}, "invalid allocation")
        first[name] += int(pair["A"] == "first")
        clips = list(TASKS[name]) if mode == "playback" else []
        require(row["clips"] == clips, "incomplete behavior")
        for clip in clips:
            for arm in ("A", "B"):
                path = folder / "participant" / trial / arm / (clip + ".wav")
                require(file_hash(path) == key["anonymousWavSha256"][pair[arm]][clip], "changed session WAV")
    require(all(abs(2 * first[k] - n) <= 1 for k, n in expected.items()), "unbalanced presentation")


def check_observation(record, person, mode, key_pin):
    require(record["keySha256"] == key_pin and text(record["witnessRecord"]),
            "observation does not identify this session")
    require(record["brandHidden"] is True and record["orderFollowed"] is True
            and record["fixedLevels"] is True and record["device"] == person["playbackDevice"],
            "unverified playback conditions")
    if mode == "playing":
        require(record["controllerA"] == record["controllerB"] == person["controller"]
                and record["pedalA"] == record["pedalB"] == person["pedal"],
                "unmatched playing equipment")


def score(value, scale):
    require(re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", value.strip()), "invalid decimal score")
    x = Fraction(value.strip())
    require(Fraction(str(scale["low"])) <= x <= Fraction(str(scale["high"])), "score outside scale")
    return x


def session_scores(folder, label, mode, protocol, issued, sealed):
    name = f"{label}/{mode}"
    key_pin = issued["keys"][name]
    key = read(folder / "organizer/key.json", key_pin)
    require((key["listener"], key["mode"]) == (label, mode), "wrong participant or mode")
    require(key["preregistrationSha256"] == issued["protocolSha256"]
            and key["levelsSha256"] == protocol["levelsSha256"], "wrong session protocol")
    order = read(folder / "participant/order.json", key["playlistSha256"])
    validate_delivery(folder, mode, order, key, protocol)
    files = sealed["files"][name]
    result = {task: [] for task in TASKS}
    if files["observation.json"] is None or files["participant/responses.csv"] is None:
        return result
    observation = read(folder / "observation.json", files["observation.json"])
    check_observation(observation, protocol["participants"][label], mode, key_pin)
    raw = (folder / "participant/responses.csv").read_bytes()
    require(digest(raw) == files["participant/responses.csv"], "changed response")
    rows = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    require(next(rows, None) == ["trial", "behavior", "A", "B", "observations"], "wrong response header")
    for row, trial, pair in zip(rows, order, key["trials"], strict=True):
        task = trial["behavior"]
        require(len(row) == 5 and row[:2] == [trial["trial"], task], "wrong response identity")
        if not row[2].strip() or not row[3].strip():
            continue
        scale = protocol["tasks"][task]["scale"]
        a, b = score(row[2], scale), score(row[3], scale)
        result[task].append(a - b if pair["A"] == protocol["moonlightArm"] else b - a)
    return result
