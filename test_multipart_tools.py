"""Exercise both MCP search paths with offline storage and encoder doubles."""

import os
import re
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from mcp.server.fastmcp import FastMCP

from memory.embedded_runtime import EmbeddedRuntime
from test_search_codebase_tool import FakeMemoryStore, load_module
from tools.brain import embedded

QUESTION = "Which checks incoming payloads and what removes expired cache entries?"
CHUNKS = [
    ("front/check.py", "def check_incoming_payloads(): pass"),
    ("helpers/a.py", "def log_payloads(): pass"),
    ("helpers/b.py", "def print_payloads(): pass"),
    ("reporting/c.py", "def list_payloads(): pass"),
    ("legacy/d.py", "def count_payloads(): pass"),
    ("cache/purge.py", "def remove_expired_cache_entries(): pass"),
]


class MultipartToolTests(unittest.IsolatedAsyncioTestCase):
    def get_tool(self, provider, name):
        mcp = FastMCP("multipart")
        provider.register(mcp)
        tool = mcp._tool_manager.get_tool(name)
        self.assertEqual(tool.parameters["properties"]["multipart"]["type"], "boolean")
        self.assertIs(tool.parameters["properties"]["multipart"]["default"], False)
        return tool

    async def test_codebase_reranks_within_one_workspace_after_path_language_and_caps(self):
        # These four rows would win over purge.py if any filter were bypassed.
        distractors = [
            ("denied/one.py", CHUNKS[-1][1]),
            ("other/two.ts", CHUNKS[-1][1]),
            ("helpers/three.py", CHUNKS[-1][1]),
            ("front/check.py", CHUNKS[-1][1]),
        ]
        rows = [
            (
                path,
                i,
                content,
                "proj123",
                {"language": "typescript" if path.endswith(".ts") else "python"},
                1 - i * 0.05,
            )
            for i, (path, content) in enumerate(CHUNKS[:3] + distractors + CHUNKS[3:])
        ]
        store = FakeMemoryStore({"proj123": rows})
        semantic = load_module(store)
        tool = self.get_tool(semantic, "search_codebase")
        encoder = mock.AsyncMock()
        encoder.embed_batch_async.return_value = [[1.0, 0.0]]
        modules = {
            "embedding_service": SimpleNamespace(get_embedding_service=lambda: encoder),
            "graph_bootstrap": SimpleNamespace(require_driver=mock.AsyncMock(return_value=None), _NEO4J_DB="fake"),
        }
        self.enterContext(mock.patch.dict(sys.modules, modules))
        self.enterContext(
            mock.patch.object(semantic._core_module.retrieval_loaders, "load_cargo_crate_rows", return_value={})
        )
        self.enterContext(mock.patch.dict(os.environ, {"LM_PROXY_CLONE_DEDUP": "0"}))
        args = dict(
            workspace_id="repo",
            query=QUESTION,
            k=5,
            dedupe_files=False,
            max_per_dir=2,
            max_per_file=1,
            exclude_paths=["denied/*"],
            languages=["python"],
        )
        baseline = [path for path, _ in CHUNKS[:5]]
        focused = baseline[:4] + ["cache/purge.py"]
        for extra, expected in [({}, baseline), ({"multipart": True}, focused), ({"multipart": False}, baseline)]:
            with self.subTest(extra=extra):
                result = await tool.run(args | extra)
                self.assertEqual(re.findall(r"^--- (.*?) ---$", result, re.M), expected, result)
        # Even when only one workspace has results, multi-project requests keep their allocation.
        cross = await tool.run(args | {"workspace_ids": ["other"], "multipart": True})
        self.assertIn("legacy/d.py", cross)
        self.assertNotIn("cache/purge.py", cross)
        self.assertEqual(encoder.embed_batch_async.await_args_list, [mock.call([QUESTION])] * 4)

    def embedded_tool(self):
        runtime = EmbeddedRuntime("/unused", 2)
        runtime._owner = owner = mock.AsyncMock()
        owner.overview.return_value = {"retrieval": {"encoder_id": "published"}}
        rows = [
            {"project_id": "p", "run_id": "r", "file_path": path, "content": content, "ref_id": f"chunk-{i}"}
            for i, (path, content) in enumerate(CHUNKS)
        ]
        owner.search.side_effect = lambda project_id, **kwargs: rows[: kwargs["limit"]]
        self.enterContext(mock.patch.object(embedded, "get_embedded_runtime", return_value=runtime))
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {
                    "LM_PROXY_STORAGE_BACKEND": "embedded",
                    "LM_PROXY_EMBEDDED_STATE": "/unused",
                },
            )
        )
        return self.get_tool(embedded, "search_embedded_repository"), runtime, owner, rows

    async def test_embedded_text_expands_only_eligible_queries_and_preserves_citations(self):
        tool, runtime, owner, rows = self.embedded_tool()
        args = dict(project_id="p", query=QUESTION, mode="text", limit=5)
        self.enterContext(mock.patch.object(runtime, "_get_encoder", side_effect=AssertionError("model touched")))
        for extra, expected, fetch in [
            ({}, rows[:5], 5),
            ({"multipart": True}, rows[:4] + [rows[-1]], 50),
            ({"multipart": True, "query": "Which checks payloads?"}, rows[:5], 5),
            ({"multipart": True, "limit": 2}, rows[:2], 2),
            ({"multipart": True, "limit": 20}, rows, 100),
        ]:
            with self.subTest(extra=extra):
                owner.search.reset_mock()
                params = args | extra
                self.assertEqual(await tool.run(params), expected)
                owner.search.assert_awaited_once_with(
                    "p",
                    encoder_id="published",
                    text=params["query"],
                    vector=None,
                    mode="text",
                    limit=fetch,
                    hybrid_head=None,
                )

    async def test_no_second_depth_for_disabled_search_single_part_filters_and_vector(self):
        tool, runtime, owner, rows = self.embedded_tool()
        encoder = runtime._encoder = mock.AsyncMock()
        encoder.encoder_id = "published"
        encoder.embed_texts.return_value = [[0.25, 0.75]]
        args = dict(project_id="p", query=QUESTION, mode="hybrid", limit=5, multipart=True)
        for extra, limit in [
            ({"multipart": False}, 5),
            ({"query": "Where is Next::run defined?"}, 5),
            ({"query": "path:src " + QUESTION}, 5),
            ({"limit": 2}, 2),
            ({"mode": "vector"}, 50),
        ]:
            with self.subTest(extra=extra):
                owner.search.reset_mock()
                await tool.run(args | extra)
                owner.search.assert_awaited_once()
                kwargs = owner.search.await_args.kwargs
                self.assertIsNone(kwargs["hybrid_head"])
                self.assertEqual(kwargs["limit"], limit)

    async def test_embedded_hybrid_uses_one_embedding_and_checks_encoder_identity(self):
        tool, runtime, owner, rows = self.embedded_tool()
        args = dict(project_id="p", query=QUESTION, mode="hybrid", limit=5, multipart=True)
        encoder = runtime._encoder = mock.AsyncMock()
        encoder.encoder_id = "published"
        encoder.embed_texts.return_value = [[0.25, 0.75]]
        self.assertEqual(await tool.run(args), rows[:4] + [rows[-1]])
        owner.search.assert_awaited_once_with(
            "p",
            encoder_id="published",
            text=QUESTION,
            vector=[0.25, 0.75],
            mode="hybrid",
            limit=50,
            hybrid_head=mock.ANY,
        )
        self.assertEqual(owner.search.await_args.kwargs["hybrid_head"].limit, 5)
        encoder.encoder_id = "different"
        with self.assertRaisesRegex(ValueError, "encoder must match"):
            await runtime.search("p", QUESTION, "vector", 5, multipart=True)
        encoder.embed_texts.assert_awaited_once_with([QUESTION])
        self.assertEqual(owner.search.await_count, 1)


if __name__ == "__main__":
    unittest.main()
