from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
import runpy
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import attack_trial, damper_return as trial, keyboard_balance


HERE = attack_trial.BASE.parent
EVIDENCE = HERE.parents[1] / "docs/audio/evidence/full-keyboard"
DAMPER = runpy.run_path(str(HERE / "damper_trial.py"))
CONTACT = DAMPER["apply_contact"]
LOADED = runpy.run_path(str(HERE / "loaded_trial.py"))


class DamperReturn(unittest.TestCase):
    def test_body_pickup_changes_audio_but_preserves_unpedalled_mechanics(self):
        with (ZipFile(EVIDENCE / "body-response.zip") as current,
              ZipFile(EVIDENCE / "register-response.zip") as prior):
            def body(name):
                return json.loads(current.read(f"body-{name}.json"))

            def register(name):
                return json.loads(prior.read(f"register-{name}.json"))

            index = json.loads(current.read("index.json"))
            ids = index["arms"]["body"]
            pickup = LOADED["build"]("body")
            self.assertEqual(sha256(pickup).hexdigest(), index["parent"])
            pack = CONTACT(pickup, "register", "development-88-damper-f12")
            self.assertEqual(sha256(pack).hexdigest(), ids["model"])
            sweep = body("tuning")
            self.assertEqual((sweep["modelSha256"], sweep["probeSha256"]), (ids["model"], ids["probe"]))
            self.assertEqual(len(sweep["rows"]), 160)
            for a, b in zip(sweep["rows"], register("tuning")["rows"], strict=True):
                for key in ("rate", "note", "velocity", "mechanicsSha256"):
                    self.assertEqual(a[key], b[key])
                self.assertNotEqual(a["pcm"], b["pcm"])
                self.assertLessEqual(abs(a["dominantFundamentalErrorCents"]), 1.)
            for pair in ("60-72", "48-60", "55-74"):
                a, b = body("receiver-"+pair), register("receiver-"+pair)
                self.assertEqual((a["packSha256"], a["probeSha256"]), (ids["model"], ids["receiver"]))
                for mode in ("connected", "disconnected"):
                    self.assertEqual(a[mode]["same"], mode == "disconnected")
                    for state in ("held", "rest"):
                        x, y = (data[mode]["rows"][state] for data in (a, b))
                        self.assertNotEqual(x["audio"], y["audio"])
                        for field in x.keys() - {"audio"}:
                            self.assertEqual(x[field], y[field])
            balance = body("balance")["models"]["trial"]
            self.assertEqual(balance["allKeys"], keyboard_balance.summarize(balance["rows"], 21, 108))
            self.assertGreater(balance["allKeys"]["monoDb"]["maxStepDb"], 1.5)
            attacks = body("attack")
            self.assertEqual(attacks["packSha256"]["trial"], ids["model"])
            self.assertEqual(attacks["rendererSha256"], ids["renderer"])
            for group in attacks["groups"].values():
                self.assertEqual(attack_trial.summarize(group["rows"], "trial"),
                                 group["meanAbsoluteErrors"]["trial"])

    def test_archived_measurements_against_the_pre_contact_keyboard(self):
        with ZipFile(EVIDENCE / "overlap-trial.zip") as archive:
            initial = archive.read("pack.mlpiano")
            history = {tuple(row["key"][:3]): row for row in json.loads(archive.read("trial.json"))["rows"]
                       if row["arm"] == "control" and row["key"][3] == .5}
        self.assertEqual(initial, attack_trial.BASE.read_text(encoding="ascii").encode("ascii"))
        with ZipFile(EVIDENCE / "damper-return.zip") as archive:
            reference = trial.reference(archive.read("reference.json"))
            for name, base, variant in (("screen", initial, "f2check"),
                                        ("grid", LOADED["build"]("register"), "f2")):
                report = json.loads(archive.read(name + ".json"))
                plan = json.loads(archive.read(name + "-plan.json"))
                self.assertEqual(name, report["suite"])
                self.assertEqual(plan["reference"], trial.REFERENCE)
                self.assertEqual(plan["identity"], report["identity"])
                candidate = CONTACT(base, "register", "development-88-damper-" + variant)
                for key, pack in (("control", base), ("candidate", candidate)):
                    self.assertEqual(report["identity"][key], sha256(pack).hexdigest())
                rows = report["rows"]
                result = trial.compare(rows, name, reference)
                self.assertEqual(json.loads(json.dumps(result)), report["result"])
                self.assertTrue(result["screeningPassed"], result["failures"])
                self.assertTrue(any(r["regressed"] for r in result["comparisons"]))
                for check in result["checks"]:
                    self.assertTrue(check["beforePedal"] and check["beforeRelease"])
                    if check["depth"] >= 96 or check["note"] >= 90:
                        self.assertTrue(check["pcm"])
                if name == "screen":
                    controls = [r for r in rows if r["arm"] == "control"]
                    self.assertEqual(len(controls), 27)
                    for row in controls:
                        data = history[tuple(row["key"])]
                        for label in data.keys() - {"key"}:
                            self.assertEqual(data[label], row[label])

    def test_tapered_grid_reuses_the_same_controller_and_same_host(self):
        source = EVIDENCE / "damper-return.zip"
        with ZipFile(source) as prior, ZipFile(EVIDENCE / "damper-taper.zip") as updated:
            plan = json.loads(updated.read("plan.json"))
            current = json.loads(updated.read("tapered.json"))
            previous = json.loads(prior.read("grid.json"))
            reference = trial.reference(prior.read("reference.json"))
        self.assertEqual(sha256(source.read_bytes()).hexdigest(), plan["parent"])
        self.assertEqual(plan["identity"], current["identity"])
        for field in ("control", "renderer"):
            self.assertEqual(previous["identity"][field], current["identity"][field])
        base = LOADED["build"]("register")
        candidate = CONTACT(base, "tapered", "development-88-damper-f3")
        self.assertEqual(sha256(candidate).hexdigest(), current["identity"]["candidate"])
        controls = [r for r in previous["rows"] if r["arm"] == "control"]
        self.assertEqual(len(controls), 102)
        self.assertEqual(len(current["rows"]), 102)
        rows = controls + current["rows"]
        result = trial.compare(rows, "grid", reference)
        self.assertEqual(json.loads(json.dumps(result)), current["result"])
        self.assertTrue(result["screeningPassed"], result["failures"])
        for old, new in zip(previous["result"]["summary"], result["summary"], strict=True):
            for field in ("shift", "window", "count"):
                self.assertEqual(old[field], new[field])
            self.assertLess(new["mae"]["candidate"], old["mae"]["candidate"])
            if new["window"] == trial.WINDOWS[0] and new["shift"] == 0.:
                self.assertEqual(new["regressions"], 15)
                self.assertLess(new["regressions"], old["regressions"])

        def middle_errors(data):
            return [abs(c["errors"]["candidate"]) for c in data["comparisons"]
                    if c["window"] == trial.WINDOWS[0] and c["shift"] == 0. and 48 <= c["note"] < 72]

        self.assertEqual(len(middle_errors(result)), 18)
        self.assertLess(np.mean(middle_errors(result)), np.mean(middle_errors(previous["result"])))
        for check in result["checks"]:
            self.assertTrue(check["beforePedal"] and check["beforeRelease"])
            if check["depth"] == 127:
                self.assertTrue(check["pcm"])

    def test_profile_changes_only_the_declared_keys(self):
        root = LOADED["build"]("body")
        applied = CONTACT(root)
        self.assertTrue(applied.startswith(root))
        rows = [row.split("=")[1].split(",") for row in applied[len(root):].decode().splitlines()]
        self.assertEqual([int(r[0]) for r in rows], list(range(21, 90)))
        values = np.array([[float(x), float(y)] for _, x, y in rows])
        np.testing.assert_allclose(values[[0, 27, 43, 68]],
                                   [[.06, .26], [.06, .87], [.043, 1.08], [.06, .51]])
        result = CONTACT(root, "register", "development-88-damper-f12")
        self.assertEqual(sha256(result).hexdigest(),
                         "497b966dd62937449aff5b8b380dc465e1a5651f7f69d5b0e42d37fb0376c2f2")
        self.assertEqual(CONTACT(root, "constant").count(b"damper_return="), len(rows))
        with self.assertRaises(ValueError):
            CONTACT(applied)
        with self.assertRaises(ValueError):
            CONTACT(root.replace(b"damper_clearance_lift=", b"other="))
        with self.assertRaises(ValueError):
            CONTACT(root, instrument_id="test\noutput_gain=1")
        with self.assertRaises(ValueError):
            CONTACT(root, "unregistered")

    def test_delayed_controller_event_and_float_prefixes(self):
        score = trial.events(60, 96, 64)
        self.assertEqual([int(r.split(",")[0]) for r in score.splitlines()],
                         [0, 26460, 48510, 70560, 114660])
        signal = np.zeros((116865, 2))
        signal[26460:70560] = [.25, -.25]
        signal[70560:] = [.125, -.125]
        windows = {"held": [.65, .9], "afterPedalledKeyOff": [1.2, 1.45]}
        original = trial.observe(signal, windows)
        self.assertAlmostEqual(original["levels"]["afterPedalledKeyOff"][1]
                               - original["levels"]["held"][1], 20*np.log10(.5))
        signal[70560, 1] *= -1
        changed = trial.observe(signal, windows)
        self.assertEqual(original["beforeRelease"], changed["beforeRelease"])
        self.assertNotEqual(original["pcm"], changed["pcm"])
        for invalid in (signal[:, :1], signal[1:], signal+1, signal*np.nan):
            with self.assertRaises(ValueError):
                trial.observe(invalid, windows)

    def test_native_screen_requires_all_controls_and_time_placements(self):
        ref = dict(strikes=[], windowsSeconds=["held", *trial.WINDOWS],
                   sourceUrl="synthetic", attribution="synthetic")
        rows = []
        digest = "1"*64
        for (n, v), depth in product(*trial.SUITES["screen"]):
            def levels(offset):
                return dict(held=[-6.]*3, afterPedalledKeyOff=[-9.+offset]*3,
                            beforePedalLift=[-12.+offset]*3)
            ref["strikes"].append(dict(midiNote=n, velocity=v, cc64=depth, pedalOffsetSeconds=.5,
                                       correctedDbfs=levels(-2. if depth == 64 else 0.),
                                       attack=dict(flags=[])))
            for arm in trial.ARMS:
                change = arm == "candidate" and depth == 64 and n < 90
                rows.append(dict(arm=arm, key=[n, v, depth], peak=.5, beforePedal=digest,
                                 beforeRelease=digest, pcm="2"*64 if change else digest, audio=digest,
                                 events=sha256(trial.events(n, v, depth).encode()).hexdigest(),
                                 levels=levels(-2. if change else 0.)))
        result = trial.compare(rows, "screen", ref)
        self.assertTrue(result["screeningPassed"])
        self.assertEqual(len(result["checks"]), 27)
        self.assertEqual(len(result["comparisons"]), 54)
        undamped = deepcopy(rows)
        row = next(r for r in undamped if r["arm"] == "candidate" and r["key"] == [92, 96, 64])
        row["pcm"] = "4"*64
        self.assertEqual(trial.compare(undamped, "screen", ref)["failures"], [
            dict(note=92, velocity=96, depth=64, check="pcm")])
        changed = deepcopy(rows)
        changed[1]["beforeRelease"] = "3"*64
        changed[3]["pcm"] = "3"*64
        changed[5]["peak"] = .98
        changed[1]["levels"]["beforePedalLift"][2] -= 50.
        failed = trial.compare(changed, "screen", ref)
        self.assertFalse(failed["screeningPassed"])
        self.assertEqual({f["check"] for f in failed["failures"]},
                         {"beforeRelease", "pcm", "peak", "mean absolute error"})
        for broken in (rows[:-1], rows+[rows[0]], [dict(rows[0], events=digest), *rows[1:]],
                       [dict(rows[0], peak=float("nan")), *rows[1:]]):
            with self.assertRaises(ValueError):
                trial.compare(broken, "screen", ref)
        with self.assertRaises(ValueError):
            trial.reference(b"{}")
