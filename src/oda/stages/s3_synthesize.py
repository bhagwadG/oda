from __future__ import annotations

from oda.schemas.candidate import Candidate
from oda.schemas.signal import SignalCard


def synthesize_candidates(cards: list[SignalCard], ctx: "RunContext") -> list[Candidate]:  # noqa: F821
    """Stage 3: Synthesize 2-3 candidates from filtered signals. Skeleton returns 2 stub candidates."""
    run_type = ctx.run_type
    return [
        Candidate(
            id="cand-001",
            title="AI-Powered GST Compliance Co-pilot for Indian SMEs",
            slug="gst-copilot-india",
            opportunity_type="digital",
            geography="india",
            why_now="LLM agents can now parse unstructured invoices and auto-file GST returns with >95% accuracy.",
            buyer="Indian SME owners (10–200 employees)",
            pain_point="Manual GST filing takes 40h/month and costs ₹5,000–₹15,000/month in CA fees.",
            wedge="Start with GST reconciliation; upsell to full accounts automation.",
            signal_card_ids=["sig-001", "sig-002"],
        ),
        Candidate(
            id="cand-002",
            title="Micro Cold-Chain-as-a-Service for Tier-2 Indian Cities",
            slug="cold-chain-tier2",
            opportunity_type="physical",
            geography="india",
            why_now="IoT sensor costs down 60% in 3 years; GST-subsidized cold storage investment underway.",
            buyer="FMCG distributors, dairy cooperatives in Tier-2/3 cities",
            pain_point="Post-harvest losses of 25–30% due to absent last-mile cold chain.",
            wedge="Partner with existing warehouse operators; provide IoT+logistics layer.",
            signal_card_ids=["sig-002", "sig-003"],
        ),
    ]
