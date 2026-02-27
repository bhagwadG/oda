"""Tests for ledger append logic."""
from __future__ import annotations

import json
from pathlib import Path

from oda.ledger import LedgerEntry, append_ledger


def _make_entry(run_id: str = "2026-02-26_digital_stub") -> LedgerEntry:
    return LedgerEntry(
        run_id=run_id,
        run_date="2026-02-26",
        run_type="digital",
        candidate_id="cand-001",
        candidate_title="Test Opportunity",
        candidate_slug="test-opportunity",
        ic_verdict="HOLD",
        ic_score=24,
        dedupe_status="novel",
        output_dir="outputs/2026-02-26_digital_stub",
    )


def test_append_ledger_creates_file(tmp_path: Path) -> None:
    ledger_path = tmp_path / "ledger" / "ledger.jsonl"
    entry = _make_entry()
    append_ledger(entry, ledger_path)

    assert ledger_path.exists()
    lines = ledger_path.read_text().strip().splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["run_id"] == "2026-02-26_digital_stub"
    assert data["ic_verdict"] == "HOLD"


def test_append_multiple_entries(tmp_path: Path) -> None:
    ledger_path = tmp_path / "ledger.jsonl"
    for i in range(3):
        entry = _make_entry(run_id=f"2026-02-2{i}_digital_stub")
        append_ledger(entry, ledger_path)

    lines = ledger_path.read_text().strip().splitlines()
    assert len(lines) == 3
    ids = [json.loads(l)["run_id"] for l in lines]
    assert ids[0] == "2026-02-20_digital_stub"
    assert ids[2] == "2026-02-22_digital_stub"


def test_ledger_entry_is_valid_json(tmp_path: Path) -> None:
    ledger_path = tmp_path / "ledger.jsonl"
    entry = _make_entry()
    append_ledger(entry, ledger_path)

    raw = ledger_path.read_text().strip()
    parsed = json.loads(raw)
    assert isinstance(parsed, dict)
    assert "candidate_title" in parsed
