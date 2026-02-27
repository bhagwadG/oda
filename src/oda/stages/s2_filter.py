from __future__ import annotations

from oda.schemas.signal import SignalCard


def filter_signals(cards: list[SignalCard], ctx: "RunContext") -> list[SignalCard]:  # noqa: F821
    """Stage 2: Filter signals against hard constraints. Skeleton returns input as-is."""
    avoid = set(getattr(ctx.config, "avoid_categories", []))
    filtered = []
    for card in cards:
        if any(tag in avoid for tag in card.tags):
            continue
        filtered.append(card)
    return filtered
