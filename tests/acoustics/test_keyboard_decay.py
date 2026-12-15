import copy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.acoustics import keyboard_replay as replay
from tools.acoustics.keyboard_decay import (
    ANCHORS, FIT, SOURCE, TUNING_CHECKS, compile_pack, compare, measurements, loss_profile,
)
from tools.acoustics.disklavier_scale import NOTES, VELOCITIES, WINDOWS


def observed(extra_loss=2.0):
    def strike(note, velocity):
        windows = {}
        for name, interval in WINDOWS.items():
            seconds = sum(interval) / 2
            level = -32 + (velocity-49)/8 - extra_loss * seconds
            windows[name] = [dict(rmsDbfs=level, centroidHz=440.) for _ in replay.SHIFTS]
        return dict(midiNote=note, velocity=velocity, cc64=0, keyOnSeconds=2, keyOffSeconds=4,
                    releaseVelocity=85, detectorReadings=[
                        dict(overBackgroundDb=b, belowPeakDb=p, frame=100,
                             windows=copy.deepcopy(windows)) for b, p in ((9, 46), (12, 40), (15, 34))])
    return dict(role="calibration", source=SOURCE, nativeRateHz=44100,
                windowsSecondsAfterAcousticAttack=WINDOWS, shiftsSeconds=replay.SHIFTS,
                strikes=[strike(n, v) for n in NOTES for v in VELOCITIES])


def synth(source):
    rows = []
    for row in source["strikes"]:
        n, v = row["midiNote"], row["velocity"]
        rows.append(dict(note=n, velocity=v, keyOnFrame=replay.START, keyOffFrame=replay.STOP,
                         scoreHash=replay.sha256(replay.score(n, v)).hexdigest(),
                         detectorReadings=copy.deepcopy(row["detectorReadings"])))
    return dict(identity=dict(rate=replay.RATE, shiftsSeconds=replay.SHIFTS), strikes=rows)


def curves(text):
    return {int(x[0]): float(x[3]) for x in (line[7:].split(",") for line in text.splitlines()
            if line.startswith("string="))}


