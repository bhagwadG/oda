"""Tests for CLI and end-to-end pipeline skeleton run."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from oda.cli import cli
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


def _invoke(run_type: str) -> tuple[int, Path]:
    """Invoke CLI run and return (exit_code, output_dir Path)."""
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", run_type, "--config", "config/oda_config.yaml"],
        catch_exceptions=False,
    )
    if result.exit_code != 0:
        return result.exit_code, Path(".")
    for line in result.output.splitlines():
        if "Run complete. Outputs:" in line:
            return 0, Path(line.split("Outputs: ")[1].strip())
    return result.exit_code, Path(".")


def test_run_digital() -> None:
    """CLI run --type digital exits 0."""
    exit_code, out_dir = _invoke("digital")
    assert exit_code == 0
    assert out_dir.exists()


def test_run_physical() -> None:
    """CLI run --type physical exits 0."""
    exit_code, out_dir = _invoke("physical")
    assert exit_code == 0
    assert out_dir.exists()


def test_output_folder_naming() -> None:
    """Output folder follows YYYY-MM-DD_type_<slug> pattern."""
    outputs_root = Path("outputs")
    if not outputs_root.exists():
        pytest.skip("outputs/ directory not yet created")

    dirs = [d for d in outputs_root.iterdir() if d.is_dir()]
    if not dirs:
        pytest.skip("No run directories found")

    for d in dirs:
        parts = d.name.split("_")
        assert len(parts) >= 3, f"Unexpected folder name: {d.name}"
        date_part, type_part = parts[0], parts[1]
        assert len(date_part) == 10 and date_part[4] == "-" and date_part[7] == "-", (
            f"Date part malformed: {date_part}"
        )
        assert type_part in ("digital", "physical"), f"Type part unexpected: {type_part}"


def test_all_required_files_present() -> None:
    """All required output files exist in the directory created by the run."""
    exit_code, out_dir = _invoke("digital")
    assert exit_code == 0
    for fname in REQUIRED_FILES:
        assert (out_dir / fname).exists(), f"Missing required file: {fname} in {out_dir}"


def test_markdown_headings_present() -> None:
    """Each markdown file contains all required headings."""
    exit_code, out_dir = _invoke("digital")
    assert exit_code == 0
    for fname, headings in REQUIRED_HEADINGS.items():
        fpath = out_dir / fname
        assert fpath.exists(), f"Missing file: {fname}"
        content = fpath.read_text(encoding="utf-8")
        for heading in headings:
            assert heading in content, f"Missing heading '{heading}' in {fname}"


def test_output_folder_not_stub() -> None:
    """Output folder must not use the placeholder slugs 'stub' or 'pending'."""
    exit_code, out_dir = _invoke("digital")
    assert exit_code == 0
    assert not out_dir.name.endswith("_stub"), f"Folder still uses stub slug: {out_dir.name}"
    assert not out_dir.name.endswith("_pending"), f"Folder still uses pending slug: {out_dir.name}"


def test_meta_run_id_matches_folder() -> None:
    """meta.json run_id must exactly match the output folder basename."""
    exit_code, out_dir = _invoke("digital")
    assert exit_code == 0
    meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["run_id"] == out_dir.name, (
        f"run_id {meta['run_id']!r} != folder {out_dir.name!r}"
    )


def test_ledger_slug_matches_folder() -> None:
    """Last ledger entry's candidate_slug must appear in the output folder name."""
    exit_code, out_dir = _invoke("digital")
    assert exit_code == 0

    ledger_path = Path("ledger/ledger.jsonl")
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


def test_collision_creates_suffix() -> None:
    """Running the same type twice on the same day produces distinct, consecutive directories."""
    import re

    exit_code1, out_dir1 = _invoke("digital")
    assert exit_code1 == 0

    exit_code2, out_dir2 = _invoke("digital")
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
