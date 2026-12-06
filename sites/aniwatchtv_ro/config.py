"""
Externalized configuration, TLD-resilient base URL handling, non-Brave UA
headers, ad/popunder blocklists, and embed host priorities for ``aniwatchtv.ro``.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse

from sites.base import DEFAULT_CHROME_USER_AGENT, sanitize_headers, sanitize_user_agent

DEFAULT_BASE_URL = "https://aniwatchtv.ro"
ENV_BASE_URL_VAR = "ANIWATCHTV_BASE_URL"
ENV_DOMAINS_VAR = "ANIWATCHTV_DOMAINS"

ZOKO_XOR_KEY = b"otaku-embed-v1"

# Observed popunder, ad-network, and telemetry domains across aniwatchtv.ro and embeds
AD_BLOCKLIST: Tuple[str, ...] = (
    "ma.inputcarping.com",
    "glasslynx.top",
    "llvpn.com",
    "butchestusker.com",
    "statlytic.net",
    "vinnyvower.cfd",
    "erdpeo.com",
    "flottenhagdenmaiming.cfd",
    "whorishcropped.rest",
    "excuditcycle.cfd",
    "adblockdetector",
    "disable-devtool",
    "google-analytics",
    "googletagmanager",
    "googlesyndication",
    "doubleclick",
    "adservice",
    "popads",
    "clarity.ms",
    "adnxs",
    "taboola",
    "outbrain",
    "scorecardresearch",
    "jwpltx.com",
    "cloudflareinsights",
    "sharethis",
    "/ads/",
    "/ad/",
)

# Dead or low-reliability embed hosts documented in research 05/06
DEAD_EMBED_HOSTS: Tuple[str, ...] = ("vidtube.site",)

# Lower number = tried first within the same audio preference (sub vs dub)
EMBED_HOST_PRIORITY: Dict[str, int] = {
    "zokoanime.video": 1,
    "megaplay.su": 2,
    "vidmoly.org": 3,
    "megaplay.buzz": 5,
    "gogoanime.me.uk": 8,
}

_CONFIG_LOCK = threading.RLock()
_OVERRIDE_BASE_URL: Optional[str] = None


def normalize_base_url(url: str) -> str:
    """Normalize a configured base URL to ``scheme://netloc`` without trailing slash."""
    raw = (url or "").strip()
    if not raw:
        return DEFAULT_BASE_URL
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    if not parsed.netloc:
        return DEFAULT_BASE_URL
    scheme = (parsed.scheme or "https").lower()
    return f"{scheme}://{parsed.netloc}".rstrip("/")


@dataclass
class AniwatchConfig:
    """Runtime configuration for the ``aniwatchtv_ro`` site adapter."""

    base_url: Optional[str] = None
    extra_domains: Tuple[str, ...] = field(default_factory=tuple)
    http_timeout: float = 12.0
    probe_timeout: float = 8.0
    playwright_timeout: int = 35
    request_delay_sec: float = 0.25
    user_agent: str = DEFAULT_CHROME_USER_AGENT
    ad_blocklist: Tuple[str, ...] = AD_BLOCKLIST
    dead_embed_hosts: Tuple[str, ...] = DEAD_EMBED_HOSTS

    @property
    def effective_base_url(self) -> str:
        """
        Resolve active base URL with precedence:
        explicit instance base_url > set_base_url() override > env var > default.
        """
        if self.base_url:
            return normalize_base_url(self.base_url)
        with _CONFIG_LOCK:
            if _OVERRIDE_BASE_URL:
                return _OVERRIDE_BASE_URL
        env_val = os.environ.get(ENV_BASE_URL_VAR, "").strip()
        if env_val:
            return normalize_base_url(env_val)
        return DEFAULT_BASE_URL

    @property
    def host(self) -> str:
        """Primary hostname extracted from ``effective_base_url``."""
        return (urlparse(self.effective_base_url).netloc or "aniwatchtv.ro").split(":")[0].lower()

    @property
    def domains(self) -> Tuple[str, ...]:
        """Tuple of domain names handled by the ``aniwatchtv_ro`` adapter."""
        items = []
        primary = self.host
        if primary:
            bare = primary[4:] if primary.startswith("www.") else primary
            for cand in (bare, f"www.{bare}"):
                if cand not in items:
                    items.append(cand)
        env_domains = os.environ.get(ENV_DOMAINS_VAR, "").strip()
        for raw_dom in list(self.extra_domains) + ([d.strip() for d in env_domains.split(",")] if env_domains else []):
            clean = raw_dom.split(":")[0].lower().strip().strip(".")
            if clean and clean not in items:
                items.append(clean)
        return tuple(items)

    @property
    def rest_base(self) -> str:
        """Base URL for custom WordPress OtakuThemes REST endpoints."""
        return f"{self.effective_base_url}/wp-json/v1/otakuthemes"

    @property
    def wp_v2_base(self) -> str:
        """Base URL for standard WordPress REST v2 endpoints."""
        return f"{self.effective_base_url}/wp-json/wp/v2"

    @property
    def feed_url(self) -> str:
        """RSS 2.0 feed URL for latest published episodes."""
        return f"{self.effective_base_url}/feed/"

    @property
    def sitemap_index_url(self) -> str:
        """Yoast XML sitemap index URL."""
        return f"{self.effective_base_url}/sitemap_index.xml"

    def build_headers(
        self,
        referer: Optional[str] = None,
        origin: Optional[str] = None,
        extra: Optional[Dict[str, str]] = None,
    ) -> Dict[str, str]:
        """Build sanitized Chrome headers (never Brave or HeadlessChrome)."""
        base_hdrs: Dict[str, str] = {
            "User-Agent": sanitize_user_agent(self.user_agent),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if extra:
            base_hdrs.update(extra)
        return sanitize_headers(base_hdrs, referer=referer, origin=origin)


DEFAULT_CONFIG = AniwatchConfig()


def get_config() -> AniwatchConfig:
    """Return the shared default ``AniwatchConfig`` instance."""
    return DEFAULT_CONFIG


def set_base_url(url: Optional[str]) -> str:
    """Set or clear a process-wide base URL override for TLD rotation."""
    global _OVERRIDE_BASE_URL
    with _CONFIG_LOCK:
        _OVERRIDE_BASE_URL = normalize_base_url(url) if url else None
        return DEFAULT_CONFIG.effective_base_url


def is_ad_url(url: str, config: Optional[AniwatchConfig] = None) -> bool:
    """Return True if ``url`` matches any known ad, popunder, or tracker pattern."""
    if not url:
        return False
    low = url.lower()
    cfg = config or DEFAULT_CONFIG
    return any(pattern in low for pattern in cfg.ad_blocklist)
