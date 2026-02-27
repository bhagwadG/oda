from __future__ import annotations

import json
import logging
import urllib.parse
from typing import Any, Callable, List, Optional

from oda.mcp.types import McpItem

log = logging.getLogger(__name__)

_HN_ALGOLIA_BASE = "https://hn.algolia.com/api/v1/search"


class HackerNewsConnector:
    """MCP connector that ingests items from Hacker News via the Algolia search API.

    connector_mode = "seed" — items point to external pages discovered via HN,
    suitable for seeding Stage 5's evidence digest with fresh signal URLs.
    """

    connector_id = "hackernews"
    connector_mode = "seed"

    def __init__(self, entry: dict, url_opener: Optional[Callable] = None) -> None:
        import urllib.request

        self._opener: Callable = url_opener or urllib.request.urlopen
        self.allowed_domains: List[str] = entry.get("allowed_domains", [])
        self._api_domains: List[str] = entry.get("api_domains", [])

    def fetch_items(
        self,
        *,
        query: str,
        run_type: str,
        geography: str,
        max_items: int,
    ) -> List[McpItem]:
        """Fetch story URLs from the HN Algolia search API.

        Sends a single API request with the given query and returns up to
        max_items McpItem instances. Ask HN / Show HN items without an
        external URL are skipped.

        On any network or parsing error, logs a warning and returns [].
        """
        try:
            params = urllib.parse.urlencode(
                {
                    "query": query,
                    "tags": "story",
                    "hitsPerPage": max_items,
                }
            )
            url = _HN_ALGOLIA_BASE + "?" + params

            import urllib.request

            req = urllib.request.Request(
                url,
                headers={"User-Agent": "ODA/1.0"},
            )
            response = self._opener(req, timeout=10)
            raw = response.read()

            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")

            data = json.loads(raw)
            hits = data.get("hits", [])

            items: List[McpItem] = []
            for hit in hits:
                hit_url = hit.get("url", "")
                if not hit_url:
                    # Skip Ask HN / Show HN etc. that have no external URL
                    continue
                title = hit.get("title", "")
                # Truncate to ISO date prefix (first 10 chars of "YYYY-MM-DDTHH:MM:SSZ")
                created_at = hit.get("created_at", "")
                published_date = created_at[:10] if created_at else ""
                items.append(
                    McpItem(
                        url=hit_url,
                        title=title,
                        published_date=published_date,
                        source="hackernews",
                    )
                )
                if len(items) >= max_items:
                    break

            return items

        except Exception as exc:
            log.warning("HackerNewsConnector: fetch_items failed — %s", exc)
            return []
