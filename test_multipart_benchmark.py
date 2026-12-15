"""Offline checks for the anchor and accounting semantics of the code benchmark."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, call

from scripts.benchmark_multipart_code import PROJECT, evaluate, rank, summarize, verified_anchor


def row(key, content, start=2, end=3):
    return {
        "file_path": "sample.py",
        "ref_id": key,
        "content": f"// File: sample.py\n{content}",
        "metadata": {"start_line": start, "end_line": end, "content_sha256": "opaque"},
    }


class TestCodeAnchors(unittest.IsolatedAsyncioTestCase):
    target = {"path": "sample.py", "symbol": "sample", "line": 3}

    def test_line_must_match_at_exact_offset(self):
        line = "return value"
        rows = [
            row("partial", "other\nreturn"),
            row("overlap", "other\n    "),
            row("wrong-line", "return value\nother"),
            dict(row("other-path", "other\nreturn value"), file_path="else.py"),
            row("match", "other\n    return value"),
        ]
        self.assertIsNone(rank(rows[:4], self.target, line))
        self.assertEqual(rank(rows, self.target, line), 5)

    async def test_paired_losses_and_gains_are_both_visible(self):
        one, two = row("one", "value = 1"), row("two", "return value", 3)
        case = {
            "id": "paired",
            "query": "sensitive query",
            "targets": [dict(self.target, line=2), self.target],
        }
        runtime = AsyncMock()
        runtime.search.side_effect = [[one], [two], [one, two]]
        with TemporaryDirectory() as root:
            source = Path(root)
            (source / "sample.py").write_text("def sample():\n    value = 1\n    return value\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                verified_anchor(source, dict(self.target, symbol="other"))
            result = await evaluate(runtime, source, case)
        args = PROJECT, case["query"], "text"
        self.assertEqual(
            runtime.search.await_args_list,
            [call(*args, 5, multipart=False), call(*args, 5, multipart=True), call(*args, 50, multipart=False)],
        )
        self.assertNotIn("return value", json.dumps(result))
        self.assertNotIn(case["query"], json.dumps(result))
        score = summarize([result])
        self.assertEqual(score["baseline"], score["multipart"])
        self.assertEqual(score["multipart"], {"hits": 1, "complete": 0})
        self.assertEqual(score["pool"], {"hits": 2, "complete": 1})
        self.assertEqual([r["line"] for r in score["gained"]], [3])
        self.assertEqual([r["line"] for r in score["lost"]], [2])


class RecordedCodeRetrieval(unittest.TestCase):
    def test_heldout_sources_and_paired_coverage(self):
        folder = Path(__file__).resolve().parent / "benchmarks"
        reports = folder / "reports/2026-12-14"
        source_sets = []
        for variant, fixture, hits in (
            ("pilot", "cases", (21, 20)),
            ("code", "cases", (21, 24)),
            ("holdout", "holdout", (20, 22)),
        ):
            raw = (folder / f"multipart_code_{fixture}.json").read_bytes()
            report = json.loads((reports / f"multipart-{variant}.json").read_bytes())
            self.assertEqual(report["fixture_sha256"], hashlib.sha256(raw).hexdigest())
            cases = report["cases"]
            self.assertEqual([c["id"] for c in cases], [c["id"] for c in json.loads(raw)["cases"]])
            for c in cases:
                self.assertEqual(c["baseline"][0], c["multipart"][0])
                self.assertEqual(len(c["multipart"]), 5)
                self.assertEqual(len({row["ref_id"] for row in c["multipart"]}), 5)
                if len(c["targets"]) == 1:
                    self.assertEqual(c["baseline"], c["multipart"])
            full = summarize(cases)
            self.assertEqual(full, report["summary"]["all"])
            self.assertEqual(full["baseline_changed_at_50"], [])
            multi = summarize([c for c in cases if len(c["targets"]) > 1])
            self.assertEqual((multi["baseline"]["hits"], multi["multipart"]["hits"]), hits)
            if variant != "pilot":
                self.assertFalse(full["lost"])
                source_sets.append({t["path"] for c in cases for t in c["targets"]})
        self.assertTrue(source_sets[0].isdisjoint(source_sets[1]))


if __name__ == "__main__":
    unittest.main()
