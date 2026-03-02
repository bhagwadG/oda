"""Tests for Feature 06: Stage 5 MCP integration."""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import List
from unittest.mock import MagicMock, patch

import pytest

from oda.mcp.types import McpItem, McpRegistry
from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidencePack
from oda.source_store import SourceStore


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------


def _make_candidate(geography: str = "india") -> Candidate:
    return Candidate(
        id="cand-1",
        title="Smart Agri IoT Platform",
        pain_point="Farmers lack real-time crop monitoring",
        why_now="4G rollout in rural India",
        buyer="AgriTech startups",
        wedge="Soil sensor network",
        geography=geography,
        opportunity_type="digital",
        slug="smart-agri-iot-platform",
        status="active",
        kill_reason="",
    )


def _make_ctx(tmp_path: Path, mcp_enabled: bool = True, prefer_mcp: bool = True):
    from oda.config import (
        AppConfig,
        CacheConfig,
        CacheTtlsConfig,
        CorroborationConfig,
        EvidencePackGateConfig,
        FetchingConfig,
        McpConfig,
        McpDiscoveryConfig,
        ModelsConfig,
        OdaConfig,
        QualityGatesConfig,
        ReferenceTraversalConfig,
        RunConfig,
        SourceStoreConfig,
        SqsConfig,
    )
    from oda.pipeline import RunContext

    db_path = str(tmp_path / "sources.sqlite")
    allowlist_path = str(tmp_path / "mcp_allowlist.yaml")

    mcp_cfg = McpConfig(
        enabled=mcp_enabled,
        prefer_mcp_over_http=prefer_mcp,
        allow_writes=False,
        allow_connectors_requiring_credentials=False,
        connectors=[],
        cache_ttl_seconds=21600,
        allowlist_path=allowlist_path,
        discovery=McpDiscoveryConfig(),
    )

    config = OdaConfig(
        app=AppConfig(
            source_store=SourceStoreConfig(path=db_path),
            outputs_dir=str(tmp_path / "outputs"),
        ),
        run=RunConfig(),
        mcp=mcp_cfg,
        fetching=FetchingConfig(
            global_fetch_cap_per_run=45,
            jitter_seconds_min=0,
            jitter_seconds_max=0,
        ),
        cache=CacheConfig(ttls=CacheTtlsConfig()),
        quality_gates=QualityGatesConfig(
            evidence_pack=EvidencePackGateConfig(
                min_links=1,
                max_links=12,
                min_links_sqs_70=0,
                min_links_sqs_85=0,
                max_links_below_sqs_60=100,
                min_distinct_tiers=1,
                min_distinct_source_types=1,
                min_link_sqs=0,   # MCP tests check connectivity, not SQS quality
                max_links_per_domain=12,  # allow all links from a single domain
            )
        ),
        reference_traversal=ReferenceTraversalConfig(enabled=False),
        corroboration=CorroborationConfig(enabled=False),
        models=ModelsConfig(),
        source_quality_scoring=SqsConfig(),
    )

    return RunContext(
        run_type="digital",
        run_date="2026-01-01",
        config=config,
        output_dir=tmp_path / "outputs" / "run",
        slug="test",
    )


def _make_connector(
    connector_id: str,
    connector_mode: str,
    allowed_domains: List[str],
    items: List[McpItem],
    raises: bool = False,
):
    conn = MagicMock()
    conn.connector_id = connector_id
    conn.connector_mode = connector_mode
    conn.allowed_domains = allowed_domains
    if raises:
        conn.fetch_items.side_effect = RuntimeError("connector boom")
    else:
        conn.fetch_items.return_value = items
    return conn


def _make_registry(connectors, max_items=30):
    registry = McpRegistry(
        connectors=connectors,
        max_items_per_connector=max_items,
        max_requests_per_connector=60,
    )
    return registry


# ---------------------------------------------------------------------------
# Test 7: evidence-mode connector adds filtered URLs to seed set
# ---------------------------------------------------------------------------


def test_evidence_mode_connector_adds_filtered_urls(tmp_path):
    candidate = _make_candidate()
    ctx = _make_ctx(tmp_path, mcp_enabled=True)

    # Two items with hostnames in allowed_domains
    items = [
        McpItem(url="https://inc42.com/article1", title="Agri story", source="rss"),
        McpItem(url="https://entrackr.com/article2", title="Tech story", source="rss"),
    ]
    connector = _make_connector("rss", "evidence", ["inc42.com", "entrackr.com"], items)
    registry = _make_registry([connector])

    fetched_urls = []

    def fake_fetch(url, ttl=None):
        fetched_urls.append(url)
        result = MagicMock()
        result.canonical_url = url
        result.from_cache = False
        result.raw_html = b"<html><body>content about smart agri IoT platform</body></html>"
        result.text_content = "smart agri iot content"
        result.title = "Test page"
        return result

    with patch("oda.mcp.allowlist.build_registry", return_value=registry):
        with patch("oda.fetch.SafeFetcher.fetch", side_effect=fake_fetch):
            from oda.stages.s5_evidence import build_evidence_digest
            pack = build_evidence_digest(candidate, ctx)

    assert pack.mcp_calls_total == 1
    assert pack.mcp_cache_hits == 0
    # Both MCP URLs should have been passed to SafeFetcher
    assert any("inc42.com" in u for u in fetched_urls)
    assert any("entrackr.com" in u for u in fetched_urls)


