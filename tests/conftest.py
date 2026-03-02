"""Shared pytest fixtures for ODA tests.

_no_live_http  — patches SafeFetcher.fetch → None so tests never make real HTTP calls.
_no_live_llm   — patches LlmClient._call_provider_api → RuntimeError so tests never make
                 real LLM provider calls.  The stub provider never calls _call_provider_api
                 so it is unaffected.  Individual tests override with patch.object if needed.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def _no_live_http():
    """Prevent all live HTTP calls in the test suite.

    Patches both SafeFetcher.fetch (used by Stage 5 HTTP fetching) and
    urllib.request.urlopen (used directly by MCP connectors such as RssConnector).
    RssConnector wraps urlopen in try/except, so the raised error is silently
    swallowed and the connector returns an empty list — tests that need specific
    MCP items should pass a url_opener mock directly to the connector or mock
    build_registry entirely.
    """
    with patch("oda.fetch.SafeFetcher.fetch", return_value=None):
        with patch(
            "urllib.request.urlopen",
            side_effect=RuntimeError("Blocked: live HTTP not allowed in tests"),
        ):
            yield


@pytest.fixture(autouse=True)
def _no_live_llm():
    """Prevent real LLM provider API calls.

    Patches LlmClient._call_provider_api to raise RuntimeError.
    Tests that need to simulate LLM responses should mock LlmClient.query directly
    (a higher-level seam that doesn't trigger this guard).
    """
    with patch(
        "oda.llm.LlmClient._call_provider_api",
        side_effect=RuntimeError(
            "Blocked: live LLM calls are not allowed in tests. "
            "Use provider='stub' or mock LlmClient.query directly."
        ),
    ):
        yield
