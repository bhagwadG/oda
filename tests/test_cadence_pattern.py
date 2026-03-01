from __future__ import annotations

from datetime import date

from oda.cli import _detect_scheduled_type
from oda.config import OdaConfig


def test_pattern_repeats_every_three_weeks() -> None:
    cfg = OdaConfig()
    assert _detect_scheduled_type(cfg, today=date(2026, 1, 2)) == "digital"
    assert _detect_scheduled_type(cfg, today=date(2026, 1, 9)) == "digital"
    assert _detect_scheduled_type(cfg, today=date(2026, 1, 16)) == "physical"
    assert _detect_scheduled_type(cfg, today=date(2026, 1, 23)) == "digital"


def test_non_friday_never_runs() -> None:
    cfg = OdaConfig()
    assert _detect_scheduled_type(cfg, today=date(2026, 1, 22)) is None
