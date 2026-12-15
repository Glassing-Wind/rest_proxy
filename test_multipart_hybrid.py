"""Offline checks for paired queries, provenance, and the frozen live reports."""

import json
from pathlib import Path
import unittest

from scripts import audit_multipart_context as context
from scripts.benchmark_multipart_hybrid import (
    ARTIFACT_SHA,
    DIM,
    LANGUAGES,
    LIMIT,
    MODEL,
    MODES,
    ORIGINAL,
    POOL,
    PRESERVATION,
    RECOVERY_PROJECTS,
    ResponseAudit,
    anchored_replay,
    candidate_limit,
    check_pair,
    fixtures,
    ids,
    summarize,
)
from scripts.audit_multipart_recovery import audit
from scripts.compare_multipart_hybrid import compare

REPORTS = Path(__file__).resolve().parent / "benchmarks/reports/2026-12-14/hybrid"
CURRENT = REPORTS.with_name("hybrid-preservation")
RECOVERY = REPORTS.with_name("hybrid-recovery")
CONTEXT = REPORTS.with_name("hybrid-context")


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

    def test_paired_replay_checks_channel_protection_and_native_depth(self):
        query = "Where are jobs scheduled and what clears expired cache entries?"
        head = [{"ref_id": key, "content": "schedule jobs"} for key in "abcde"]
        fresh = {"ref_id": "f", "content": "def clear_expired_cache_entries(): pass"}
        arms = dict(baseline=head, pool=[fresh] + head, text=head[:3], vector=[head[4], head[0]])
        with self.assertRaisesRegex(ValueError, "replay"):
            check_pair(dict(arms, multipart=head[:4] + [fresh]), query, ["q"] * 4)
        arms["multipart"] = head[:3] + [head[4], fresh]
        self.assertTrue(check_pair(arms, query, ["q"] * 4))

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
        for directory, projects in (
            (REPORTS, ORIGINAL),
            (CURRENT, PRESERVATION),
            (RECOVERY, RECOVERY_PROJECTS),
            (CONTEXT, LANGUAGES),
            (CONTEXT / "before", ("persistence", "uv_filename")),
            (CONTEXT / "first-pass", ("persistence",)),
        ):
            for name in projects:
                with self.subTest(name=name, directory=directory.name):
                    self.check_report(directory, name)

    def check_report(self, directory, name):
        legacy = directory == REPORTS
        doc = json.loads((directory / f"{name}.json").read_bytes())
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
            active = candidate_limit(expected["query"], LIMIT) == POOL
            # The archived filter mistook unquoted Rust paths for field prefixes.
            if legacy and "::" in expected["query"]:
                active = False
            self.assertEqual(case["active"], active)
            if not legacy:
                self.assertEqual(active, len(expected["targets"]) > 1)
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
                self.assertEqual(rows["wide_head" if legacy else "baseline"][0], rows["multipart"][0])
                if not legacy:
                    self.assertEqual(rows["wide_head"][0], rows["wide_ranked"][0])
            else:
                self.assertEqual(rows["baseline"], rows["multipart"])
            self.assertEqual(rows["anchored"][0], rows["baseline"][0])
        for label, multipart in (("multipart", True), ("controls", False)):
            group = [c for c in cases if (len(c["targets"]) > 1) == multipart]
            self.assertEqual(summarize(group, legacy=legacy), doc["summary"][label])
        self.assertFalse(doc["summary"]["controls"]["overall"]["order_changed"])

    def test_recovery_uses_frozen_denominator_and_preserves_known_evidence(self):
        result = audit(CURRENT, RECOVERY)
        self.assertEqual(result, json.loads((RECOVERY / "audit.json").read_text()))
        self.assertEqual(result["recovery"]["eligible_count"], 21)
        self.assertEqual(result["original"]["multipart"]["questions"], 97)
        self.assertEqual(result["fresh"]["multipart"]["questions"], 24)
        self.assertEqual(result["combined"]["controls"]["questions"], 28)
        for group in ("original", "fresh", "combined"):
            for comparison in ("vs_previous", "vs_baseline"):
                delta = result[group]["multipart"][comparison]
                self.assertFalse(delta["targets_lost"])
                self.assertFalse(delta["questions_lost"])
                self.assertFalse(delta["leader_changed"])
                self.assertFalse(result[group]["controls"][comparison]["order_changed"])

    def test_context_preserves_gains_and_matches_the_review_ledger(self):
        from hashlib import sha256

        report = context.audit(RECOVERY, CONTEXT)
        self.assertEqual(report, json.loads((CONTEXT / "audit.json").read_text()))
        self.assertEqual(report["original_recovery"], audit(CURRENT, RECOVERY)["recovery"])
        self.assertEqual(len(report["gains_retained"]), 11)
        self.assertEqual(report["gains_lost"], [])
        reviews = report["reviews"]
        self.assertEqual(len(reviews["pairs"]), 41)
        self.assertEqual(reviews["agreement"], {"keep": 13, "replace": 19, "tie": 6})
        self.assertEqual(reviews["disagreements_with_decision"], [])
        self.assertEqual(reviews["counts"]["keep_keep"], 15)
        self.assertEqual(reviews["counts"]["replace_replace"], 19)
        self.assertEqual(
            sha256((CONTEXT / "reviews.json").read_bytes()).hexdigest(),
            "8d250b37c5cc41ccf1279e7017c614eb7d578dd1820396866be1f9b80c8a0c8c",
        )
        revised = report["reviewed_sets"]["multipart"]
        self.assertEqual(revised["scores"]["multipart"], revised["before"])
        self.assertFalse(revised["vs_before"]["targets_lost"])
        self.assertFalse(revised["vs_before"]["targets_gained"])
        self.assertEqual(report["holdout"]["multipart"]["questions"], 12)
        self.assertEqual(report["holdout_first_pass"]["changes"]["persistence/persistence-03"], "keep")
        self.assertEqual(report["holdout"]["changes"]["persistence/persistence-03"], "replace")
        self.assertEqual(report["transfer"]["multipart"]["questions"], 12)
        self.assertEqual(report["transfer"]["multipart"]["vs_before"]["order_changed"], [])
        self.assertEqual(report["transfer"]["controls"]["scores"]["baseline"]["hits"], 0)
        for group in ("reviewed_sets", "holdout_first_pass", "holdout", "transfer"):
            self.assertFalse(report[group]["controls"]["vs_before"]["order_changed"])
            self.assertFalse(report[group]["multipart"]["vs_before"]["leader_changed"])

    def test_context_comparison_rejects_rerouting_and_inconsistent_ranks(self):
        from copy import deepcopy

        original = json.loads((RECOVERY / "axum.json").read_text())["cases"][0]
        revised = json.loads((CONTEXT / "axum.json").read_text())["cases"][0]
        self.assertEqual(context._outcome("axum-01", original, revised), "keep")
        for field in ("order", "position", "pool"):
            bad = deepcopy(revised)
            if field == "order":
                bad["results"]["multipart"][-2:] = bad["results"]["multipart"][-2:][::-1]
            elif field == "position":
                bad["targets"][0]["positions"]["multipart"] = None
            else:
                bad["pool_sha256"] = "0" * 64
            with self.assertRaises(ValueError):
                context._outcome("test", original, bad)

    def test_comparison_rejects_drift_or_a_changed_previous_answer(self):
        from copy import deepcopy
        from scripts.audit_multipart_recovery import _verify_replay

        before = json.loads((CURRENT / "gin.json").read_text())["cases"][0]
        after = json.loads((RECOVERY / "gin.json").read_text())["cases"][0]
        for change in ("previous", "pool_sha256", "anchor_sha256"):
            bad = deepcopy(after)
            if change == "previous":
                bad["results"]["previous"].reverse()
            elif change == "pool_sha256":
                bad[change] = "0" * 64
            else:
                bad["targets"][0][change] = "0" * 64
            with self.assertRaises(ValueError):
                _verify_replay("test", bad, before)

    def test_compare_matches_stored_summary(self):
        comparison = compare(REPORTS, CURRENT)
        self.assertEqual(comparison, json.loads((CURRENT / "comparison.json").read_text()))
        self.assertEqual(comparison["combined"]["multipart"]["questions"], 97)
        self.assertEqual(comparison["combined"]["controls"]["questions"], 22)
        self.assertEqual(comparison["stability"]["questions"], 89)
        for field, changed in comparison["stability"].items():
            if field.endswith("_changed"):
                self.assertEqual(changed, [], field)
        for group in ("original", "fresh", "combined"):
            self.assertFalse(comparison[group]["multipart"]["vs_baseline"]["targets_lost"])
            self.assertFalse(comparison[group]["multipart"]["vs_baseline"]["questions_lost"])
            self.assertFalse(comparison[group]["multipart"]["vs_baseline"]["leader_changed"])
            self.assertFalse(comparison[group]["controls"]["vs_baseline"]["order_changed"])


if __name__ == "__main__":
    unittest.main()
