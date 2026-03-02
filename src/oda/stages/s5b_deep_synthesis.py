"""Stage 5b: Deep synthesis — holistic reasoning over evidence before narration."""
from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Optional, Set
from urllib.parse import urlparse

from oda.schemas.candidate import Candidate
from oda.schemas.deep_synthesis import DeepSynthesisResult
from oda.schemas.evidence import EvidencePack
from oda.source_store import canonicalize_url
from oda.stages._utils import get_client, load_prompt, serialize_evidence_links

if TYPE_CHECKING:
    from oda.pipeline import RunContext  # pragma: no cover

log = logging.getLogger(__name__)

_STAGE = "s5b_deep_synthesis"
_TIER_ATTR = "deep_synthesis"


def _enforce_best_tier(ctx: "RunContext") -> str:
    """Resolve model and enforce that it matches the 'best' tier.

    Returns the resolved model name on success.
    Raises ValueError if best tier is missing, deep_synthesis tier doesn't resolve,
    or the resolved model doesn't match best.
    """
    deep_tier = getattr(ctx.config.models, _TIER_ATTR)
    resolved = ctx.config.llm.models.get(deep_tier)
    best_model = ctx.config.llm.models.get("best")

    if best_model in (None, ""):
        raise ValueError("s5b_deep_synthesis: llm.models['best'] is missing or empty.")

    if resolved in (None, ""):
        raise ValueError(
            f"s5b_deep_synthesis: models.deep_synthesis tier {deep_tier!r} "
            "does not resolve in llm.models."
        )

    if resolved != best_model:
        raise ValueError(
            f"s5b_deep_synthesis: models.deep_synthesis must resolve to the 'best' "
            f"model ({best_model!r}), but resolves to {resolved!r}. "
            f"Set  models.deep_synthesis: best  in oda_config.yaml."
        )

    return resolved


def _build_evidence_quality_summary(pack: EvidencePack) -> dict:
    """Compute deterministic evidence quality context for the LLM."""
    sqs_bands = {"90_100": 0, "70_89": 0, "50_69": 0, "below_50": 0}
    domains: set = set()

    for lnk in pack.links:
        if lnk.sqs >= 90:
            sqs_bands["90_100"] += 1
        elif lnk.sqs >= 70:
            sqs_bands["70_89"] += 1
        elif lnk.sqs >= 50:
            sqs_bands["50_69"] += 1
        else:
            sqs_bands["below_50"] += 1

        try:
            host = urlparse(lnk.url).hostname or ""
            parts = host.split(".")
            if len(parts) >= 2:
                domains.add(".".join(parts[-2:]))
            else:
                domains.add(host)
        except Exception as e:
            log.debug("Domain extraction failed for URL %s: %s", lnk.url, e)

    return {
        "total_links": len(pack.links),
        "sqs_bands": sqs_bands,
        "distinct_domains": len(domains),
    }


def _sanitize_claims(
    result: DeepSynthesisResult, pack_urls: Set[str]
) -> DeepSynthesisResult:
    """Remove invalid URLs from claims; drop claims with zero valid URLs."""
    sanitized_claims = []
    for claim in result.validated_claims:
        seen: set = set()
        clean_urls: list = []
        for url in claim.supporting_source_urls:
            canon = canonicalize_url(url)
            if canon in pack_urls and canon not in seen:
                seen.add(canon)
                clean_urls.append(canon)
        if clean_urls:
            claim.supporting_source_urls = clean_urls
            sanitized_claims.append(claim)
    result.validated_claims = sanitized_claims
    return result


def deep_synthesize(
    candidate: Candidate,
    pack: EvidencePack,
    ctx: "RunContext",
) -> Optional[DeepSynthesisResult]:
    """Stage 5b: Deep synthesis over evidence pack.

    Returns None if disabled or preconditions not met.
    Raises on execution errors (pipeline handles recovery).
    """
    if not ctx.config.deep_synthesis.enabled:
        return None

    if not pack.sqs_gate_passed:
        return None

    model_name = _enforce_best_tier(ctx)
    client = get_client(ctx, _STAGE)
    system = load_prompt("s5b_deep_synthesis.md")

    evidence_quality = _build_evidence_quality_summary(pack)

    user = json.dumps({
        "candidate": candidate.model_dump(),
        "evidence_links": serialize_evidence_links(pack, include_body=True),
        "evidence_quality_summary": evidence_quality,
    }, indent=2)

    result = client.query(
        stage=_STAGE,
        model_name=model_name,
        system=system,
        user=user,
        response_model=DeepSynthesisResult,
    )
    ctx.llm_usage.append(result.usage)

    # Sanitize claim URLs against actual pack URLs
    pack_urls = {canonicalize_url(lnk.url) for lnk in pack.links}
    _sanitize_claims(result.value, pack_urls)

    return result.value
