"""tools/documentation.py — documentation tool registration."""

from mcp.server.fastmcp import FastMCP


def register(mcp: FastMCP) -> None:
    from tools.brain.docs import research as docs_research
    from tools.brain.docs import research_evidence
    from tools.brain.docs import index_jobs as docs_index_jobs
    from tools.brain.docs import search as docs_search
    from tools.brain.docs import admin as docs_admin
    from tools.brain.docs import authored as docs_authored

    docs_research.register(mcp)
    research_evidence.register(mcp)
    docs_index_jobs.register(mcp)
    docs_search.register(mcp)
    docs_admin.register(mcp)
    docs_authored.register(mcp)
