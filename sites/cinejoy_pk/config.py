"""Configuration and domain rules for the isolated ``cinejoy.pk`` adapter."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional, Tuple
from urllib.parse import urlparse

DEFAULT_BASE_URL = "https://cinejoy.pk"
DEFAULT_DOMAINS: Tuple[str, ...] = (
    "cinejoy.pk",
    "www.cinejoy.pk",
    "cinejoy.to",
    "www.cinejoy.to",
)

SERVERS_API_URL = "https://api2.wing.st/servers"
SUBS_API_BASE_URL = "https://subs2.wing.st"
TMDB_API_HOST = "api.themoviedb.org"

AD_BLOCKLIST: Tuple[str, ...] = (
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "popads.net",
    "popcash.net",
    "propellerads.com",
    "exoclick.com",
    "adsterra.com",
    "histats.com",
    "clarity.ms",
    "a.wing.st/js/pa-",
)

_ACTIVE_BASE_URL_OVERRIDE: Optional[str] = None


def set_base_url(url: Optional[str]) -> None:
    """Override the active base URL programmatically (useful for mirror rotation/tests)."""
    global _ACTIVE_BASE_URL_OVERRIDE
    cleaned = (url or "").strip().rstrip("/")
    _ACTIVE_BASE_URL_OVERRIDE = cleaned or None


def _normalize_domains(raw_domains: Tuple[str, ...], active_url: str) -> Tuple[str, ...]:
    """Ensure the active base URL host and its ``www.`` variant are included."""
    seen = set()
    out = []
    host = (urlparse(active_url).hostname or "").lower()
    candidates = list(raw_domains)
    if host:
        candidates.append(host)
        if not host.startswith("www."):
            candidates.append(f"www.{host}")
    env_extra = os.environ.get("CINEJOY_DOMAINS", "").strip()
    if env_extra:
        for item in env_extra.split(","):
            val = item.strip().lower()
            if val:
                candidates.append(val)
    for d in candidates:
        low = d.strip().lower()
        if low and low not in seen:
            seen.add(low)
            out.append(low)
    return tuple(out)


@dataclass
class CinejoyConfig:
    """Runtime configuration for ``CinejoyPkAdapter``."""

    base_url: Optional[str] = None
    request_timeout: int = 20
    playwright_timeout: int = 40
    ad_blocklist: Tuple[str, ...] = field(default_factory=lambda: AD_BLOCKLIST)

    @property
    def effective_base_url(self) -> str:
        """Return effective base URL respecting explicit > programmatic > env > default."""
        if self.base_url:
            return self.base_url.strip().rstrip("/")
        if _ACTIVE_BASE_URL_OVERRIDE:
            return _ACTIVE_BASE_URL_OVERRIDE
        env_url = os.environ.get("CINEJOY_BASE_URL", "").strip().rstrip("/")
        if env_url:
            return env_url
        return DEFAULT_BASE_URL

    @property
    def domains(self) -> Tuple[str, ...]:
        """Return normalized host list handled by this adapter."""
        return _normalize_domains(DEFAULT_DOMAINS, self.effective_base_url)

    def is_ad_url(self, url: str) -> bool:
        """Return True if URL matches known ad/analytics/tracker substrings."""
        low = (url or "").lower()
        if not low:
            return False
        return any(sig in low for sig in self.ad_blocklist)


def get_config() -> CinejoyConfig:
    """Return a default ``CinejoyConfig`` instance."""
    return CinejoyConfig()
