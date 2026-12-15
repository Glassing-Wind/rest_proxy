"""Pure regression checks for clause coverage and code-specific evidence."""

from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from graphrag_core.code_evidence import HybridHead, candidate_limit, rerank_code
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

    def test_implementation_can_fill_only_a_weak_unprotected_slot(self):
        rows = [
            row("a", "def build_invoice(): return invoice"),
            row("b", "def clear_expired_cache_entries(): ..."),
            row("c", "pending = None"),
            row("d", "metadata = 0"),
            row("e", "operations = []"),
            row("f", "if cache.is_expired():\n    cache.clear_expired_entries()"),
            row("g", "if invoice.ready:\n    return build_invoice()"),
        ]
        ranks = {item["ref_id"]: i for i, item in enumerate(rows, 1)}
        original = deepcopy(rows)
        self.assertIs(rerank_code(rows, QUESTION, 5), rows)
        result = rerank_code(rows, QUESTION, 5, wide_ranks=ranks)
        self.assertEqual([item["ref_id"] for item in result[:5]], list("abcdf"))
        self.assertEqual(set(map(id, result)), set(map(id, rows)))
        self.assertEqual(original, rows)
        # Even a strong implementation cannot supersede explicit evidence or a clause winner.
        rows[4]["implementation_definition_hit"] = True
        self.assertIs(rerank_code(rows, QUESTION, 5, protected_refs=frozenset("cd"), wide_ranks=ranks), rows)
        rows[-1]["run_id"] = "other"
        self.assertIs(rerank_code(rows, QUESTION, 5, wide_ranks=ranks), rows)

    def test_context_cannot_lock_an_irrelevant_tail_in_a_single_file(self):
        # A declaration, test or matching file name alone is insufficient.
        rows = [
            row("a", "def build_invoice(): return invoice"),
            row("b", "def clear_expired_cache_entries(): ..."),
            row("c", "pending = None"),
            row("d", "metadata = 0"),
            row("e", ""),
            row("f", "if cache.is_expired():\n    cache.clear_expired_cache_entries()"),
        ]
        ranks = {item["ref_id"]: i for i, item in enumerate(rows, 1)}
        for text in (
            "operations = []",
            "class Unrelated:",
            "def calculate_total():",
            "def test_unrelated():\n    assert 1",
            "async def test_unrelated():\n    assert 1",
            "// File: invoice_cache.py\nclass Unrelated:",
        ):
            for destination in ("invoice_cache.py", "other.py"):
                with self.subTest(tail=text, destination=destination):
                    for item in rows:
                        item["file_path"] = "invoice_cache.py"
                    rows[-2]["content"] = text
                    rows[-1]["file_path"] = destination
                    result = rerank_code(rows, QUESTION, 5, wide_ranks=ranks)
                    self.assertEqual([item["ref_id"] for item in result[:5]], list("abcdf"))

    def test_context_uses_retained_neighbors_and_question_terms(self):
        from graphrag_core.code_evidence import _body_terms, _implementation, _preserve_context

        wanted = _body_terms(QUESTION)
        keyed = {name: row(name, "value = 1") for name in "abcdef"}
        keyed["a"]["content"] = "return build_invoice()"

        def protect(drop, add, destination="same.py"):
            keyed["e"]["content"] = drop
            keyed["f"].update(content=add, file_path=destination)
            data = {key: _implementation(item, wanted) for key, item in keyed.items()}
            return _preserve_context(QUESTION, wanted, keyed, data, list("abcde"), "e", "f")

        self.assertFalse(protect("class InvoiceCache:", "return other.clear()"))
        keyed["a"]["metadata"] = {"context_path": ["InvoiceCache", "build_invoice"]}
        self.assertTrue(protect("class InvoiceCache:", "return other.clear()"))
        self.assertFalse(protect("def recalc_invoice_cache():", "return other.clear()"))
        keyed["a"]["file_path"] = "sibling.py"
        self.assertFalse(protect("class InvoiceCache:", "return other.clear()"))
        keyed["a"]["file_path"] = "same.py"
        for prefix in ("def", "async def"):
            example = f"{prefix} test_cache_expired():\n    assert cache.expired()"
            self.assertTrue(protect(example, "return other.clear()"))
            self.assertFalse(protect(example, "return build_invoice()"))
        # A direct link and a new action can leave a cluster of matching files.
        self.assertFalse(protect("def invoice_cache(): pass", "return build_invoice(cache)", "worker.py"))
        self.assertTrue(protect("def invoice_cache(): pass", "return build_invoice()", "worker.py"))

    def test_context_respects_explicit_names_and_two_subject_comparisons(self):
        from graphrag_core.code_evidence import _body_terms, _implementation, _preserve_context

        query = "How does InvoiceCache build an invoice and what clears expired receipts?"
        wanted = _body_terms(query)
        keyed = {key: row(key, "return clear_receipts()") for key in "abcdef"}
        for key in keyed:
            keyed[key]["file_path"] = "invoice.py" if key in "ae" else "receipts.py"

        def veto():
            data = {key: _implementation(item, wanted) for key, item in keyed.items()}
            return _preserve_context(query, wanted, keyed, data, list("abcde"), "e", "f")

        keyed["e"]["content"] = "return build_invoice()"
        keyed["f"]["content"] = "return clear_receipts(expired)"
        self.assertTrue(veto())
        keyed["b"]["file_path"] = "other.py"
        self.assertFalse(veto())
        keyed["e"]["content"] = "return InvoiceCache()"
        self.assertTrue(veto())
        keyed["f"]["content"] = "return InvoiceCache().clear_receipts(expired)"
        self.assertFalse(veto())

    def test_veto_keeps_the_whole_prior_order_instead_of_trying_another_drop(self):
        rows = [
            row("a", "def build_invoice(): return invoice"),
            row("b", "def clear_expired_cache_entries(): ..."),
            *[row(ref, "value = 1") for ref in "cde"],
            row("f", "if cache.is_expired():\n    cache.clear_expired_entries()"),
        ]
        ranks = {item["ref_id"]: i for i, item in enumerate(rows, 1)}
        with patch("graphrag_core.code_evidence._preserve_context", return_value=True) as veto:
            self.assertIs(rerank_code(rows, QUESTION, 5, wide_ranks=ranks), rows)
            veto.assert_called_once()
            args = veto.call_args.args
            self.assertEqual([args[2][key]["ref_id"] for key in args[-2:]], ["e", "f"])

    def test_recovery_ignores_mentions_and_does_not_touch_short_queries(self):
        rows = [
            row("a", "def build_invoice(): return invoice"),
            row("b", "def clear_expired_cache_entries(): ..."),
            *[row(ref, "value = 1") for ref in "cde"],
            row("f", "# if cache.is_expired():\n#     cache.clear_expired_entries()"),
            row("g", '"' * 3 + "Documentation\ncache.clear_expired_entries()\n" + '"' * 3),
        ]
        ranks = {item["ref_id"]: i for i, item in enumerate(rows, 1)}
        self.assertIs(rerank_code(rows, QUESTION, 5, wide_ranks=ranks), rows)
        with patch("graphrag_core.code_evidence._implementation", side_effect=AssertionError("unexpected scan")):
            for query in ("Where is the cache?", "lang:python " + QUESTION):
                self.assertIs(rerank_code(rows, query, 5, wide_ranks=ranks), rows)
            self.assertIs(rerank_code(rows, QUESTION, 5), rows)

    def test_rust_paths_keep_filter_and_operator_bypass(self):
        for symbol in ("Next::run", "crate::router::Handler", "Vec::<u8>::new", "::std::io", "Self::_init"):
            self.assertEqual(candidate_limit(QUESTION.replace("invoice", symbol), 5), 50, symbol)
        for syntax in ("src:foo", "path:src::lib", "x:::y", "x::", "lang:rust", "-Next::run", "OR", '"Next::run"'):
            self.assertEqual(candidate_limit(QUESTION.replace("invoice", syntax), 5), 5, syntax)

    def test_rust_impl_scope_and_optional_parser(self):
        from graphrag_core.code_evidence import _clauses, _local_rust_parser, _rust_methods

        query = "Where is invoice built and what calls crate::Next::run?"
        rows = self.rows[:5] + [row("z", "impl<T> Next<T> { pub async fn run(&self) {} }")]
        rows[-1]["file_path"] = "router.rs"
        with patch("graphrag_core.code_evidence._local_rust_parser", return_value=None):
            self.assertEqual(len(rerank_code(rows, query, 5)), len(rows))
        broken = Mock()
        broken.parse.side_effect = ValueError("parser unavailable")
        self.assertEqual(_rust_methods(broken, rows[-1]["content"]), set())
        turbofish = query.replace("Next::run", "Next::<String>::run")
        self.assertIn("Next::run", _clauses(turbofish)[1])
        parser = _local_rust_parser()
        if parser is None:
            self.skipTest("No locally installed Rust grammar")
        self.assertEqual(_rust_methods(parser, rows[-1]["content"]), {"Next::run"})
        other = "// impl Next { fn run() {} }\nimpl Next { fn stop() {} } impl Other { fn run() {} }"
        self.assertEqual(_rust_methods(parser, other), {"Next::stop", "Other::run"})
        self.assertIs(rerank_code(rows, query, 5)[4], rows[-1])
        self.assertIs(rerank_code(rows, turbofish, 5)[4], rows[-1])

    def test_leading_single_channel_evidence_is_kept_with_the_native_leader(self):
        head = HybridHead(5)
        head.observe(["c", "d", "a", "b", "h"], ["a", "e", "b", "c", "i"])
        self.assertEqual(head.protected_refs, {"d", "e"})
        result = rerank_code(self.rows, QUESTION, 5, protected_refs=head.protected_refs)
        self.assertEqual([r["ref_id"] for r in result[:5]], list("abdeg"))
        head.observe([], ["e", "d", "c"])
        self.assertEqual(head.protected_refs, {"e"})
        self.assertIs(rerank_code(self.rows, QUESTION, 5, protected_refs=frozenset("cde")), self.rows)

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
