"""Offline checks for evidence dependency review paths."""

import unittest

from graphrag_core.research_dependencies import affected_claims


class ResearchDependenciesTest(unittest.TestCase):
    def test_source_revision_flags_only_dependents(self):
        before = {"edition": "abc", "copy": "xyz"}
        after = {"edition": "def", "copy": "xyz"}
        changed = (key for key in before if before[key] != after[key])
        edges = [("edition", "reading"), ("reading", "date"), ("copy", "parallel")]
        self.assertEqual(
            affected_claims(changed, iter(edges)),
            {"reading": ("edition", "reading"), "date": ("edition", "reading", "date")},
        )
        self.assertEqual(affected_claims(["date"], edges), {})

    def test_cycles_duplicates_and_changed_descendant(self):
        edges = [("a", "b"), ("b", "a"), ("a", "b"), ("b", "b"), ("b", "c"), ("c", "d")]
        self.assertEqual(
            affected_claims(["a", "c", "a"], edges),
            {"b": ("a", "b"), "d": ("c", "d")},
        )

    def test_shortest_path_and_reproducible_tie_break(self):
        edges = [("y", "c"), ("z", "c"), ("x", "b"), ("b", "c"), ("x", "a"), ("b", "d"), ("a", "d")]
        paths = affected_claims(["z", "y", "x"], edges)
        self.assertEqual(paths["c"], ("y", "c"))
        self.assertEqual(paths["d"], ("x", "a", "d"))
        self.assertEqual(paths, affected_claims(["x", "y", "z"], reversed(edges)))

    def test_no_changes_or_dependencies(self):
        self.assertEqual(affected_claims([], [("a", "b")]), {})
        self.assertEqual(affected_claims(["a"], []), {})

    def test_invalid_ids_and_pairs(self):
        for roots, edges in [("a", []), ([" "], []), (["a"], ["ab"]), (["a"], [("a", 2)]),
                             (["a"], [("a", "b", "related")])]:
            with self.subTest(roots=roots, edges=edges), self.assertRaises(ValueError):
                affected_claims(roots, edges)


if __name__ == "__main__":
    unittest.main()
