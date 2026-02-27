"""Tests for CLI and end-to-end pipeline skeleton run."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from oda.cli import cli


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


def _run_cli(tmp_path: Path, run_type: str) -> Path:
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", run_type, "--config", "config/oda_config.yaml"],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, f"CLI failed:\n{result.output}"

    # Find the output directory created under outputs/
    outputs_root = Path("outputs")
    dirs = sorted(outputs_root.glob(f"*_{run_type}_stub"))
    assert dirs, f"No output directory found for type={run_type}"
    return dirs[-1]


def test_run_digital(tmp_path: Path) -> None:
    """CLI run --type digital exits 0."""
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", "digital", "--config", "config/oda_config.yaml"],
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    assert "Run complete" in result.output


def test_run_physical(tmp_path: Path) -> None:
    """CLI run --type physical exits 0."""
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", "physical", "--config", "config/oda_config.yaml"],
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    assert "Run complete" in result.output


def test_output_folder_naming() -> None:
    """Output folder follows YYYY-MM-DD_type_stub pattern."""
    outputs_root = Path("outputs")
    if not outputs_root.exists():
        pytest.skip("outputs/ directory not yet created")

    dirs = list(outputs_root.iterdir())
    for d in dirs:
        if not d.is_dir():
            continue
        parts = d.name.split("_")
        assert len(parts) >= 3, f"Unexpected folder name: {d.name}"
        date_part, type_part = parts[0], parts[1]
        assert len(date_part) == 10 and date_part[4] == "-" and date_part[7] == "-", (
            f"Date part malformed: {date_part}"
        )
        assert type_part in ("digital", "physical"), f"Type part unexpected: {type_part}"


def test_all_required_files_present() -> None:
    """All required output files exist after a run."""
    outputs_root = Path("outputs")
    if not outputs_root.exists():
        pytest.skip("outputs/ directory not yet created")

    dirs = sorted(d for d in outputs_root.iterdir() if d.is_dir())
    if not dirs:
        pytest.skip("No run directories found")

    latest = dirs[-1]
    for fname in REQUIRED_FILES:
        fpath = latest / fname
        assert fpath.exists(), f"Missing required file: {fname} in {latest}"


def test_markdown_headings_present() -> None:
    """Each markdown file contains all required headings."""
    outputs_root = Path("outputs")
    if not outputs_root.exists():
        pytest.skip("outputs/ directory not yet created")

    dirs = sorted(d for d in outputs_root.iterdir() if d.is_dir())
    if not dirs:
        pytest.skip("No run directories found")

    latest = dirs[-1]
    for fname, headings in REQUIRED_HEADINGS.items():
        fpath = latest / fname
        if not fpath.exists():
            pytest.fail(f"Missing file: {fname}")
        content = fpath.read_text(encoding="utf-8")
        for heading in headings:
            assert heading in content, (
                f"Missing heading '{heading}' in {fname}"
            )
