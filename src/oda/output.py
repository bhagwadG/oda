from __future__ import annotations

import json
import logging
from pathlib import Path

from oda.pipeline import PipelineResult

log = logging.getLogger(__name__)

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


def write_run_outputs(result: PipelineResult) -> Path:
    """Write all output artifacts for the run. Returns the output directory path."""
    ctx = result.ctx
    out_dir = ctx.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    narrative = result.narrative

    if narrative:
        _write(out_dir / "exec_brief.md", narrative.exec_brief)
        _write(out_dir / "evidence.md", narrative.evidence)
        _write(out_dir / "economics.md", narrative.economics)
        _write(out_dir / "competitors.md", narrative.competitors)
        _write(out_dir / "mvp_prd.md", narrative.mvp_prd)
        _write(out_dir / "validation_plan.md", narrative.validation_plan)
        _write(out_dir / "killed.md", narrative.killed)
    else:
        # Halted pipeline — write placeholder files
        for fname in REQUIRED_FILES:
            if fname == "meta.json":
                continue
            heading = fname.replace(".md", "").replace("_", " ").title()
            _write(out_dir / fname, f"# {heading}\n\n_Pipeline halted: no feasible candidates._\n")

    if result.meta:
        meta_path = out_dir / "meta.json"
        meta_path.write_text(
            result.meta.model_dump_json(indent=2),
            encoding="utf-8",
        )
        log.info(f"Wrote meta.json → {meta_path}")

    log.info(f"Run outputs written to: {out_dir}")
    return out_dir


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    log.debug(f"Wrote {path.name}")
