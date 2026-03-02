"""Tests for Change 1: RSS relevance filter with word-boundary matching."""
from __future__ import annotations

from typing import List
from unittest.mock import MagicMock

import pytest

from oda.mcp.connectors.rss import RssConnector


def _make_connector(domains: List[str] | None = None) -> RssConnector:
    """Build a connector with an optional domain list."""
    entry = {"allowed_domains": domains or ["example.com"]}
    return RssConnector(entry)


def _rss_xml(items: List[tuple]) -> bytes:
    """Build a minimal RSS 2.0 feed with given (title, link) items."""
    items_xml = "".join(
        f"<item><title>{t}</title><link>{l}</link><description>desc</description></item>"
        for t, l in items
    )
    return (
        f'<?xml version="1.0"?>'
        f"<rss version=\"2.0\"><channel>{items_xml}</channel></rss>"
    ).encode()


def _make_opener(xml_data: bytes):
    """Return a callable opener that returns XML from any URL."""
    resp = MagicMock()
    resp.read.return_value = xml_data
    opener = MagicMock(return_value=resp)
    return opener


class TestRssRelevanceFilter:
    """Change 1: word-boundary relevance filter in RssConnector."""

    def test_short_stopword_tokens_do_not_match(self):
        """Tokens like 'at', 'for', 'and' (len < 4) should not produce matches.

        'at' would previously match 'amazon.com' as a substring.
        """
        xml = _rss_xml([
            ("AWS re:Invent keynote", "https://aws.amazon.com/news/re-invent"),
            ("Google Cloud blog", "https://cloud.google.com/blog/post"),
        ])
        opener = _make_opener(xml)
        conn = RssConnector(
            {"allowed_domains": ["aws.amazon.com"]},
            url_opener=opener,
        )
        # Query with only short tokens — no meaningful (len>=4) token matches anything
        items = conn.fetch_items(
            query="at for and",
            run_type="digital",
            geography="india",
            max_items=10,
        )
        # Nothing should pass the filter (all tokens < 4 chars → meaningful=[], threshold=1, matches=0)
        assert len(items) == 0

    def test_meaningful_two_token_overlap_required(self):
        """Need ≥2 matches when query has ≥5 meaningful tokens."""
        xml = _rss_xml([
            # Only 1 overlap with query → should be rejected
            ("GST updates 2024", "https://incometax.gov.in/gst-updates"),
            # 2+ overlaps → should pass
            ("GST compliance India SMEs", "https://entrackr.com/gst-compliance-india"),
        ])
        opener = _make_opener(xml)
        conn = RssConnector(
            {"allowed_domains": ["incometax.gov.in", "entrackr.com"]},
            url_opener=opener,
        )
        items = conn.fetch_items(
            query="gst compliance india sme automation",  # 5 meaningful tokens
            run_type="digital",
            geography="india",
            max_items=10,
        )
        # Only the second item has ≥2 matches (gst, india/compliance in title+link)
        urls = [i.url for i in items]
        assert any("entrackr" in u for u in urls), (
            f"Expected entrackr.com item to pass; got: {urls}"
        )

    def test_short_query_needs_only_one_match(self):
        """When query has fewer than 5 meaningful tokens, threshold drops to 1."""
        xml = _rss_xml([
            ("India startup funding Q1", "https://inc42.com/india-startup"),
        ])
        opener = _make_opener(xml)
        conn = RssConnector(
            {"allowed_domains": ["inc42.com"]},
            url_opener=opener,
        )
        # Only 2 meaningful tokens → threshold=1
        items = conn.fetch_items(
            query="india funding",
            run_type="digital",
            geography="india",
            max_items=10,
        )
        assert len(items) == 1
        assert "inc42.com" in items[0].url

    def test_legitimate_topic_match_still_passes(self):
        """A title with strong topical overlap matching the query passes."""
        xml = _rss_xml([
            (
                "India pharma exports reach record high",
                "https://pharmabiz.com/india-pharma-exports",
            ),
        ])
        opener = _make_opener(xml)
        conn = RssConnector(
            {"allowed_domains": ["pharmabiz.com"]},
            url_opener=opener,
        )
        items = conn.fetch_items(
            query="india pharma exports growth policy",
            run_type="physical",
            geography="india",
            max_items=10,
        )
        assert len(items) == 1

    def test_empty_query_passes_all_items(self):
        """Empty query skips the filter — all items are returned."""
        xml = _rss_xml([
            ("Random article", "https://example.com/random"),
            ("Another piece", "https://example.com/another"),
        ])
        opener = _make_opener(xml)
        conn = RssConnector(
            {"allowed_domains": ["example.com"]},
            url_opener=opener,
        )
        items = conn.fetch_items(
            query="",  # empty — filter skipped
            run_type="digital",
            geography="india",
            max_items=10,
        )
        assert len(items) == 2

    def test_no_match_produces_empty_list(self):
        """Items with no token overlap with query are filtered out entirely."""
        xml = _rss_xml([
            ("Space exploration news", "https://isro.gov.in/space-news"),
        ])
        opener = _make_opener(xml)
        conn = RssConnector(
            {"allowed_domains": ["isro.gov.in"]},
            url_opener=opener,
        )
        items = conn.fetch_items(
            query="India GST compliance invoice automation",
            run_type="digital",
            geography="india",
            max_items=10,
        )
        assert len(items) == 0
