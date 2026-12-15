"""Pure regression checks for clause coverage and code-specific evidence."""

from copy import deepcopy
import unittest

from graphrag_core.code_evidence import candidate_limit, rerank_code
from graphrag_core.multipart import Evidence, Match, rank_clause, select_evidence, split_question

QUESTION = "Which method builds the invoice and what clears expired cache entries?"


def row(name, text, **extra):
    return dict(project_id="p", run_id="run", file_path="same.py", ref_id=name, content=text, **extra)


def candidate(key, score=8):
    return Match(score, Evidence(key, frozenset(["example"])))


class SharedPolicyTests(unittest.TestCase):
    def test_explicit_clauses(self):
        self.assertEqual(len(split_question(QUESTION)), 2)
        self.assertEqual(len(split_question("What runs? Why then? Where next?")), 3)
        for text in ("Where are blue and red birds?", QUESTION[:-1], "and what now?"):
            self.assertEqual(split_question(text), ())

    def test_local_frequency_stable_ties_and_weights(self):
        features = [
            Evidence("a", frozenset(["common"])),
            Evidence("b", frozenset(["common"])),
            Evidence("c", frozenset(["distinct"])),
            Evidence("d", frozenset(["title"]), downweight=frozenset(["title"])),
            Evidence("e", frozenset(), bonus=90),
        ]
        hits = rank_clause(features)
        self.assertEqual([hit.row.key for hit in hits], list("cbad"))
        self.assertEqual(hits, rank_clause(reversed(features)))

    def test_late_pins_protected_slots_and_duplicate_winners(self):
        visible = list("abcde")
        rankings = [[candidate(k)] for k in "ffghe"]
        selected, receipt = select_evidence(visible, rankings, protected={"c"})
        self.assertEqual(selected, list("acefg"))
        self.assertEqual([v[0] for v in receipt.values()], [1, 3])
        self.assertEqual(visible, list("abcde"))
        self.assertEqual(select_evidence(visible, rankings, protected=set("cde")), (visible, {}))

    def test_threshold_margin_and_veto(self):
        ids = list("abcde")
        for ranking in ([candidate("f", 6)], [candidate("f", 11), candidate("d", 10)]):
            self.assertEqual(select_evidence(ids, [ranking]), (ids, {}))
        self.assertEqual(select_evidence(ids, [[candidate("f")]], accept=lambda *_: False), (ids, {}))


class CodeCoverageTests(unittest.TestCase):
    def setUp(self):
        self.rows = [row("a", "def build_invoice(): pass")]
        self.rows += [row(key, "item_count = 0") for key in "bcde"]
        self.rows += [
            row("f", "def clear_expired_cache_entries():\n    "),
            row("g", "cache.pop(key)", metadata={"context_path": ["clear_expired_cache_entries"]}),
        ]

    def test_body_can_outrank_split_header_without_mutating_or_losing_rows(self):
        before = deepcopy(self.rows)
        result = rerank_code(self.rows, QUESTION, 5)
        self.assertEqual([item["ref_id"] for item in result], list("abcdgef"))
        self.assertEqual(self.rows, before)
        self.assertEqual(set(map(id, result)), set(map(id, self.rows)))

    def test_json_metadata_and_normalized_standard_search_metadata(self):
        del self.rows[-2]  # Isolate the body from the separate declaration.
        self.rows[-1]["metadata"] = '{"context_path":["clear_expired_cache_entries"]}'
        self.assertIs(rerank_code(self.rows, QUESTION, 5)[4], self.rows[-1])
        self.rows[-1]["metadata"] = "unparseable"
        self.assertIs(rerank_code(self.rows, QUESTION, 5), self.rows)
        self.rows[-1]["_meta"] = {"context_path": ["clear_expired_cache_entries"]}
        self.assertIs(rerank_code(self.rows, QUESTION, 5)[4], self.rows[-1])

    def test_retain_exact_hits_and_skip_mixed_runs(self):
        self.rows[4]["implementation_exact_identifier_text_hit"] = 1
        output = rerank_code(self.rows, QUESTION, 5)
        self.assertIn(self.rows[4], output[:5])
        self.rows[-1]["run_id"] = "stale"
        self.assertIs(rerank_code(self.rows, QUESTION, 5), self.rows)

    def test_ignore_unrelated_file_symbols_and_text_outside_budget(self):
        self.rows[-1] = row(
            "g", "x" * 4096 + " clear expired cache entries", metadata={"file_symbols": ["clear_expired_cache_entries"]}
        )
        del self.rows[-2]
        self.assertEqual(rerank_code(self.rows, QUESTION, 5), self.rows)
        self.assertEqual(candidate_limit(QUESTION, 5), 50)
        self.assertEqual(candidate_limit(QUESTION, 20), 100)
        for lookup in (
            QUESTION[:-1],
            QUESTION.replace("invoice", '"invoice"'),
            "path:src " + QUESTION,
            "invoice OR cache and what next?",
            "x" * 513 + QUESTION,
        ):
            self.assertEqual(candidate_limit(lookup, 5), 5)


if __name__ == "__main__":
    unittest.main()
