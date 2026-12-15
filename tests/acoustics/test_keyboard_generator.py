"""Development keyboard generation, geometry and input boundaries."""
from contextlib import redirect_stderr
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "keyboard_generator", Path(__file__).resolve().parents[2] / "fixtures/physical-keyboard/generate.py")
generate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generate)


FIXTURES = generate.BASE_PACK.parent


class GeneratorTests(unittest.TestCase):
    def test_default_and_alternate_packs_retain_their_v1_bytes(self):
        self.assertEqual(generate.model().encode("ascii"), generate.BASE_PACK.read_bytes())
        for args, expected in [
            (["--bass-radiation"], "53f9da9305ca96b41d12f970c8049d399b334314ce4275f9a12735d58dd6e7d2"),
            (["--treble-felt"], "13cfda9f380c08828315b9d844b00b5dfeb0f3bb57707e9575ebf3c1c60cf226"),
            (["--treble-felt", "--unloaded-tuning-correction", str(FIXTURES / "treble-felt-tuning.json")],
             "abe4ff12105202fe28977faebb972170df42d0b3b9ac519cf0a33bf86eb19183"),
        ]:
            with self.subTest(args=args), tempfile.TemporaryDirectory() as folder:
                output = Path(folder) / "trial.mlpiano"
                generate.main([*args, "--output", str(output)])
                self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), expected)

    @unittest.skipUnless(importlib.util.find_spec("scipy"), "measured dispersion requires SciPy")
    def test_measured_dispersion_pack_retains_its_v1_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "trial.mlpiano"
            generate.main(["--dispersion-calibration", str(FIXTURES / "disklavier-dispersion.json"),
                           "--output", str(output)])
            self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(),
                             "7b3f60521d1cf45234ba240f1d2784e7315b1b592877284d61199808c8233451")


class CalibrationTests(unittest.TestCase):
    def test_invalid_anchors_are_rejected_before_an_output_is_written(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "anchors.json"
            output = Path(folder) / "trial.mlpiano"
            for body in [
                '{"anchors":{},"anchors":{"60":0.001}}',
                '{"anchors":{"60":0.001,"60":0.002}}',
                '{"anchors":{"60":0.001,"060":0.002}}',
                '{"anchors":{"60":0.001},"velocity":true}',
                '{"anchors":{"60":0.001},"velocity":128}',
                '{"anchors":[]}', '{"anchors":{}}', '[]',
                *[f'{{"anchors":{{"{key}":0.001}}}}' for key in ("+60", " 60", "２０", "20", "109")],
                *[f'{{"anchors":{{"60":{value}}}}}' for value in
                  ("NaN", "Infinity", "-Infinity", "1e999", "true", '"0.001"', "0", "-1", "0.1")],
            ]:
                with self.subTest(body=body):
                    source.write_text(body, encoding="utf8")
                    with self.assertRaises(ValueError):
                        generate.main(["--dispersion-calibration", str(source), "--output", str(output)])
                    self.assertFalse(output.exists())

    def test_invalid_elastic_calibration(self):
        original = generate.read_calibration(generate.ELASTIC_CALIBRATION)
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "elastic.json"
            for field, value in [
                ("boardPortStiffnessNPerM", False), ("boardPortStiffnessNPerM", 1e8),
                ("c4DamperStrength", True), ("c4DamperStrength", 0), ("c4DamperStrength", 4.01),
                ("unloadedTuningCents", [0] * 87), ("unloadedTuningCents", [True] * 88),
                ("unloadedTuningCents", [-101] * 88), ("unloadedTuningCents", [math.inf] * 88),
            ]:
                with self.subTest(field=field, value=value), patch.object(generate, "ELASTIC_CALIBRATION", source):
                    source.write_text(json.dumps({**original, field: value}), encoding="utf8")
                    with self.assertRaises(ValueError):
                        generate.model()

    def test_tuning_offsets_bind_the_base_and_only_change_the_specified_key(self):
        base = generate.model()
        digest = hashlib.sha256(base.encode("ascii")).hexdigest()

        def corrected(offsets, expected=digest):
            return generate.model(tuning_correction={"basePackSha256": expected,
                                                      "offsetCentsByMidiNote": offsets})

        with self.assertRaises(ValueError):
            corrected({"60": 1}, "0" * 64)
        for offsets in ({"060": 1}, {"60": True}, {"60": None}, {"60": math.inf},
                        {"109": 1}, {"21": -99}, {"108": 101}):
            with self.subTest(offsets=offsets), self.assertRaises(ValueError):
                corrected(offsets)
        before, original = base.split("unloaded_tuning_cents=")
        after, revised = corrected({"60": 1}).split("unloaded_tuning_cents=")
        self.assertEqual(before, after)
        pairs = list(zip(original.split(","), revised.split(","), strict=True))
        self.assertEqual([n for n, (a, b) in enumerate(pairs, 21) if a != b], [60])
        a, b = pairs[60 - 21]
        self.assertAlmostEqual(float(b) - float(a), 1.0)

    def test_alternate_output_cannot_replace_sources_or_hard_links(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            base, elastic, anchors, tuning = [directory / name for name in
                                              ("base.mlpiano", "elastic.json", "anchors.json", "tuning.json")]
            with patch.object(generate, "BASE_PACK", base), patch.object(generate, "ELASTIC_CALIBRATION", elastic):
                for source in (base, elastic, anchors, tuning):
                    source.write_bytes(b"preserve")
                    linked = source.with_suffix(".link")
                    linked.hardlink_to(source)
                    for output in (source, linked):
                        with self.subTest(output=output), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                            generate.main(["--treble-felt", "--dispersion-calibration", str(anchors),
                                           "--unloaded-tuning-correction", str(tuning), "--output", str(output)])
                        self.assertEqual(source.read_bytes(), b"preserve")


if __name__ == "__main__":
    unittest.main()
