"""Tests for CLI and end-to-end pipeline skeleton run."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from oda.cli import _detect_scheduled_type, cli
from oda.config import OdaConfig
from oda.llm import LlmClient
from oda.schemas.meta import KilledCandidate

from tests.helpers import cli_mock_query


@pytest.fixture(autouse=True)
def _mock_llm_for_cli_tests():
    """Patch LlmClient.query in all CLI tests so the pipeline runs end-to-end."""
    with patch.object(LlmClient, "query", side_effect=cli_mock_query):
        yield


REQUIRED_FILES = [
    "exec_brief.md",
    "evidence.md",
    "economics.md",
    "competitors.md",
    "mvp_prd.md",
    "validation_plan.md",
    "killed.md",
    "meta.json",
]

REQUIRED_HEADINGS = {
    "exec_brief.md": [
        "# Executive Brief",
        "## The Opportunity",
        "## Why Now",
        "## Why India-First",
        "## Tailwinds & Headwinds",
    ],
    "evidence.md": [
        "# Evidence Pack",
        "## Evidence Links",
        "## Source Quality Notes",
    ],
    "economics.md": [
        "# Economics",
        "## Revenue Model",
        "## Unit Economics",
        "## Budget",
    ],
    "competitors.md": [
        "# Competitors",
        "## Competitive Landscape",
        "## Wedge",
    ],
    "mvp_prd.md": [
        "# MVP PRD",
        "## Problem",
        "## Solution",
        "## MVP Scope",
        "## Non-Goals",
    ],
    "validation_plan.md": [
        "# Validation Plan",
        "## 7-Day Plan",
        "## Success Signals",
    ],
    "killed.md": [
        "# Kill Log",
    ],
}


def _write_test_config(tmp_path: Path) -> Path:
    """Write a minimal config YAML pointing outputs + ledger into tmp_path."""
    config_path = tmp_path / "oda_test_config.yaml"
    outputs_dir = tmp_path / "outputs"
    ledger_path = tmp_path / "ledger" / "ledger.jsonl"
    sources_db = tmp_path / "ledger" / "sources.sqlite"

    config_path.write_text(
        "\n".join(
            [
                "app:",
                f"  outputs_dir: {outputs_dir}",
                f"  ledger_path: {ledger_path}",
                "  source_store:",
                f"    path: {sources_db}",
                "llm:",
                "  provider: stub",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return config_path


def _invoke(run_type: str, config_path: Path) -> tuple[int, Path]:
    """Invoke CLI run and return (exit_code, output_dir Path)."""
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", run_type, "--config", str(config_path)],
        catch_exceptions=False,
    )
    if result.exit_code != 0:
        return result.exit_code, Path(".")
    for line in result.output.splitlines():
        if "Run complete. Outputs:" in line:
            return 0, Path(line.split("Outputs: ")[1].strip())
    return result.exit_code, Path(".")


def test_run_digital(tmp_path: Path) -> None:
    """CLI run --type digital exits 0."""
    config_path = _write_test_config(tmp_path)
    exit_code, out_dir = _invoke("digital", config_path)
    assert exit_code == 0
    assert out_dir.exists()


def test_run_physical(tmp_path: Path) -> None:
    """CLI run --type physical exits 0."""
    config_path = _write_test_config(tmp_path)
    exit_code, out_dir = _invoke("physical", config_path)
    assert exit_code == 0
    assert out_dir.exists()


def test_output_folder_naming(tmp_path: Path) -> None:
    """Output folder follows YYYY-MM-DD_type_<slug> pattern."""
    config_path = _write_test_config(tmp_path)
    exit_code, out_dir = _invoke("digital", config_path)
    assert exit_code == 0

    parts = out_dir.name.split("_")
    assert len(parts) >= 3, f"Unexpected folder name: {out_dir.name}"
    date_part, type_part = parts[0], parts[1]
    assert len(date_part) == 10 and date_part[4] == "-" and date_part[7] == "-", (
        f"Date part malformed: {date_part}"
    )
    assert type_part in ("digital", "physical"), f"Type part unexpected: {type_part}"


def test_all_required_files_present(tmp_path: Path) -> None:
    """All required output files exist in the directory created by the run."""
    config_path = _write_test_config(tmp_path)
    exit_code, out_dir = _invoke("digital", config_path)
    assert exit_code == 0
    for fname in REQUIRED_FILES:
        assert (out_dir / fname).exists(), f"Missing required file: {fname} in {out_dir}"


def test_markdown_headings_present(tmp_path: Path) -> None:
    """Each markdown file contains all required headings."""
    config_path = _write_test_config(tmp_path)
    exit_code, out_dir = _invoke("digital", config_path)
    assert exit_code == 0
    for fname, headings in REQUIRED_HEADINGS.items():
        fpath = out_dir / fname
        assert fpath.exists(), f"Missing file: {fname}"
        content = fpath.read_text(encoding="utf-8")
        for heading in headings:
            assert heading in content, f"Missing heading '{heading}' in {fname}"


def test_output_folder_not_stub(tmp_path: Path) -> None:
    """Output folder must not use the placeholder slugs 'stub' or 'pending'."""
    config_path = _write_test_config(tmp_path)
    exit_code, out_dir = _invoke("digital", config_path)
    assert exit_code == 0
    assert not out_dir.name.endswith("_stub"), f"Folder still uses stub slug: {out_dir.name}"
    assert not out_dir.name.endswith("_pending"), f"Folder still uses pending slug: {out_dir.name}"


def test_meta_run_id_matches_folder(tmp_path: Path) -> None:
    """meta.json run_id must exactly match the output folder basename."""
    config_path = _write_test_config(tmp_path)
    exit_code, out_dir = _invoke("digital", config_path)
    assert exit_code == 0
    meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["run_id"] == out_dir.name, (
        f"run_id {meta['run_id']!r} != folder {out_dir.name!r}"
    )


def test_ledger_slug_matches_folder(tmp_path: Path) -> None:
    """Last ledger entry's candidate_slug must appear in the output folder name."""
    config_path = _write_test_config(tmp_path)
    exit_code, out_dir = _invoke("digital", config_path)
    assert exit_code == 0

    ledger_path = tmp_path / "ledger" / "ledger.jsonl"
    assert ledger_path.exists(), "ledger.jsonl not found"
    entries = [json.loads(ln) for ln in ledger_path.read_text().splitlines() if ln.strip()]
    assert entries, "Ledger is empty"

    last = entries[-1]
    assert last["candidate_slug"] in out_dir.name, (
        f"candidate_slug {last['candidate_slug']!r} not found in folder {out_dir.name!r}"
    )
    # run_id in ledger must also match folder exactly
    assert last["run_id"] == out_dir.name, (
        f"ledger run_id {last['run_id']!r} != folder {out_dir.name!r}"
    )


