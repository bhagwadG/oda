"""Tests for Stage 8 dedupe logic — unit tests + integration wiring test."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from oda.cli import cli
from oda.config import AppConfig, OdaConfig
from oda.llm import LlmClient
from tests.helpers import cli_mock_query
from oda.pipeline import RunContext
from oda.schemas.candidate import Candidate
from oda.schemas.scoring import IcRubricScores, IcScoreResult
from oda.stages.s8_dedupe import DedupeResult, dedupe_and_commit


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_ctx(ledger_path: Path) -> RunContext:
    config = OdaConfig(app=AppConfig(ledger_path=str(ledger_path)))
    return RunContext(
        run_type="digital",
        run_date="2026-02-26",
        config=config,
        output_dir=Path("outputs/test"),
        slug="pending",
    )


def _make_candidate(title: str = "GST Compliance Co-pilot", slug: str = "gst-copilot-india") -> Candidate:
    return Candidate(
        id="cand-001",
        title=title,
        slug=slug,
        opportunity_type="digital",
        geography="india",
        why_now="LLMs now parse invoices accurately.",
        buyer="Indian SMEs",
        pain_point="Manual GST filing costs 40h/month.",
        wedge="Start with reconciliation.",
    )


def _make_score() -> IcScoreResult:
    rubric = IcRubricScores(
        why_now_strength=3, buyer_budget_clarity=3, speed_to_validation=3,
        speed_to_mvp=3, moat_path=3, unit_economics_potential=3,
        competition_intensity_or_wedge=3, execution_fit=3,
    )
    return IcScoreResult(
        candidate_id="cand-001",
        rubric=rubric,
        total_score=rubric.total,
        verdict="HOLD",
    )


def _shipped_novel_entry(
    run_id: str = "2026-01-01_digital_gst-copilot-india",
    candidate_slug: str = "gst-copilot-india",
    candidate_title: str = "AI-Powered GST Compliance Co-pilot for Indian SMEs",
) -> str:
    entry = {
        "run_id": run_id,
        "run_date": "2026-01-01",
        "run_type": "digital",
        "candidate_id": "cand-001",
        "candidate_title": candidate_title,
        "candidate_slug": candidate_slug,
        "ic_verdict": "SHIP",
        "ic_score": 32,
        "dedupe_status": "novel",
        "output_dir": "outputs/2026-01-01_digital_gst-copilot-india",
        "warnings": [],
    }
    return json.dumps(entry)


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------

def test_dedupe_novel_when_ledger_missing(tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path / "nonexistent.jsonl")
    result = dedupe_and_commit(_make_candidate(), _make_score(), ctx)
    assert result.status == "novel"
    assert result.matched_ledger_id == ""


def test_dedupe_novel_when_ledger_empty(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("")
    result = dedupe_and_commit(_make_candidate(), _make_score(), _make_ctx(ledger))
    assert result.status == "novel"


def test_dedupe_duplicate_by_slug(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(_shipped_novel_entry() + "\n")
    result = dedupe_and_commit(_make_candidate(), _make_score(), _make_ctx(ledger))
    assert result.status == "duplicate"
    assert result.similarity_score == 1.0
    assert result.matched_ledger_id == "2026-01-01_digital_gst-copilot-india"


def test_dedupe_near_duplicate_by_title(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    # Slightly different title, different slug — should match by fuzzy title
    ledger.write_text(_shipped_novel_entry(
        run_id="2026-01-01_digital_gst-ai-copilot",
        candidate_slug="gst-ai-copilot",
        candidate_title="AI-Powered GST Compliance Copilot for Indian SMEs",  # one word diff
    ) + "\n")
    candidate = _make_candidate(
        title="AI-Powered GST Compliance Co-pilot for Indian SMEs",
        slug="gst-copilot-india-v2",
    )
    result = dedupe_and_commit(candidate, _make_score(), _make_ctx(ledger))
    assert result.status in ("near_duplicate", "duplicate")
    assert result.matched_ledger_id != ""
    assert result.similarity_score >= 0.88


def test_dedupe_skips_non_shipped_entries(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    hold_entry = {
        "run_id": "2026-01-01_digital_gst-copilot-india",
        "run_date": "2026-01-01",
        "run_type": "digital",
        "candidate_id": "cand-001",
        "candidate_title": "AI-Powered GST Compliance Co-pilot for Indian SMEs",
        "candidate_slug": "gst-copilot-india",
        "ic_verdict": "HOLD",       # not SHIP — should be ignored
        "ic_score": 24,
        "dedupe_status": "novel",
        "output_dir": "outputs/test",
        "warnings": [],
    }
    kill_entry = dict(hold_entry)
    kill_entry["ic_verdict"] = "KILL"
    ledger.write_text(json.dumps(hold_entry) + "\n" + json.dumps(kill_entry) + "\n")
    result = dedupe_and_commit(_make_candidate(), _make_score(), _make_ctx(ledger))
    assert result.status == "novel"


def test_dedupe_skips_corrupt_lines(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(
        "not valid json at all\n" +
        _shipped_novel_entry() + "\n"
    )
    # Should not crash; should still find the valid SHIP+novel entry
    result = dedupe_and_commit(_make_candidate(), _make_score(), _make_ctx(ledger))
    assert result.status == "duplicate"


def test_dedupe_novel_no_close_match(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(_shipped_novel_entry(
        candidate_slug="cold-chain-tier2",
        candidate_title="Micro Cold-Chain-as-a-Service for Tier-2 Indian Cities",
    ) + "\n")
    candidate = _make_candidate(
        title="AI-Powered GST Compliance Co-pilot for Indian SMEs",
        slug="gst-copilot-india",
    )
    result = dedupe_and_commit(candidate, _make_score(), _make_ctx(ledger))
    assert result.status == "novel"
    assert result.similarity_score == 0.0


# ---------------------------------------------------------------------------
# Integration test — wiring: CLI → pipeline → meta.json → ledger
# ---------------------------------------------------------------------------

def test_dedupe_wiring_via_cli() -> None:
    """
    Verify that when a prior SHIP+novel entry exists in the ledger for the same
    candidate slug, the second CLI run records dedupe_result != 'novel' in both
    meta.json and the ledger line.
    """
    ledger_path = Path("ledger/ledger.jsonl")

    with patch.object(LlmClient, "query", side_effect=cli_mock_query):
        # Step 1 — run CLI once to confirm baseline works
        runner = CliRunner()
        r1 = runner.invoke(
            cli,
            ["run", "--type", "digital", "--config", "config/oda_config.yaml"],
            catch_exceptions=False,
        )
        assert r1.exit_code == 0

        # Step 2 — inject a synthetic SHIP+novel entry for the stub candidate slug
        # (necessary because the skeleton IC scorer always returns HOLD, so real
        # runs never write a SHIP entry; R2 only dedupes against SHIP+novel entries)
        seed_entry = {
            "run_id": "2026-01-01_digital_gst-copilot-india",
            "run_date": "2026-01-01",
            "run_type": "digital",
            "candidate_id": "cand-001",
            "candidate_title": "AI-Powered GST Compliance Co-pilot for Indian SMEs",
            "candidate_slug": "gst-copilot-india",   # matches stub digital candidate
            "ic_verdict": "SHIP",
            "ic_score": 32,
            "dedupe_status": "novel",
            "output_dir": "outputs/2026-01-01_digital_gst-copilot-india",
            "warnings": [],
        }
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with ledger_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(seed_entry) + "\n")

        # Step 3 — run CLI again with the same type
        r2 = runner.invoke(
            cli,
            ["run", "--type", "digital", "--config", "config/oda_config.yaml"],
            catch_exceptions=False,
        )
        assert r2.exit_code == 0

    # Parse output dir from CLI stdout
    out_dir = None
    for line in r2.output.splitlines():
        if "Run complete. Outputs:" in line:
            out_dir = Path(line.split("Outputs: ")[1].strip())
            break
    assert out_dir is not None and out_dir.exists()

    # Step 4 — assert meta.json reflects dedupe
    meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["quality_gates"]["dedupe_result"] != "novel", (
        f"Expected dedupe_result != 'novel', got: {meta['quality_gates']['dedupe_result']}"
    )
    assert meta["quality_gates"]["final_decision"] == "KILL", (
        f"Expected final_decision=KILL for duplicate, got: {meta['quality_gates']['final_decision']}"
    )

    # Step 5 — assert ledger entry reflects dedupe
    entries = [
        json.loads(ln) for ln in ledger_path.read_text().splitlines() if ln.strip()
    ]
    last = entries[-1]
    assert last["dedupe_status"] != "novel", (
        f"Expected ledger dedupe_status != 'novel', got: {last['dedupe_status']}"
    )
