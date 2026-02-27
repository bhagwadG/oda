from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

log = logging.getLogger(__name__)


class LedgerEntry(BaseModel):
    run_id: str
    run_date: str
    run_type: Literal["digital", "physical"]
    candidate_id: str
    candidate_title: str
    candidate_slug: str
    ic_verdict: Literal["SHIP", "HOLD", "KILL"]
    ic_score: int
    dedupe_status: Literal["novel", "duplicate", "near_duplicate"]
    output_dir: str
    warnings: list[str] = Field(default_factory=list)


def append_ledger(entry: LedgerEntry, path: Path) -> None:
    """Append a ledger entry as a JSON line. Creates the file and parent dirs if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = entry.model_dump_json()
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    log.info(f"Ledger entry appended: {entry.run_id} → {path}")
