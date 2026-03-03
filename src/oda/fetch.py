"""Safe HTTP fetcher with per-domain throttling, global cap, jitter and backoff.

The ``url_opener`` and ``sleep_fn`` arguments are injectable so that tests can
replace them with mocks without binding sockets or blocking.
"""
from __future__ import annotations

import hashlib
import html
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable, Dict, List, Optional, Tuple

from oda.config import FetchingConfig
from oda.source_store import SourceStore, canonicalize_url

try:
    import trafilatura
    _HAS_TRAFILATURA = True
except ImportError:
    _HAS_TRAFILATURA = False

log = logging.getLogger(__name__)

# Heuristic indicators that content requires a subscription
_PAYWALL_PHRASES = (
    "subscribe to read",
    "subscription required",
    "sign in to read",
    "premium content",
    "member-only",
)

# Hard HTTP read limit per page
_READ_LIMIT_BYTES = 200_000

# Jina AI Reader — full-text fallback for robots-blocked / 403'd URLs
_JINA_BASE = "https://r.jina.ai/"
_JINA_TITLE_RE = re.compile(r"^Title:\s*(.+)$", re.MULTILINE)
_JINA_DATE_RE = re.compile(r"^Published Time:\s*(\d{4}-\d{2}-\d{2})", re.MULTILINE)


# ---------------------------------------------------------------------------
# HTML parsing helpers
# ---------------------------------------------------------------------------


class _TextExtractor(HTMLParser):
    """Strip HTML tags; collect visible text + page title."""

    _SKIP = frozenset(["script", "style", "head", "meta", "link", "noscript"])

    def __init__(self) -> None:
        super().__init__()
        self._skip: int = 0
        self._chunks: List[str] = []
        self._title_parts: List[str] = []
        self._in_title: bool = False

    def handle_starttag(self, tag: str, attrs: list) -> None:  # type: ignore[override]
        if tag in self._SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:  # type: ignore[override]
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        cleaned = data.strip()
        if not cleaned:
            return
        if self._in_title:
            self._title_parts.append(data)
        if self._skip == 0:
            self._chunks.append(cleaned)

    @property
    def text(self) -> str:
        return " ".join(self._chunks)

    @property
    def title(self) -> str:
        return html.unescape("".join(self._title_parts).strip())


class _LinkExtractor(HTMLParser):
    """Collect (absolute_url, anchor_text) pairs from an HTML page."""

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self._base = base_url
        self.links: List[Tuple[str, str]] = []
        self._href: str = ""
        self._text: List[str] = []
        self._in_a: bool = False

    def handle_starttag(self, tag: str, attrs: list) -> None:  # type: ignore[override]
        if tag != "a":
            return
        attr_dict = dict(attrs)
        href = attr_dict.get("href", "")
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            return
        absolute = urllib.parse.urljoin(self._base, href)
        scheme = urllib.parse.urlparse(absolute).scheme
        if scheme in ("http", "https"):
            self._href = absolute
            self._text = []
            self._in_a = True

    def handle_endtag(self, tag: str) -> None:  # type: ignore[override]
        if tag == "a" and self._in_a:
            anchor = html.unescape(" ".join(self._text).strip())
            self.links.append((self._href, anchor))
            self._in_a = False
            self._href = ""

    def handle_data(self, data: str) -> None:
        if self._in_a:
            stripped = data.strip()
            if stripped:
                self._text.append(stripped)


def extract_text_and_title(html_content: str) -> Tuple[str, str]:
    """Return (visible_text, page_title) from raw HTML."""
    parser = _TextExtractor()
    try:
        parser.feed(html_content)
    except Exception:
        pass
    return parser.text, parser.title


def extract_links(html_content: str, base_url: str) -> List[Tuple[str, str]]:
    """Return list of (absolute_url, anchor_text) from raw HTML."""
    parser = _LinkExtractor(base_url)
    try:
        parser.feed(html_content)
    except Exception:
        pass
    return parser.links


