"""Shared pytest fixtures for ODA tests.

The most important fixture here is `_no_live_http`, which patches
SafeFetcher.fetch to always return None for every test.  This keeps
the test suite fast, deterministic, and offline.

Individual tests that need to simulate HTTP responses can override
the behaviour by using unittest.mock.patch themselves (the conftest
patch has function scope, so test-level patches layer on top).
"""
from __future__ import annotations

from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def _no_live_http():
    """Prevent all live HTTP calls in the test suite."""
    with patch("oda.fetch.SafeFetcher.fetch", return_value=None):
        yield
