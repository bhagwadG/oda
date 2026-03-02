"""Tests for CLI and end-to-end pipeline skeleton run."""
from __future__ import annotations

import json
from datetime import date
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
    state_dir = tmp_path / ".oda_state"

    config_path.write_text(
        "\n".join(
            [
                "app:",
                f"  outputs_dir: {outputs_dir}",
                f"  ledger_path: {ledger_path}",
                f"  state_dir: {state_dir}",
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


def test_collision_overwrites_same_dir(tmp_path: Path) -> None:
    """Running the same type twice on the same day reuses the same directory."""
    config_path = _write_test_config(tmp_path)

    exit_code1, out_dir1 = _invoke("digital", config_path)
    assert exit_code1 == 0

    exit_code2, out_dir2 = _invoke("digital", config_path)
    assert exit_code2 == 0

    assert out_dir1 == out_dir2, "Second run should reuse the same directory (overwrite)"


class TestDetectScheduledType:
    """Tests for Friday cadence with D,D,P weekly pattern."""

    def test_friday_week_0_returns_digital(self):
        config = OdaConfig()
        assert _detect_scheduled_type(config, today=date(2026, 1, 2)) == "digital"

    def test_friday_week_1_returns_digital(self):
        config = OdaConfig()
        assert _detect_scheduled_type(config, today=date(2026, 1, 9)) == "digital"

    def test_friday_week_2_returns_physical(self):
        config = OdaConfig()
        assert _detect_scheduled_type(config, today=date(2026, 1, 16)) == "physical"

    def test_non_scheduled_day_returns_none(self):
        config = OdaConfig()
        assert _detect_scheduled_type(config, today=date(2026, 1, 13)) is None


def test_help_includes_local_and_focus_options() -> None:
    runner = CliRunner()
    result = runner.invoke(cli, ["run", "--help"])
    assert result.exit_code == 0
    assert "--local" in result.output
    assert "--focus-area" in result.output
    assert "--list-focus-areas" in result.output
    assert "--date" in result.output
    assert "--resume" in result.output
    assert "--clean-state" in result.output


def test_list_focus_areas_prints_options(tmp_path: Path) -> None:
    config_path = _write_test_config(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--list-focus-areas", "--config", str(config_path)],
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    assert "Available focus areas:" in result.output
    assert "agriculture" in result.output


def test_invalid_focus_area_fails_with_help_message(tmp_path: Path) -> None:
    config_path = _write_test_config(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", "digital", "--focus-area", "not-a-real-area", "--config", str(config_path)],
    )
    assert result.exit_code != 0
    assert "Unknown --focus-area value(s)" in result.output
    assert "--list-focus-areas" in result.output


def test_local_run_skips_ledger_persistence(tmp_path: Path) -> None:
    config_path = _write_test_config(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", "digital", "--local", "--config", str(config_path)],
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    out_line = next(line for line in result.output.splitlines() if "Run complete. Outputs:" in line)
    out_dir = Path(out_line.split("Outputs: ")[1].strip())
    assert out_dir.exists()
    assert (out_dir / "meta.json").exists()
    assert not (tmp_path / "ledger" / "ledger.jsonl").exists()
    state_root = tmp_path / ".oda_state"
    # Local mode clears checkpoints after successful completion.
    assert not state_root.exists() or not any(state_root.iterdir())


def test_non_local_run_clears_checkpoint_state_on_success(tmp_path: Path) -> None:
    config_path = _write_test_config(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", "digital", "--config", str(config_path)],
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    state_root = tmp_path / ".oda_state"
    assert not state_root.exists() or not any(state_root.iterdir())


def test_local_run_reuses_single_output_directory(tmp_path: Path) -> None:
    config_path = _write_test_config(tmp_path)
    runner = CliRunner()

    result1 = runner.invoke(
        cli,
        ["run", "--type", "digital", "--local", "--config", str(config_path)],
        catch_exceptions=False,
    )
    assert result1.exit_code == 0
    out_line1 = next(line for line in result1.output.splitlines() if "Run complete. Outputs:" in line)
    out_dir1 = Path(out_line1.split("Outputs: ")[1].strip())
    assert out_dir1.exists()

    result2 = runner.invoke(
        cli,
        ["run", "--type", "digital", "--local", "--config", str(config_path)],
        catch_exceptions=False,
    )
    assert result2.exit_code == 0
    out_line2 = next(line for line in result2.output.splitlines() if "Run complete. Outputs:" in line)
    out_dir2 = Path(out_line2.split("Outputs: ")[1].strip())
    assert out_dir2.exists()

    assert out_dir1 == out_dir2

    all_digital_dirs = sorted((tmp_path / "outputs").glob("*_digital_*"))
    assert len(all_digital_dirs) == 1
    assert all_digital_dirs[0] == out_dir1


def test_resume_without_checkpoint_starts_fresh(tmp_path: Path) -> None:
    config_path = _write_test_config(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", "digital", "--local", "--resume", "--config", str(config_path)],
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    assert "No checkpoint found at:" in result.output


def test_clean_state_option(tmp_path: Path) -> None:
    config_path = _write_test_config(tmp_path)
    state_dir = tmp_path / ".oda_state" / "dummy"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "x.txt").write_text("x", encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["run", "--type", "digital", "--local", "--clean-state", "--config", str(config_path)],
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    assert "State cleaned:" in result.output


def test_failed_run_cleans_partial_output_dir(tmp_path: Path) -> None:
    config_path = _write_test_config(tmp_path)
    runner = CliRunner()

    def _boom(ctx):
        ctx.output_dir.mkdir(parents=True, exist_ok=True)
        (ctx.output_dir / "partial.txt").write_text("x", encoding="utf-8")
        raise RuntimeError("boom")

    with patch("oda.cli.run_pipeline", side_effect=_boom):
        result = runner.invoke(
            cli,
            ["run", "--type", "digital", "--config", str(config_path)],
        )

    assert result.exit_code != 0
    outputs_dir = tmp_path / "outputs"
    # Failed run must not leave behind partial output directories.
    assert not outputs_dir.exists() or not any(outputs_dir.iterdir())
