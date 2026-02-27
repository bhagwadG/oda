from __future__ import annotations

from oda.schemas.signal import SignalCard


def collect_signals(ctx: "RunContext") -> list[SignalCard]:  # noqa: F821
    """Stage 1: Collect signals from sources. Returns stub signal cards."""
    return [
        SignalCard(
            id="sig-001",
            title="AI agents enabling autonomous B2B workflow automation",
            source_url="https://news.ycombinator.com/",
            source_tier=1,
            source_type="forum",
            geography="global",
            signal_class="capability_shift",
            summary="Multi-agent orchestration frameworks now stable enough for production B2B workflows.",
            tags=["ai_agents", "automation", "b2b"],
            published_date="2026-02-25",
        ),
        SignalCard(
            id="sig-002",
            title="India SME sector digitization gap — invoicing and compliance",
            source_url="https://entrackr.com/",
            source_tier=3,
            source_type="news",
            geography="india",
            signal_class="market_pain",
            summary="80%+ of Indian SMEs still use manual invoicing; GST compliance overhead ~40h/month.",
            tags=["india", "sme", "compliance", "fintech"],
            published_date="2026-02-20",
        ),
        SignalCard(
            id="sig-003",
            title="Physical cold-chain logistics gap in Tier-2/3 Indian cities",
            source_url="https://www.ibef.org/industry",
            source_tier=3,
            source_type="research",
            geography="india",
            signal_class="market_pain",
            summary="Cold-chain penetration in Tier-2/3 cities remains under 15%; post-harvest losses ~$14B/year.",
            tags=["india", "logistics", "cold_chain", "physical"],
            published_date="2026-02-15",
        ),
    ]
