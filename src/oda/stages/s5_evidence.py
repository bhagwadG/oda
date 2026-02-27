"""Stage 5: Evidence Digest — safe fetch + canonical source cache + SQS gating.

Design:
1. Start from a curated seed URL set (keyed by run_type + geography).
2. Fetch each seed page; extract outgoing links (pre-fetch ranking by anchor+URL).
3. Score extracted links via Jaccard similarity against candidate tokens.
4. Fetch top-ranked links in descending order until max_links or global cap.
5. Score each fetched page with a deterministic SQS scorer.
6. Enforce evidence-pack gates; set sqs_gate_passed.
7. Return populated EvidencePack.

Ref-traversal counters (refs_followed_total etc.) are zeroed — see Feature 04B.
"""
from __future__ import annotations

import datetime
import logging
import re
import unicodedata
import urllib.parse
from typing import Dict, FrozenSet, List, Tuple

from oda.config import OdaConfig
from oda.fetch import SafeFetcher, extract_links
from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidenceLink, EvidencePack
from oda.source_store import SourceStore, canonicalize_url

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Seed URLs (hardcoded for 04A; keyed by run_type -> geography -> list)
# ---------------------------------------------------------------------------

_SEEDS: Dict[str, Dict[str, List[str]]] = {
    "digital": {
        "india": [
            "https://entrackr.com/",
            "https://inc42.com/",
            "https://yourstory.com/",
            "https://www.meity.gov.in/",
            "https://news.ycombinator.com/",
            "https://openai.com/blog",
            "https://github.com/trending",
        ],
        "us": [
            "https://news.ycombinator.com/",
            "https://openai.com/blog",
            "https://github.com/trending",
            "https://www.indiehackers.com/",
            "https://www.producthunt.com/",
        ],
        "global": [
            "https://news.ycombinator.com/",
            "https://openai.com/blog",
            "https://github.com/trending",
            "https://entrackr.com/",
            "https://inc42.com/",
        ],
    },
    "physical": {
        "india": [
            "https://www.ibef.org/industry",
            "https://www.indiamart.com/",
            "https://entrackr.com/",
            "https://inc42.com/",
            "https://www.makeinindia.com/",
            "https://news.ycombinator.com/",
        ],
        "us": [
            "https://www.alibaba.com/",
            "https://news.ycombinator.com/",
            "https://www.indiehackers.com/",
        ],
        "global": [
            "https://www.ibef.org/industry",
            "https://www.indiamart.com/",
            "https://news.ycombinator.com/",
            "https://www.makeinindia.com/",
        ],
    },
}

# ---------------------------------------------------------------------------
# Domain metadata -> (tier, source_type)
# ---------------------------------------------------------------------------

_DOMAIN_META: Dict[str, Tuple[int, str]] = {
    # Tier 1
    "openai.com": (1, "research"),
    "anthropic.com": (1, "research"),
    "deepmind.google": (1, "research"),
    "deepmind.com": (1, "research"),
    "aws.amazon.com": (1, "blog"),
    "cloud.google.com": (1, "blog"),
    "engineering.atspotify.com": (1, "blog"),
    "netflixtechblog.com": (1, "blog"),
    "stripe.com": (1, "blog"),
    "github.com": (1, "repo"),
    "arxiv.org": (1, "research"),
    # Tier 2
    "www.producthunt.com": (2, "news"),
    "www.ycombinator.com": (2, "news"),
    "www.indiehackers.com": (2, "forum"),
    "wellfound.com": (2, "news"),
    # Tier 3 India
    "entrackr.com": (3, "news"),
    "inc42.com": (3, "news"),
    "yourstory.com": (3, "news"),
    "www.meity.gov.in": (3, "policy"),
    "meity.gov.in": (3, "policy"),
    "www.rbi.org.in": (3, "policy"),
    "rbi.org.in": (3, "policy"),
    "dpiit.gov.in": (3, "policy"),
    "www.dpiit.gov.in": (3, "policy"),
    "www.startupindia.gov.in": (3, "policy"),
    "data.gov.in": (3, "dataset"),
    "www.indiabudget.gov.in": (3, "policy"),
    "www.ibef.org": (3, "research"),
    "ibef.org": (3, "research"),
    "www.makeinindia.com": (3, "policy"),
    # Tier 4
    "news.ycombinator.com": (4, "forum"),
    "www.reddit.com": (4, "forum"),
    "stackoverflow.com": (4, "forum"),
    "dev.to": (4, "blog"),
    "lobste.rs": (4, "forum"),
    # Tier 5
    "www.indiamart.com": (5, "marketplace"),
    "www.alibaba.com": (5, "marketplace"),
    "www.tradeindia.com": (5, "marketplace"),
    "www.exportgenius.in": (5, "research"),
    "www.dgft.gov.in": (5, "policy"),
}

_DEFAULT_META: Tuple[int, str] = (4, "blog")

# ---------------------------------------------------------------------------
# Stopwords
# ---------------------------------------------------------------------------

