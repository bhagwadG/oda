from __future__ import annotations

from typing import Any, Optional


def _make_connector(entry: dict, url_opener: Optional[Any] = None) -> Any:
    """Instantiate a connector from an allowlist entry dict.

    Raises ValueError for unknown connector IDs.
    """
    connector_id = entry["id"]
    if connector_id == "rss":
        from oda.mcp.connectors.rss import RssConnector
        return RssConnector(entry, url_opener=url_opener)
    elif connector_id == "hackernews":
        from oda.mcp.connectors.hackernews import HackerNewsConnector
        return HackerNewsConnector(entry, url_opener=url_opener)
    elif connector_id == "producthunt":
        from oda.mcp.connectors.producthunt import ProductHuntConnector
        return ProductHuntConnector(entry, url_opener=url_opener)
    else:
        raise ValueError(
            f"Unknown connector id: {connector_id!r}. No implementation registered."
        )
