"""Small generated sessions exercise custody and scoring, never acoustic acceptance."""

import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

from tools.acoustics.listening_blind import TASKS
from tools.acoustics.listening_gain import file_hash
from tools.acoustics.listening_protocol import METHOD, PIANOS, preflight, template, write
from tools.acoustics.listening_review import review
from tools.acoustics.listening_interval import paired_interval
from tools.acoustics.listening_sessions import issue, score, seal, sessions


def load(path):
    return json.loads(path.read_bytes())


def update(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class StudyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.midi = self.root / "midi"
        self.midi.mkdir()
        clips = ["gain-anchor", *(name for group in TASKS.values() for name in group)]
        self.entries = []
        for clip in clips:
            path = self.midi / (clip + ".mid")
            path.write_bytes(clip.encode())
            self.entries.append(dict(file=path.name, durationMs=10, sha256=file_hash(path)))
        write(self.midi / "manifest.json", {"files": self.entries})

    def register(self, choice, players=3, producers=0):
        root = self.root / choice
        series = root / "series"
        levels = dict(midiManifestSha256=file_hash(self.midi / "manifest.json"), arms={})
        for i, arm in enumerate(("first", "second")):
            folder = series / arm
            folder.mkdir(parents=True)
            files = []
            for entry in self.entries:
                path = folder / Path(entry["file"]).with_suffix(".wav")
                peak = .1 * (i + 1) + .01 * PIANOS.index(choice)
                sf.write(path, np.linspace(0, peak, 480), 48000, subtype="FLOAT")
                files.append(dict(stimulus=entry["file"], midiSha256=entry["sha256"],
                                  outputSha256=file_hash(path), frames=480))
            calibration = dict(rate=48000, channels=1, gainLinear=1, gainDb=0, targetLufs=-22, adjustedAnchorLufs=-22)
            levels["arms"][arm] = dict(files=files, calibration=calibration)
        write(series / "levels.json", levels)
        p = template(choice, series, self.midi)
        for model in ("pianoteq", "moonlight"):
            p[model] = dict.fromkeys(p[model], "unit fixture")
        p["moonlight"].update(commit="b" * 40, packId=choice, packSha256=str(PIANOS.index(choice)) * 64)
        p.update(moonlightArm="second", dryCaptureComparison="fixture only", playingProtocol="fixture only",
                 silentKeyEvidence={"first": "fixture", "second": "fixture"})
        for i in range(players + producers):
            p["participants"][f"p{i}"] = dict(role="pianist" if i < players else "producer",
                                               playbackDevice="headphones", controller="one", pedal="CC64")
        for t in p["tasks"].values():
            t.update(instructions="artificial task", scale=dict(low=0, high=10, lowAnchor="left", highAnchor="right"),
                     margin=1, rationale="synthetic unit boundary", repetitions=dict(playing=1, playback=2),
                     method=METHOD, confidence=.5)
        write(root / "protocol.json", p)
        return p

    def complete(self, choice, adjust=None, players=3, producers=0):
        p = self.register(choice, players, producers)
        root = self.root / choice
        pin = file_hash(root / "protocol.json")
        issued = issue(root, choice, pin, self.midi)
        for label, mode in sessions(p):
            folder = root / "sessions" / label / mode
            key = folder / "organizer/key.json"
            observation = dict(witnessRecord="unit test", keySha256=file_hash(key), brandHidden=True,
                               orderFollowed=True, fixedLevels=True, device="headphones",
                               controllerA="one", controllerB="one", pedalA="CC64", pedalB="CC64")
            path = folder / "participant/responses.csv"
            with path.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.reader(stream))
            for row, pair in zip(rows[1:], load(key)["trials"], strict=True):
                row[2:4] = ["5", "6"] if pair["A"] == "first" else ["6", "5"]
            if adjust:
                adjust(label, mode, rows, observation)
            with path.open("w", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerows(rows)
            write(folder / "observation.json", observation)
        sealed = seal(root, issued)
        return {choice: dict(protocolSha256=pin, issuedSha256=issued, sealedSha256=sealed,
                             **{k: p["moonlight"][k] for k in ("commit", "packId", "packSha256")})}

    def test_three_instruments_and_different_panels(self):
        pins = {}
        for choice in PIANOS:
            pins.update(self.complete(choice, players=2, producers=1))
        result = review(self.root, pins, self.midi)
        self.assertEqual(result["decisions"], {"within": 18})
        for study in result["studies"].values():
            self.assertFalse(study["minimumHeadcountsMet"])
            for row in study["rows"].values():
                self.assertEqual(row["playing"]["participants"], 2)
                self.assertEqual(row["playback"]["participants"], 3)
                self.assertEqual(row["playback"]["interval"], [1., 1.])
        folder = self.root / PIANOS[0] / "sessions/p0"
        self.assertFalse(list((folder / "playing").rglob("*.wav")))
        self.assertEqual({p.name for p in (folder / "playing/participant").iterdir()}, {"order.json", "responses.csv"})
        with self.assertRaises(FileExistsError):
            issue(self.root / PIANOS[0], PIANOS[0], pins[PIANOS[0]]["protocolSha256"], self.midi)

    def test_missing_repetition_and_opposing_results_stay_visible(self):
        def adjust(label, mode, rows, _):
            for row in rows[1:]:
                if row[1] == "touch" and mode == "playing" and label == "p0":
                    row[2] = ""
                if row[1] in ("pedal", "unison") and mode == "playback":
                    if row[1] == "pedal" or label == "p0":
                        row[2:4] = ["3" if x == "5" else x for x in row[2:4]]
        choice = PIANOS[0]
        result = review(self.root, self.complete(choice, adjust), self.midi)
        self.assertFalse(result["allIntervalsWithin"])
        self.assertEqual(result["decisions"], {"missing": 13, "within": 3, "inconclusive": 1, "outside": 1})
        study = result["studies"][choice]
        self.assertFalse(study["minimumHeadcountsMet"])
        self.assertEqual(study["rows"]["touch"]["playing"]["missingPairs"], 1)
        self.assertEqual(study["rows"]["pedal"]["playback"]["interval"], [3., 3.])
        self.assertEqual(study["rows"]["unison"]["playback"]["interval"], [1., 3.])

    def test_reused_candidate_pcm_is_rejected_even_after_swapping_arms(self):
        def evaluate(root, choice, pins, registration):
            pcm = dict(first="common", second=choice) if choice == PIANOS[0] else dict(first=choice, second="common")
            return dict(rows={task: dict(status="within") for task in TASKS}, pcmSha256=pcm)
        with patch("tools.acoustics.listening_review.evaluate", evaluate):
            result = review(self.root, dict.fromkeys(PIANOS, {}), self.midi)
        self.assertEqual(result["decisions"], {"missing": 18})

    def test_changed_or_missing_material_cannot_count(self):
        choice = PIANOS[1]
        pins = self.complete(choice)
        folder = self.root / choice
        files = ["sessions/issued.json", "sessions/sealed.json", "protocol.json", "series/levels.json",
                 "series/second/touch.wav", "sessions/p1/playback/organizer/key.json",
                 "sessions/p1/playing/observation.json", "sessions/p1/playing/participant/responses.csv",
                 "sessions/p1/playback/participant/order.json"]
        files.append(next((folder / "sessions/p2/playback/participant").rglob("*.wav")))
        files.append(self.midi / "pedal.mid")
        for name in files:
            with self.subTest(name=name):
                path = folder / name
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                self.assertEqual(review(self.root, pins, self.midi)["decisions"], {"missing": 18})
                path.write_bytes(original)
        for field in ("commit", "packId", "packSha256", "protocolSha256", "issuedSha256", "sealedSha256"):
            changed = {choice: dict(pins[choice], **{field: None})}
            self.assertEqual(review(self.root, changed, self.midi)["decisions"], {"missing": 18})

    def test_preregistration_rejects_missing_or_invalid_fields(self):
        choice = PIANOS[0]
        self.register(choice)
        root = self.root / choice
        path = root / "protocol.json"
        original = path.read_bytes()
        for key, value in (("margin", True), ("margin", 0), ("margin", 10), ("method", ""),
                           ("rationale", " "), ("confidence", 1), ("instructions", ""),
                           ("repetitions", {"playing": 1, "playback": 2.5})):
            p = json.loads(original)
            p["tasks"]["decay"][key] = value
            update(path, p)
            with self.assertRaises(ValueError):
                preflight(root, choice, file_hash(path), self.midi)
        path.write_bytes(b'{"instrument":"x",' + original[1:])
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            preflight(root, choice, file_hash(path), self.midi)

    def test_decimal_scores_exactly_at_the_margin(self):
        scale = dict(low=0, high=10)
        diff = score("7.4", scale) - score("7.3", scale)
        self.assertEqual(paired_interval([[diff], [.05, .15]], .1, .5)["status"], "within")
        above = score("7.40000000000000001", scale) - score("7.3", scale)
        self.assertEqual(paired_interval([[above], [above]], .1, .5)["status"], "outside")

    def test_identical_or_silent_audio_does_not_form_a_pair(self):
        choice = PIANOS[0]
        protocol = self.register(choice)
        root = self.root / choice
        levels_path = root / "series/levels.json"
        levels = load(levels_path)
        for name in ("resonance-receiver-only", "touch"):
            for arm in ("first", "second"):
                path = root / "series" / arm / (name + ".wav")
                sf.write(path, np.zeros(480), 48000, subtype="FLOAT")
                row = next(r for r in levels["arms"][arm]["files"] if r["stimulus"] == name + ".mid")
                row["outputSha256"] = file_hash(path)
            update(levels_path, levels)
            protocol["levelsSha256"] = file_hash(levels_path)
            update(root / "protocol.json", protocol)
            pin = file_hash(root / "protocol.json")
            if name == "touch":
                with self.assertRaisesRegex(ValueError, "silent stimulus"):
                    preflight(root, choice, pin, self.midi)
            else:
                preflight(root, choice, pin, self.midi)
        touch = root / "series/first/touch.wav"
        sf.write(touch, np.linspace(0, .1, 480), 48000, subtype="FLOAT")
        row = next(r for r in levels["arms"]["first"]["files"] if r["stimulus"] == "touch.mid")
        row["outputSha256"] = file_hash(touch)
        levels["arms"]["second"] = levels["arms"]["first"]
        update(levels_path, levels)
        protocol["levelsSha256"] = file_hash(levels_path)
        update(root / "protocol.json", protocol)
        for path in (root / "series/first").glob("*.wav"):
            (root / "series/second" / path.name).write_bytes(path.read_bytes())
        with self.assertRaisesRegex(ValueError, "identical signals"):
            preflight(root, choice, file_hash(root / "protocol.json"), self.midi)

    def test_different_controller_or_incomplete_order_is_invalid(self):
        def alter(label, mode, rows, record):
            if label == "p0" and mode == "playing":
                record["controllerA"] = "different"

        def omit(label, mode, rows, record):
            rows.pop()

        def invalid(label, mode, rows, record):
            rows[1][2] = "NaN"

        for choice, fn in zip(PIANOS, (alter, omit, invalid)):
            pins = self.complete(choice, fn, players=1)
            self.assertEqual(review(self.root, pins, self.midi)["decisions"], {"missing": 18})
