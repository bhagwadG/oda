from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import click

from oda.checkpointing import CheckpointStore
from oda.config import OdaConfig, load_config
from oda.ledger import LedgerEntry, append_ledger
from oda.output import write_run_outputs
from oda.pipeline import RunContext, run_pipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("oda")

WEEKDAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _today_in_config_tz(config: OdaConfig) -> date:
    tz = ZoneInfo(config.app.timezone)
    return datetime.now(tz).date()


def _parse_run_date(run_date: str) -> date:
    try:
        return date.fromisoformat(run_date)
    except ValueError as exc:
        raise click.UsageError("--date must be in YYYY-MM-DD format.") from exc


def _detect_scheduled_type(config: OdaConfig, today: date | None = None) -> Literal["digital", "physical"] | None:
    """Return run type for local-today based on configured weekday and D,D,P pattern."""
    if today is None:
        today = _today_in_config_tz(config)

    scheduled_day = config.cadence.scheduled_day.strip().lower()
    if scheduled_day not in WEEKDAY_NAMES:
        log.error("Invalid cadence.scheduled_day=%r; must be weekday name.", scheduled_day)
        return None

    today_name = WEEKDAY_NAMES[today.weekday()]
    if today_name != scheduled_day:
        return None

    pattern = [p.strip().lower() for p in config.cadence.pattern if p.strip()]
    if not pattern:
        pattern = ["digital", "digital", "physical"]
    if any(p not in ("digital", "physical") for p in pattern):
        log.error("Invalid cadence.pattern=%r; only digital|physical allowed.", pattern)
        return None

    try:
        anchor = date.fromisoformat(config.cadence.pattern_anchor_date)
    except ValueError:
        log.error(
            "Invalid cadence.pattern_anchor_date=%r; expected YYYY-MM-DD.",
            config.cadence.pattern_anchor_date,
        )
        return None
    weeks_since_anchor = (today - anchor).days // 7
    return pattern[weeks_since_anchor % len(pattern)]  # type: ignore[return-value]


def _make_output_dir(config: OdaConfig, run_type: str, run_date: str, slug: str) -> Path:
    base = Path(config.app.outputs_dir)
    folder = f"{run_date}_{run_type}_{slug}"
    return base / folder


def _run_manifest(
    *,
    run_type: str,
    run_date: str,
    local: bool,
    focus_areas: list[str],
    config: OdaConfig,
) -> dict:
    focus = focus_areas or list(config.focus_areas)
    return {
        "run_type": run_type,
        "run_date": run_date,
        "timezone": config.app.timezone,
        "local_mode": local,
        "focus_areas": focus,
        "llm_provider": config.llm.provider,
        "llm_models": config.llm.models,
        "max_signal_cards_total": config.run.max_signal_cards_total,
        "s1_batch_size": config.run.s1_batch_size,
    }


def _manifest_fingerprint(manifest: dict) -> str:
    blob = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(blob).hexdigest()[:10]


def _cleanup_failed_output_dir(output_dir: Path) -> None:
    """Delete partial output directory from a failed run."""
    if output_dir.exists() and output_dir.is_dir():
        shutil.rmtree(output_dir, ignore_errors=True)
        log.info("Cleaned failed run output directory: %s", output_dir)


@click.group()
def cli() -> None:
    """ODA — Opportunity Discovery Agent CLI."""


