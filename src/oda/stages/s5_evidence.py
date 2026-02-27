from __future__ import annotations

from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidenceLink, EvidencePack


def build_evidence_digest(candidate: Candidate, ctx: "RunContext") -> EvidencePack:  # noqa: F821
    """Stage 5: Build evidence pack. Skeleton returns 8 stub links without fetching."""
    stub_links = [
        EvidenceLink(
            url="https://entrackr.com/stub-1",
            title="India SME GST compliance burden — 2025 survey",
            tier=3,
            source_type="news",
            sqs=82,
            gist="40h/month average GST compliance time for SMEs with <50 employees.",
            why_it_matters="Quantifies the pain; buyer motivation is strong.",
            published_date="2026-01-15",
            from_cache=False,
        ),
        EvidenceLink(
            url="https://www.meity.gov.in/stub-2",
            title="MEITY Digital India SME digitization report",
            tier=3,
            source_type="policy",
            sqs=88,
            gist="GOI targets 100% GST e-invoicing for SMEs by end of FY2026.",
            why_it_matters="Policy mandate creates urgency; forced buyer.",
            published_date="2025-11-01",
            from_cache=False,
        ),
        EvidenceLink(
            url="https://openai.com/blog/stub-3",
            title="GPT-4o document parsing accuracy benchmarks",
            tier=1,
            source_type="research",
            sqs=90,
            gist="LLMs achieve >95% extraction accuracy on structured financial documents.",
            why_it_matters="Technical feasibility of AI-driven invoice parsing is proven.",
            published_date="2025-10-20",
            from_cache=False,
        ),
        EvidenceLink(
            url="https://github.com/trending/stub-4",
            title="Open-source GST filing SDKs gaining traction",
            tier=1,
            source_type="github",
            sqs=75,
            gist="Multiple open-source libraries for GST API integration appeared in 2025.",
            why_it_matters="Build cost drops; faster MVP timeline.",
            published_date="2026-02-01",
            from_cache=False,
        ),
        EvidenceLink(
            url="https://inc42.com/stub-5",
            title="Fintech SaaS for Indian SMEs — funding trends 2025",
            tier=3,
            source_type="news",
            sqs=78,
            gist="₹2,400 Cr invested in Indian SME fintech in 2025, up 3x YoY.",
            why_it_matters="Capital available; investor appetite validates market.",
            published_date="2026-01-20",
            from_cache=False,
        ),
        EvidenceLink(
            url="https://news.ycombinator.com/stub-6",
            title="HN: \"Who is building GST automation for Indian small businesses?\"",
            tier=4,
            source_type="forum",
            sqs=70,
            gist="High-engagement HN thread; founders expressing unmet need.",
            why_it_matters="Builder-side signal; demand exists without good solution.",
            published_date="2026-02-10",
            from_cache=False,
        ),
        EvidenceLink(
            url="https://www.rbi.org.in/stub-7",
            title="RBI report on MSME credit and compliance costs",
            tier=3,
            source_type="policy",
            sqs=86,
            gist="Compliance overhead is the #2 barrier to MSME credit access.",
            why_it_matters="Corroborates pain from a primary institutional source.",
            published_date="2025-09-15",
            from_cache=False,
        ),
        EvidenceLink(
            url="https://stripe.com/blog/stub-8",
            title="Payment infra + tax automation convergence",
            tier=1,
            source_type="blog",
            sqs=72,
            gist="Stripe Tax expanded to India; signals global infra players entering the space.",
            why_it_matters="Incumbents moving slowly; wedge for a focused India-first product.",
            published_date="2025-12-01",
            from_cache=False,
        ),
    ]

    return EvidencePack(
        candidate_id=candidate.id,
        links=stub_links,
        sqs_gate_passed=True,  # Skeleton always passes
        cache_hits=0,
        cache_misses=8,
        fetch_count_by_domain={},
    )
