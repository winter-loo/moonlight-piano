from copy import deepcopy
import json
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import bridge_decay as b


class BridgeDecay(unittest.TestCase):
    def test_noise_margin_window_placement_and_truncation(self):
        fs = 1000
        t = (np.arange(3500)-300)/fs
        x = np.where(t < 0, .01, 10**(-t/2))
        trace = b.trace(np.column_stack((x, -x)), fs, 300, recorded=True)
        self.assertAlmostEqual(trace["backgroundRms"], .01)
        for row in trace["levels"]:
            self.assertEqual(row["relativeDb"][0], 0.)
            self.assertAlmostEqual(row["relativeDb"][2], -8.)
            self.assertAlmostEqual(row["relativeDb"][6], -28.)
            self.assertIsNone(row["rms"][7])
            self.assertIsNone(row["relativeDb"][7])
        longer = np.r_[x, np.full(2000, .019)]
        observation = b.trace(longer[:, None], fs, 300, recorded=True)
        for row in observation["levels"]:
            self.assertAlmostEqual(row["rms"][-1], .019)
            self.assertIsNone(row["relativeDb"][-1])
            self.assertFalse(row["valid"][-1])

    def test_quiet_anchor_cannot_create_a_relative_level(self):
        x = np.ones((5300, 2))
        x[900:] = 100.
        result = b.trace(x, 1000, 300, recorded=True)
        for row in result["levels"]:
            self.assertTrue(row["valid"][-1])
            self.assertTrue(all(v is None for v in row["relativeDb"]))
        with self.assertRaises(ValueError):
            b.trace(x, 1000, 0, recorded=True)
        with self.assertRaises(ValueError):
            b.trace(np.array([[np.nan]]), 1000, 0, recorded=False)
        with self.assertRaises(ValueError):
            b.location(37)

    def test_summary_requires_all_three_strikes_and_all_offsets(self):
        rows = [dict(note=60, take=t, bridge=dict(levels=[
            dict(shiftSeconds=shift, relativeDb=[-float(j)]*len(b.CENTERS))
            for shift in b.SHIFTS])) for j, t in enumerate(b.plath.TAKES)]
        rows[1]["bridge"]["levels"][2]["relativeDb"][1] = None
        summary = b.envelopes(rows, "bridge")
        self.assertEqual(summary[0]["rangeDb"], [-2., 0.])
        self.assertEqual(summary[1]["medianDb"], -1.)
        self.assertEqual(summary[1]["available"], 8)
        self.assertIsNone(summary[1]["rangeDb"])
        with self.assertRaises(ValueError):
            b.envelopes([rows[0], rows[1], deepcopy(rows[0])], "bridge")
        rows[2]["bridge"]["levels"].pop()
        with self.assertRaises(ValueError):
            b.envelopes(rows, "bridge")

    def test_frozen_measurements_match_registry_and_replay_all_summaries(self):
        root = b.ROOT / "data/acoustic"
        sources = {s["id"]: s for s in json.loads((root / "registry.json").read_bytes())["sources"]}
        split = json.loads((root / "development-splits.json").read_bytes())
        calibration = set(split["roles"]["calibration"])
        with ZipFile(b.ROOT / "docs/audio/evidence/full-keyboard/bridge-decay.zip") as archive:
            data = json.loads(archive.read("calibration.json"))
        self.assertEqual(data["centersSeconds"], list(b.CENTERS))
        self.assertEqual(data["shiftsSeconds"], list(b.SHIFTS))
        self.assertEqual(data["sampleRateHz"], 50000)
        self.assertEqual([r["note"] for r in data["rows"]], list(b.NOTES))
        for source_id, info in data["inputs"].items():
            source = sources[source_id]
            b.check_use(source)
            self.assertEqual(info["attribution"], source["license"]["attribution"])
            self.assertEqual(info["sha256"], {a["id"]: a["integrity"]["sha256"] for a in source["assets"]})
            for name in info["sha256"].keys() - {"license"}:
                self.assertIn(f"{source_id}:{name}", calibration)
        for row in data["rows"]:
            for take in row["takes"]:
                self.assertEqual(take["note"], row["note"])
                self.assertEqual((take["source"], take["key"]), b.location(row["note"]))
                for ext in ("txt", "csv"):
                    self.assertIn(f"{take['key']}-{take['take']}-{ext}",
                                  data["inputs"][take["source"]]["sha256"])
            for channel in ("pressure", "bridge"):
                self.assertEqual(b.envelopes(row["takes"], channel), row[channel])
                for take in row["takes"]:
                    measurement = take[channel]
                    self.assertEqual(len(measurement["first100msRmsBy10ms"]), 10)
                    for series in measurement["levels"]:
                        floor = measurement["backgroundRms"] * 10**(b.MARGIN_DB/20)
                        self.assertEqual(series["valid"], [x > floor for x in series["rms"]])
                        for rms, actual in zip(series["rms"], series["relativeDb"], strict=True):
                            if min(rms, series["rms"][0]) <= floor:
                                self.assertIsNone(actual)
                            else:
                                self.assertAlmostEqual(20*np.log10(rms/series["rms"][0]), actual)
        for channel, complete in (("pressure", 112), ("bridge", 100)):
            self.assertEqual(sum(e["rangeDb"] is not None for r in data["rows"] for e in r[channel]),
                             complete)
