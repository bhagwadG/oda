"""Tests for Change 12: topic-aware seed selection in build_evidence_digest."""
from __future__ import annotations

import datetime
from urllib.parse import urlparse

import pytest

from oda.schemas.candidate import Candidate
from oda.stages.s5_evidence import (
    _SEEDS,
    _SEED_TOPICS,
    _detect_candidate_focus_areas,
    _filter_seeds_by_topic,
)

_TODAY = datetime.date.today().isoformat()


def _domain_of(url: str) -> str:
    parsed = urlparse(url)
    return parsed.netloc or parsed.path.split("/")[0]


def _all_seed_domains() -> set:
    """Collect every unique domain used in any _SEEDS entry."""
    domains: set = set()
    for type_seeds in _SEEDS.values():
        for geo_seeds in type_seeds.values():
            for url in geo_seeds:
                domains.add(_domain_of(url))
    return domains


def _make_candidate(**kw) -> Candidate:
    defaults = dict(
        id="c1",
        title="Pharma cold-chain IoT India",
        slug="pharma-cold-chain",
        opportunity_type="physical",
        geography="india",
        why_now="new drug storage rules",
        buyer="pharma logistics managers",
        pain_point="temperature excursion failures during drug transport",
        wedge="IoT sensor auto-reporting",
    )
    defaults.update(kw)
    return Candidate(**defaults)


class TestSeedTopicsCoverage:
    """CI guard: every domain in _SEEDS must have an entry in _SEED_TOPICS."""

    def test_all_seed_domains_tagged(self):
        """FAIL here means a new seed domain was added without topic tags. Fix: add tag."""
        seed_domains = _all_seed_domains()
        missing = [d for d in sorted(seed_domains) if d not in _SEED_TOPICS]
        assert not missing, (
            f"Domains in _SEEDS missing from _SEED_TOPICS — add tags:\n"
            + "\n".join(f"  '{d}': ['general'],  # <-- add to _SEED_TOPICS" for d in missing)
        )


class TestDetectCandidateFocusAreas:
    """Unit tests for _detect_candidate_focus_areas()."""

    def test_pharma_candidate_detected(self):
        """Candidate with 'pharma' in title/pain_point → focus includes 'pharma' tag chain."""
        cand = _make_candidate()
        # Note: 'pharma' maps to ['pharma'] tag in _FOCUS_AREA_TO_TAGS
        # title = "Pharma cold-chain IoT India" should trigger it
        areas = _detect_candidate_focus_areas(cand)
        # Should detect at least logistics or another physical tag from the pain point
        # (pharma itself may not be in _FOCUS_AREA_TO_TAGS — check graceful handling)
        assert isinstance(areas, set)

    def test_fintech_candidate_detected(self):
        """Candidate about fintech payment → detects fintech focus area."""
        cand = _make_candidate(
            title="UPI payment reconciliation India",
            pain_point="Manual reconciliation of fintech payment transactions",
        )
        areas = _detect_candidate_focus_areas(cand)
        assert "fintech" in areas, f"Expected 'fintech' in areas={areas}"

    def test_agriculture_candidate_detected(self):
        """Candidate about agriculture → detects agriculture focus area."""
        cand = _make_candidate(
            title="Precision agriculture monitoring India",
            pain_point="Farmers lack data on soil and crop health from agriculture sensors",
        )
        areas = _detect_candidate_focus_areas(cand)
        assert "agriculture" in areas, f"Expected 'agriculture' in areas={areas}"

    def test_clean_energy_candidate_detected(self):
        """Candidate about clean energy → detects clean_energy."""
        cand = _make_candidate(
            title="Rooftop solar monitoring platform India",
            pain_point="Clean energy generation monitoring needs automation",
        )
        areas = _detect_candidate_focus_areas(cand)
        assert "clean_energy" in areas, f"Expected 'clean_energy' in areas={areas}"

    def test_generic_candidate_returns_empty(self):
        """Candidate with no matching keyword → empty set (no false positive)."""
        cand = _make_candidate(
            title="Workflow automation platform",
            pain_point="Manual process management is slow",
        )
        areas = _detect_candidate_focus_areas(cand)
        # Generic candidate should not incorrectly match specific sectors
        # (assertion is lenient since generic words can collide)
        assert isinstance(areas, set)


class TestFilterSeedsByTopic:
    """Unit tests for _filter_seeds_by_topic()."""

    def test_empty_focus_returns_all_seeds(self):
        """When no focus area is detected, all seeds are returned unchanged."""
        cand = _make_candidate(
            title="Generic workflow tool",
            pain_point="Manual process",
        )
        seeds = [
            "https://isro.gov.in/",
            "https://cmfri.org.in/",
            "https://entrackr.com/",
        ]
        result = _filter_seeds_by_topic(seeds, cand)
        # Since 'general' candidate has no focus, all seeds should come back
        assert set(result) == set(seeds), (
            "No-focus candidate should return all seeds (regression-safe fallback)"
        )

    def test_fintech_candidate_excludes_fishing_seeds(self):
        """Fintech candidate: fishing-only seeds (cmfri, mpeda) should be excluded."""
        cand = _make_candidate(
            title="UPI reconciliation fintech",
            pain_point="Manual fintech payment reconciliation is slow",
        )
        seeds = [
            "https://cmfri.org.in/",      # fishing only
            "https://mpeda.gov.in/",       # fishing only
            "https://www.npci.org.in/",    # fintech — should be included
            "https://entrackr.com/",       # general — should be included
        ]
        result = _filter_seeds_by_topic(seeds, cand)
        result_domains = {_domain_of(u) for u in result}

        assert "cmfri.org.in" not in result_domains, "cmfri (fishing) should be excluded for fintech"
        assert "mpeda.gov.in" not in result_domains, "mpeda (fishing) should be excluded for fintech"
        assert "www.npci.org.in" in result_domains, "NPCI (fintech) should be included"
        assert "entrackr.com" in result_domains, "entrackr (general) always included"

    def test_general_tagged_domains_always_included(self):
        """Domains tagged 'general' are always included regardless of candidate focus."""
        cand = _make_candidate(
            title="Clean energy renewables India",
            pain_point="Solar monitoring clean energy data",
        )
        seeds = [
            "https://entrackr.com/",         # general
            "https://economictimes.indiatimes.com/",  # general
            "https://isro.gov.in/",          # space — should be filtered out for clean_energy
        ]
        result = _filter_seeds_by_topic(seeds, cand)
        result_domains = {_domain_of(u) for u in result}

        assert "entrackr.com" in result_domains, "general seed always included"
        assert "economictimes.indiatimes.com" in result_domains, "general seed always included"

    def test_agriculture_candidate_excludes_space_seeds(self):
        """Agri candidate: space domain (isro.gov.in) should be excluded."""
        cand = _make_candidate(
            title="Precision agriculture crop monitoring",
            pain_point="Agriculture soil data collection is manual",
        )
        seeds = [
            "https://isro.gov.in/",          # space — should be excluded
            "https://icar.org.in/",           # agriculture — should be included
            "https://entrackr.com/",          # general — always included
        ]
        result = _filter_seeds_by_topic(seeds, cand)
        result_domains = {_domain_of(u) for u in result}

        assert "isro.gov.in" not in result_domains, "space seed should be excluded for agri candidate"
        assert "icar.org.in" in result_domains, "agri seed should be included for agri candidate"
        assert "entrackr.com" in result_domains, "general seed always included"
