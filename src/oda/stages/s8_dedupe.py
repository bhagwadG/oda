from __future__ import annotations

import difflib
import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from oda.schemas.candidate import Candidate
from oda.schemas.scoring import IcScoreResult

if TYPE_CHECKING:
    from oda.pipeline import RunContext

log = logging.getLogger(__name__)

NEAR_DUPLICATE_THRESHOLD = 0.88
DUPLICATE_THRESHOLD = 0.95


@dataclass
class DedupeResult:
    candidate_id: str
    status: Literal["novel", "duplicate", "near_duplicate"]
    matched_ledger_id: str = ""
    similarity_score: float = 0.0


def _normalize_title(text: str) -> str:
    """Lowercase + ASCII fold + collapse whitespace — for fuzzy comparison only."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _load_shipped_novel_entries(ledger_path: Path) -> list[dict]:
    """Return SHIP+novel entries from the ledger, skipping missing file or corrupt lines."""
    if not ledger_path.exists():
        return []
    entries = []
    with ledger_path.open(encoding="utf-8") as f:
        for lineno, raw in enumerate(f, 1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError:
                log.warning(f"[s8] Skipping corrupt ledger line {lineno}")
                continue
            if entry.get("ic_verdict") == "SHIP" and entry.get("dedupe_status") == "novel":
                entries.append(entry)
    return entries


def dedupe_and_commit(
    candidate: Candidate,
    score_result: IcScoreResult,
    ctx: RunContext,
) -> DedupeResult:
    """Stage 8: Compare candidate against prior SHIP+novel ledger entries."""
    from oda.slug import slugify

    ledger_path = Path(ctx.config.app.ledger_path)
    prior = _load_shipped_novel_entries(ledger_path)

    if not prior:
        log.info("[s8] No prior SHIP+novel entries in ledger — novel.")
        return DedupeResult(candidate_id=candidate.id, status="novel")

    # Step 1 — exact slug match
    current_slug = slugify(candidate.slug or candidate.title)
    for entry in prior:
        if entry.get("candidate_slug", "").lower() == current_slug:
            log.info(f"[s8] Exact slug match → duplicate (matched: {entry['run_id']})")
            return DedupeResult(
                candidate_id=candidate.id,
                status="duplicate",
                matched_ledger_id=entry["run_id"],
                similarity_score=1.0,
            )

    # Step 2 — fuzzy title similarity
    current_norm = _normalize_title(candidate.title)
    best_score = 0.0
    best_entry: dict = {}

    for entry in prior:
        prior_norm = _normalize_title(entry.get("candidate_title", ""))
        score = difflib.SequenceMatcher(None, current_norm, prior_norm).ratio()
        if score > best_score:
            best_score = score
            best_entry = entry

    if best_score >= DUPLICATE_THRESHOLD:
        log.info(f"[s8] Title similarity {best_score:.2f} → duplicate (matched: {best_entry['run_id']})")
        return DedupeResult(
            candidate_id=candidate.id,
            status="duplicate",
            matched_ledger_id=best_entry["run_id"],
            similarity_score=best_score,
        )
    if best_score >= NEAR_DUPLICATE_THRESHOLD:
        log.info(f"[s8] Title similarity {best_score:.2f} → near_duplicate (matched: {best_entry['run_id']})")
        return DedupeResult(
            candidate_id=candidate.id,
            status="near_duplicate",
            matched_ledger_id=best_entry["run_id"],
            similarity_score=best_score,
        )

    log.info(f"[s8] Best title similarity {best_score:.2f} — novel.")
    return DedupeResult(candidate_id=candidate.id, status="novel", similarity_score=0.0)
