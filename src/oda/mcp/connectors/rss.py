from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from typing import Callable, Dict, List, Optional

from oda.mcp.types import McpItem

log = logging.getLogger(__name__)

# XML namespaces
_ATOM_NS = "http://www.w3.org/2005/Atom"
_CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"

# Strip HTML tags for plain-text summaries
_HTML_TAG_RE = re.compile(r"<[^>]+>")

# Maximum number of domains to attempt per fetch_items call
_MAX_DOMAINS = 10

# Generic feed path candidates tried in order per domain
_FEED_PATHS = ["/feed", "/rss", "/rss.xml", "/feed.xml", "/atom.xml"]

# Known non-standard feed paths for specific domains, tried before generic paths.
# Keyed by exact hostname (with or without www).
_KNOWN_FEED_PATHS: Dict[str, List[str]] = {
    # India business/finance news
    "economictimes.indiatimes.com": [
        "/rssfeedsdefault/4719148.cms",   # Startups & Tech
        "/rssfeedsdefault/1715249839.cms",  # Companies
        "/rss/topstories.cms",
    ],
    "www.livemint.com": ["/rss/news", "/rss/economy", "/rss/technology"],
    "livemint.com": ["/rss/news", "/rss/economy"],
    "www.business-standard.com": [
        "/rss/current-affairs-national-3.rss",
        "/rss/technology-and-tech-3.rss",
        "/rss/markets-106.rss",
    ],
    "business-standard.com": ["/rss/current-affairs-national-3.rss"],
    "www.moneycontrol.com": ["/rss/economy.xml", "/rss/MCtopnews.xml"],
    "moneycontrol.com": ["/rss/economy.xml"],
    "ndtvprofit.com": ["/feeds/latest.xml", "/feeds/business.xml"],
    # India startup / tech
    "finshots.in": ["/archive/rss/"],
    # India government / sector bodies
    "isro.gov.in": ["/news/rss", "/news/feed"],
    "msme.gov.in": ["/en/rss"],
    "mnre.gov.in": ["/news/rss"],
    "pib.gov.in": ["/RssMain.aspx"],
    "niti.gov.in": ["/feed"],
    # Global
    "restofworld.org": ["/feed/"],
    "reuters.com": ["/rssFeed/INdiaTop.xml", "/rssFeed/technologNews.xml"],
    "www.reuters.com": ["/rssFeed/INdiaTop.xml", "/rssFeed/technologNews.xml"],
}


def _clean_html(text: str) -> str:
    """Strip HTML tags and normalise whitespace for plain-text summaries."""
    return " ".join(_HTML_TAG_RE.sub(" ", text or "").split())


def _extract_items_from_xml(root: ET.Element) -> List[tuple]:
    """Return (title, link, description) tuples from an RSS or Atom XML root."""
    results: List[tuple] = []

    # Atom feed: <feed xmlns="..."><entry>…</entry></feed>
    atom_entries = root.findall(f"{{{_ATOM_NS}}}entry")
    if atom_entries:
        for entry in atom_entries:
            title_el = entry.find(f"{{{_ATOM_NS}}}title")
            title = title_el.text or "" if title_el is not None else ""
            link_el = entry.find(f"{{{_ATOM_NS}}}link")
            if link_el is not None:
                link = link_el.get("href", "") or (link_el.text or "")
            else:
                link = ""
            desc = ""
            summary_el = entry.find(f"{{{_ATOM_NS}}}summary")
            if summary_el is not None and summary_el.text:
                desc = summary_el.text
            content_el = entry.find(f"{{{_ATOM_NS}}}content")
            if content_el is not None and content_el.text:
                desc = content_el.text
            results.append((title.strip(), link.strip(), _clean_html(desc)[:2000]))
        return results

    # RSS 2.0 / RSS 1.0: <channel><item>…</item></channel>
    for item in root.iter("item"):
        title_el = item.find("title")
        title = title_el.text or "" if title_el is not None else ""
        link_el = item.find("link")
        link = link_el.text or "" if link_el is not None else ""
        # Prefer content:encoded (full body), fall back to description (summary)
        desc = ""
        content_el = item.find(f"{{{_CONTENT_NS}}}encoded")
        if content_el is not None and content_el.text:
            desc = content_el.text
        else:
            desc_el = item.find("description")
            if desc_el is not None and desc_el.text:
                desc = desc_el.text
        results.append((title.strip(), link.strip(), _clean_html(desc)[:2000]))

    return results


class RssConnector:
    """MCP connector that ingests RSS/Atom feeds from a list of allowed domains.

    connector_mode = "evidence" — items are direct evidence URLs from known
    domains, suitable for feeding into Stage 5 as pre-ranked evidence links.
    McpItem.summary is populated from <description> / <content:encoded> so
    Stage 5 can build EvidenceLinks without a subsequent HTTP fetch.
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

        For each domain (up to _MAX_DOMAINS), tries known feed paths first,
        then generic candidates. Filters items to those whose title or link
        contains at least one token from the query string. Returns up to
        max_items McpItem instances with summary populated from description.
        """
        collected: List[McpItem] = []
        query_tokens = [t for t in query.lower().split() if t]
        domains = self.allowed_domains[:_MAX_DOMAINS]

        for domain in domains:
            if len(collected) >= max_items:
                break

            known = _KNOWN_FEED_PATHS.get(domain, [])
            paths_to_try = known + [p for p in _FEED_PATHS if p not in known]

            for path in paths_to_try:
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

                    for title, link, description in pairs:
                        if not link:
                            continue
                        # Change 1: word-boundary relevance filter.
                        # Require ≥2 distinct meaningful tokens (len ≥4) from query to
                        # match word-boundary tokens in the combined title+link text.
                        # This prevents single-char/short tokens like "at", "for", "and"
                        # from matching every URL (e.g. "at" as a substring of any .amazon URL).
                        if query_tokens:
                            combined_words = set(
                                re.split(r"[^a-z0-9]+", (title + " " + link).lower())
                            ) - {""}
                            meaningful = [t for t in query_tokens if len(t) >= 4]
                            # Fallback: if fewer than 5 meaningful tokens, require ≥1 match
                            threshold = 2 if len(meaningful) >= 5 else 1
                            matches = sum(1 for t in meaningful if t in combined_words)
                            if matches < threshold:
                                continue
                        collected.append(
                            McpItem(
                                url=link,
                                title=title,
                                summary=description,
                                source="rss",
                            )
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
