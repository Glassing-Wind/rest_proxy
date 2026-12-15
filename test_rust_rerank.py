"""In-process checks for the optional native benchmark, without a running index."""

import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

try:
    from scripts import benchmark_rust_rerank as bench
except ModuleNotFoundError as exc:
    if exc.name != "tree_sitter_language_pack":
        raise
    bench = None


@skipUnless(bench and hasattr(bench.pack, "trace_diverse_texts"), "requires the Rust trace extension")
class RustBenchmarkTests(TestCase):
    def setUp(self):
        self.profiles = json.loads(bench.PROFILES.read_bytes())
        self.query = "format order totals"

    def test_settings_are_isolated(self):
        key = "LM_PROXY_DUPLICATE_THRESHOLD_STRUCT"
        with patch.dict(os.environ, {key: "0.99"}):
            for name, profile in self.profiles.items():
                with self.subTest(name=name):
                    config = bench.flags(profile, self.query)
                    self.assertEqual(config["threshold_struct"], profile.get("threshold_struct"))
                    self.assertEqual(config["helper_clone_suppression"], profile["stage"] == "stage3")
                    self.assertEqual(os.environ[key], "0.99")

    def suppressed(self, left, right):
        context = [
            dict(
                file_path=f"src/helpers/{name}.rs",
                metadata={
                    "file_symbols": ["order_value"],
                    "node_types": ["function_item"],
                    "context_path": ["Helper", "Order"],
                },
            )
            for name in ("alpha", "beta")
        ]
        outcomes = {}
        for name, profile in self.profiles.items():
            config = bench.flags(profile, self.query)
            trace = bench.pack.trace_diverse_texts(
                [left, right], [0.98, 0.93], self.query, "code", json.dumps(context), json.dumps(config)
            )
            self.assertEqual(trace["experiments"], {"query_class_override": None, **config})
            outcomes[name] = trace["telemetry"]["experimental_suppressions"]
        return {name for name, count in outcomes.items() if count}

    def test_stage3_can_remove_renamed_helper(self):
        def helper(prefix):
            assignments = "".join(f"let {prefix}{i} = amount / 10; " for i in range(7))
            return "fn order_value(amount: i64) -> i64 { " + assignments + "amount + " + prefix + "6 }"

        results = self.suppressed(helper("part"), helper("item"))
        self.assertNotIn("stage2", results)
        self.assertIn("stage3", results)
        self.assertNotIn("strict", results)

    def test_threshold_can_save_changed_arithmetic(self):
        text = "fn order_value(amount: i64) -> i64 { let tax = amount / 10; let shipping = amount / 30; let cost = shipping + tax; amount + cost }"
        results = self.suppressed(text, text.replace("10", "20"))
        self.assertEqual(results, set(self.profiles) - {"strict", "exact_only"})

    def test_missing_or_invalid_relevance_fails(self):
        for value in (float("nan"), float("inf"), 0):
            with self.assertRaises(ValueError):
                bench.prepare([{"_relevance_score": value}], self.query)
        with self.assertRaises(KeyError):
            bench.prepare([{}], self.query)

    def test_incomplete_trace_fails(self):
        values = [0.8, 0.7, 0.6, 0.5, 0.4, 0.3]
        trace = {
            "experiments": {"query_class_override": None},
            "candidates": [{"idx": i, "base_relevance": x} for i, x in enumerate(values)],
            "selection": {"keep_indices": [0, 1, 2, 3, 4], "suppressed_indices": [5]},
        }
        self.assertEqual(bench.validate(trace, values, {}), list(range(5)))
        with self.assertRaises(ValueError):
            bench.validate(trace, values, {"helper_clone_suppression": True})
        with self.assertRaises(ValueError):
            bench.validate(trace, values[::-1], {})
        trace["selection"]["suppressed_indices"] = [4]
        with self.assertRaises(ValueError):
            bench.validate(trace, values, {})

    def test_strict_five_distinct_sources(self):
        for ids in ("abcdef", "abcd", "abcda"):
            with self.assertRaises(ValueError):
                bench.score([{"ref_id": k} for k in ids], {}, [])


class FrozenComparisonTests(TestCase):
    def test_all_five_citations_against_independent_channel_labels(self):
        import csv
        import hashlib
        from collections import Counter
        from scripts.compare_hybrid_fusion import ARCHIVE, PROJECTS

        base = ARCHIVE.parents[1] / "2026-12-15"
        root = base / "rust"
        summary = json.loads((root / "summary.json").read_bytes())
        for file in (
            base / "fusion.json",
            ARCHIVE / "audit.json",
            base.parents[1] / "rust_rerank_profiles.json",
            *(ARCHIVE / f"{p}.json" for p in PROJECTS),
        ):
            self.assertEqual(summary["inputs"][file.name], hashlib.sha256(file.read_bytes()).hexdigest())
        records = [json.loads(line) for line in (root / "cases.jsonl").read_text().splitlines()]
        cases = {row["case"]: row for row in records}
        self.assertEqual(len(cases), len(records))
        self.assertEqual(len(cases), summary["questions"])
        with (root / "timings.csv").open() as stream:
            measurements = Counter((r["case"], r["profile"]) for r in csv.DictReader(stream))
        self.assertEqual(measurements, Counter((k, p) for k in cases for p in summary["profiles"]))
        seen = set()
        results = {}
        for project in PROJECTS:
            for channel in json.loads((base / "channels" / f"{project}.json").read_bytes())["cases"]:
                key = project + "/" + channel["id"]
                seen.add(key)
                case = cases[key]
                labels = channel["labels"]
                self.assertEqual(case["active"], len(labels) > 1)
                pool = {i for rows in channel["lists"]["wide"].values() for i, _ in rows}
                ranked = {}
                for group in case["arms"]:
                    ids = group["ids"]
                    self.assertEqual(len(ids), 5)
                    self.assertEqual(len(set(ids) & pool), 5)
                    positions = [next((j for j, k in enumerate(ids, 1) if k in label), None) for label in labels]
                    self.assertEqual(positions, group["positions"])
                    for method in group["methods"]:
                        self.assertNotIn(method, ranked)
                        ranked[method] = ids
                        counts = results.setdefault(method, Counter())
                        if case["active"]:
                            counts["lines"] += sum(map(bool, positions))
                            counts["complete"] += all(positions)
                        else:
                            counts["controls"] += all(positions)
                self.assertEqual(
                    Counter(p for g in case["traces"] for p in g["methods"]), Counter(summary["profiles"].keys())
                )
                for name in summary["profiles"]:
                    both = ranked[name + "_multipart"]
                    if not case["active"]:
                        self.assertEqual(ranked[name], both)
        self.assertEqual(seen, set(cases))
        for name, counts in results.items():
            for metric, total in counts.items():
                self.assertEqual(total, summary["scores"][name][metric], name)