_STOPWORDS: FrozenSet[str] = frozenset(
    [
        "the", "and", "for", "are", "but", "not", "you", "all",
        "can", "has", "had", "its", "one", "our", "out", "use",
        "was", "will", "with", "this", "that", "from", "they",
        "have", "been", "were", "which", "more", "how", "what",
        "who", "get", "new", "via", "into", "over", "also",
    ]
)

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _normalize(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return nfkd.encode("ascii", "ignore").decode("ascii").lower()


def _tokenize(text: str) -> FrozenSet[str]:
    normalized = _normalize(text)
    tokens = _NON_ALNUM.split(normalized)
    return frozenset(t for t in tokens if len(t) >= 3 and t not in _STOPWORDS)


def _candidate_tokens(candidate: Candidate) -> FrozenSet[str]:
    combined = " ".join(
        [candidate.title, candidate.pain_point, candidate.why_now,
         candidate.buyer, candidate.wedge]
    )
    return _tokenize(combined)


def _link_tokens(url: str, anchor: str) -> FrozenSet[str]:
    """Pre-fetch tokens: anchor text + URL path segments only (not target body)."""
    path = urllib.parse.urlparse(url).path
    path_text = path.replace("/", " ").replace("-", " ").replace("_", " ")
    return _tokenize(anchor + " " + path_text)


def jaccard(a: FrozenSet[str], b: FrozenSet[str]) -> float:
    if not a and not b:
        return 0.0
    union = len(a | b)
    return (len(a & b) / union) if union else 0.0


# ---------------------------------------------------------------------------
# TTL lookup
# ---------------------------------------------------------------------------

_DOMAIN_TTL_KEY: Dict[str, str] = {
    "news.ycombinator.com": "hn_front_or_trending",
    "github.com": "github_trending",
    "www.producthunt.com": "producthunt",
    "wellfound.com": "job_boards",
    "openai.com": "research_and_blogs",
    "anthropic.com": "research_and_blogs",
    "deepmind.google": "research_and_blogs",
    "deepmind.com": "research_and_blogs",
    "arxiv.org": "research_and_blogs",
    "www.meity.gov.in": "policy_and_budget",
    "meity.gov.in": "policy_and_budget",
    "www.rbi.org.in": "policy_and_budget",
    "dpiit.gov.in": "policy_and_budget",
    "www.indiabudget.gov.in": "policy_and_budget",
    "www.indiamart.com": "marketplaces_and_listings",
    "www.alibaba.com": "marketplaces_and_listings",
    "www.tradeindia.com": "marketplaces_and_listings",
}


def _ttl_for(url: str, config: OdaConfig) -> int:
    domain = urllib.parse.urlparse(url).hostname or ""
    key = _DOMAIN_TTL_KEY.get(domain, "default")
    return int(getattr(config.cache.ttls, key, config.cache.ttls.default))


def _domain_meta(url: str) -> Tuple[int, str]:
    domain = urllib.parse.urlparse(url).hostname or ""
    return _DOMAIN_META.get(domain, _DEFAULT_META)


# ---------------------------------------------------------------------------
# SQS scorer (deterministic, no LLM; corroboration=0 in 04A)
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"\d[\d,\.]*%?")
_PROMO = ("download our", "sign up for free", "free trial", "subscribe now", "click here")
_REPOST = ("originally posted", "cross-posted", "reposted from")
_PREDICTION = ("will be", "is expected to", "is projected to", "is forecast to")


def _score_authority(tier: int) -> int:
    return {1: 28, 2: 22, 3: 20, 4: 12, 5: 15}.get(tier, 10)


def _score_primariness(source_type: str) -> int:
    return {
        "research": 20, "policy": 19, "dataset": 19, "repo": 18,
        "blog": 14, "news": 13, "marketplace": 12, "forum": 9,
    }.get(source_type, 10)


def _score_recency(published_date: str) -> int:
    if not published_date:
        return 5
    try:
        pub = datetime.date.fromisoformat(published_date[:10])
    except ValueError:
        return 5
    days = (datetime.date.today() - pub).days
    if days <= 30:
        return 15
    if days <= 90:
        return 12
    if days <= 180:
        return 9
    if days <= 365:
        return 6
    return 3


def _score_specificity(text: str) -> int:
    if not text:
        return 0
    numbers = _NUMBER_RE.findall(text[:5_000])
    return min(len(numbers) * 3, 15)


def _penalties(text: str, title: str) -> int:
    combined = (text[:3_000] + " " + title).lower()
    total = 0
    if any(p in combined for p in _PROMO):
        total += 15
    if any(p in combined for p in _REPOST):
        total += 10
    if any(p in combined for p in _PREDICTION) and not _NUMBER_RE.search(combined):
        total += 10
    return total


def compute_sqs(url: str, title: str, text: str, published_date: str) -> int:
    """Return a deterministic SQS score [0, 100].  Corroboration is 0 in 04A."""
    tier, source_type = _domain_meta(url)
    raw = (
        _score_authority(tier)
        + _score_primariness(source_type)
        + _score_recency(published_date)
        + _score_specificity(text)
    )
    return max(0, min(100, raw - _penalties(text, title)))


# ---------------------------------------------------------------------------
# Gate checker
# ---------------------------------------------------------------------------