class DecayCompiler(unittest.TestCase):
    def setUp(self):
        self.base = replay.BASE_PACK.read_text(encoding="ascii")
        self.target = observed()
        self.control = synth(observed(0.))

    def test_known_excess_loss_and_passive_bounds(self):
        parameters = curves(self.base)
        self.assertEqual((len(ANCHORS), len(FIT), len(TUNING_CHECKS)), (8, 16, 32))
        loss = loss_profile({n: 2.0 for n in ANCHORS}, parameters, 6.)
        for n, value in loss.items():
            self.assertAlmostEqual(value, 2. if n <= 80 else max(0, (88-n)/4))
        zero = loss_profile({n: -1. for n in ANCHORS}, parameters, 6.)
        self.assertTrue(all(x == 0 for x in zero.values()))
        pack, report = compile_pack(self.base, measurements(self.target, self.control))
        for n, decay in curves(pack).items():
            self.assertAlmostEqual(10/decay - 10/parameters[n], loss[n], places=8)
        for row in report["anchors"]:
            self.assertAlmostEqual(row["estimatedDbPerSecond"], 2.)
        extremes = loss_profile({n: 1e5 for n in ANCHORS}, parameters, 6.)
        self.assertTrue(all(0 <= value <= 10 / parameters[n] for n, value in extremes.items()))

    def test_a_global_gain_or_excluded_measurements_cannot_move_the_fit(self):
        original, report = compile_pack(self.base, measurements(self.target, self.control))
        for row in self.target["strikes"]:
            key = row["midiNote"], row["velocity"]
            for detector in row["detectorReadings"]:
                for window, readings in detector["windows"].items():
                    for entry in readings:
                        entry["rmsDbfs"] += 23
                        if key not in FIT and window == "tail":
                            entry["rmsDbfs"] -= 75
        repeated, other = compile_pack(self.base, measurements(self.target, self.control))
        self.assertEqual(original, repeated)
        self.assertEqual(report["keys"], other["keys"])
        self.assertEqual(len(report["keys"]), 88)
        for line, output in zip(self.base.splitlines(), original.splitlines(), strict=True):
            if line.startswith("string="):
                a, b = line.split(","), output.split(",")
                self.assertEqual(a[:3]+a[4:], b[:3]+b[4:])
            elif not line.startswith("instrument_id="):
                self.assertEqual(line, output)

    def test_centered_fit_keeps_both_offset_envelopes_separate(self):
        original, _ = compile_pack(self.base, measurements(self.target, self.control))
        for row in self.target["strikes"]:
            row["detectorReadings"][0]["windows"]["tail"][0]["rmsDbfs"] -= 4
        pack, review = compile_pack(self.base, measurements(self.target, self.control))
        self.assertEqual(pack, original)
        self.assertGreater(review["keys"][35]["wideRange"][1]-review["keys"][35]["wideRange"][0], 0)
        self.assertAlmostEqual(*review["keys"][35]["narrowRange"])

    def test_scoring_retains_a_regression_even_if_both_decay_windows_improve(self):
        fitted = synth(self.target)
        control = measurements(self.target, self.control)
        after = measurements(self.target, fitted)
        # Perfect decay with the wrong early level still fails at the fixed gain.
        self.assertEqual(compare(control, after)["failures"],
                         [f"{arm}/earlyHold/level" for arm in ("central", "narrow", "wide")])
        for row, original in zip(fitted["strikes"], self.control["strikes"], strict=True):
            for detector, baseline in zip(row["detectorReadings"], original["detectorReadings"], strict=True):
                detector["windows"]["earlyHold"] = baseline["windows"]["earlyHold"]
        after = measurements(self.target, fitted)
        report = compare(control, after)
        self.assertTrue(report["passed"])
        self.assertEqual(len(report["groups"]), 12)
        self.assertAlmostEqual(report["fixedGainDb"], -.35)
        first = next(r for r in fitted["strikes"] if r["note"] == 28 and r["velocity"] == 80)
        first["detectorReadings"][0]["windows"]["lateHold"][0]["centroidHz"] *= 4
        report = compare(control, measurements(self.target, fitted))
        self.assertFalse(report["passed"])
        self.assertTrue(any("wide" in failure and "centroid" in failure for failure in report["failures"]))

    def test_incomplete_grids_nonfinite_readings_wrong_clocks_and_scores_stop_the_fit(self):
        for change in ("duplicate", "unlicensed", "late", "nonfinite", "gap", "wrong-shift", "wrong-score"):
            with self.subTest(change=change):
                a, b = copy.deepcopy(self.target), copy.deepcopy(self.control)
                if change == "duplicate":
                    a["strikes"][1] = a["strikes"][0]
                elif change == "unlicensed":
                    a["role"] = "crossPianoValidation"
                elif change == "late":
                    a["strikes"][2]["keyOffSeconds"] += .1
                elif change == "nonfinite":
                    b["strikes"][0]["detectorReadings"][1]["windows"]["tail"][2]["rmsDbfs"] = math.nan
                elif change == "gap":
                    b["strikes"][0]["detectorReadings"][1]["windows"]["tail"][0] = None
                elif change == "wrong-shift":
                    b["identity"]["shiftsSeconds"] = (0.,)
                else:
                    b["strikes"][0]["scoreHash"] = "unrelated"
                with self.assertRaises(ValueError):
                    measurements(a, b)

    def test_role_and_rights_are_enforced_before_reading_audio(self):
        with TemporaryDirectory() as td, patch.object(replay, "ROOT", Path(td)), patch.object(replay, "measure") as load:
            folder = Path(td) / "data/acoustic"
            folder.mkdir(parents=True)
            registry = dict(sources=[dict(id=SOURCE, permittedUse=dict(commercial=True, modelParameterFitting=True),
                                        license=dict(evidenceAssetId="license"), status="product-eligible")])
            (folder / "registry.json").write_text(json.dumps(registry), encoding="utf8")
            roles = dict(calibration=[f"{SOURCE}:dry-events", f"{SOURCE}:dry-master"],
                         crossPianoValidation=[], developmentValidation=[f"{SOURCE}:dry-events"])
            (folder / "development-splits.json").write_text(json.dumps(dict(roles=roles)), encoding="utf8")
            with self.assertRaises(ValueError):
                replay.calibration(folder)
            roles["developmentValidation"] = []
            (folder / "development-splits.json").write_text(json.dumps(dict(roles=roles)), encoding="utf8")
            registry["sources"][0]["permittedUse"]["modelParameterFitting"] = False
            (folder / "registry.json").write_text(json.dumps(registry), encoding="utf8")
            with self.assertRaises(ValueError):
                replay.calibration(folder)
            load.assert_not_called()