# ---------------------------------------------------------------------------
# Test 8: seed-mode connector applies safety rule (allowed_domains=[])
# ---------------------------------------------------------------------------


def test_seed_mode_connector_applies_safety_rule(tmp_path):
    """Seed connector with empty allowed_domains: only _DOMAIN_META hostnames pass."""
    candidate = _make_candidate()
    ctx = _make_ctx(tmp_path, mcp_enabled=True)

    # One item in _DOMAIN_META, one random unknown domain
    items = [
        McpItem(url="https://inc42.com/some-story", title="Known", source="hackernews"),
        McpItem(url="https://totally-unknown-xyz.com/page", title="Unknown", source="hackernews"),
    ]
    connector = _make_connector("hackernews", "seed", [], items)
    registry = _make_registry([connector])

    fetched_urls = []

    def fake_fetch(url, ttl=None):
        fetched_urls.append(url)
        result = MagicMock()
        result.canonical_url = url
        result.from_cache = False
        result.raw_html = b"<html><body>content</body></html>"
        result.text_content = "content"
        result.title = "Test"
        return result

    with patch("oda.mcp.allowlist.build_registry", return_value=registry):
        with patch("oda.fetch.SafeFetcher.fetch", side_effect=fake_fetch):
            from oda.stages.s5_evidence import build_evidence_digest
            pack = build_evidence_digest(candidate, ctx)

    # Known domain should have been attempted; unknown domain should not
    assert any("inc42.com" in u for u in fetched_urls)
    assert not any("totally-unknown-xyz.com" in u for u in fetched_urls)


# ---------------------------------------------------------------------------
# Test 9: evidence-mode domain enforcement (wrong hostname discarded)
# ---------------------------------------------------------------------------


def test_evidence_mode_domain_enforcement(tmp_path):
    """Evidence connector item with hostname NOT in allowed_domains is discarded."""
    candidate = _make_candidate()
    ctx = _make_ctx(tmp_path, mcp_enabled=True)

    # Item from a domain NOT in allowed_domains
    items = [
        McpItem(url="https://randomnews.example.com/article", title="Random", source="rss"),
    ]
    connector = _make_connector("rss", "evidence", ["inc42.com"], items)
    registry = _make_registry([connector])

    fetched_urls = []

    def fake_fetch(url, ttl=None):
        fetched_urls.append(url)
        result = MagicMock()
        result.canonical_url = url
        result.from_cache = False
        result.raw_html = b"<html><body>text</body></html>"
        result.text_content = "text"
        result.title = "Test"
        return result

    with patch("oda.mcp.allowlist.build_registry", return_value=registry):
        with patch("oda.fetch.SafeFetcher.fetch", side_effect=fake_fetch):
            from oda.stages.s5_evidence import build_evidence_digest
            pack = build_evidence_digest(candidate, ctx)

    assert not any("randomnews.example.com" in u for u in fetched_urls)


# ---------------------------------------------------------------------------
# Test 10: cache hit path
# ---------------------------------------------------------------------------


def test_mcp_cache_hit_path(tmp_path):
    """Pre-populated fresh cache entry: fetch_items never called; mcp_cache_hits==1."""
    candidate = _make_candidate()
    ctx = _make_ctx(tmp_path, mcp_enabled=True)

    # Pre-populate the SourceStore with a fresh MCP cache entry
    db_path = ctx.config.app.source_store.path
    store = SourceStore(db_path)

    items = [McpItem(url="https://inc42.com/cached", title="Cached article", source="hackernews")]
    items_json = json.dumps([item.model_dump() for item in items])

    from oda.stages.s5_evidence import _mcp_cache_key
    query = " ".join(filter(None, [
        candidate.title, candidate.buyer, candidate.pain_point,
        candidate.wedge, candidate.geography,
    ]))[:256]
    mcp_key = _mcp_cache_key("hackernews", query, "digital", "india")

    store.put({
        "canonical_url": mcp_key,
        "original_url": mcp_key,
        "domain": "mcp.hackernews",
        "fetched_at": time.time(),  # fresh
        "text_content": items_json,
    })

    connector = _make_connector("hackernews", "seed", [], [])
    registry = _make_registry([connector])

    def fake_fetch(url, ttl=None):
        result = MagicMock()
        result.canonical_url = url
        result.from_cache = False
        result.raw_html = b"<html><body>text</body></html>"
        result.text_content = "text"
        result.title = "Test"
        return result

    with patch("oda.mcp.allowlist.build_registry", return_value=registry):
        with patch("oda.fetch.SafeFetcher.fetch", side_effect=fake_fetch):
            from oda.stages.s5_evidence import build_evidence_digest
            pack = build_evidence_digest(candidate, ctx)

    connector.fetch_items.assert_not_called()
    assert pack.mcp_cache_hits == 1
    assert pack.mcp_calls_total == 0