def _extract_article_text(raw_html: str) -> Tuple[str, str]:
    """Extract article body text and title from raw HTML.

    Uses trafilatura for clean article extraction when available,
    falling back to _TextExtractor (tag-stripping) otherwise.
    """
    if _HAS_TRAFILATURA:
        extracted = trafilatura.extract(
            raw_html,
            include_comments=False,
            include_tables=True,
            no_fallback=False,
        )
        if extracted and len(extracted) > 200:
            _, title = extract_text_and_title(raw_html)
            return extracted, title
    return extract_text_and_title(raw_html)


# ---------------------------------------------------------------------------
# FetchResult
# ---------------------------------------------------------------------------


@dataclass
class FetchResult:
    canonical_url: str
    original_url: str
    status_code: int
    content_type: str
    etag: str
    last_modified: str
    content_hash: str
    title: str
    text_content: str
    from_cache: bool
    raw_html: str = ""


# ---------------------------------------------------------------------------
# SafeFetcher
# ---------------------------------------------------------------------------


class SafeFetcher:
    """Thread-unsafe single-run fetcher with domain throttling, cap, and backoff.

    Parameters
    ----------
    config:
        Fetching configuration (jitter, cap, backoff, etc.).
    store:
        Canonical source store used for cache reads/writes.
    url_opener:
        Replacement for ``urllib.request.urlopen``.  Useful in tests.
    sleep_fn:
        Replacement for ``time.sleep``.  Useful in tests.
    """

    def __init__(
        self,
        config: FetchingConfig,
        store: SourceStore,
        *,
        url_opener: Optional[Callable] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.config = config
        self.store = store
        self._opener: Callable = url_opener or urllib.request.urlopen
        self._sleep: Callable[[float], None] = sleep_fn or time.sleep

        self._fetch_count: int = 0
        self._domain_last_fetch: Dict[str, float] = {}
        self._domain_cooldown_until: Dict[str, float] = {}
        self._domain_403_counts: Dict[str, int] = {}
        self._blocked_domains: set[str] = set()
        # robots: domain -> RobotFileParser (already read)
        self._robots: Dict[str, urllib.robotparser.RobotFileParser] = {}
        # per-domain fetch count for stats
        self.fetch_count_by_domain: Dict[str, int] = {}
        # domains for which we have already logged the budget-exhausted summary
        self._budget_logged: set[str] = set()

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    @property
    def fetch_count(self) -> int:
        return self._fetch_count

    def is_domain_blocked(self, url: str) -> bool:
        return self._domain_of(url) in self._blocked_domains

    def fetch(self, url: str, ttl: int) -> Optional[FetchResult]:
        """Fetch ``url``, honouring the cache TTL.

        Returns None when the URL is skipped (cap, cooldown, robots, paywall).
        """
        canonical = canonicalize_url(url)
        domain = self._domain_of(canonical)

        # --- cache hit? ---
        if self.store.is_fresh(canonical, ttl):
            row = self.store.get(canonical)
            assert row is not None
            return FetchResult(
                canonical_url=canonical,
                original_url=row.get("original_url") or url,
                status_code=row.get("status_code") or 200,
                content_type=row.get("content_type") or "",
                etag=row.get("etag") or "",
                last_modified=row.get("last_modified") or "",
                content_hash=row.get("content_hash") or "",
                title=row.get("title") or "",
                text_content=row.get("text_content") or "",
                from_cache=True,
            )

        # --- global cap ---
        if self._fetch_count >= self.config.global_fetch_cap_per_run:
            log.warning("[fetch] cap=%d reached; skipping %s", self.config.global_fetch_cap_per_run, url)
            return None

        # --- per-domain fetch budget (Change 5) ---
        # Counts both direct fetches and Jina fallbacks against the content domain.
        # Jina fallback is also blocked — it fetches the same domain's content and
        # would defeat the diversity goal if allowed to bypass the cap.
        domain_count = self.fetch_count_by_domain.get(domain, 0)
        if domain_count >= self.config.max_fetches_per_domain:
            if domain not in self._budget_logged:
                log.info(
                    "[fetch] domain budget reached: domain=%s limit=%d (further URLs → debug)",
                    domain, self.config.max_fetches_per_domain,
                )
                self._budget_logged.add(domain)
            log.debug("[fetch] domain budget skip: domain=%s url=%s", domain, url)
            return None

        # --- domain cooldown ---
        now = time.time()
        if domain in self._blocked_domains:
            log.info("[fetch] domain %s blocked; trying Jina fallback for %s", domain, url)
            return self._fetch_via_jina(url, canonical)
        if now < self._domain_cooldown_until.get(domain, 0):
            log.info("[fetch] domain %s in cooldown; skipping %s", domain, url)
            return None

        # --- robots.txt (counts against cap) ---
        if not self._can_fetch(url):
            log.info("[fetch] robots.txt disallows %s; trying Jina fallback", url)
            return self._fetch_via_jina(url, canonical)

        # --- per-domain jitter (only after first request to that domain) ---
        if domain in self._domain_last_fetch:
            import random
            wait = random.uniform(self.config.jitter_seconds_min, self.config.jitter_seconds_max)
            self._sleep(wait)

        # --- build request (conditional GET if desired) ---
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "ODA/1.0 (+https://github.com/oda)"},
        )
        if self.config.conditional_get:
            row = self.store.get(canonical)
            if row:
                if row.get("etag"):
                    req.add_header("If-None-Match", row["etag"])
                if row.get("last_modified"):
                    req.add_header("If-Modified-Since", row["last_modified"])

        # --- retry loop ---
        attempt = 0
        while attempt <= self.config.max_retries:
            try:
                self._fetch_count += 1
                self._domain_last_fetch[domain] = time.time()
                self.fetch_count_by_domain[domain] = (
                    self.fetch_count_by_domain.get(domain, 0) + 1
                )

                response = self._opener(req, timeout=self.config.timeout_seconds)
                status: int = response.status
                content_type: str = response.headers.get("Content-Type") or ""
                etag: str = response.headers.get("ETag") or ""
                last_modified: str = response.headers.get("Last-Modified") or ""
                raw_bytes: bytes = response.read(_READ_LIMIT_BYTES)
                raw_html = raw_bytes.decode("utf-8", errors="replace")

                # Paywall check
                if not self.config.allow_paywalled_sources and self._is_paywalled(raw_html):
                    log.info("[fetch] paywall detected at %s; skipping", url)
                    return None

                content_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
                text, title = _extract_article_text(raw_html)

                record = {
                    "canonical_url": canonical,
                    "original_url": url,
                    "domain": domain,
                    "fetched_at": time.time(),
                    "status_code": status,
                    "etag": etag,
                    "last_modified": last_modified,
                    "content_hash": content_hash,
                    "content_type": content_type,
                    "title": title,
                    "text_content": text[:10_000],
                }
                self.store.put(record)

                return FetchResult(
                    canonical_url=canonical,
                    original_url=url,
                    status_code=status,
                    content_type=content_type,
                    etag=etag,
                    last_modified=last_modified,
                    content_hash=content_hash,
                    title=title,
                    text_content=text[:10_000],
                    from_cache=False,
                    raw_html=raw_html,
                )

            except urllib.error.HTTPError as exc:
                if exc.code in (429, 403):
                    backoff = self.config.backoff_base_seconds * (2 ** attempt)
                    log.warning("[fetch] HTTP %d on %s; backoff %.1fs", exc.code, url, backoff)
                    self._domain_cooldown_until[domain] = (
                        time.time() + self.config.domain_cooldown_seconds
                    )
                    if exc.code == 403:
                        count = self._domain_403_counts.get(domain, 0) + 1
                        self._domain_403_counts[domain] = count
                        if count >= self.config.domain_403_block_threshold:
                            self._blocked_domains.add(domain)
                            log.warning(
                                "[fetch] domain %s reached 403 threshold=%d; blocking for rest of run",
                                domain,
                                self.config.domain_403_block_threshold,
                            )
                    self._sleep(backoff)
                    attempt += 1
                    retry_cap = (
                        self.config.max_retries_403 if exc.code == 403 else self.config.max_retries
                    )
                    if attempt <= retry_cap:
                        continue
                    if exc.code == 403:
                        log.info("[fetch] 403 retries exhausted for %s; trying Jina fallback", url)
                        return self._fetch_via_jina(url, canonical)
                    return None
                log.warning("[fetch] HTTP %d on %s", exc.code, url)
                return None
            except Exception as exc:
                log.warning("[fetch] failed %s: %s", url, exc)
                return None

        return None

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _fetch_via_jina(self, url: str, canonical: str) -> Optional[FetchResult]:
        """Fallback: fetch full-text article via Jina AI Reader (r.jina.ai)."""
        if not self.config.jina_reader_enabled:
            return None
        if self._fetch_count >= self.config.global_fetch_cap_per_run:
            log.warning("[fetch/jina] cap=%d reached; skipping %s", self.config.global_fetch_cap_per_run, url)
            return None

        jina_url = _JINA_BASE + url
        jina_req = urllib.request.Request(
            jina_url,
            headers={"User-Agent": "ODA/1.0 (+https://github.com/oda)", "Accept": "text/plain"},
        )

        try:
            self._fetch_count += 1
            self.fetch_count_by_domain["r.jina.ai"] = (
                self.fetch_count_by_domain.get("r.jina.ai", 0) + 1
            )
            # Count against the content domain too so budget cap is enforced
            # regardless of whether the fetch was direct or via Jina.
            content_domain = self._domain_of(canonical)
            self.fetch_count_by_domain[content_domain] = (
                self.fetch_count_by_domain.get(content_domain, 0) + 1
            )
            response = self._opener(jina_req, timeout=self.config.timeout_seconds)
            raw_bytes = response.read(_READ_LIMIT_BYTES)
            text = raw_bytes.decode("utf-8", errors="replace")

            title_match = _JINA_TITLE_RE.search(text)
            title = title_match.group(1).strip() if title_match else ""
            date_match = _JINA_DATE_RE.search(text)
            published_date = date_match.group(1) if date_match else None

            # Strip metadata header: find first blank line and take everything after it
            lines = text.split("\n")
            body = text
            for i, line in enumerate(lines):
                if not line.strip() and i > 0:
                    body = "\n".join(lines[i + 1:]).strip()
                    break

            body = body[:10_000]

            record = {
                "canonical_url": canonical,
                "original_url": url,
                "domain": self._domain_of(canonical),
                "fetched_at": time.time(),
                "status_code": 200,
                "title": title,
                "text_content": body,
                "etag": "",
                "last_modified": "",
                "content_hash": "",
                "content_type": "text/plain",
            }
            self.store.put(record)

            return FetchResult(
                canonical_url=canonical,
                original_url=url,
                status_code=200,
                content_type="text/plain",
                etag="",
                last_modified=published_date or "",
                content_hash="",
                title=title,
                text_content=body,
                from_cache=False,
                raw_html="",
            )
        except Exception as exc:
            log.warning("[fetch/jina] failed for %s: %s", url, exc)
            return None

    @staticmethod
    def _domain_of(url: str) -> str:
        return urllib.parse.urlparse(url).hostname or ""

    def _can_fetch(self, url: str) -> bool:
        """Check robots.txt.  Fetching robots.txt itself counts against cap."""
        if not self.config.respect_robots_txt:
            return True
        domain = self._domain_of(url)
        if domain not in self._robots:
            parsed = urllib.parse.urlparse(url)
            robots_url = f"{parsed.scheme}://{domain}/robots.txt"
            rp = urllib.robotparser.RobotFileParser()
            rp.set_url(robots_url)
            # Counts as a real HTTP request
            if self._fetch_count < self.config.global_fetch_cap_per_run:
                try:
                    self._fetch_count += 1
                    self.fetch_count_by_domain[domain] = (
                        self.fetch_count_by_domain.get(domain, 0) + 1
                    )
                    rp.read()
                except Exception:
                    pass  # permissive if robots.txt unreachable
            self._robots[domain] = rp
        return self._robots[domain].can_fetch("*", url)

    @staticmethod
    def _is_paywalled(text: str) -> bool:
        lower = text[:3_000].lower()
        return any(phrase in lower for phrase in _PAYWALL_PHRASES)
