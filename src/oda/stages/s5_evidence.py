"""Stage 5: Evidence Digest — safe fetch + canonical source cache + SQS gating.

04B additions:
- Persisted outlinks (R0): discovery + traversal work on cache hits without re-fetching.
- Depth-2 reference traversal: breadth-first, balanced per parent (R1, R6).
- Reference Value Score (RVS): deterministic filter for which refs to follow (R2).
- Corroboration bonus: numeric claims confirmed across distinct domains (R3).
- Composite rank_score = relevance + tier_prior replaces raw Jaccard for depth-1 (R4).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import re
import time
import unicodedata
import urllib.parse
from typing import Dict, FrozenSet, List, Optional, Tuple

from oda.config import OdaConfig
from oda.fetch import FetchResult, SafeFetcher, extract_links
from oda.mcp.types import McpItem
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
            # India startup / tech
            "https://entrackr.com/",
            "https://inc42.com/",
            "https://yourstory.com/",
            "https://www.meity.gov.in/",
            # Global tech
            "https://news.ycombinator.com/",
            "https://openai.com/blog",
            "https://github.com/trending",
            # Business news
            "https://economictimes.indiatimes.com/",
            "https://www.livemint.com/",
            "https://www.business-standard.com/",
            "https://www.moneycontrol.com/",
            "https://restofworld.org/",
            "https://techcrunch.com/",
            "https://finshots.in/",
            # Discussion & ideas
            "https://www.reddit.com/r/india/",
            "https://www.reddit.com/r/IndiaInvestments/",
            "https://lobste.rs/",
            "https://dev.to/",
            # Research
            "https://arxiv.org/",
            "https://nasscom.in/",
            "https://niti.gov.in/",
            # Fintech / financial services
            "https://www.npci.org.in/",
            "https://www.sebi.gov.in/",
            # AI / analytics
            "https://hai.stanford.edu/",
            # Procurement / funding
            "https://gem.gov.in/",
            "https://www.crunchbase.com/",
            "https://tracxn.com/",
        ],
        "global": [
            "https://news.ycombinator.com/",
            "https://openai.com/blog",
            "https://github.com/trending",
            "https://entrackr.com/",
            "https://inc42.com/",
            "https://www.reuters.com/",
            "https://restofworld.org/",
            "https://techcrunch.com/",
            "https://arxiv.org/",
            "https://www.reddit.com/r/Entrepreneur/",
            "https://www.reddit.com/r/startups/",
        ],
    },
    "physical": {
        "india": [
            # India manufacturing / physical
            "https://www.ibef.org/industry",
            "https://www.indiamart.com/",
            "https://entrackr.com/",
            "https://inc42.com/",
            "https://www.makeinindia.com/",
            "https://news.ycombinator.com/",
            # Business news
            "https://economictimes.indiatimes.com/",
            "https://www.livemint.com/",
            # Agriculture
            "https://icar.org.in/",
            "https://agmarknet.gov.in/",
            "https://nabard.org/",
            "https://agfundernews.com/",
            # Manufacturing / MSMEs
            "https://msme.gov.in/",
            "https://www.cii.in/",
            "https://www.ficci.in/",
            # Clean energy / renewable
            "https://mnre.gov.in/",
            "https://www.ireda.in/",
            "https://www.irena.org/",
            # Logistics
            "https://sagarmala.gov.in/",
            # Fishing
            "https://cmfri.org.in/",
            "https://mpeda.gov.in/",
            # Procurement
            "https://gem.gov.in/",
            "https://eprocure.gov.in/",
            # Infrastructure
            "https://nhai.gov.in/",
            "https://smartcities.gov.in/",
            "https://pib.gov.in/",
            # Space
            "https://isro.gov.in/",
        ],
        "global": [
            "https://www.ibef.org/industry",
            "https://www.indiamart.com/",
            "https://news.ycombinator.com/",
            "https://www.makeinindia.com/",
            "https://www.fao.org/",
            "https://www.iea.org/",
            "https://www.worldbank.org/",
            "https://www.unido.org/",
        ],
    },
}

# ---------------------------------------------------------------------------
# Domain metadata -> (tier, source_type)
# ---------------------------------------------------------------------------

_DOMAIN_META: Dict[str, Tuple[int, str]] = {
    # ---------------------------------------------------------------
    # Tier 1 — Frontier capability / authoritative global research
    # ---------------------------------------------------------------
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
    "scholar.google.com": (1, "research"),
    "hai.stanford.edu": (1, "research"),
    "www.reuters.com": (1, "news"),
    "www.fao.org": (1, "research"),
    "www.irena.org": (1, "research"),
    "www.iea.org": (1, "research"),
    "www.who.int": (1, "research"),
    "www.unido.org": (1, "research"),
    "www.bis.org": (1, "research"),
    "www.nasa.gov": (1, "research"),
    "www.esa.int": (1, "research"),
    "www.worldbank.org": (1, "research"),

    # ---------------------------------------------------------------
    # Tier 2 — Business news, consulting, startup signals
    # ---------------------------------------------------------------
    "www.producthunt.com": (2, "news"),
    "www.ycombinator.com": (2, "news"),
    "www.indiehackers.com": (2, "forum"),
    "wellfound.com": (2, "news"),
    # Business news & market intelligence
    "economictimes.indiatimes.com": (2, "news"),
    "www.livemint.com": (2, "news"),
    "www.business-standard.com": (2, "news"),
    "www.moneycontrol.com": (2, "news"),
    "restofworld.org": (2, "news"),
    "techcrunch.com": (2, "news"),
    # Research & consulting
    "www.mckinsey.com": (2, "research"),
    "www2.deloitte.com": (2, "research"),
    "www.pwc.in": (2, "research"),
    "www.bcg.com": (2, "research"),
    "www.technologyreview.com": (2, "research"),
    # Procurement & funding
    "gem.gov.in": (2, "marketplace"),
    "www.crunchbase.com": (2, "news"),
    "tracxn.com": (2, "news"),
    "patents.google.com": (2, "research"),
    # Sector-specific
    "agfundernews.com": (2, "news"),
    "www.finextra.com": (2, "news"),
    "www.eetimes.com": (2, "news"),
    "www.semiconductors.org": (2, "research"),
    "spacenews.com": (2, "news"),
    "www.adb.org": (2, "policy"),
    "www.eea.europa.eu": (2, "research"),
    "unfccc.int": (2, "policy"),
    "about.bnef.com": (2, "research"),

    # ---------------------------------------------------------------
    # Tier 3 — India gov, sector bodies, research institutions
    # ---------------------------------------------------------------
    "entrackr.com": (3, "news"),
    "inc42.com": (3, "news"),
    "yourstory.com": (3, "news"),
    "finshots.in": (3, "news"),
    "www.ndtvprofit.com": (3, "news"),
    "en.wikipedia.org": (3, "reference"),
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
    # Procurement & funding (India)
    "eprocure.gov.in": (3, "policy"),
    "ipindia.gov.in": (3, "policy"),
    # Agriculture
    "icar.org.in": (3, "research"),
    "agmarknet.gov.in": (3, "dataset"),
    "icrisat.org": (3, "research"),
    "apeda.gov.in": (3, "policy"),
    "nabard.org": (3, "research"),
    "agritech.tnau.ac.in": (3, "research"),
    "www.wur.nl": (3, "research"),
    # Clean energy / renewable / clean air
    "mnre.gov.in": (3, "policy"),
    "cea.nic.in": (3, "dataset"),
    "www.ireda.in": (3, "policy"),
    "cpcb.nic.in": (3, "policy"),
    "safar.iitm.ac.in": (3, "research"),
    "moef.gov.in": (3, "policy"),
    # Fintech / financial services
    "www.npci.org.in": (3, "policy"),
    "www.sebi.gov.in": (3, "policy"),
    "www.sidbi.in": (3, "policy"),
    # Pharma
    "cdsco.gov.in": (3, "policy"),
    "pharmexcil.com": (3, "research"),
    # Manufacturing / MSMEs
    "msme.gov.in": (3, "policy"),
    "www.cii.in": (3, "research"),
    "www.ficci.in": (3, "research"),
    # Analytics / AI
    "nasscom.in": (3, "research"),
    "niti.gov.in": (3, "policy"),
    # Logistics
    "sagarmala.gov.in": (3, "policy"),
    # Fishing
    "cmfri.org.in": (3, "research"),
    "mpeda.gov.in": (3, "policy"),
    "dof.gov.in": (3, "policy"),
    # Semiconductors
    "iesa.org": (3, "research"),
    "www.tsmc.com": (3, "blog"),
    # Infrastructure
    "nhai.gov.in": (3, "policy"),
    "smartcities.gov.in": (3, "policy"),
    "pib.gov.in": (3, "policy"),
    # Space
    "isro.gov.in": (3, "research"),
    "in-space.gov.in": (3, "policy"),

    # ---------------------------------------------------------------
    # Tier 4 — Discussion forums, blogs, regional
    # ---------------------------------------------------------------
    "news.ycombinator.com": (4, "forum"),
    "www.reddit.com": (4, "forum"),
    "stackoverflow.com": (4, "forum"),
    "dev.to": (4, "blog"),
    "lobste.rs": (4, "forum"),
    # Regional
    "himachal.nic.in": (4, "policy"),
    "itbt.karnataka.gov.in": (4, "policy"),

    # ---------------------------------------------------------------
    # Tier 5 — Marketplaces, trade data
    # ---------------------------------------------------------------
    "www.indiamart.com": (5, "marketplace"),
    "www.alibaba.com": (5, "marketplace"),
    "www.tradeindia.com": (5, "marketplace"),
    "www.exportgenius.in": (5, "research"),
    "www.dgft.gov.in": (5, "policy"),
    "www.bis.gov.in": (5, "policy"),
    "www.nseindia.com": (5, "marketplace"),
}

_DEFAULT_META: Tuple[int, str] = (4, "blog")

# Known low-yield / access-constrained domains mapped to safer alternatives.
# Used to preserve signal coverage when seeds are blocked by robots/403/paywall.
_SEED_FALLBACKS: Dict[str, List[str]] = {
    "www.meity.gov.in": ["https://pib.gov.in/", "https://www.startupindia.gov.in/"],
    "meity.gov.in": ["https://pib.gov.in/", "https://www.startupindia.gov.in/"],
    "openai.com": ["https://www.anthropic.com/research", "https://hai.stanford.edu/"],
    "www.livemint.com": ["https://economictimes.indiatimes.com/", "https://www.reuters.com/"],
    "www.business-standard.com": ["https://economictimes.indiatimes.com/", "https://www.reuters.com/"],
    "www.moneycontrol.com": ["https://economictimes.indiatimes.com/", "https://www.reuters.com/"],
    "techcrunch.com": ["https://www.producthunt.com/", "https://news.ycombinator.com/"],
    "www.crunchbase.com": ["https://www.producthunt.com/", "https://www.ycombinator.com/companies"],
    "tracxn.com": ["https://www.producthunt.com/", "https://www.ycombinator.com/companies"],
}

# R4: tier priors used in rank_score = relevance + tier_prior
_TIER_PRIOR: Dict[int, float] = {1: 0.20, 2: 0.12, 3: 0.10, 4: 0.06, 5: 0.04}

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
    # Short TTL — trending / ephemeral
    "news.ycombinator.com": "hn_front_or_trending",
    "github.com": "github_trending",
    "www.producthunt.com": "producthunt",
    "wellfound.com": "job_boards",
    # Research & blogs (30d)
    "openai.com": "research_and_blogs",
    "anthropic.com": "research_and_blogs",
    "deepmind.google": "research_and_blogs",
    "deepmind.com": "research_and_blogs",
    "arxiv.org": "research_and_blogs",
    "scholar.google.com": "research_and_blogs",
    "hai.stanford.edu": "research_and_blogs",
    "www.mckinsey.com": "research_and_blogs",
    "www2.deloitte.com": "research_and_blogs",
    "www.pwc.in": "research_and_blogs",
    "www.bcg.com": "research_and_blogs",
    "www.technologyreview.com": "research_and_blogs",
    "www.fao.org": "research_and_blogs",
    "www.irena.org": "research_and_blogs",
    "www.iea.org": "research_and_blogs",
    "www.who.int": "research_and_blogs",
    "www.unido.org": "research_and_blogs",
    "www.bis.org": "research_and_blogs",
    "www.worldbank.org": "research_and_blogs",
    "nasscom.in": "research_and_blogs",
    "www.cii.in": "research_and_blogs",
    "www.ficci.in": "research_and_blogs",
    "icar.org.in": "research_and_blogs",
    "icrisat.org": "research_and_blogs",
    "nabard.org": "research_and_blogs",
    "agritech.tnau.ac.in": "research_and_blogs",
    "www.wur.nl": "research_and_blogs",
    "about.bnef.com": "research_and_blogs",
    "www.eea.europa.eu": "research_and_blogs",
    "cmfri.org.in": "research_and_blogs",
    "pharmexcil.com": "research_and_blogs",
    "iesa.org": "research_and_blogs",
    "www.semiconductors.org": "research_and_blogs",
    "www.nasa.gov": "research_and_blogs",
    "www.esa.int": "research_and_blogs",
    "www.adb.org": "research_and_blogs",
    "isro.gov.in": "research_and_blogs",
    "safar.iitm.ac.in": "research_and_blogs",
    # Policy & budget (30-90d)
    "www.meity.gov.in": "policy_and_budget",
    "meity.gov.in": "policy_and_budget",
    "www.rbi.org.in": "policy_and_budget",
    "dpiit.gov.in": "policy_and_budget",
    "www.indiabudget.gov.in": "policy_and_budget",
    "niti.gov.in": "policy_and_budget",
    "mnre.gov.in": "policy_and_budget",
    "cea.nic.in": "policy_and_budget",
    "www.ireda.in": "policy_and_budget",
    "cpcb.nic.in": "policy_and_budget",
    "moef.gov.in": "policy_and_budget",
    "www.npci.org.in": "policy_and_budget",
    "www.sebi.gov.in": "policy_and_budget",
    "www.sidbi.in": "policy_and_budget",
    "cdsco.gov.in": "policy_and_budget",
    "msme.gov.in": "policy_and_budget",
    "sagarmala.gov.in": "policy_and_budget",
    "mpeda.gov.in": "policy_and_budget",
    "dof.gov.in": "policy_and_budget",
    "nhai.gov.in": "policy_and_budget",
    "smartcities.gov.in": "policy_and_budget",
    "pib.gov.in": "policy_and_budget",
    "in-space.gov.in": "policy_and_budget",
    "apeda.gov.in": "policy_and_budget",
    "eprocure.gov.in": "policy_and_budget",
    "ipindia.gov.in": "policy_and_budget",
    "unfccc.int": "policy_and_budget",
    "himachal.nic.in": "policy_and_budget",
    "itbt.karnataka.gov.in": "policy_and_budget",
    # Marketplaces & listings (7d)
    "www.indiamart.com": "marketplaces_and_listings",
    "www.alibaba.com": "marketplaces_and_listings",
    "www.tradeindia.com": "marketplaces_and_listings",
    "gem.gov.in": "marketplaces_and_listings",
    "agmarknet.gov.in": "marketplaces_and_listings",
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
    combined = (text[200:3_000] + " " + title).lower()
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
# Reference Value Score (R2)
# ---------------------------------------------------------------------------

_RVS_PRIMARY = frozenset(["policy", "dataset", "research", "repo"])
_RVS_SECONDARY = frozenset(["blog", "news"])
_RVS_REPORT_PATHS = (
    "pdf", "report", "whitepaper", "dataset", "paper",
    "arxiv", "gov", "tender", "budget", "notification",
)
_RVS_OPINION = ("opinion", "thoughts", "my take", "thread", "discussion", "repost")
_RVS_SOCIAL_DOMAINS = frozenset([
    "twitter.com", "x.com", "t.co", "facebook.com",
    "linkedin.com", "instagram.com", "tiktok.com",
])
_RVS_SHARE_PATHS = ("share", "intent", "tweet")


def compute_rvs(url: str, anchor: str) -> int:
    """Return a Reference Value Score in [0, 100] from URL + anchor text only.

    Used to rank and filter which depth-2 references to follow; not stored in
    EvidenceLink or used in SQS directly.
    """
    _, source_type = _domain_meta(url)
    score = 0

    if source_type in _RVS_PRIMARY:
        score += 30
    elif source_type in _RVS_SECONDARY:
        score += 12
    else:
        score += 5  # forum, marketplace

    if _NUMBER_RE.search(anchor):
        score += 15

    url_path = urllib.parse.urlparse(url).path.lower()
    if any(pat in url_path for pat in _RVS_REPORT_PATHS):
        score += 10

    anchor_lower = anchor.lower()
    if any(p in anchor_lower for p in _RVS_OPINION):
        score -= 15

    domain = urllib.parse.urlparse(url).hostname or ""
    if domain in _RVS_SOCIAL_DOMAINS or any(t in url_path for t in _RVS_SHARE_PATHS):
        score -= 25

    return max(0, min(100, score))


# ---------------------------------------------------------------------------
# Corroboration scoring (R3)
# ---------------------------------------------------------------------------

def extract_claim_signatures(text: str) -> List[Tuple[str, FrozenSet[str]]]:
    """Extract (normalised_number, keyword_frozenset) claim signatures from page text.

    Only signatures with ≥ 2 distinctive surrounding keywords are returned, so
    bare years like "2025" with no context are filtered out.
    """
    tokens = text.split()
    sigs: List[Tuple[str, FrozenSet[str]]] = []
    for i, tok in enumerate(tokens):
        bare = tok.strip(".,;:)([]")
        if not _NUMBER_RE.fullmatch(bare):
            continue
        number_str = bare.replace(",", "")
        window_start = max(0, i - 6)
        window_end = min(len(tokens), i + 7)
        window = tokens[window_start:i] + tokens[i + 1:window_end]
        kw_set = _tokenize(" ".join(window))
        if len(kw_set) >= 2:
            sigs.append((number_str, kw_set))
    return sigs


def apply_corroboration_bonus(
    links: List[EvidenceLink],
    texts: Dict[str, str],
    bonus_per_hit: int,
    max_bonus: int,
    min_overlap: float,
) -> List[EvidenceLink]:
    """Return a new list of EvidenceLinks with SQS adjusted for corroboration.

    Rules (R3):
    - A "hit" = same number + overlapping keyword context (Jaccard ≥ min_overlap)
      confirmed on a DIFFERENT domain.
    - Each link's SQS gains bonus_per_hit per hit, capped at max_bonus total.
    - Same-domain matches do not count.
    - Corroboration never creates or removes links; it only adjusts SQS.
    """
    if not links:
        return links

    from collections import defaultdict

    # Build per-link claim signatures
    link_sigs: Dict[str, List[Tuple[str, FrozenSet[str]]]] = {}
    for lnk in links:
        link_sigs[lnk.url] = extract_claim_signatures(texts.get(lnk.url, ""))

    # Index: number_str → [(url, domain, kw_set), ...]
    number_index: Dict[str, List[Tuple[str, str, FrozenSet[str]]]] = defaultdict(list)
    for lnk in links:
        domain = urllib.parse.urlparse(lnk.url).hostname or lnk.url
        for num, kw_set in link_sigs.get(lnk.url, []):
            number_index[num].append((lnk.url, domain, kw_set))

    # Count hits per link
    link_hits: Dict[str, int] = {lnk.url: 0 for lnk in links}
    for entries in number_index.values():
        if len(entries) < 2:
            continue
        for i in range(len(entries)):
            url_i, dom_i, kw_i = entries[i]
            for j in range(i + 1, len(entries)):
                url_j, dom_j, kw_j = entries[j]
                if dom_i == dom_j:
                    continue
                if jaccard(kw_i, kw_j) >= min_overlap:
                    link_hits[url_i] = link_hits.get(url_i, 0) + 1
                    link_hits[url_j] = link_hits.get(url_j, 0) + 1

    # Apply bonuses (create new EvidenceLink objects via model_copy)
    updated: List[EvidenceLink] = []
    for lnk in links:
        hits = link_hits.get(lnk.url, 0)
        if hits > 0:
            bonus = min(max_bonus, hits * bonus_per_hit)
            new_sqs = min(100, max(0, lnk.sqs + bonus))
            updated.append(lnk.model_copy(update={"sqs": new_sqs}))
        else:
            updated.append(lnk)
    return updated


# ---------------------------------------------------------------------------
# Outlink persistence (R0)
# ---------------------------------------------------------------------------

_OUTLINKS_CAP = 200


def _extract_and_persist_outlinks(
    url: str,
    result: FetchResult,
    store: SourceStore,
) -> List[Tuple[str, str]]:
    """Return outlinks for a fetched page, persisting them on cache misses.

    Cache miss (raw_html available): extract links, filter to http(s) + dedup by
    canonical URL, cap at _OUTLINKS_CAP, persist to store, return.
    Cache hit (raw_html empty): load previously persisted outlinks_json from store.
    Returns [] if neither source is available.
    """
    if not result.from_cache and result.raw_html:
        raw_links = extract_links(result.raw_html, url)
        seen_c: set = set()
        filtered: List[Tuple[str, str]] = []
        for link_url, anchor in raw_links:
            if urllib.parse.urlparse(link_url).scheme not in ("http", "https"):
                continue
            c = canonicalize_url(link_url)
            if c in seen_c:
                continue
            seen_c.add(c)
            filtered.append((link_url, anchor))
        capped = filtered[:_OUTLINKS_CAP]
        store.patch(result.canonical_url, {"outlinks_json": json.dumps(capped)})
        return capped

    # Cache hit or no raw_html: load from store
    row = store.get(result.canonical_url)
    if not row:
        return []
    raw = row.get("outlinks_json")
    if not raw:
        return []
    try:
        return json.loads(raw)
    except Exception:
        return []


# ---------------------------------------------------------------------------
# EvidenceLink builder (shared by depth-1 and depth-2 fetches)
# ---------------------------------------------------------------------------

def _build_evidence_link(url: str, result: FetchResult, candidate: Candidate) -> EvidenceLink:
    """Build an EvidenceLink from a FetchResult and the current candidate."""
    date_match = re.search(r"(\d{4}-\d{2}-\d{2})", url)
    published_date = date_match.group(1) if date_match else ""
    sqs = compute_sqs(url, result.title, result.text_content, published_date)
    tier, source_type = _domain_meta(url)
    gist_raw = result.text_content[:300].strip()
    gist = (gist_raw + "...") if len(result.text_content) > 300 else gist_raw
    if not gist:
        host = urllib.parse.urlparse(url).hostname or url
        gist = "Content from " + host
    body_text = result.text_content[:1500]
    pain_snippet = candidate.pain_point[:120]
    why = "Supports candidate pain point: " + pain_snippet
    return EvidenceLink(
        url=result.canonical_url,
        title=result.title or url,
        tier=tier,  # type: ignore[arg-type]
        source_type=source_type,
        sqs=sqs,
        gist=gist,
        why_it_matters=why,
        published_date=published_date,
        from_cache=result.from_cache,
        body_text=body_text,
    )


# ---------------------------------------------------------------------------
# MCP helpers
# ---------------------------------------------------------------------------

def _mcp_cache_key(connector_id: str, query: str, run_type: str, geography: str) -> str:
    h = hashlib.sha256(
        (query + "|" + run_type + "|" + geography).encode()
    ).hexdigest()[:16]
    return "mcp://" + connector_id + "/" + h


def _domain_of(url: str) -> str:
    return urllib.parse.urlparse(url).hostname or ""


# ---------------------------------------------------------------------------
# Stage entry point
# ---------------------------------------------------------------------------

def build_evidence_digest(
    candidate: Candidate,
    ctx: "RunContext",  # noqa: F821
) -> EvidencePack:
    """Stage 5: Build an evidence-backed EvidencePack via safe HTTP fetching.

    Phase 1: Fetch seed pages; extract + rank candidate links (R0, R4).
    Phase 2: Fetch depth-1 evidence links breadth-first until max_links (R0, R6-3).
    Phase 3: Depth-2 reference traversal, breadth-first balanced (R0, R1, R2, R6-4).
    Phase 4: Apply corroboration bonus (R3).
    Phase 5: Re-check gate + return (R6-6).
    """
    config: OdaConfig = ctx.config
    rt_cfg = config.reference_traversal
    corr_cfg = config.corroboration
    gate = config.quality_gates.evidence_pack

    store = SourceStore(config.app.source_store.path)
    fetcher = SafeFetcher(config=config.fetching, store=store)

    # R6 step-7: require_feasibility_pass guard (Option A — Candidate has both fields).
    traversal_enabled = rt_cfg.enabled
    if traversal_enabled and rt_cfg.require_feasibility_pass:
        if candidate.status != "active" or bool(candidate.kill_reason):
            log.info(
                "[s5] require_feasibility_pass blocked depth-2 for candidate %s (status=%s)",
                candidate.id,
                candidate.status,
            )
            traversal_enabled = False

    # ------------------------------------------------------------------
    # MCP preamble: Steps 0–4 (Feature 06)
    # ------------------------------------------------------------------

    # Step 0 — counter init + geo normalisation (unconditional so Step 4 can use geo
    # even when mcp.enabled=false).
    mcp_calls_total = 0
    mcp_cache_hits = 0
    mcp_failures_by_connector: Dict[str, int] = {}
    mcp_seed_urls: set = set()
    # RSS items with summaries collected during Step 3; used in Step 4.5 to build
    # EvidenceLinks directly without a SafeFetcher HTTP call.
    _rss_prebuilt: List[Tuple[McpItem, set]] = []

    geo = (candidate.geography or "global").strip().lower()
    if geo not in {"india", "global"}:
        geo = "global"

    if not ctx.config.mcp.enabled:
        pass  # skip all MCP logic; mcp_seed_urls stays empty
    else:
        # Step 1 — build candidate query string (deterministic, ≤ 256 chars)
        query = " ".join(filter(None, [
            candidate.title,
            candidate.buyer,
            candidate.pain_point,
            candidate.wedge,
            candidate.geography,
        ]))[:256]

        # Step 2 — load registry
        from oda.mcp.allowlist import build_registry
        registry = build_registry(
            ctx.config.mcp.allowlist_path,
            mcp_config=ctx.config.mcp,
        )

        # Step 3 — collect MCP seed URLs
        for connector in registry.connectors:
            mcp_key = _mcp_cache_key(
                connector.connector_id, query, ctx.run_type, geo
            )
            ttl_seconds = int(ctx.config.mcp.cache_ttl_seconds)

            try:
                if store.is_fresh(mcp_key, ttl_seconds):
                    mcp_cache_hits += 1
                    cached = store.get(mcp_key) or {}
                    raw = cached.get("text_content") or "[]"
                    items = [McpItem(**d) for d in json.loads(raw)]
                else:
                    mcp_calls_total += 1
                    items = connector.fetch_items(
                        query=query,
                        run_type=ctx.run_type,
                        geography=geo,
                        max_items=registry.max_items_per_connector,
                    )
                    store.put({
                        "canonical_url": mcp_key,
                        "original_url": mcp_key,
                        "domain": "mcp." + connector.connector_id,
                        "fetched_at": time.time(),
                        "text_content": json.dumps([item.model_dump() for item in items]),
                    })

                if connector.allowed_domains:
                    allowed = set(connector.allowed_domains)
                elif connector.connector_mode == "seed":
                    # Seed connectors with no explicit allowlist fall back to curated map.
                    allowed = set(_DOMAIN_META.keys())
                else:
                    allowed = set()

                for item in items:
                    canon = canonicalize_url(item.url)
                    if _domain_of(canon) in allowed:
                        mcp_seed_urls.add(canon)
                        if connector.connector_id == "rss" and item.summary:
                            _rss_prebuilt.append((item, allowed))

            except Exception as exc:
                mcp_failures_by_connector[connector.connector_id] = (
                    mcp_failures_by_connector.get(connector.connector_id, 0) + 1
                )
                log.warning("[mcp] connector=%s error=%s", connector.connector_id, exc)

    # Step 4 — combine MCP seeds + HTTP seeds (deterministic order + dedup)
    run_type = ctx.run_type
    type_seeds = _SEEDS.get(run_type, {})
    geo_seeds: List[str] = type_seeds.get(geo) or type_seeds.get("global") or []

    def _stable_dedupe(urls: List[str]) -> List[str]:
        seen: set = set()
        out: List[str] = []
        for u in urls:
            if u in seen:
                continue
            seen.add(u)
            out.append(u)
        return out

    if ctx.config.mcp.prefer_mcp_over_http:
        seeds: List[str] = _stable_dedupe(sorted(mcp_seed_urls) + geo_seeds)
    else:
        seeds = _stable_dedupe(geo_seeds + sorted(mcp_seed_urls))

    # Replace known problematic seeds with higher-yield alternatives before fetching.
    expanded_seeds: List[str] = []
    for seed in seeds:
        expanded_seeds.append(seed)
        dom = _domain_of(seed)
        expanded_seeds.extend(_SEED_FALLBACKS.get(dom, []))
    seeds = _stable_dedupe(expanded_seeds)

    cand_tokens = _candidate_tokens(candidate)
    log.info("[s5] candidate token sample: %s", sorted(cand_tokens)[:8])

    # Run-level traversal state (R1)
    seen_canonical_urls: set = set()
    seen_content_hashes: set = set()
    refs_followed_total = 0
    refs_skipped_total = 0
    max_depth_reached = 0
    cache_hits = 0
    cache_misses = 0

    # ------------------------------------------------------------------
    # Step 4.5: Direct evidence from RSS items that carry a summary.
    #
    # We try SafeFetcher first (which has Jina as a fallback internally) to
    # get full article text. Only if both HTTP and Jina fail do we fall back
    # to the RSS summary, writing it to the store as a safety net.
    # ------------------------------------------------------------------
    evidence_links: List[EvidenceLink] = []
    evidence_texts: Dict[str, str] = {}

    for item, allowed_set in _rss_prebuilt:
        if len(evidence_links) >= gate.max_links:
            break
        canon = canonicalize_url(item.url)
        if canon in seen_canonical_urls:
            continue

        ttl = _ttl_for(item.url, config)
        result = fetcher.fetch(item.url, ttl)

        if result is not None and result.text_content:
            text_content = result.text_content
            title = result.title or item.title
            if result.from_cache:
                cache_hits += 1
            else:
                cache_misses += 1
        else:
            # Neither HTTP nor Jina succeeded — use RSS summary as safety net
            text_content = item.summary
            title = item.title
            store.put({
                "canonical_url": canon,
                "original_url": item.url,
                "domain": _domain_of(canon),
                "fetched_at": time.time(),
                "text_content": item.summary,
                "title": item.title,
                "status_code": 200,
            })

        seen_canonical_urls.add(canon)

        # Content-hash dedup
        content_sig = hashlib.sha256(text_content[:500].encode()).hexdigest()[:12]
        if content_sig in seen_content_hashes:
            log.info("[s5] content-hash dedup: skipping %s", canon)
            continue
        seen_content_hashes.add(content_sig)

        evidence_texts[canon] = text_content
        tier, source_type = _domain_meta(item.url)
        sqs = compute_sqs(item.url, title, text_content, item.published_date)
        gist_raw = text_content[:300].strip()
        gist = (gist_raw + "...") if len(text_content) > 300 else gist_raw
        if not gist:
            gist = "Content from " + (_domain_of(canon) or canon)
        evidence_links.append(EvidenceLink(
            url=canon,
            title=title or item.url,
            tier=tier,
            source_type=source_type,
            sqs=sqs,
            gist=gist,
            why_it_matters="Supports candidate pain point: " + candidate.pain_point[:120],
            published_date=item.published_date,
            from_cache=result.from_cache if result else False,
            body_text=text_content[:1500],
        ))

    log.info("[s5] %d direct evidence links from RSS pre-population", len(evidence_links))

    # ------------------------------------------------------------------
    # Phase 1: fetch seed pages; collect + rank candidate links (R0, R4)
    # ------------------------------------------------------------------
    discovered_canonicals: set = set()
    discovered: List[Tuple[float, str, str]] = []  # (rank_score, url, anchor)

    for seed_url in seeds:
        if canonicalize_url(seed_url) in seen_canonical_urls:
            continue  # already handled (e.g. pre-populated from RSS in Step 4.5)
        if fetcher.is_domain_blocked(seed_url):
            continue
        ttl = _ttl_for(seed_url, config)
        result = fetcher.fetch(seed_url, ttl)
        if result is None:
            continue
        seen_canonical_urls.add(result.canonical_url)
        outlinks = _extract_and_persist_outlinks(seed_url, result, store)
        for link_url, anchor in outlinks:
            canonical = canonicalize_url(link_url)
            if canonical in seen_canonical_urls or canonical in discovered_canonicals:
                continue
            discovered_canonicals.add(canonical)
            tier, _ = _domain_meta(link_url)
            relevance = jaccard(cand_tokens, _link_tokens(link_url, anchor))
            rank_score = relevance + _TIER_PRIOR.get(tier, 0.06)
            discovered.append((rank_score, link_url, anchor))

    discovered.sort(key=lambda x: x[0], reverse=True)
    log.info("[s5] %d candidate links ranked for fetch", len(discovered))

    # ------------------------------------------------------------------
    # Phase 2: fetch depth-1 evidence links (breadth-first, R6-step3)
    # ------------------------------------------------------------------
    # evidence_links and evidence_texts already initialised in Step 4.5.
    # Triples kept for depth-2 pass: (original_url, FetchResult, outlinks)
    depth1_triples: List[Tuple[str, FetchResult, List[Tuple[str, str]]]] = []

    for _rank, link_url, _anchor in discovered:
        if len(evidence_links) >= gate.max_links:
            break
        if fetcher.fetch_count >= config.fetching.global_fetch_cap_per_run:
            log.warning("[s5] global cap reached; stopping at %d depth-1 links", len(evidence_links))
            break

        canonical = canonicalize_url(link_url)
        if canonical in seen_canonical_urls:
            continue
        if fetcher.is_domain_blocked(link_url):
            continue

        ttl = _ttl_for(link_url, config)
        result = fetcher.fetch(link_url, ttl)
        if result is None:
            continue

        seen_canonical_urls.add(result.canonical_url)
        if result.from_cache:
            cache_hits += 1
        else:
            cache_misses += 1

        # Content-hash dedup
        content_sig = hashlib.sha256(result.text_content[:500].encode()).hexdigest()[:12]
        if content_sig in seen_content_hashes:
            log.info("[s5] content-hash dedup: skipping %s", link_url)
            continue
        seen_content_hashes.add(content_sig)

        # Persist/load outlinks now so Phase 3 can use them from cache hits too.
        outlinks = _extract_and_persist_outlinks(link_url, result, store)
        depth1_triples.append((link_url, result, outlinks))

        ev = _build_evidence_link(link_url, result, candidate)
        evidence_links.append(ev)
        evidence_texts[result.canonical_url] = result.text_content

    if evidence_links:
        max_depth_reached = 1
    log.info("[s5] %d depth-1 evidence links built", len(evidence_links))

    # ------------------------------------------------------------------
    # Phase 3: depth-2 reference traversal (breadth-first, balanced; R1, R2, R6-4)
    # ------------------------------------------------------------------
    if traversal_enabled and rt_cfg.max_depth >= 2 and len(evidence_links) < gate.max_links:
        # Build per-parent queues sorted by (-rvs, -relevance, tier) so best ref is first.
        queued_refs: set = set()  # prevents same URL appearing in multiple parent queues
        # Each item in a queue: (-rvs, -relevance, tier_val, ref_url, anchor)
        parent_queues: List[List[Tuple]] = []

        for parent_url, parent_result, parent_outlinks in depth1_triples:
            parent_canonical = parent_result.canonical_url
            queue: List[Tuple] = []
            for ref_url, anchor in parent_outlinks:
                ref_canonical = canonicalize_url(ref_url)
                # Pre-"considered" filters: self-links, already-seen, cross-queue dups.
                if ref_canonical == parent_canonical:
                    continue
                if ref_canonical in seen_canonical_urls:
                    continue
                if ref_canonical in queued_refs:
                    continue
                # Now "considered" — apply RVS filter.
                rvs = compute_rvs(ref_url, anchor)
                if rvs < rt_cfg.min_rvs_to_follow:
                    refs_skipped_total += 1
                    log.debug("[s5] ref skip below_min_rvs rvs=%d url=%s", rvs, ref_url)
                    continue
                queued_refs.add(ref_canonical)
                relevance = jaccard(cand_tokens, _link_tokens(ref_url, anchor))
                tier_val, _ = _domain_meta(ref_url)
                queue.append((-rvs, -relevance, tier_val, ref_url, anchor))

            queue.sort()  # best refs first (lowest -rvs = highest rvs)
            parent_queues.append(queue)

        per_parent_followed: List[int] = [0] * len(parent_queues)
        global_cap_hit = False

        while True:
            any_progress = False
            limit_hit = False

            for pi, queue in enumerate(parent_queues):
                if len(evidence_links) >= gate.max_links:
                    limit_hit = True
                    break

                # Drain items that exceed this parent's per-doc cap.
                while queue and per_parent_followed[pi] >= rt_cfg.max_follow_links_per_document:
                    item = queue.pop(0)
                    refs_skipped_total += 1
                    log.debug("[s5] ref skip per_doc_cap url=%s", item[3])

                if not queue:
                    continue

                # Global cap: count all remaining items in all queues and stop.
                if fetcher.fetch_count >= config.fetching.global_fetch_cap_per_run:
                    for q in parent_queues:
                        refs_skipped_total += len(q)
                        q.clear()
                    global_cap_hit = True
                    break

                _, _, _, ref_url, anchor = queue.pop(0)
                ref_canonical = canonicalize_url(ref_url)
                seen_canonical_urls.add(ref_canonical)
                if fetcher.is_domain_blocked(ref_url):
                    refs_skipped_total += 1
                    continue

                ttl = _ttl_for(ref_url, config)
                ref_result = fetcher.fetch(ref_url, ttl)
                if ref_result is None:
                    refs_skipped_total += 1
                    log.debug("[s5] ref skip safe_fetcher_skip url=%s", ref_url)
                    continue

                if ref_result.from_cache:
                    cache_hits += 1
                else:
                    cache_misses += 1

                # Content-hash dedup
                content_sig = hashlib.sha256(ref_result.text_content[:500].encode()).hexdigest()[:12]
                if content_sig in seen_content_hashes:
                    log.info("[s5] content-hash dedup: skipping %s", ref_url)
                    refs_skipped_total += 1
                    continue
                seen_content_hashes.add(content_sig)

                per_parent_followed[pi] += 1
                refs_followed_total += 1
                any_progress = True
                max_depth_reached = 2

                ev = _build_evidence_link(ref_url, ref_result, candidate)
                evidence_links.append(ev)
                evidence_texts[ref_result.canonical_url] = ref_result.text_content

            if global_cap_hit or limit_hit or not any_progress:
                break

        # Drain remaining per_doc_cap items (only when not stopped by global_cap,
        # which already cleared all queues; and only when stopped by limit or no-progress).
        if not global_cap_hit:
            for pi, queue in enumerate(parent_queues):
                for item in queue:
                    if per_parent_followed[pi] >= rt_cfg.max_follow_links_per_document:
                        refs_skipped_total += 1
                        log.debug("[s5] ref skip per_doc_cap url=%s", item[3])
                    # else: stopped by gate.max_links; these refs were not needed.

    log.info(
        "[s5] refs_followed=%d refs_skipped=%d max_depth=%d",
        refs_followed_total,
        refs_skipped_total,
        max_depth_reached,
    )

    # ------------------------------------------------------------------
    # Phase 4: corroboration bonus (R3)
    # ------------------------------------------------------------------
    if corr_cfg.enabled and len(evidence_links) >= 2:
        evidence_links = apply_corroboration_bonus(
            evidence_links,
            evidence_texts,
            corr_cfg.corroboration_bonus_per_hit,
            corr_cfg.max_bonus_per_link,
            corr_cfg.min_keyword_overlap,
        )

    # ------------------------------------------------------------------
    # Phase 5: gate + return
    # ------------------------------------------------------------------
    gate_passed = check_sqs_gate(evidence_links, gate)
    if not gate_passed:
        log.warning("[s5] SQS gate NOT passed (%d links)", len(evidence_links))

    # Step 6 — record MCP stats onto pack so pipeline._build_meta() can read them
    pack = EvidencePack(
        candidate_id=candidate.id,
        links=evidence_links,
        sqs_gate_passed=gate_passed,
        refs_followed_total=refs_followed_total,
        refs_skipped_total=refs_skipped_total,
        max_depth_reached=max_depth_reached,
        cache_hits=cache_hits,
        cache_misses=cache_misses,
        fetch_count_by_domain=dict(fetcher.fetch_count_by_domain),
        mcp_calls_total=mcp_calls_total,
        mcp_cache_hits=mcp_cache_hits,
        mcp_failures_by_connector=mcp_failures_by_connector,
    )
    return pack