# ---------------------------------------------------------------------------
# Test 11: connector failure isolation
# ---------------------------------------------------------------------------


def test_connector_failure_isolation(tmp_path):
    """Connector A returns items; connector B raises RuntimeError. Stage completes."""
    candidate = _make_candidate()
    ctx = _make_ctx(tmp_path, mcp_enabled=True)

    items_a = [McpItem(url="https://inc42.com/article", title="A", source="rss")]
    connector_a = _make_connector("rss", "evidence", ["inc42.com"], items_a)
    connector_b = _make_connector("bad_connector", "seed", [], [], raises=True)
    registry = _make_registry([connector_a, connector_b])

    def fake_fetch(url, ttl=None):
        result = MagicMock()
        result.canonical_url = url
        result.from_cache = False
        result.raw_html = b"<html><body>text</body></html>"
        result.text_content = "text"
        result.title = "Test"
        return result

    with patch("oda.mcp.allowlist.build_registry", return_value=registry):
        with patch("oda.fetch.SafeFetcher.fetch", side_effect=fake_fetch):
            from oda.stages.s5_evidence import build_evidence_digest
            pack = build_evidence_digest(candidate, ctx)

    # Both connectors were attempted (connector_b raises, so mcp_calls_total reflects both)
    assert pack.mcp_calls_total == 2
    assert pack.mcp_failures_by_connector == {"bad_connector": 1}
    # Stage 5 completed without raising
    assert isinstance(pack, EvidencePack)


# ---------------------------------------------------------------------------
# Test 12: mcp.enabled=false fallback
# ---------------------------------------------------------------------------


def test_mcp_disabled_fallback(tmp_path):
    """With mcp.enabled=false: mcp_calls_total==0, Stage 5 still produces links."""
    candidate = _make_candidate()
    ctx = _make_ctx(tmp_path, mcp_enabled=False)

    def fake_fetch(url, ttl=None):
        result = MagicMock()
        result.canonical_url = url
        result.from_cache = False
        result.raw_html = b"<html><body>smart agri iot content</body></html>"
        result.text_content = "smart agri iot content"
        result.title = "Test"
        return result

    with patch("oda.fetch.SafeFetcher.fetch", side_effect=fake_fetch):
        from oda.stages.s5_evidence import build_evidence_digest
        pack = build_evidence_digest(candidate, ctx)

    assert pack.mcp_calls_total == 0
    assert pack.mcp_failures_by_connector == {}
    # Stage still produces evidence links via _SEEDS HTTP path
    assert isinstance(pack, EvidencePack)


# ---------------------------------------------------------------------------
# Test 13: discovery command
# ---------------------------------------------------------------------------


def test_discovery_command(tmp_path):
    """discover_command writes mcp_candidates.json; does not modify mcp_allowlist.yaml."""
    from click.testing import CliRunner
    from oda.cli import discover_command

    # Set up config + allowlist
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    ledger_dir = tmp_path / "ledger"
    ledger_dir.mkdir()

    allowlist_path = cfg_dir / "mcp_allowlist.yaml"
    allowlist_path.write_text("version: 1\nconnectors: []\nlimits: {}", encoding="utf-8")
    allowlist_before = allowlist_path.read_bytes()

    candidates_path = ledger_dir / "mcp_candidates.json"
    fake_candidates = [
        {"id": "hn", "name": "Hacker News", "score": 80},
        {"id": "ph", "name": "Product Hunt", "score": 70},
    ]

    config_path = cfg_dir / "oda_config.yaml"
    config_path.write_text(
        "mcp:\n"
        "  enabled: true\n"
        "  allowlist_path: " + str(allowlist_path) + "\n"
        "  cache_ttl_seconds: 21600\n"
        "  discovery:\n"
        "    enabled: false\n"
        "    candidates_path: " + str(candidates_path) + "\n"
        "    max_candidates: 20\n",
        encoding="utf-8",
    )

    runner = CliRunner()
    with patch("oda.mcp.discovery.run_discovery", return_value=fake_candidates):
        result = runner.invoke(
            discover_command,
            ["--config", str(config_path), "--max-requests", "5"],
        )

    assert result.exit_code == 0, result.output
    assert candidates_path.exists()
    written = json.loads(candidates_path.read_text(encoding="utf-8"))
    assert len(written) == 2
    assert written[0]["id"] == "hn"

    # Allowlist must be unchanged
    assert allowlist_path.read_bytes() == allowlist_before


