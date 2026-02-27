"""Tests for pydantic schema validation."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidenceLink, EvidencePack
from oda.schemas.meta import (
    BudgetStats,
    CacheFetchStats,
    EvidenceDigestStats,
    KilledCandidate,
    MetaJson,
    PdfEmailStats,
    PipelineResults,
    QualityGateResults,
)
from oda.schemas.signal import SignalCard


def _make_meta(**overrides) -> MetaJson:
    defaults = dict(
        run_id="2026-02-26_digital_stub",
        run_date="2026-02-26",
        run_type="digital",
        timezone="America/New_York",
    )
    defaults.update(overrides)
    return MetaJson(**defaults)


def test_meta_json_valid() -> None:
    meta = _make_meta()
    assert meta.run_id == "2026-02-26_digital_stub"
    assert meta.run_type == "digital"


def test_meta_json_required_fields() -> None:
    with pytest.raises(ValidationError):
        MetaJson()  # Missing required fields


def test_meta_json_invalid_run_type() -> None:
    with pytest.raises(ValidationError):
        _make_meta(run_type="weekly")  # Not a valid Literal


def test_signal_card_valid() -> None:
    card = SignalCard(
        id="sig-001",
        title="Test signal",
        source_url="https://example.com",
        source_tier=1,
        source_type="blog",
        geography="india",
        signal_class="capability_shift",
        summary="A test summary.",
    )
    assert card.id == "sig-001"
    assert card.source_tier == 1


def test_signal_card_invalid_tier() -> None:
    with pytest.raises(ValidationError):
        SignalCard(
            id="sig-x",
            title="Bad tier",
            source_url="https://example.com",
            source_tier=6,  # Not in Literal[1,2,3,4,5]
            source_type="blog",
            geography="india",
            signal_class="capability_shift",
            summary="x",
        )


def test_evidence_pack_valid() -> None:
    link = EvidenceLink(
        url="https://example.com/1",
        title="Source 1",
        tier=1,
        source_type="research",
        sqs=85,
        gist="Key finding.",
        why_it_matters="Supports the thesis.",
    )
    pack = EvidencePack(candidate_id="cand-001", links=[link])
    assert len(pack.links) == 1
    assert pack.links[0].sqs == 85


def test_evidence_link_sqs_bounds() -> None:
    with pytest.raises(ValidationError):
        EvidenceLink(
            url="https://example.com",
            title="Bad SQS",
            tier=1,
            source_type="blog",
            sqs=150,  # Out of range
            gist="x",
            why_it_matters="y",
        )


def test_ic_rubric_scores_total() -> None:
    from oda.schemas.scoring import IcRubricScores
    rubric = IcRubricScores(
        why_now_strength=3,
        buyer_budget_clarity=3,
        speed_to_validation=3,
        speed_to_mvp=3,
        moat_path=3,
        unit_economics_potential=3,
        competition_intensity_or_wedge=3,
        execution_fit=3,
    )
    assert rubric.total == 24
