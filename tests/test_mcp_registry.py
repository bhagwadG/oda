"""Tests for Feature 06: MCP registry / allowlist loading."""
from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

from oda.mcp.allowlist import build_registry
from oda.mcp.types import McpRegistry


def _write_allowlist(tmp_path: Path, data: dict) -> str:
    p = tmp_path / "mcp_allowlist.yaml"
    p.write_text(yaml.dump(data), encoding="utf-8")
    return str(p)


def _make_mcp_config(**kwargs):
    cfg = MagicMock()
    cfg.allow_writes = kwargs.get("allow_writes", False)
    cfg.allow_connectors_requiring_credentials = kwargs.get(
        "allow_connectors_requiring_credentials", False
    )
    cfg.connectors = kwargs.get("connectors", [])
    return cfg


_BASE_ALLOWLIST = {
    "version": 1,
    "limits": {
        "max_items_per_connector_per_run": 30,
        "max_requests_per_connector_per_run": 60,
    },
    "connectors": [
        {
            "id": "rss",
            "enabled": True,
            "read_only": True,
            "requires_credentials": False,
            "transport": "internal",
            "endpoint": "",
            "connector_mode": "evidence",
            "api_domains": [],
            "allowed_domains": ["inc42.com", "entrackr.com"],
            "notes": "test",
        },
        {
            "id": "hackernews",
            "enabled": True,
            "read_only": True,
            "requires_credentials": False,
            "transport": "internal",
            "endpoint": "",
            "connector_mode": "seed",
            "api_domains": ["hn.algolia.com"],
            "allowed_domains": [],
            "notes": "test",
        },
    ],
}


def test_valid_allowlist_loads(tmp_path):
    """Test 1: build_registry returns McpRegistry with correct counts and limits."""
    path = _write_allowlist(tmp_path, _BASE_ALLOWLIST)
    cfg = _make_mcp_config()
    registry = build_registry(path, mcp_config=cfg)

    assert isinstance(registry, McpRegistry)
    assert len(registry.connectors) == 2
    assert registry.max_items_per_connector == 30
    assert registry.max_requests_per_connector == 60


def test_disabled_connector_excluded(tmp_path):
    """Test 2: Entry with enabled: false is absent from registry.connectors."""
    data = {
        "version": 1,
        "limits": {
            "max_items_per_connector_per_run": 30,
            "max_requests_per_connector_per_run": 60,
        },
        "connectors": [
            {
                "id": "rss",
                "enabled": False,
                "read_only": True,
                "requires_credentials": False,
                "transport": "internal",
                "endpoint": "",
                "connector_mode": "evidence",
                "api_domains": [],
                "allowed_domains": [],
                "notes": "disabled",
            },
            {
                "id": "hackernews",
                "enabled": True,
                "read_only": True,
                "requires_credentials": False,
                "transport": "internal",
                "endpoint": "",
                "connector_mode": "seed",
                "api_domains": [],
                "allowed_domains": [],
                "notes": "enabled",
            },
        ],
    }
    path = _write_allowlist(tmp_path, data)
    cfg = _make_mcp_config()
    registry = build_registry(path, mcp_config=cfg)

    assert len(registry.connectors) == 1
    assert registry.connectors[0].connector_id == "hackernews"


def test_non_read_only_connector_rejected(tmp_path):
    """Test 3: read_only: false raises ValueError when allow_writes=false."""
    data = {
        "version": 1,
        "limits": {
            "max_items_per_connector_per_run": 30,
            "max_requests_per_connector_per_run": 60,
        },
        "connectors": [
            {
                "id": "bad",
                "enabled": True,
                "read_only": False,
                "requires_credentials": False,
                "transport": "internal",
                "endpoint": "",
                "connector_mode": "seed",
                "api_domains": [],
                "allowed_domains": [],
                "notes": "write enabled",
            },
        ],
    }
    path = _write_allowlist(tmp_path, data)
    cfg = _make_mcp_config(allow_writes=False)
    with pytest.raises(ValueError, match="not read-only"):
        build_registry(path, mcp_config=cfg)


def test_missing_api_domains_treated_as_empty(tmp_path):
    """Test 4: Missing api_domains key is backwards-compatible (treated as [])."""
    data = {
        "version": 1,
        "limits": {
            "max_items_per_connector_per_run": 30,
            "max_requests_per_connector_per_run": 60,
        },
        "connectors": [
            {
                "id": "hackernews",
                "enabled": True,
                "read_only": True,
                "requires_credentials": False,
                "transport": "internal",
                "endpoint": "",
                "connector_mode": "seed",
                # api_domains intentionally omitted
                "allowed_domains": [],
                "notes": "no api_domains key",
            },
        ],
    }
    path = _write_allowlist(tmp_path, data)
    cfg = _make_mcp_config()
    registry = build_registry(path, mcp_config=cfg)
    assert len(registry.connectors) == 1


def test_credentialed_connector_rejected(tmp_path):
    """Test 5: requires_credentials: true raises ValueError when flag is false."""
    data = {
        "version": 1,
        "limits": {
            "max_items_per_connector_per_run": 30,
            "max_requests_per_connector_per_run": 60,
        },
        "connectors": [
            {
                "id": "secret_connector",
                "enabled": True,
                "read_only": True,
                "requires_credentials": True,
                "transport": "internal",
                "endpoint": "",
                "connector_mode": "seed",
                "api_domains": [],
                "allowed_domains": [],
                "notes": "needs creds",
            },
        ],
    }
    path = _write_allowlist(tmp_path, data)
    cfg = _make_mcp_config(allow_connectors_requiring_credentials=False)
    with pytest.raises(ValueError, match="credentials"):
        build_registry(path, mcp_config=cfg)


def test_config_connector_filter(tmp_path):
    """Test 6: mcp.connectors=['rss'] instantiates only rss; unknown IDs raise ValueError."""
    path = _write_allowlist(tmp_path, _BASE_ALLOWLIST)

    # Only 'rss' requested — should succeed with 1 connector
    cfg = _make_mcp_config(connectors=["rss"])
    registry = build_registry(path, mcp_config=cfg)
    assert len(registry.connectors) == 1
    assert registry.connectors[0].connector_id == "rss"

    # Unknown ID requested — should raise
    cfg_bad = _make_mcp_config(connectors=["nonexistent"])
    with pytest.raises(ValueError, match="nonexistent"):
        build_registry(path, mcp_config=cfg_bad)
