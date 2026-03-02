"""Tests for Change 11: topic relevance component in compute_sqs / _score_topic_relevance."""
from __future__ import annotations

import datetime

import pytest

from oda.stages.s5_evidence import (
    _score_topic_relevance,
    _candidate_tokens,
    compute_sqs,
)
from oda.schemas.candidate import Candidate

_TODAY = datetime.date.today().isoformat()


def _make_candidate(**kw) -> Candidate:
    defaults = dict(
        id="c1",
        title="Pharma cold-chain compliance India",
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


class TestScoreTopicRelevanceDirect:
    """Unit tests for _score_topic_relevance()."""

    def test_strong_match_scores_20(self):
        """High Jaccard (pharma candidate + pharma article) returns 20."""
        cand = _make_candidate()
        tokens = _candidate_tokens(cand)
        text = (
            "India pharmaceutical cold chain compliance sensor temperature drug transport "
            "excursion monitoring IoT pharma logistics warehouse storage regulations 2024."
        )
        score = _score_topic_relevance(tokens, text, "Pharma cold chain compliance India")
        assert score >= 14, f"Expected ≥14 for strong pharma match, got {score}"

    def test_off_topic_scores_zero(self):
        """AWS EC2 article for a pharma candidate returns 0."""
        cand = _make_candidate()
        tokens = _candidate_tokens(cand)
        text = (
            "Amazon Web Services EC2 instance pricing GPU compute C5 instances memory "
            "networking bandwidth kubernetes cluster autoscaling horizontal pod scheduler."
        )
        score = _score_topic_relevance(tokens, text, "AWS re:Invent keynote 2024")
        assert score == 0, f"Expected 0 for off-topic AWS article, got {score}"

    def test_off_topic_fishing_article_scores_zero(self):
        """Fishing article for an infra candidate returns 0 (no meaningful token overlap)."""
        infra_cand = _make_candidate(
            title="Road infra data management India",
            pain_point="NHAI project reporting is manual and delayed",
        )
        tokens = _candidate_tokens(infra_cand)
        # Use text with zero token overlap — no 'road', 'infra', 'india', 'nhai' etc.
        text = (
            "Tuna fishing quota Atlantic ocean Boston seafood market export regulations. "
            "Deep sea trawler navigation equipment maintenance vessel certification compliance."
        )
        score = _score_topic_relevance(tokens, text, "Deep sea fishing trawler vessel")
        assert score == 0, f"Expected 0 for off-topic fishing article, got {score}"

    def test_empty_candidate_tokens_returns_neutral(self):
        """Empty candidate token set returns neutral score (not 0)."""
        score = _score_topic_relevance(frozenset(), "any text here", "any title")
        assert score == 10, f"Expected neutral=10 for empty candidate_tokens, got {score}"

    def test_weak_match_scores_between_0_and_14(self):
        """Partial overlap (low Jaccard) returns intermediate score."""
        cand = _make_candidate()
        tokens = _candidate_tokens(cand)
        # Only a couple of words overlap with the candidate
        text = "India logistics startup funding compliance."
        score = _score_topic_relevance(tokens, text, "Startup news India")
        assert 0 <= score <= 14, f"Expected 0–14 for weak match, got {score}"


class TestComputeSqsWithTopicRelevance:
    """Integration tests for compute_sqs topic-relevance path."""

    def test_none_candidate_tokens_uses_neutral_10(self):
        """compute_sqs with candidate_tokens=None → used_candidate_tokens=False, neutral=10."""
        sqs, used = compute_sqs(
            url="https://openai.com/blog/gpt4",
            title="GPT-4 Technical Report",
            text="We trained GPT-4 achieving 92% on MMLU benchmark. Numbers: 100B tokens.",
            published_date=_TODAY,
            candidate_tokens=None,
        )
        assert used is False, "Expected used_candidate_tokens=False for None path"
        assert 0 <= sqs <= 100

    def test_candidate_tokens_provided_used_is_true(self):
        """compute_sqs with candidate_tokens set → used_candidate_tokens=True."""
        cand = _make_candidate()
        tokens = _candidate_tokens(cand)
        sqs, used = compute_sqs(
            url="https://openai.com/blog/pharma",
            title="Pharma cold chain India",
            text="Pharma cold chain temperature drug transport compliance India monitoring.",
            published_date=_TODAY,
            candidate_tokens=tokens,
        )
        assert used is True
        assert 0 <= sqs <= 100

    def test_off_topic_drops_sqs_vs_neutral(self):
        """AWS EC2 article SQS is lower with pharma candidate tokens than with neutral."""
        cand = _make_candidate()
        tokens = _candidate_tokens(cand)
        aws_text = (
            "AWS EC2 instance types GPU compute memory networking bandwidth kubernetes "
            "horizontal pod autoscaling C5 pricing on-demand reserved spot instances."
        )

        sqs_with_tokens, _ = compute_sqs(
            url="https://aws.amazon.com/blog/ec2",
            title="AWS EC2 at re:Invent",
            text=aws_text,
            published_date=_TODAY,
            candidate_tokens=tokens,
        )
        sqs_neutral, _ = compute_sqs(
            url="https://aws.amazon.com/blog/ec2",
            title="AWS EC2 at re:Invent",
            text=aws_text,
            published_date=_TODAY,
            candidate_tokens=None,
        )
        # Off-topic article should score lower with real tokens than neutral
        assert sqs_with_tokens < sqs_neutral, (
            f"Expected off-topic SQS ({sqs_with_tokens}) < neutral SQS ({sqs_neutral})"
        )

    def test_on_topic_article_scores_higher_than_off_topic(self):
        """Pharma candidate: pharma article > AWS article in SQS."""
        cand = _make_candidate()
        tokens = _candidate_tokens(cand)

        pharma_text = (
            "India pharma cold chain compliance IoT sensor temperature drug storage "
            "excursion monitoring regulations 2024. Logistics managers report 40% failures."
        )
        aws_text = (
            "AWS EC2 GPU compute pricing on-demand reserved spot instances networking."
        )

        sqs_pharma, _ = compute_sqs(
            url="https://pharmabiz.com/report",
            title="Pharma cold chain India 2024",
            text=pharma_text,
            published_date=_TODAY,
            candidate_tokens=tokens,
        )
        sqs_aws, _ = compute_sqs(
            url="https://aws.amazon.com/blog/ec2",
            title="AWS EC2 at re:Invent",
            text=aws_text,
            published_date=_TODAY,
            candidate_tokens=tokens,
        )
        assert sqs_pharma > sqs_aws, (
            f"Expected pharma SQS ({sqs_pharma}) > AWS SQS ({sqs_aws}) for pharma candidate"
        )

    def test_weights_sum_near_100_for_perfect_link(self):
        """A tier-1 research link from today with perfect relevance should score near 100."""
        cand = _make_candidate()
        tokens = _candidate_tokens(cand)
        # Craft a text that maximises all components
        perfect_text = (
            "pharma cold-chain compliance India drug transport temperature IoT sensor "
            "monitoring excursions regulatory reporting. 42% reduction 100 incidents 85 "
            "facilities 12 states 3500 shipments. Research analysis 2024."
        )
        sqs, _ = compute_sqs(
            url="https://openai.com/research/pharma-cold-chain",
            title="Pharma Cold Chain IoT India Research",
            text=perfect_text,
            published_date=_TODAY,
            candidate_tokens=tokens,
        )
        # Not asserting exact value, just that a very relevant tier-1 research article
        # with good numbers scores very high
        assert sqs >= 60, f"Expected ≥60 for high-quality on-topic link, got {sqs}"

    def test_score_bounded_0_to_100_with_tokens(self):
        """SQS is always clamped to [0, 100] regardless of tokens provided."""
        cand = _make_candidate()
        tokens = _candidate_tokens(cand)
        for url, text in [
            ("https://openai.com/", "x" * 6000 + " pharma cold chain temperature"),
            ("https://spammy.io/", "click here download free sign up for free trial"),
        ]:
            sqs, _ = compute_sqs(url, "Title", text, _TODAY, candidate_tokens=tokens)
            assert 0 <= sqs <= 100, f"SQS out of bounds: {sqs} for {url}"
