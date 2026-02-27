from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from typing import Any, Callable, List, Optional

from oda.mcp.types import McpItem

log = logging.getLogger(__name__)

# XML namespaces used by Atom feeds
_ATOM_NS = "http://www.w3.org/2005/Atom"

# Maximum number of domains to attempt per fetch_items call
_MAX_DOMAINS = 10

# RSS/Atom feed path candidates tried in order per domain
_FEED_PATHS = ["/feed", "/rss", "/rss.xml", "/feed.xml", "/atom.xml"]


def _extract_items_from_xml(root: ET.Element) -> List[tuple]:
    """Return a list of (title, link) tuples from an RSS or Atom XML root element."""
    results: List[tuple] = []

    # Atom feed: <feed xmlns="..."><entry><title>…</title><link href="…"/></entry></feed>
    atom_entries = root.findall(f"{{{_ATOM_NS}}}entry")
    if atom_entries:
        for entry in atom_entries:
            title_el = entry.find(f"{{{_ATOM_NS}}}title")
            title = title_el.text or "" if title_el is not None else ""
            # Atom <link> uses href attribute, not text
            link_el = entry.find(f"{{{_ATOM_NS}}}link")
            if link_el is not None:
                link = link_el.get("href", "") or (link_el.text or "")
            else:
                link = ""
            results.append((title.strip(), link.strip()))
        return results

    # RSS 2.0 / RSS 1.0: <channel><item><title>…</title><link>…</link></item></channel>
    for item in root.iter("item"):
        title_el = item.find("title")
        title = title_el.text or "" if title_el is not None else ""
        link_el = item.find("link")
        link = link_el.text or "" if link_el is not None else ""
        results.append((title.strip(), link.strip()))

    return results


class RssConnector:
    """MCP connector that ingests RSS/Atom feeds from a list of allowed domains.

    connector_mode = "evidence" — items are direct evidence URLs from known
    domains, suitable for feeding into Stage 5 as pre-ranked evidence links.
    """

    connector_id = "rss"
    connector_mode = "evidence"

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
        """Fetch RSS/Atom feed items from allowed domains.

        For each domain (up to _MAX_DOMAINS), tries standard feed paths in order.
        Filters items to those whose title or link contains at least one token
        from the query string. Returns up to max_items McpItem instances.
        """
        collected: List[McpItem] = []
        query_tokens = [t for t in query.lower().split() if t]
        domains = self.allowed_domains[:_MAX_DOMAINS]

        for domain in domains:
            if len(collected) >= max_items:
                break

            for path in _FEED_PATHS:
                if len(collected) >= max_items:
                    break

                url = "https://" + domain + path
                try:
                    import urllib.request

                    req = urllib.request.Request(
                        url,
                        headers={"User-Agent": "ODA/1.0"},
                    )
                    response = self._opener(req, timeout=10)
                    raw = response.read()
                    root = ET.fromstring(raw)
                    pairs = _extract_items_from_xml(root)

                    for title, link in pairs:
                        if not link:
                            continue
                        combined = (title + " " + link).lower()
                        if query_tokens and not any(tok in combined for tok in query_tokens):
                            continue
                        collected.append(
                            McpItem(url=link, title=title, source="rss")
                        )
                        if len(collected) >= max_items:
                            break

                    # Successfully parsed this domain — no need to try other paths
                    break

                except Exception as exc:
                    log.debug(
                        "RssConnector: failed to fetch %s — %s", url, exc
                    )
                    continue

        return collected
