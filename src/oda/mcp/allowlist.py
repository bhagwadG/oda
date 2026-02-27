from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, List

import yaml

from oda.mcp.types import McpRegistry
from oda.mcp.registry import _make_connector

log = logging.getLogger(__name__)


def build_registry(path: str, mcp_config: Any) -> McpRegistry:
    """Load config/mcp_allowlist.yaml and return a McpRegistry.

    Args:
        path: Filesystem path to mcp_allowlist.yaml.
        mcp_config: An instance of oda.config.McpConfig (duck-typed; not imported
                    at module level to avoid circular imports).

    Raises:
        ValueError: If a requested connector ID is missing, disabled, requires
                    credentials when not allowed, or is not read-only when writes
                    are disabled.
    """
    allowlist_path = Path(path)
    if not allowlist_path.exists():
        log.debug("MCP allowlist not found at %s; returning empty registry.", path)
        return McpRegistry()

    with allowlist_path.open() as f:
        data = yaml.safe_load(f) or {}

    limits: dict = data.get("limits", {})
    max_items: int = limits.get("max_items_per_connector_per_run", 30)
    max_requests: int = limits.get("max_requests_per_connector_per_run", 60)

    all_entries: List[dict] = data.get("connectors", [])

    requested_ids: List[str] = list(mcp_config.connectors) if mcp_config.connectors else []

    if requested_ids:
        entries_map: dict = {e["id"]: e for e in all_entries}
        for cid in requested_ids:
            if cid not in entries_map:
                raise ValueError(f"Connector {cid!r} not in allowlist")
            entry = entries_map[cid]
            if not entry.get("enabled", True):
                raise ValueError(f"Connector {cid!r} is disabled")
        entries: List[dict] = [entries_map[cid] for cid in requested_ids]
    else:
        entries = [e for e in all_entries if e.get("enabled", True)]

    # Enforce security constraints on each entry
    for entry in entries:
        read_only: bool = entry.get("read_only", True)
        requires_credentials: bool = entry.get("requires_credentials", False)

        if not read_only and not mcp_config.allow_writes:
            cid = entry.get("id", "<unknown>")
            raise ValueError(
                f"Connector {cid!r} is not read-only but mcp.allow_writes is False."
            )

        if requires_credentials and not mcp_config.allow_connectors_requiring_credentials:
            cid = entry.get("id", "<unknown>")
            raise ValueError(
                f"Connector {cid!r} requires credentials but "
                "mcp.allow_connectors_requiring_credentials is False."
            )

    connectors = [_make_connector(entry) for entry in entries]

    return McpRegistry(
        connectors=connectors,
        max_items_per_connector=max_items,
        max_requests_per_connector=max_requests,
    )
