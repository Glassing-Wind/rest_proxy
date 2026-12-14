# Local research reader for GraphRAG Brain

`search_research_evidence` exposes one operator-selected research reader to a trusted local MCP host. The default is off. It does not ingest files, migrate stores or create embeddings.

For a dedicated, single-user stdio host, set `LM_PROXY_RESEARCH_READER` in that process **before registration** to the absolute path of a trusted regular Python file with suffix `.py`. Exclude symlinks. If the script changes on disk, review it and start a fresh host. Blank, missing and invalid paths keep the tool absent. Brain's documentation registration includes this tool automatically when configured. A standalone host can use just this registration.

```python
from mcp.server.fastmcp import FastMCP
from tools.brain.docs import research_evidence

mcp = FastMCP("research")
research_evidence.register(mcp)
mcp.run(transport="stdio")
```

A tool call takes one request object.

```json
{"request":{"operation":"search","query":"diary 18′","limit":5,"include_ai":false}}
```

The allowed operations are `status`, `search`, `lookup`, `related` and `review`. Search requires `query` (up to 2,048 characters). Optional fields are `source_id` and `claim_id` (up to 256 characters), `ordinal` (positive signed 32-bit integer), `limit` (1–10) and `include_ai` (boolean). Unknown fields are rejected. Individual readers enforce their own required selectors. Readers must exclude AI notes unless explicitly requested and label such notes separately.

The host launches its own Python interpreter with `-B SCRIPT --mcp-stdio` in the script's parent directory without a shell. One UTF-8 JSON request goes to stdin (the inner object only, up to 16 KiB). A successful reader returns one UTF-8 JSON object, up to 256 KiB on stdout, then exits zero. Preserve citation locators, reviewed claim status, source hashes and explicit uncertainty in that object. The bridge permits two concurrent processes per registration and a 20-second deadline. Invalid requests and unavailable readers return bounded status objects. Child stderr is discarded. Readers must sanitize their own successful responses.

## Trust boundary

The configured script, interpreter and database role are trusted local code. Keep them under operator control. The subprocess inherits only PATH, HOME, LANG, LC_ALL and TMPDIR, disables user site packages and requests read-only PostgreSQL transactions. Use a database role with SELECT privileges only. Read-only MCP annotations and a client-side default do not restrict what an arbitrary Python program can do. Restrict access to one user and intended evidence. The local client check rejects direct non-loopback HTTP peers. It cannot identify users behind a reverse proxy, so do not enable this integration on a shared server.

Run `.venv/bin/python -B test_research_evidence.py` for offline transport and safety checks.
