from hashlib import sha256
import json
import math
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parents[2] / "fixtures" / "physical-keyboard"
BRIDGE = runpy.run_path(str(HERE / "bridge_trial.py"))


def values(blob, field):
    return [list(map(float, row.split("=", 1)[1].split(",")))
            for row in blob.decode("ascii").splitlines() if row.startswith(field+"=")]


class BridgeTrial(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = runpy.run_path(str(HERE / "voicing_trial.py"))["build"]()
        cls.initial = BRIDGE["build"]("initial")
        cls.damped = BRIDGE["build"]("damped")
        cls.tuned = BRIDGE["build"]()

    def test_port_loading_follows_the_string_scale_and_respects_the_cap(self):
        self.assertEqual(values(self.tuned, "board_slope_limit"), [[4.]])
        self.assertNotIn(b"board_port_stiffness_n_per_m=", self.tuned)
        ks, = values(self.tuned, "board_port_stiffness_profile_n_per_m")
        self.assertEqual(len(ks), 88)
        self.assertEqual(ks[-1], 400)
        self.assertGreater(ks[0], 50)
        self.assertLess(ks[0], ks[39])
        courses = values(self.base, "course")
        for row, k in zip(values(self.base, "string"), ks, strict=True):
            n, cents = row[:2]
            mass = sum(c[3] for c in courses if c[0] == n)
            hz = 440 * 2**((n-69+cents/100)/12)
            self.assertAlmostEqual(k, min(400, 50 + .012*mass*(2*math.pi*hz)**2), places=8)
        with self.assertRaises(ValueError):
            BRIDGE["load_terms"]([s for s in self.base.decode("ascii").splitlines()
                                  if not s.startswith("course=21,")])

    def test_shared_board_trims_leave_mobility_and_hammer_input_unchanged(self):
        for key in ("direct_pickup", "hammer_radiation_mode", "felt", "felt_linear_n_per_m",
                    "partial", "string", "course", "board_ports", "unison_ports"):
            def lines(pack):
                return [s for s in pack.splitlines() if s.startswith(key.encode()+b"=")]
            self.assertTrue(lines(self.base), key)
            self.assertEqual(lines(self.tuned), lines(self.base))
        before = values(self.base, "board_mode")
        after = values(self.tuned, "board_mode")
        self.assertEqual(len(after), 212)
        for a, b in zip(before, after, strict=True):
            self.assertEqual(a[:3]+a[5:], b[:3]+b[5:])
            self.assertTrue(all(-1 <= x <= 1 for x in b[3:5]))
            self.assertAlmostEqual(a[3]*b[4], a[4]*b[3], places=10)

    def test_damping_and_tuning_are_separate_replayable_changes(self):
        def excluding(blob, key):
            return [s for s in blob.splitlines() if not s.startswith((b"instrument_id=", key))]
        self.assertEqual(excluding(self.initial, b"damper="), excluding(self.damped, b"damper="))
        for (n, a), (m, b) in zip(values(self.initial, "damper"), values(self.damped, "damper"), strict=True):
            self.assertEqual(n, m)
            if 55 <= n <= 65:
                self.assertAlmostEqual(b, 1.35*a, places=10)
            elif n <= 41 or n >= 74:
                self.assertEqual(a, b)
            else:
                self.assertTrue(a <= b <= 1.35*a)
        self.assertEqual(excluding(self.damped, b"unloaded_tuning_cents="),
                         excluding(self.tuned, b"unloaded_tuning_cents="))
        meta = json.loads((HERE / "bridge-tuning.json").read_bytes())
        self.assertEqual(sha256(self.initial).hexdigest(), meta["trainingPackSha256"])
        self.assertEqual(sha256(self.damped).hexdigest(), meta["basePackSha256"])
        original, = values(self.damped, "unloaded_tuning_cents")
        tuned, = values(self.tuned, "unloaded_tuning_cents")
        self.assertEqual(len(tuned), 88)
        for n, (x, y) in enumerate(zip(original, tuned, strict=True), 21):
            self.assertAlmostEqual(y-x, meta["offsetCentsByMidiNote"].get(str(n), 0), places=8)

    def test_cli_writes_once_and_never_modifies_the_source_instrument(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.mlpiano"
            cmd = [sys.executable, str(HERE / "bridge_trial.py"), "--output", str(target)]
            subprocess.run(cmd, check=True)
            self.assertEqual(target.read_bytes(), self.tuned)
            failed = subprocess.run(cmd+["--variant", "initial"], capture_output=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(target.read_bytes(), self.tuned)