class KeyboardReplay(unittest.TestCase):
    def test_replay_resumes_only_a_matching_prefix(self):
        with TemporaryDirectory() as td:
            folder = Path(td)
            renderer = folder / "fake-renderer"
            renderer.write_bytes(b"test host")
            output = folder / "result.json"
            calls = []

            def fake(_exe, _pack, note, velocity, _output):
                calls.append((note, velocity))
                if len(calls) == 3:
                    raise RuntimeError("interrupted")
                return dict(note=note, velocity=velocity, scoreHash=replay.sha256(
                    replay.score(note, velocity)).hexdigest())

            with patch.object(replay, "render_strike", side_effect=fake), patch("builtins.print"):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    replay.replay(renderer, replay.BASE_PACK, output)
                saved = json.loads(output.read_bytes())
                self.assertEqual(len(saved["strikes"]), 2)
                resumed = replay.replay(renderer, replay.BASE_PACK, output)
                self.assertEqual(len(resumed["strikes"]), 63)
                self.assertEqual(len(calls), 64)
                replay.replay(renderer, replay.BASE_PACK, output)
                self.assertEqual(len(calls), 64)
                saved["strikes"][1]["scoreHash"] = "different"
                replay.write_report(output, saved)
                with self.assertRaisesRegex(ValueError, "event hash"):
                    replay.replay(renderer, replay.BASE_PACK, output)
                saved["strikes"].reverse()
                replay.write_report(output, saved)
                with self.assertRaisesRegex(ValueError, "order"):
                    replay.replay(renderer, replay.BASE_PACK, output)
                renderer.write_bytes(b"another host")
                with self.assertRaisesRegex(ValueError, "inputs differ"):
                    replay.replay(renderer, replay.BASE_PACK, output)

    def test_compiler_keeps_a_separate_parameter_pack_and_deterministic_provenance(self):
        from tools.acoustics import compile_keyboard_decay as cli

        data = observed()
        data.update(sourceUrl="synthetic", attribution="test fixture", inputSha256={})
        with TemporaryDirectory() as td:
            folder = Path(td)
            base = folder / "bundled.mlpiano"
            cli.write_pack(base, replay.BASE_PACK.read_text(encoding="ascii"))
            control = synth(observed(0))
            control["identity"].update(pack=replay.digest(base), renderer="synthetic")
            replay.write_report(folder / "scale.json", data)
            replay.write_report(folder / "control.json", control)
            trial, before = cli.fit(folder, data, control)
            first = (folder / "fit.json").read_bytes()
            self.assertEqual(len(json.loads(first)["calibrationStrikes"]), 16)
            self.assertEqual(json.loads(first)["modelSha256"], replay.digest(trial))
            cli.fit(folder, data, control)
            self.assertEqual(first, (folder / "fit.json").read_bytes())
            candidate = synth(data)
            candidate["identity"].update(pack=replay.digest(trial), renderer="synthetic")
            replay.write_report(folder / "candidate.json", candidate)
            review = cli.evaluate(folder, data, control, before, candidate, trial)
            self.assertFalse(review["passed"])
            self.assertIn("central/earlyHold/level", (folder / "comparison.md").read_text("utf8"))
            candidate["identity"]["renderer"] = "changed"
            with self.assertRaisesRegex(ValueError, "identity"):
                cli.evaluate(folder, data, control, before, candidate, trial)
            with self.assertRaisesRegex(ValueError, "differs"):
                cli.write_pack(trial, "unrelated")
            self.assertEqual(json.loads(first)["modelSha256"], replay.digest(trial))
