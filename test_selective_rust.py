"""Guard tests use no model server, index or private source data."""

import json
from unittest import TestCase
from unittest.mock import patch

from graphrag_core.selective_rust import Candidate, Support, propose, fill_code

QUERY = "Where is the request parsed, and how are errors handled?"


class EvidenceTests(TestCase):
    def setUp(self):
        self.visible = list("abcde")
        self.candidates = {k: Candidate(k, "path", 0.1) for k in "abcdefg"}
        hit = Support(8, frozenset({"parser"}), True)
        self.clauses = [
            {"a": hit, "c": Support(1, hit.cues, True)},
            {"d": hit, "f": Support(9, frozenset({"errors"}), True), "g": Support(8, frozenset({"handler"}), True)},
        ]

    def run_pass(self, pinned=(), veto=False, native=True):
        return propose(
            QUERY,
            self.visible,
            self.candidates,
            self.clauses,
            set(pinned),
            mode="code",
            veto=lambda a, b: veto,
            native=native,
        )

    def test_only_one_addition_even_if_native_inverts_order(self):
        with patch("graphrag_core.selective_rust._native_order", return_value=list("gfedcba")) as rust:
            result, receipt = self.run_pass()
        self.assertEqual(receipt["clause"], 2)
        self.assertEqual(result, list("abcdg"))
        self.assertEqual(rust.call_count, 1)
        self.assertNotIn("request", rust.call_args.args[0])
        self.assertEqual(self.run_pass(native=False)[0], list("abcdf"))
        self.assertEqual(self.visible, list("abcde"))

    def test_veto_stops_instead_of_displacing_another_source(self):
        self.assertEqual(self.run_pass(veto=True, native=False)[0], self.visible)

    def test_never_trade_unique_cues_or_protected_rows(self):
        self.clauses[0]["e"] = Support(0.1, frozenset({"context"}), False)
        with patch("graphrag_core.selective_rust._native_order") as rust:
            self.assertEqual(self.run_pass("c")[1]["status"], "protected")
            rust.assert_not_called()

    def test_no_new_evidence_no_call(self):
        self.clauses[1]["d"] = Support(8, frozenset({"errors", "handler"}), True)
        with patch("graphrag_core.selective_rust._native_order") as rust:
            self.assertEqual(self.run_pass()[1]["status"], "no_gap")
            rust.assert_not_called()

    def test_single_or_cross_publication_list_cannot_trigger(self):
        head = [dict(project_id="p", run_id=1, ref_id=k, content=k) for k in self.visible]
        pool = head + [dict(head[0], ref_id="g", run_id=2)]
        self.assertEqual(fill_code(QUERY, head, head, pool)[1]["status"], "scope")
        self.assertEqual(fill_code("Where is the parser?", head, head, pool)[1]["status"], "bypass")

    def test_native_policy_is_explicit(self):
        import sys
        from unittest.mock import Mock

        pack = Mock()
        pack.trace_diverse_texts.return_value = {"selection": dict(keep_indices=[], suppressed_indices=[])}
        with patch.dict(sys.modules, {"tree_sitter_language_pack": pack}):
            with self.assertRaises(ValueError):
                self.run_pass()
        self.assertTrue(all(v is False for v in json.loads(pack.trace_diverse_texts.call_args.args[-1]).values()))


class FrozenResultsTests(TestCase):
    def test_all_anchored_slots_and_scores(self):
        import hashlib
        from pathlib import Path

        here = Path(__file__).resolve().parent
        dest = here / "benchmarks/reports/2026-12-15/selective-rust"
        for group in ("fresh", "reviewed"):
            report = json.loads((dest / f"{group}.json").read_bytes())
            self.assertEqual(
                report["ranker_sha256"],
                hashlib.sha256((here / "graphrag_core/selective_rust.py").read_bytes()).hexdigest(),
            )
            original = {}
            for project, fingerprint in report["inputs"].items():
                path = (
                    dest / f"corpus-{project}.json"
                    if group == "fresh"
                    else dest.parents[1] / "2026-12-14/hybrid-context" / f"{project}.json"
                )
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), fingerprint)
                doc = json.loads(path.read_bytes())
                for case in doc["cases"]:
                    original[project + "/" + case["id"]] = case
            records = [json.loads(line) for line in (dest / f"{group}.jsonl").read_text().splitlines()]
            self.assertEqual(len(records), len(original))
            self.assertEqual({r["key"] for r in records}, set(original))
            for rec in records:
                old = original[rec["key"]]
                current = rec["arms"]["multipart"]
                self.assertEqual(current["ids"], [v["ref_id"] for v in old["results"]["multipart"]])
                self.assertEqual(current["positions"], [v["positions"]["multipart"] for v in old["targets"]])
                protected = set(current["ids"]) - set(rec["arms"]["default"]["ids"])
                for mode in ("rules", "selective"):
                    row = rec["arms"][mode]
                    self.assertEqual(len(set(row["ids"])), 5)
                    self.assertEqual(len(row["ids"]), 5)
                    self.assertEqual(row["ids"][:2], current["ids"][:2])
                    self.assertTrue(protected.issubset(row["ids"]))
                    if row["receipt"]["status"] == "changed":
                        drop = row["receipt"]["removed"]
                        self.assertEqual(row["ids"][:-1], [k for k in current["ids"] if k != drop])
                        self.assertEqual(row["ids"][-1], row["added_citation"]["ref_id"])
                    else:
                        self.assertEqual(row["ids"], current["ids"])
                    if not rec["active"] or len(rec["labels"]) == 1:
                        self.assertEqual(row["ids"], current["ids"])
                    for prev, now in zip(current["positions"], row["positions"], strict=True):
                        if prev:
                            self.assertTrue(now)
                            self.assertEqual(current["ids"][prev - 1], row["ids"][now - 1])
            for mode, summary in report["summary"].items():
                multi = [r["arms"][mode]["positions"] for r in records if len(r["labels"]) > 1]
                self.assertEqual(sum(sum(map(bool, x)) for x in multi), summary["hits"])
                self.assertEqual(sum(map(all, multi)), summary["complete"])
