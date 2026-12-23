from hashlib import sha256
import json
from pathlib import Path
import runpy
import unittest
from zipfile import ZipFile

from tools.acoustics import attack_trial, held_pressure


def archive(name):
    with ZipFile(held_pressure.REFERENCE.with_name(name + ".zip")) as bag:
        return {Path(p).stem: json.loads(bag.read(p)) for p in bag.namelist()}


class BoardLoading(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = archive("board-loading")
        cls.index = cls.data["index"]
        cls.sources = {k: archive(k) for k in cls.index["references"]}
        cls.trial = runpy.run_path(str(attack_trial.BASE.with_name("board_loading_trial.py")))

    def test_only_the_shared_modes_change(self):
        models = []
        for label, fixture in (("return", self.trial["PARENT"]), ("board", self.trial)):
            raw = fixture["build"]()
            self.assertEqual(sha256(raw).hexdigest(), self.index["arms"][label]["model"])
            models.append(raw.decode("ascii").splitlines())
        changed = [0, 0]
        count = 0
        for left, right in zip(*models, strict=True):
            if left.startswith("instrument_id="):
                self.assertNotEqual(left, right)
                continue
            if not left.startswith("board_mode="):
                self.assertEqual(left, right)
                continue
            self.assertTrue(right.startswith("board_mode="))
            a, b = (list(map(float, row[11:].split(","))) for row in (left, right))
            self.assertEqual((len(a), len(b)), (93, 93))
            self.assertEqual(a[0], b[0])
            self.assertGreater(min(b[1:3]), 0.)
            if not 105. < a[0] < 1180.:
                self.assertEqual(left, right)
            if a[0] <= 295. or count < 14:
                self.assertEqual(a[5:], b[5:])
            for i in (3, 4):
                self.assertAlmostEqual(a[i]/a[2], b[i]/b[2], delta=1.e-10*abs(a[i]/a[2]))
            changed[int(count >= 14)] += left != right
            count += 1
        self.assertEqual(count, 212)
        self.assertTrue(all(changed))
        with self.assertRaises(ValueError):
            self.trial["mode"]("board_mode=100,1,1,0,0", 0)

    def test_paired_sources_are_bound_to_the_prior_experiment(self):
        self.assertCountEqual(self.index["arms"], ["return", "board"])
        for name, checksum in self.index["references"].items():
            raw = held_pressure.REFERENCE.with_name(name + ".zip").read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), checksum)
        source = self.sources["loaded-release"]
        self.assertEqual(self.index["arms"]["return"], source["index"]["arms"]["return"])
        self.assertEqual(self.data["return-release"], source["return-release"])
        release = self.data["board-release"]
        self.assertEqual(release["packSha256"]["trial"], self.index["arms"]["board"]["model"])
        self.assertEqual(release["inputSha256"], source["return-release"]["inputSha256"])
        self.assertEqual([row["velocity"] for row in release["rows"]], [49, 80, 96])
        for a, b in zip(release["rows"], source["return-release"]["rows"], strict=True):
            self.assertEqual(a["recorded"], b["recorded"])
            self.assertLess(abs(a["trial"]["releasedMinusHeldDb"] - a["recorded"]["releasedMinusHeldDb"]), 2.)

    def test_three_intervals_and_neighbours_include_nulls_and_off_band_power(self):
        self.assertEqual(self.index["controls"], [[48, 60], [60, 72], [55, 74]])
        for tag, ids in self.index["arms"].items():
            for n, r in self.index["controls"]:
                for j in (r, r+1):
                    name = f"{tag}-receiver-{n}-{j}"
                    record = self.data[name]
                    self.assertEqual((record["driver"], record["receiver"]), (n, j))
                    self.assertEqual((record["probeSha256"], record["packSha256"]),
                                     (ids["receiver"], ids["model"]))
                    for mode in ("connected", "disconnected"):
                        response = record[mode]
                        if tag == "return":
                            original = self.sources["loaded-release"][name][mode]
                            self.assertEqual({k: v for k, v in response.items() if k != "tailBands"}, original)
                        silent = mode == "disconnected"
                        self.assertEqual(response["same"], silent)
                        for t in response["rows"].values():
                            self.assertLess(t["maxSystemErrorJ"], 1.e-8)
                            if silent:
                                self.assertEqual(t["receiverMaxJ"], 0.)
                        bands = response["tailBands"]
                        self.assertAlmostEqual(bands["receiverHz"], 440*2**((j-69)/12))
                        self.assertEqual([b["shiftMs"] for b in bands["rows"]], [-5, 0, 5]*2)
                        for idx, b in enumerate(bands["rows"]):
                            self.assertEqual(b["windowFrames"], [24000, 36000] if idx < 3 else [36000, 69600])
                            powers = b["powerFractions"]
                            self.assertEqual(len(powers), 4)
                            if silent:
                                self.assertEqual(powers, [None]*4)
                                self.assertIsNone(b["deltaDbfs"])
                            else:
                                self.assertGreaterEqual(min(powers), 0.)
                                self.assertLessEqual(sum(powers), 1. + 1.e-12)
                                if idx >= 3:
                                    self.assertAlmostEqual(b["deltaDbfs"] - response["driverDbfs"],
                                                           response["deltaOverDriverDb"][idx-3])

    def test_stronger_low_and_twelfth_but_the_octave_remains_narrow(self):
        for n, r in self.index["controls"]:
            now, neighbour = (self.data[f"board-receiver-{n}-{j}"]["connected"] for j in (r, r+1))
            old = self.data[f"return-receiver-{n}-{r}"]["connected"]
            base = self.sources["radiation-projection"][f"concert-receiver-{n}-{r}"]["connected"]
            self.assertLess(abs(now["driverDbfs"] - base["driverDbfs"]), 1.5)
            for a, b, c in zip(*(p["deltaOverDriverDb"] for p in (now, neighbour, base)), strict=True):
                self.assertGreater(a-b, 20.)
                self.assertGreater(a-c, -2.)
            peak = now["rows"]["held"]["receiverMaxDb"] - base["rows"]["held"]["receiverMaxDb"]
            self.assertGreater(peak, -1. if n == 60 else 2.)
            late = now["tailBands"]["rows"][4]
            before = old["tailBands"]["rows"][4]
            if n == 60:
                self.assertGreater(late["powerFractions"][0], .995)
                self.assertLess(now["driverDbfs"] - old["driverDbfs"], -1.5)
            else:
                self.assertGreater(late["deltaDbfs"] - base["driverDbfs"] - base["deltaOverDriverDb"][1], 2.)
                self.assertGreater(now["rows"]["held"]["receiverTailOverInputDb"] -
                                   old["rows"]["held"]["receiverTailOverInputDb"], 2.)
                self.assertGreater(late["deltaDbfs"], before["deltaDbfs"])
                if n == 48:
                    self.assertLess(late["powerFractions"][1], before["powerFractions"][1])
