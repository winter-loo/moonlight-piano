import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.acoustics import keyboard_provenance as provenance


class KeyboardProvenance(unittest.TestCase):
    def setUp(self):
        self.files = provenance.read_chain()
        self.fit = json.loads(self.files["fit.json"])
        self.scale = json.loads(self.files["scale.json"])
        self.control = json.loads(self.files["control.json"])
        data = provenance.ROOT / "data/acoustic"
        self.registry = json.loads((data / "registry.json").read_bytes())
        self.roles = json.loads((data / "development-splits.json").read_bytes())["roles"]

    def test_mixed_line_endings_are_preserved_and_checked_before_normalizing(self):
        check = provenance.check_scripts
        hashes = check(self.files, self.fit, self.scale, self.control)
        self.assertEqual(len(hashes), 6)
        self.assertEqual(hashes["keyboard_decay.py"]["crlfLines"], 2)
        name = "source/keyboard_decay.py.txt"
        self.files[name] = self.files[name].replace(b"\r\n", b"\n")
        with self.assertRaisesRegex(ValueError, "historical source"):
            check(self.files, self.fit, self.scale, self.control)

    def test_untrusted_archive_cannot_select_its_own_hash(self):
        with patch.object(provenance, "CHAIN_SHA256", "0" * 64):
            with self.assertRaisesRegex(ValueError, "frozen development"):
                provenance.read_chain()

    def test_offline_receipt_preserves_failures_and_distinct_voices(self):
        saved = json.loads((provenance.EVIDENCE / "keyboard-decay-provenance.json").read_bytes())
        offline = dict(saved, rawRemeasured=False, rendererBytesChecked=False)
        provenance.check_receipt(offline)
        for change in (dict(calibrationPassed=True), dict(releaseApproved=True),
                       dict(failures=[]), dict(package=saved["nativeSwitchPackage"])):
            with self.assertRaisesRegex(ValueError, "reproduced trial"):
                provenance.check_receipt(dict(offline, **change))
        with patch.object(provenance, "RECEIPT_SHA256", "f" * 64):
            with self.assertRaisesRegex(ValueError, "historical receipt"):
                provenance.check_receipt(offline)

    def test_only_the_registered_calibration_source_and_license_are_allowed(self):
        check = provenance.check_registry
        check(self.fit, self.registry, self.roles)
        for field, value in (("role", "developmentValidation"), ("attribution", ""),
                             ("sourceUrl", "other"), ("inputSha256", {}),
                             ("inputSha256", dict(self.fit["inputSha256"], other="0" * 64))):
            with self.subTest(field=field), self.assertRaises(ValueError):
                check(dict(self.fit, **{field: value}), self.registry, self.roles)
        self.roles["crossPianoValidation"].append(provenance.SOURCE + ":dry-master")
        with self.assertRaisesRegex(ValueError, "split"):
            check(self.fit, self.registry, self.roles)
        self.roles["crossPianoValidation"].pop()
        source = next(s for s in self.registry["sources"] if s["id"] == provenance.SOURCE)
        source["permittedUse"]["modelParameterFitting"] = False
        with self.assertRaisesRegex(ValueError, "permissions"):
            check(self.fit, self.registry, self.roles)

    def test_unrelated_parameter_changes_and_hidden_data_are_rejected(self):
        base, model = self.files["bundled.mlpiano"], self.files[provenance.MODEL]
        keys = self.fit["keys"]
        self.assertEqual(len(provenance.audit_delta(base, model, keys)), 67)
        for altered in (model.replace(b"output_gain=0.011\n", b"output_gain=0.012\n"),
                        model + b"#sample=UklGRg==\n", model.replace(b"\n", b"\r\n")):
            self.assertNotEqual(model, altered)
            with self.assertRaisesRegex(ValueError, "declared decay"):
                provenance.audit_delta(base, altered, keys)
        with self.assertRaises(ValueError):
            provenance.audit_delta(base, model, keys[:-1])

    def replay(self):
        with TemporaryDirectory() as folder:
            return provenance.replay_trial(Path(folder), self.files, self.fit, self.scale, self.control)

    def test_frozen_acoustic_rejection_cannot_be_rewritten_as_a_pass(self):
        result = self.replay()
        self.assertFalse(result["passed"])
        self.assertEqual(len(result["failures"]), 15)
        self.files["comparison.json"] = b'{"passed":true,"failures":[]}'
        with self.assertRaisesRegex(ValueError, "comparison"):
            self.replay()

    def test_changed_fit_or_render_inputs_cannot_be_relabelled(self):
        self.fit["keys"][0]["wideRange"][0] += 0.01
        with self.assertRaisesRegex(ValueError, "calibration record"):
            self.replay()
        self.fit = json.loads(self.files["fit.json"])
        self.files["control.json"] += b"\n"
        with self.assertRaisesRegex(ValueError, "calibration record"):
            self.replay()
