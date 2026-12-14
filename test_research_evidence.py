"""Offline checks of the opt-in, local research MCP tool. No live DB or environment required."""
import asyncio
import json
import os
import sys
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp import FastMCP

from tools.brain import primary, tool_catalog
from tools.brain.docs import research_evidence as reader


SCRIPT = """
import json, os, sys, time
assert sys.argv[1:] == ['--mcp-stdio']
assert os.getcwd() == os.path.dirname(__file__)
assert 'UNRELATED_ENV' not in os.environ
assert 'PYTHONPATH' not in os.environ
assert os.environ['PGOPTIONS'] == '-c default_transaction_read_only=on'
r = json.load(sys.stdin)
q = r.get('query', '')
if q == 'slow':
    time.sleep(10)
if q == 'overflow':
    sys.stdout.write('x' * 1000000)
elif q == 'failure':
    sys.stderr.write('sensitive detail')
    print('{"debug":"sensitive backend detail"}')
    sys.exit(2)
elif q == 'invalid':
    print('{"value": NaN}')
elif q == 'multi':
    print('{} {}')
elif q == 'array':
    print('[]')
else:
    print(json.dumps({'status':'ok','request':r}, ensure_ascii=False))
"""


class ResearchEvidenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.script = Path(folder.name).resolve() / 'sample reader.py'
        self.script.write_text(SCRIPT, encoding='utf-8')

    @staticmethod
    def host(path):
        mcp = FastMCP('research-offline')
        with patch.dict(os.environ, {'LM_PROXY_RESEARCH_READER': str(path)}):
            reader.register(mcp)
        return mcp

    @staticmethod
    async def invoke(mcp, request, context=None):
        tool = mcp._tool_manager.get_tool('search_research_evidence')
        return await tool.run({'request': request}, context=context)

    async def test_bad_or_missing_program_keeps_tool_unregistered(self):
        symlink = self.script.with_name('alias.py')
        symlink.symlink_to(self.script)
        for path in ('', 'relative.py', self.script.parent, self.script.with_name('absent.py'), symlink):
            mcp = self.host(path)
            self.assertFalse(await mcp.list_tools())

    async def test_tool_and_scope_available_only_when_registered(self):
        mcp = self.host(self.script)
        tool_catalog.register(mcp)
        primary.apply_primary_tool_filter(mcp)
        tools = {t.name: t for t in await mcp.list_tools()}
        self.assertTrue(tools['search_research_evidence'].annotations.readOnlyHint)
        catalog = mcp._tool_manager.get_tool('get_mcp_tool_catalog')
        self.assertIn('search_research_evidence', await catalog.run({'intent': 'research'}))

    async def test_exact_utf8_roundtrip_uses_explicit_local_script_only(self):
        mcp = self.host(self.script)
        request = {'operation': 'search', 'query': '月・ŠA₃ ⸢ziq⸣-[pi ...] $HOME "quoted"',
                   'limit': 1, 'include_ai': False}
        with patch.dict(os.environ, {'UNRELATED_ENV': 'private', 'LM_PROXY_RESEARCH_READER': '/elsewhere'}):
            response = await mcp.call_tool('search_research_evidence', {'request': request})
        blocks = response[0] if isinstance(response, tuple) else response
        self.assertEqual(json.loads(blocks[0].text), {'status': 'ok', 'request': request})
        self.assertEqual((await self.invoke(mcp, {'operation': 'status'}))['status'], 'ok')

    async def test_rejects_unscoped_or_malformed_arguments_before_execution(self):
        mcp = self.host(self.script)
        with patch.object(reader, '_invoke', side_effect=AssertionError('invalid request ran')):
            for request in ({}, {'operation': 'write'}, {'operation': 'search'},
                            {'operation': 'status', 'path': '/other'}, {'operation': 'status', 'include_ai': 1},
                            {'operation': 'search', 'query': 'x' * 2049}, {'operation': 'search', 'query': 'x\x00'},
                            {'operation': 'search', 'query': ['unbounded']}, {'operation': 'status', 'limit': True},
                            {'operation': 'related', 'claim_id': ' '}, {'operation': 'lookup', 'ordinal': 0},
                            {'operation': 'review', 'limit': 11}):
                self.assertEqual(await self.invoke(mcp, request), {'status': 'invalid_request'})

    async def test_changed_reader_and_remote_clients_refused(self):
        mcp = self.host(self.script)
        request = {'operation': 'status'}
        ctx = SimpleNamespace(request_context=SimpleNamespace(
            request=SimpleNamespace(client=SimpleNamespace(host='192.0.2.1'))))
        self.assertEqual((await self.invoke(mcp, request, ctx))['reason'], 'local_only')
        self.script.write_text('raise AssertionError("must not execute")')
        self.assertEqual((await self.invoke(mcp, request))['reason'], 'reader_changed')

    async def test_output_limits_and_fixed_error_receipts(self):
        mcp = self.host(self.script)
        for query in ('failure', 'invalid', 'multi', 'array', 'overflow'):
            result = await asyncio.wait_for(self.invoke(mcp, {'operation': 'search', 'query': query}), 4)
            self.assertEqual(result, {'status': 'unavailable', 'reason': 'reader_failure'})

    async def test_stdio_host_returns_the_exact_evidence_object(self):
        host = """
from mcp.server.fastmcp import FastMCP
from tools.brain.docs import research_evidence
mcp = FastMCP('research')
research_evidence.register(mcp)
mcp.run(transport='stdio')
"""
        params = StdioServerParameters(command=sys.executable, args=['-B', '-c', host],
                                       cwd=str(Path(__file__).resolve().parent),
                                       env={'LM_PROXY_RESEARCH_READER': str(self.script)})
        async with asyncio.timeout(10), stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            self.assertEqual([t.name for t in (await client.list_tools()).tools], ['search_research_evidence'])
            request = {'operation': 'lookup', 'source_id': 'diary', 'ordinal': 6}
            result = await client.call_tool('search_research_evidence', {'request': request})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent, {'status': 'ok', 'request': request})
            self.assertEqual(json.loads(result.content[0].text), result.structuredContent)

    async def test_concurrency_limit_and_cancellation(self):
        mcp = self.host(self.script)
        request = {'operation': 'status'}
        event = asyncio.Event()
        entered = 0

        async def pending(*args):
            nonlocal entered
            entered += 1
            if entered == 2:
                event.set()
            await asyncio.Event().wait()

        with patch.object(reader, '_invoke', side_effect=pending):
            first = [asyncio.create_task(self.invoke(mcp, request)) for _ in range(2)]
            try:
                await asyncio.wait_for(event.wait(), 2)
                self.assertEqual((await self.invoke(mcp, request))['reason'], 'busy')
            finally:
                for task in first:
                    task.cancel()
                await asyncio.gather(*first, return_exceptions=True)
                self.assertTrue(all(task.cancelled() for task in first))
        self.assertEqual((await self.invoke(mcp, request))['status'], 'ok')

    async def test_timeout_does_not_prevent_next_read(self):
        mcp = self.host(self.script)
        with patch.object(reader, '_TIMEOUT_SECONDS', .3):
            result = await self.invoke(mcp, {'operation': 'search', 'query': 'slow'})
        self.assertEqual(result, {'status': 'unavailable', 'reason': 'timeout'})
        self.assertEqual((await self.invoke(mcp, {'operation': 'status'}))['status'], 'ok')


if __name__ == '__main__':
    unittest.main()