def check_sqs_gate(links: List[EvidenceLink], gate) -> bool:  # type: ignore[type-arg]
    """Return True when the evidence pack satisfies all SQS gate thresholds."""
    total = len(links)
    if total < gate.min_links or total > gate.max_links:
        return False
    sqs_vals = [lnk.sqs for lnk in links]
    if sum(1 for s in sqs_vals if s >= 70) < gate.min_links_sqs_70:
        return False
    if sum(1 for s in sqs_vals if s >= 85) < gate.min_links_sqs_85:
        return False
    if sum(1 for s in sqs_vals if s < 60) > gate.max_links_below_sqs_60:
        return False
    if len({lnk.tier for lnk in links}) < gate.min_distinct_tiers:
        return False
    if len({lnk.source_type for lnk in links}) < gate.min_distinct_source_types:
        return False
    return True


# ---------------------------------------------------------------------------
# Stage entry point
# ---------------------------------------------------------------------------

def build_evidence_digest(
    candidate: Candidate,
    ctx: "RunContext",  # noqa: F821
) -> EvidencePack:
    """Stage 5: Build an evidence-backed EvidencePack via safe HTTP fetching."""
    config: OdaConfig = ctx.config
    gate = config.quality_gates.evidence_pack

    store = SourceStore(config.app.source_store.path)
    fetcher = SafeFetcher(config=config.fetching, store=store)

    geo = candidate.geography
    run_type = ctx.run_type
    type_seeds = _SEEDS.get(run_type, {})
    seeds: List[str] = type_seeds.get(geo) or type_seeds.get("global") or []

    cand_tokens = _candidate_tokens(candidate)
    log.info("[s5] candidate token sample: %s", sorted(cand_tokens)[:8])

    # ------------------------------------------------------------------
    # Phase 1: fetch seed pages; collect candidate links (pre-fetch ranking)
    # ------------------------------------------------------------------
    discovered: List[Tuple[float, str, str]] = []  # (score, url, anchor)
    seen: set = set()

    for seed_url in seeds:
        ttl = _ttl_for(seed_url, config)
        result = fetcher.fetch(seed_url, ttl)
        if result is None or not result.raw_html:
            continue
        for link_url, anchor in extract_links(result.raw_html, seed_url):
            canonical = canonicalize_url(link_url)
            if canonical in seen:
                continue
            seen.add(canonical)
            score = jaccard(cand_tokens, _link_tokens(link_url, anchor))
            discovered.append((score, link_url, anchor))

    discovered.sort(key=lambda x: x[0], reverse=True)
    log.info("[s5] %d candidate links ranked for fetch", len(discovered))

    # ------------------------------------------------------------------
    # Phase 2: fetch ranked links until max_links or cap exhausted
    # ------------------------------------------------------------------
    evidence_links: List[EvidenceLink] = []
    cache_hits = 0
    cache_misses = 0

    for _score, link_url, _anchor in discovered:
        if len(evidence_links) >= gate.max_links:
            break
        if fetcher.fetch_count >= config.fetching.global_fetch_cap_per_run:
            log.warning("[s5] global cap reached; stopping at %d links", len(evidence_links))
            break

        ttl = _ttl_for(link_url, config)
        result = fetcher.fetch(link_url, ttl)
        if result is None:
            continue

        if result.from_cache:
            cache_hits += 1
        else:
            cache_misses += 1

        # Date heuristic: look for YYYY-MM-DD in URL path
        date_match = re.search(r"(\d{4}-\d{2}-\d{2})", link_url)
        published_date = date_match.group(1) if date_match else ""

        sqs = compute_sqs(link_url, result.title, result.text_content, published_date)
        tier, source_type = _domain_meta(link_url)

        gist_raw = result.text_content[:300].strip()
        gist = (gist_raw + "...") if len(result.text_content) > 300 else gist_raw
        if not gist:
            host = urllib.parse.urlparse(link_url).hostname or link_url
            gist = "Content from " + host

        pain_snippet = candidate.pain_point[:120]
        why = "Supports candidate pain point: " + pain_snippet

        evidence_links.append(
            EvidenceLink(
                url=result.canonical_url,
                title=result.title or link_url,
                tier=tier,  # type: ignore[arg-type]
                source_type=source_type,
                sqs=sqs,
                gist=gist,
                why_it_matters=why,
                published_date=published_date,
                from_cache=result.from_cache,
            )
        )

    log.info("[s5] %d evidence links built", len(evidence_links))

    # ------------------------------------------------------------------
    # Phase 3: gate + return
    # ------------------------------------------------------------------
    gate_passed = check_sqs_gate(evidence_links, gate)
    if not gate_passed:
        log.warning("[s5] SQS gate NOT passed (%d links)", len(evidence_links))

    return EvidencePack(
        candidate_id=candidate.id,
        links=evidence_links,
        sqs_gate_passed=gate_passed,
        refs_followed_total=0,
        refs_skipped_total=0,
        max_depth_reached=0,
        cache_hits=cache_hits,
        cache_misses=cache_misses,
        fetch_count_by_domain=dict(fetcher.fetch_count_by_domain),
    )
