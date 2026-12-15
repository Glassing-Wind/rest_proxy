"""Offline checks for paired queries, provenance, and the frozen live reports."""

import json
from pathlib import Path
import unittest

from scripts.benchmark_multipart_hybrid import (
    ARTIFACT_SHA,
    DIM,
    LANGUAGES,
    LIMIT,
    MODEL,
    MODES,
    POOL,
    ResponseAudit,
    anchored_replay,
    candidate_limit,
    check_pair,
    fixtures,
    ids,
    summarize,
)

REPORTS = Path(__file__).resolve().parent / "benchmarks/reports/2026-12-14/hybrid"


class BenchmarkGuards(unittest.TestCase):
    def test_actual_response_identity(self):
        audit = ResponseAudit()
        good = {"model": MODEL, "data": [{"embedding": [0.2] * DIM}]}
        audit.record(good)
        for wrong in ({"data": good["data"]}, dict(good, model="unrelated"), dict(good, data=[{"embedding": [1]}])):
            with self.assertRaises(ValueError):
                audit.record(wrong)
        self.assertEqual(audit.inputs, 1)

    def test_paired_search_requires_same_query_vectors_and_order(self):
        row = {"ref_id": "a"}
        arms = {"baseline": [row], "pool": [row], "multipart": [row]}
        self.assertFalse(check_pair(arms, "Where does the server start?", ["q"] * 4))
        for bad in (["q"] * 3, ["q"] * 3 + ["other"]):
            with self.assertRaises(ValueError):
                check_pair(arms, "How does it work?", bad)
        with self.assertRaises(ValueError):
            check_pair(dict(arms, multipart=[{"ref_id": "b"}]), "How does it work?", ["q"] * 4)
        with self.assertRaises(ValueError):
            check_pair(dict(arms, pool=[row, row]), "How does it work?", ["q"] * 4)

    def test_diagnostic_preserves_original_leader_and_deduplicates(self):
        query = "Where are jobs scheduled and what clears expired cache entries?"
        head = [{"ref_id": key, "content": "schedule jobs"} for key in "abcde"]
        pool = [head[1], {"ref_id": "f", "content": "def clear_expired_cache_entries(): pass"}] + head[2:]
        result = ids(anchored_replay(query, head, pool))
        self.assertEqual(result, list("abcdf"))
        self.assertEqual(ids(head), list("abcde"))

    def test_broader_pool_and_reranking_are_isolated(self):
        target = {"path": "sample.rs", "line": 12, "positions": dict.fromkeys(MODES, 1)}
        target["positions"]["wide_head"] = None
        rows = {name: [{"ref_id": name}] for name in MODES}
        summary = summarize([{"id": "sample", "active": True, "targets": [target], "results": rows}])
        self.assertEqual(len(summary["depth"]["lost"]), 1)
        self.assertEqual(len(summary["ranking"]["gained"]), 1)
        self.assertEqual(summary["overall"]["lost"], [])
        self.assertEqual(summary["overall"]["gained"], [])


class LiveReports(unittest.TestCase):
    def test_frozen_inputs_budget_and_paired_totals(self):
        for name in LANGUAGES:
            with self.subTest(name=name):
                doc = json.loads((REPORTS / f"{name}.json").read_bytes())
                rev, fingerprints, inputs = fixtures(name)
                self.assertEqual((doc["revision"], doc["fixture_sha256"]), (rev, fingerprints))
                self.assertEqual(doc["model"]["model"], MODEL)
                self.assertEqual(doc["model"]["dimension"], DIM)
                self.assertEqual(doc["model"]["artifact_sha256"], ARTIFACT_SHA)
                self.assertEqual(doc["verified_vectors"], 1 + doc["chunks"] + 4 * len(inputs))
                self.assertEqual(doc["limit"], LIMIT)
                self.assertEqual(doc["pool_limit"], POOL)
                cases = doc["cases"]
                for case, expected in zip(cases, inputs, strict=True):
                    self.assertEqual(case["id"], expected["id"])
                    self.assertEqual(case["active"], candidate_limit(expected["query"], LIMIT) == POOL)
                    for answer, target in zip(case["targets"], expected["targets"], strict=True):
                        self.assertEqual({k: answer[k] for k in target}, target)
                        for arm, pos in answer["positions"].items():
                            if not pos:
                                continue
                            if arm == "pool":
                                self.assertLessEqual(pos, case["pool_size"])
                                continue
                            row = case["results"][arm][pos - 1]
                            self.assertEqual(row["path"], target["path"])
                            self.assertTrue(row["start"] <= target["line"] <= row["end"])
                    for rows in case["results"].values():
                        self.assertLessEqual(len(rows), LIMIT)
                        self.assertEqual(len(rows), len(set(ids(rows))))
                    rows = case["results"]
                    if case["active"]:
                        self.assertEqual(rows["wide_head"][0], rows["multipart"][0])
                    else:
                        self.assertEqual(rows["baseline"], rows["multipart"])
                    self.assertEqual(rows["anchored"][0], rows["baseline"][0])
                for label, multipart in (("multipart", True), ("controls", False)):
                    group = [c for c in cases if (len(c["targets"]) > 1) == multipart]
                    self.assertEqual(summarize(group), doc["summary"][label])
                self.assertFalse(doc["summary"]["controls"]["overall"]["order_changed"])


if __name__ == "__main__":
    unittest.main()
