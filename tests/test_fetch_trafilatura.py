"""Tests for trafilatura article extraction in fetch.py."""
from __future__ import annotations

from unittest.mock import patch, MagicMock

import pytest

from oda.fetch import _extract_article_text, extract_text_and_title


_SAMPLE_HTML = (
    "<html><head><title>Great Article</title></head>"
    "<body><nav>Home About Contact</nav>"
    "<article><p>This is a long article body with more than two hundred characters "
    "of meaningful content about the Indian GST compliance landscape and how small "
    "and medium enterprises are struggling with manual filing processes that consume "
    "over forty hours per month in administrative overhead.</p></article>"
    "<footer>Copyright 2026</footer></body></html>"
)

_CLEAN_BODY = (
    "This is a long article body with more than two hundred characters "
    "of meaningful content about the Indian GST compliance landscape and how small "
    "and medium enterprises are struggling with manual filing processes that consume "
    "over forty hours per month in administrative overhead."
)


class TestExtractArticleText:
    def test_trafilatura_extracts_article_body(self):
        """When trafilatura returns clean text >200 chars, it's preferred over _TextExtractor."""
        with patch("oda.fetch._HAS_TRAFILATURA", True), \
             patch("oda.fetch.trafilatura") as mock_traf:
            mock_traf.extract.return_value = _CLEAN_BODY
            text, title = _extract_article_text(_SAMPLE_HTML)

        assert text == _CLEAN_BODY
        assert title == "Great Article"
        mock_traf.extract.assert_called_once()

    def test_trafilatura_fallback_on_short_output(self):
        """When trafilatura returns <200 chars, falls back to _TextExtractor."""
        with patch("oda.fetch._HAS_TRAFILATURA", True), \
             patch("oda.fetch.trafilatura") as mock_traf:
            mock_traf.extract.return_value = "Short text"
            text, title = _extract_article_text(_SAMPLE_HTML)

        # Should fall back to _TextExtractor which includes nav/footer text
        assert "Home About Contact" in text
        assert title == "Great Article"

    def test_trafilatura_import_error_fallback(self):
        """When _HAS_TRAFILATURA is False, uses _TextExtractor directly."""
        with patch("oda.fetch._HAS_TRAFILATURA", False):
            text, title = _extract_article_text(_SAMPLE_HTML)

        # _TextExtractor joins all visible text including nav/footer
        assert "Home About Contact" in text
        assert title == "Great Article"

    def test_trafilatura_preserves_html_title(self):
        """Title always comes from _TextExtractor even when trafilatura extracts body."""
        html_with_title = (
            "<html><head><title>My Specific Title</title></head>"
            "<body><article>" + ("x " * 200) + "</article></body></html>"
        )
        with patch("oda.fetch._HAS_TRAFILATURA", True), \
             patch("oda.fetch.trafilatura") as mock_traf:
            mock_traf.extract.return_value = "x " * 200
            text, title = _extract_article_text(html_with_title)

        assert title == "My Specific Title"
