from __future__ import annotations

import logging
from typing import Any, Dict, List

log = logging.getLogger(__name__)

# Static list of well-known, publicly available MCP server candidates.
# These are real servers from the Model Context Protocol ecosystem.
# No live network calls are made — this list is embedded at import time.
_KNOWN_MCP_SERVERS: List[Dict[str, Any]] = [
    {
        "id": "mcp-server-fetch",
        "name": "MCP Fetch Server",
        "source": "github",
        "repo_url": "https://github.com/modelcontextprotocol/servers/tree/main/src/fetch",
        "version": "",
        "tools": ["fetch"],
        "read_only_guess": True,
        "permissions_needed": "outbound HTTP only",
        "risk_notes": (
            "Official Anthropic MCP server. Fetches URLs and returns content. "
            "Low risk — read-only, no credentials required."
        ),
        "score": 72,
    },
    {
        "id": "mcp-server-brave-search",
        "name": "Brave Search MCP Server",
        "source": "github",
        "repo_url": "https://github.com/modelcontextprotocol/servers/tree/main/src/brave-search",
        "version": "",
        "tools": ["brave_web_search", "brave_local_search"],
        "read_only_guess": True,
        "permissions_needed": "Brave Search API key",
        "risk_notes": (
            "Official Anthropic MCP server. Requires a Brave Search API key. "
            "Read-only search; moderate risk due to credential requirement."
        ),
        "score": 58,
    },
    {
        "id": "mcp-server-github",
        "name": "GitHub MCP Server",
        "source": "github",
        "repo_url": "https://github.com/modelcontextprotocol/servers/tree/main/src/github",
        "version": "",
        "tools": [
            "search_repositories",
            "get_file_contents",
            "search_code",
            "search_issues",
        ],
        "read_only_guess": False,
        "permissions_needed": "GitHub personal access token",
        "risk_notes": (
            "Official Anthropic MCP server. Has write tools (create_issue, push_files, etc.). "
            "Should not be enabled unless mcp.allow_writes=true."
        ),
        "score": 42,
    },
    {
        "id": "mcp-server-hackernews",
        "name": "Hacker News MCP Server (community)",
        "source": "github",
        "repo_url": "https://github.com/wong2/mcp-server-hackernews",
        "version": "",
        "tools": ["get_top_stories", "get_item", "search_stories"],
        "read_only_guess": True,
        "permissions_needed": "none",
        "risk_notes": (
            "Community MCP server wrapping HN Algolia API. "
            "No credentials needed. Low risk — read-only."
        ),
        "score": 65,
    },
    {
        "id": "mcp-server-rss",
        "name": "RSS/Atom Feed MCP Server (community)",
        "source": "github",
        "repo_url": "https://github.com/calclavia/mcp-server-rss",
        "version": "",
        "tools": ["fetch_feed", "list_items"],
        "read_only_guess": True,
        "permissions_needed": "none",
        "risk_notes": (
            "Community MCP server for RSS/Atom feed ingestion. "
            "No credentials needed. Read-only. Verify before enabling."
        ),
        "score": 60,
    },
]


def run_discovery(config: Any, max_requests: int = 10) -> List[Dict[str, Any]]:
    """Return a ranked list of known MCP server candidates (suggest-only).

    This is a V1 static implementation: no live network calls are made.
    The list is pre-curated from well-known public MCP repositories.

    Args:
        config: OdaConfig instance (duck-typed). Uses
                `config.mcp.discovery.max_candidates` to cap results.
        max_requests: Reserved for future use when live discovery is added.

    Returns:
        A list of dicts, each describing an MCP server candidate, sorted
        descending by score and capped at max_candidates.
    """
    try:
        max_candidates: int = config.mcp.discovery.max_candidates
    except AttributeError:
        # Fallback: McpDiscoveryConfig not yet present on this config instance.
        max_candidates = len(_KNOWN_MCP_SERVERS)

    candidates = sorted(_KNOWN_MCP_SERVERS, key=lambda c: c["score"], reverse=True)
    candidates = candidates[:max_candidates]

    log.debug(
        "MCP discovery (static): returning %d candidates (cap=%d).",
        len(candidates),
        max_candidates,
    )
    return candidates
