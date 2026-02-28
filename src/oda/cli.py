from __future__ import annotations

import logging
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import click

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


def _detect_scheduled_type(config: OdaConfig) -> Literal["digital", "physical"] | None:
    """Return run type for today based on cadence config, or None if not a scheduled day.

    For Thursday: alternates digital (odd ISO weeks) / physical (even ISO weeks).
    All other scheduled days use the type from config directly.
    """
    tz = ZoneInfo(config.app.timezone)
    now = datetime.now(tz)
    today_name = WEEKDAY_NAMES[now.weekday()]
    scheduled = config.cadence.scheduled_days
    run_type = scheduled.get(today_name)
    if run_type not in ("digital", "physical"):
        return None

    # Thursday alternation: odd ISO week → digital, even → physical
    if today_name == "thursday":
        iso_week = now.isocalendar()[1]
        if iso_week % 2 == 1:
            return "digital"
        return "physical"

    return run_type  # type: ignore[return-value]


def _make_output_dir(config: OdaConfig, run_type: str, run_date: str, slug: str) -> Path:
    base = Path(config.app.outputs_dir)
    folder = f"{run_date}_{run_type}_{slug}"
    return base / folder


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
def run_command(run_type: str | None, scheduled: bool, config_path: str | None) -> None:
    """Run the ODA pipeline."""
    if run_type and scheduled:
        raise click.UsageError("--type and --scheduled are mutually exclusive.")
    if not run_type and not scheduled:
        raise click.UsageError("Provide either --type [digital|physical] or --scheduled.")

    config = load_config(config_path)

    if scheduled:
        detected = _detect_scheduled_type(config)
        if detected is None:
            click.echo("Today is not a scheduled run day. Exiting.")
            sys.exit(0)
        run_type = detected
        log.info(f"Scheduled run detected: type={run_type}")

    run_date = date.today().isoformat()

    # Bootstrap context with a placeholder slug; pipeline.py overwrites
    # ctx.slug and ctx.output_dir after Stage 4 selects the shipped candidate.
    placeholder_dir = _make_output_dir(config, run_type, run_date, "pending")

    ctx = RunContext(
        run_type=run_type,  # type: ignore[arg-type]
        run_date=run_date,
        config=config,
        output_dir=placeholder_dir,
        slug="pending",
    )

    log.info(f"Starting ODA run: type={run_type} date={run_date}")
    result = run_pipeline(ctx)
    # ctx.slug and ctx.output_dir are now final (set by pipeline after Stage 4)

    out_path = write_run_outputs(result)
    click.echo(f"Run complete. Outputs: {out_path}")

    # Append ledger entry — run_id uses the final directory name (may have -2 suffix);
    # candidate_slug is the base slug without any collision suffix.
    if result.meta:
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
        ledger_path = Path(config.app.ledger_path)
        append_ledger(entry, ledger_path)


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
