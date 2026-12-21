from hashlib import sha256
import json
import math
from pathlib import Path
import runpy
import unittest
from zipfile import ZipFile

from tools.acoustics import attack_trial, held_pressure


def read_archive(path):
    with ZipFile(path) as bag:
        return {Path(k).stem: json.loads(bag.read(k)) for k in bag.namelist()}


def second_order(connected):
    held = connected["rows"]["held"]
    energy = held["partialEnergy"]["rows"][7]["receiverMeanJ"][1]
    band = connected["tailBands"]["rows"][4]
    return (10*math.log10(energy/held["inputJ"]),
            band["deltaDbfs"] + 10*math.log10(band["powerFractions"][1]))


class UpperMobility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read_archive(held_pressure.REFERENCE.with_name("order-transfer.zip"))
        cls.index = cls.data["index"]
        cls.base_path = held_pressure.REFERENCE.with_name("board-loading.zip")
        cls.prior = read_archive(cls.base_path)
        cls.trial = runpy.run_path(str(attack_trial.BASE.with_name("upper_mobility_trial.py")))

    def test_only_adjust_inertia_and_matching_pickup(self):
        raw = self.trial["build"]()
        self.assertEqual(sha256(raw).hexdigest(), self.index["arms"]["upper"])
        parent = self.trial["PARENT"]["build"]()
        self.assertEqual(sha256(parent).hexdigest(), self.index["arms"]["board"])
        changed = 0
        for a, b in zip(parent.splitlines(), raw.splitlines(), strict=True):
            if a == b or a.startswith(b"instrument_id="):
                continue
            self.assertTrue(a.startswith(b"board_mode=") and b.startswith(b"board_mode="))
            original, current = (list(map(float, v[11:].split(b","))) for v in (a, b))
            self.assertEqual(original[:2], current[:2])
            self.assertEqual(original[5:], current[5:])
            self.assertTrue(720. < original[0] < 3900.)
            self.assertTrue(0 < current[2] < original[2])
            for col in (3, 4):
                self.assertTrue(math.isclose(current[col]/current[2],
                                             original[col]/original[2], rel_tol=1.e-10))
            changed += 1
        self.assertGreater(changed, 0)

    def test_observer_preserves_both_existing_controls(self):
        self.assertEqual(sha256(self.base_path.read_bytes()).hexdigest(), self.index["baseSha256"])
        for label in ("return", "board"):
            for n, r in self.index["intervals"]:
                observed = self.data[f"{label}-{n}-{r}"]["connected"]
                rows = {k: {name: v for name, v in row.items() if name != "partialEnergy"}
                        for k, row in observed["rows"].items()}
                self.assertEqual({**observed, "rows": rows},
                                 self.prior[f"{label}-receiver-{n}-{r}"]["connected"])

    def test_all_windows_and_silent_controls(self):
        for name, record in self.data.items():
            if "connected" not in record:
                continue
            self.assertEqual(record["probe"], self.index["orderProbe"])
            self.assertEqual(record["model"], self.index["arms"][name.split("-")[0]])
            for mode in ("connected", "disconnected"):
                if mode not in record:
                    self.assertFalse(name.startswith("upper-"))
                    continue
                result = record[mode]
                self.assertEqual(result["same"], mode == "disconnected")
                for row in result["rows"].values():
                    self.assertLess(row["maxSystemErrorJ"], 1.e-8)
                    means = row["partialEnergy"]["rows"]
                    self.assertEqual(len(means), 9)
                    for i, item in enumerate(means):
                        shift = self.index["shiftsMs"][i % 3]
                        self.assertEqual(item["shiftMs"], shift)
                        self.assertEqual(item["windowFrames"], self.index["windows"][i // 3])
                        for field in ("receiverMeanJ", "driverMeanJ"):
                            self.assertGreaterEqual(len(item[field]), 4)
                            self.assertTrue(all(math.isfinite(x) and x >= 0 for x in item[field]))
                        if mode == "disconnected":
                            self.assertEqual(sum(item["receiverMeanJ"]), 0.)
                    if mode == "connected":
                        ratio = sum(means[7]["receiverMeanJ"])/row["inputJ"]
                        self.assertAlmostEqual(10*math.log10(ratio), row["receiverTailOverInputDb"], 8)

    def test_keep_failed_low_octave_and_tuning_results(self):
        for n, r in self.index["intervals"]:
            base = self.data[f"board-{n}-{r}"]["connected"]
            trial = self.data[f"upper-{n}-{r}"]["connected"]
            neighbor = self.data[f"upper-{n}-{r+1}"]["connected"]
            for a, b in zip(trial["deltaOverDriverDb"], neighbor["deltaOverDriverDb"], strict=True):
                self.assertGreater(a-b, 26.)
            gains = [a-b for a, b in zip(second_order(trial), second_order(base), strict=True)]
            if n == 48:
                self.assertLess(max(gains), 1.)
            else:
                self.assertGreater(min(gains), 9.)
        for label in ("upper", "board"):
            checks = self.data[f"{label}-pitch40"]
            self.assertEqual(checks["model"], self.index["arms"][label])
            self.assertCountEqual([(row["rate"], row["velocity"]) for row in checks["rows"]],
                                  [(48000, 80), (48000, 24), (48000, 120), (44100, 24), (44100, 120)])
            for row in checks["rows"]:
                self.assertEqual(row["note"], 40)
                self.assertLess(row["dominantFundamentalErrorCents"], -1.)