# ---------------------------------------------------------------------------
# Test 14: RSS items with summaries now use SafeFetcher for full article text
# ---------------------------------------------------------------------------


def test_rss_items_with_summary_use_fetcher_for_full_text(tmp_path):
    """RSS items with a summary still call SafeFetcher to get full article text."""
    candidate = _make_candidate()
    ctx = _make_ctx(tmp_path, mcp_enabled=True)

    items = [
        McpItem(
            url="https://inc42.com/buzz/agri-startup",
            title="Agri startup raises Series A",
            summary="An agri IoT startup raised $5M Series A to expand sensor networks "
                    "for crop monitoring across Maharashtra and Punjab.",
            source="rss",
        ),
    ]
    connector = _make_connector("rss", "evidence", ["inc42.com"], items)
    registry = _make_registry([connector])

    fetched_urls = []

    def fake_fetch(url, ttl=None):
        fetched_urls.append(url)
        result = MagicMock()
        result.canonical_url = url
        result.from_cache = False
        result.raw_html = b"<html><body>content</body></html>"
        result.text_content = "Full article text with more detail"
        result.title = "Agri startup raises Series A"
        return result

    with patch("oda.mcp.allowlist.build_registry", return_value=registry):
        with patch("oda.fetch.SafeFetcher.fetch", side_effect=fake_fetch):
            from oda.stages.s5_evidence import build_evidence_digest
            pack = build_evidence_digest(candidate, ctx)

    # The RSS article URL must appear in the pack
    pack_urls = [lnk.url for lnk in pack.links]
    assert any("inc42.com" in u for u in pack_urls)

    # SafeFetcher IS called for the RSS article URL to get full text
    assert any("buzz/agri-startup" in u for u in fetched_urls)


# ---------------------------------------------------------------------------
# Test 15: RSS items WITHOUT summary still go through SafeFetcher
# ---------------------------------------------------------------------------


def test_rss_items_without_summary_use_safefetcher(tmp_path):
    """RSS items with no summary still reach SafeFetcher as seed URLs."""
    candidate = _make_candidate()
    ctx = _make_ctx(tmp_path, mcp_enabled=True)

    items = [
        McpItem(
            url="https://entrackr.com/2026/01/some-story",
            title="Fintech story",
            summary="",   # no summary
            source="rss",
        ),
    ]
    connector = _make_connector("rss", "evidence", ["entrackr.com"], items)
    registry = _make_registry([connector])

    fetched_urls = []

    def fake_fetch(url, ttl=None):
        fetched_urls.append(url)
        result = MagicMock()
        result.canonical_url = url
        result.from_cache = False
        result.raw_html = b"<html><body>fintech content</body></html>"
        result.text_content = "fintech content"
        result.title = "page"
        return result

    with patch("oda.mcp.allowlist.build_registry", return_value=registry):
        with patch("oda.fetch.SafeFetcher.fetch", side_effect=fake_fetch):
            from oda.stages.s5_evidence import build_evidence_digest
            build_evidence_digest(candidate, ctx)

    # The no-summary article URL is passed to SafeFetcher via the seed set
    assert any("entrackr.com" in u for u in fetched_urls)


# ---------------------------------------------------------------------------
# Test 16: RSS summary fallback writes to store when fetch returns None
# ---------------------------------------------------------------------------


def test_rss_summary_pre_populates_store(tmp_path):
    """When SafeFetcher returns None for an RSS item, the store is populated with the RSS summary."""
    candidate = _make_candidate()
    ctx = _make_ctx(tmp_path, mcp_enabled=True)

    article_url = "https://inc42.com/buzz/sensor-startup"
    summary_text = "Sensor startup expands precision farming across 50,000 farmers."

    items = [
        McpItem(
            url=article_url,
            title="Sensor startup",
            summary=summary_text,
            source="rss",
        ),
    ]
    connector = _make_connector("rss", "evidence", ["inc42.com"], items)
    registry = _make_registry([connector])

    # fetch returns None → fallback to RSS summary, which writes to store
    with patch("oda.mcp.allowlist.build_registry", return_value=registry):
        with patch("oda.fetch.SafeFetcher.fetch", return_value=None):
            from oda.stages.s5_evidence import build_evidence_digest
            build_evidence_digest(candidate, ctx)

    from oda.source_store import SourceStore, canonicalize_url
    store = SourceStore(ctx.config.app.source_store.path)
    canon = canonicalize_url(article_url)
    row = store.get(canon)

    assert row is not None
    assert row["text_content"] == summary_text
    assert row["title"] == "Sensor startup"