@cli.command("run")
@click.option(
    "--type",
    "run_type",
    type=click.Choice(["digital", "physical"]),
    default=None,
    help="Run type: digital or physical.",
)
@click.option(
    "--scheduled",
    is_flag=True,
    default=False,
    help="Auto-detect run type from cadence schedule.",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    help="Path to config YAML (default: config/oda_config.yaml).",
)
@click.option(
    "--date",
    "run_date_override",
    default=None,
    help="Optional run date override (YYYY-MM-DD). Defaults to today in app timezone.",
)
@click.option(
    "--focus-area",
    "focus_areas_override",
    multiple=True,
    help="Override focus area for this run. Repeat the flag to set multiple areas.",
)
@click.option(
    "--list-focus-areas",
    is_flag=True,
    default=False,
    help="Print available configured focus areas and exit.",
)
@click.option(
    "--local",
    is_flag=True,
    default=False,
    help="Local stateless mode: no ledger persistence, no dedupe history, no AWS delivery.",
)
@click.option(
    "--resume",
    is_flag=True,
    default=False,
    help="Resume from saved stage checkpoints for this run context.",
)
@click.option(
    "--clean-state",
    is_flag=True,
    default=False,
    help="Delete saved checkpoints for this run context and exit.",
)
def run_command(
    run_type: str | None,
    scheduled: bool,
    config_path: str | None,
    run_date_override: str | None,
    focus_areas_override: tuple[str, ...],
    list_focus_areas: bool,
    local: bool,
    resume: bool,
    clean_state: bool,
) -> None:
    """Run the ODA pipeline."""
    config = load_config(config_path)

    if list_focus_areas:
        click.echo("Available focus areas:")
        for area in config.focus_areas:
            click.echo(f"- {area}")
        return

    if run_type and scheduled:
        raise click.UsageError("--type and --scheduled are mutually exclusive.")
    if local and scheduled:
        raise click.UsageError("--local and --scheduled are mutually exclusive.")
    if clean_state and resume:
        raise click.UsageError("--clean-state and --resume are mutually exclusive.")
    if not run_type and not scheduled:
        raise click.UsageError("Provide either --type [digital|physical] or --scheduled.")
    if run_date_override:
        _parse_run_date(run_date_override)

    selected_focus_areas = [a.strip() for a in focus_areas_override if a.strip()]
    if selected_focus_areas:
        allowed = set(config.focus_areas)
        invalid = [a for a in selected_focus_areas if a not in allowed]
        if invalid:
            raise click.UsageError(
                "Unknown --focus-area value(s): "
                + ", ".join(invalid)
                + ". Run with --list-focus-areas to see valid options."
            )

    config_for_run = config.model_copy(deep=True)
    local_state_dir: tempfile.TemporaryDirectory[str] | None = None
    if local:
        config_for_run.email.enabled = False
        config_for_run.aws.ses.enabled = False
        local_state_dir = tempfile.TemporaryDirectory(prefix="oda_local_state_")
        local_root = Path(local_state_dir.name)
        config_for_run.app.ledger_path = str(local_root / "ledger.jsonl")
        config_for_run.app.source_store.path = str(local_root / "sources.sqlite")

    if scheduled:
        run_date = _parse_run_date(run_date_override) if run_date_override else _today_in_config_tz(config_for_run)
        detected = _detect_scheduled_type(config_for_run, today=run_date)
        if detected is None:
            click.echo("Today is not a scheduled run day. Exiting.")
            sys.exit(0)
        run_type = detected
        log.info(f"Scheduled run detected: type={run_type}")
    else:
        run_date = _parse_run_date(run_date_override) if run_date_override else _today_in_config_tz(config_for_run)

    run_date_str = run_date.isoformat()
    manifest = _run_manifest(
        run_type=run_type,  # type: ignore[arg-type]
        run_date=run_date_str,
        local=local,
        focus_areas=selected_focus_areas,
        config=config_for_run,
    )
    fingerprint = _manifest_fingerprint(manifest)
    run_key = f"{run_date_str}_{run_type}_{fingerprint}"
    state_root = Path(config_for_run.app.state_dir)
    checkpoint_store = CheckpointStore(state_root / run_key)

    if clean_state:
        checkpoint_store.clear()
        click.echo(f"State cleaned: {checkpoint_store.run_dir}")
        return

    if resume and checkpoint_store.exists():
        saved_manifest = checkpoint_store.load_manifest()
        if saved_manifest and saved_manifest != manifest:
            raise click.UsageError(
                "Checkpoint state exists but run inputs changed. "
                "Use --clean-state to delete old checkpoints for this context."
            )
        latest = checkpoint_store.latest_completed_stage() or "none"
        click.echo(f"Resuming from checkpoint path: {checkpoint_store.run_dir}")
        click.echo(f"Last completed checkpoint: {latest}")
    elif resume:
        click.echo(f"No checkpoint found at: {checkpoint_store.run_dir}. Starting fresh.")

    # Bootstrap context with a placeholder slug; pipeline.py overwrites
    # ctx.slug and ctx.output_dir after Stage 4 selects the shipped candidate.
    placeholder_dir = _make_output_dir(config_for_run, run_type, run_date_str, "pending")

    ctx = RunContext(
        run_type=run_type,  # type: ignore[arg-type]
        run_date=run_date_str,
        config=config_for_run,
        output_dir=placeholder_dir,
        slug="pending",
        local_mode=local,
        focus_areas_override=selected_focus_areas or None,
        checkpoint_store=checkpoint_store,
        resume_from_checkpoint=resume,
    )
    checkpoint_store.save_manifest(manifest)

    log.info(f"Starting ODA run: type={run_type} date={run_date_str}")
    try:
        result = run_pipeline(ctx)
        # ctx.slug and ctx.output_dir are now final (set by pipeline after Stage 4)

        out_path = write_run_outputs(result)
        click.echo(f"Run complete. Outputs: {out_path}")

        # Append ledger entry — run_id uses the final directory name (may have -2 suffix);
        # candidate_slug is the base slug without any collision suffix.
        if result.meta and not local:
            meta = result.meta
            entry = LedgerEntry(
                run_id=ctx.run_id,
                run_date=meta.run_date,
                run_type=meta.run_type,
                candidate_id=meta.pipeline_results.candidate_shipped_id,
                candidate_title=meta.pipeline_results.candidate_shipped_title,
                candidate_slug=ctx.slug,
                ic_verdict=meta.quality_gates.ic_verdict,
                ic_score=meta.quality_gates.ic_score,
                dedupe_status=meta.quality_gates.dedupe_result,
                output_dir=str(out_path),
                warnings=meta.warnings,
            )
            ledger_path = Path(config_for_run.app.ledger_path)
            append_ledger(entry, ledger_path)
        if local:
            checkpoint_store.clear()
            click.echo(f"Local checkpoint state cleaned after success: {checkpoint_store.run_dir}")
    except Exception:
        _cleanup_failed_output_dir(ctx.output_dir)
        raise
    finally:
        if local_state_dir is not None:
            local_state_dir.cleanup()


@cli.group("mcp")
def mcp_group() -> None:
    """MCP connector management commands."""


@mcp_group.command("discover")
@click.option("--config", "config_path", default=None)
@click.option("--max-requests", default=10, show_default=True)
def discover_command(config_path: "str | None", max_requests: int) -> None:
    """Discover MCP connector candidates (suggest-only; does not modify allowlist)."""
    import json
    from pathlib import Path as _Path
    config = load_config(config_path)
    from oda.mcp.discovery import run_discovery
    candidates = run_discovery(config, max_requests=max_requests)
    out_path = _Path(config.mcp.discovery.candidates_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(candidates, indent=2), encoding="utf-8")
    click.echo(f"Discovery complete. {len(candidates)} candidates written to {out_path}")
