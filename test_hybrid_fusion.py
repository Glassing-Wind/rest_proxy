"""Check frozen comparisons without importing optional framework packages."""

from copy import deepcopy
import hashlib
import json
import unittest

from scripts.compare_hybrid_fusion import ARCHIVE, PROJECTS, check_case

HERE = ARCHIVE.parents[1] / "2026-12-15"


class FusionChecks(unittest.TestCase):
    def test_frozen_rankings_and_five_slot_budget(self):
        report = json.loads((HERE / "fusion.json").read_bytes())
        for project in PROJECTS:
            raw = (ARCHIVE / f"{project}.json").read_bytes()
            frozen = json.loads((HERE / "channels" / f"{project}.json").read_bytes())
            self.assertEqual(frozen["archive_sha256"], hashlib.sha256(raw).hexdigest())
            for case, item in zip(frozen["cases"], json.loads(raw)["cases"], strict=True):
                check_case(case, item)
                result = report["cases"][project + "/" + item["id"]]
                self.assertEqual(len(result["top"]), 8)
                for arm, hits in result["top"].items():
                    union = {ref for rows in case["lists"][arm.split("_")[0]].values() for ref, _ in rows}
                    self.assertEqual(len(hits), 5)
                    self.assertEqual(len(set(hits) & union), 5)
                    expected = [bool(set(hits).intersection(labels)) for labels in case["labels"]]
                    self.assertEqual(result["found"][arm], expected)
        for active, scope in ((True, "multipart"), (False, "controls")):
            for mode, scores in report["scores"][scope].items():
                found = [
                    case["found"][mode] for case in report["cases"].values() if (len(case["found"][mode]) > 1) == active
                ]
                self.assertEqual(scores["questions"], len(found))
                self.assertEqual(scores["hits"], sum(map(sum, found)))
                self.assertEqual(scores["complete"], sum(map(all, found)))

    def test_missing_reordered_or_repeated_hits_fail(self):
        source = json.loads((HERE / "channels/gin.json").read_bytes())["cases"][0]
        old = json.loads((ARCHIVE / "gin.json").read_bytes())["cases"][0]
        for change in ("reorder", "duplicate", "empty"):
            case = deepcopy(source)
            if change == "reorder":
                case["lists"]["short"]["text"].reverse()
            elif change == "duplicate":
                case["lists"]["wide"]["vector"][1] = case["lists"]["wide"]["vector"][0]
            else:
                case["lists"]["short"]["vector"] = []
            with self.assertRaises(ValueError):
                check_case(case, old)
