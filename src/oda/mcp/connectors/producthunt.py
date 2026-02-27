from __future__ import annotations

import logging
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable, List, Optional

from oda.mcp.types import McpItem

log = logging.getLogger(__name__)

_PRODUCTHUNT_RSS_URL = "https://www.producthunt.com/feed"


class ProductHuntConnector:
    """MCP connector that ingests items from the Product Hunt RSS feed.

    connector_mode = "seed" — items point to product/launch URLs, suitable for
    seeding Stage 5's evidence digest with fresh product-market signal URLs.
    """

    connector_id = "producthunt"
    connector_mode = "seed"

    def __init__(self, entry: dict, url_opener: Optional[Callable] = None) -> None:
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
        """Fetch product items from the Product Hunt RSS feed.

        No keyword filtering is applied — the PH feed is already curated/recent
        and all items are returned up to max_items.

        On any network or parsing error, logs a warning and returns [].
        """
        try:
            req = urllib.request.Request(
                _PRODUCTHUNT_RSS_URL,
                headers={"User-Agent": "ODA/1.0"},
            )
            response = self._opener(req, timeout=10)
            raw = response.read()
            root = ET.fromstring(raw)

            items: List[McpItem] = []
            for item in root.iter("item"):
                link_el = item.find("link")
                url = link_el.text or "" if link_el is not None else ""
                if not url:
                    continue
                title_el = item.find("title")
                title = title_el.text or "" if title_el is not None else ""
                items.append(
                    McpItem(url=url.strip(), title=title.strip(), source="producthunt")
                )
                if len(items) >= max_items:
                    break

            return items

        except Exception as exc:
            log.warning("ProductHuntConnector: fetch_items failed — %s", exc)
            return []