def test_collision_creates_suffix(tmp_path: Path) -> None:
    """Running the same type twice on the same day produces distinct, consecutive directories."""
    import re

    config_path = _write_test_config(tmp_path)

    exit_code1, out_dir1 = _invoke("digital", config_path)
    assert exit_code1 == 0

    exit_code2, out_dir2 = _invoke("digital", config_path)
    assert exit_code2 == 0

    assert out_dir1 != out_dir2, "Second run should produce a different directory"

    def suffix_num(name: str) -> int:
        m = re.search(r"-(\d+)$", name)
        return int(m.group(1)) if m else 1

    n1 = suffix_num(out_dir1.name)
    n2 = suffix_num(out_dir2.name)
    assert n2 == n1 + 1, (
        f"Expected consecutive collision suffix: {out_dir1.name!r} → {out_dir2.name!r}"
    )


class TestDetectScheduledType:
    """Tests for Thursday alternation logic in _detect_scheduled_type."""

    def test_thursday_odd_week_returns_digital(self):
        """Thursday in an odd ISO week → digital."""
        from datetime import datetime
        from unittest.mock import patch as _patch

        config = OdaConfig()
        # ISO week 1 is odd → digital
        fake_now = datetime(2026, 1, 1, 10, 0, 0)  # 2026-01-01 is Thursday, ISO week 1
        with _patch("oda.cli.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = _detect_scheduled_type(config)
        assert result == "digital"

    def test_thursday_even_week_returns_physical(self):
        """Thursday in an even ISO week → physical."""
        from datetime import datetime
        from unittest.mock import patch as _patch

        config = OdaConfig()
        # ISO week 2 is even → physical
        fake_now = datetime(2026, 1, 8, 10, 0, 0)  # 2026-01-08 is Thursday, ISO week 2
        with _patch("oda.cli.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = _detect_scheduled_type(config)
        assert result == "physical"

    def test_monday_always_digital(self):
        """Monday returns digital regardless of ISO week parity."""
        from datetime import datetime
        from unittest.mock import patch as _patch

        config = OdaConfig()
        # 2026-01-05 is Monday, ISO week 2 (even)
        fake_now = datetime(2026, 1, 5, 10, 0, 0)
        with _patch("oda.cli.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = _detect_scheduled_type(config)
        assert result == "digital"

    def test_non_scheduled_day_returns_none(self):
        """A non-scheduled day (Tuesday) returns None."""
        from datetime import datetime
        from unittest.mock import patch as _patch

        config = OdaConfig()
        # 2026-01-06 is Tuesday
        fake_now = datetime(2026, 1, 6, 10, 0, 0)
        with _patch("oda.cli.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            result = _detect_scheduled_type(config)
        assert result is None
