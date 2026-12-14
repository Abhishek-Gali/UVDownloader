"""
Core plugin contract, shared data models, registry, and HTTP/DoH helpers for
pluggable site workflow adapters.

Any future researched website can add an isolated subpackage under
``sites/<site_id>/`` implementing ``SiteAdapter`` and register an instance in
``SiteRegistry`` without modifying core downloader or workflow engine modules.
"""

from __future__ import annotations

import base64
import json
import re
import sys
import threading
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

DEFAULT_CHROME_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_DOH_LOCK = threading.RLock()
_DOH_CACHE: Dict[str, str] = {}
_COOKIE_LOCK = threading.RLock()
_SITE_COOKIES: Dict[str, Dict[str, str]] = {}
_HTTP_ERROR_STATE = threading.local()


def get_last_http_error() -> str:
    """Return the most recent transport or non-200 HTTP error recorded on this thread."""
    return str(getattr(_HTTP_ERROR_STATE, "last_error", "") or "")


def _set_last_http_error(msg: str) -> None:
    _HTTP_ERROR_STATE.last_error = str(msg or "")


@dataclass
class EpisodeInfo:
    """Normalized metadata for a single episode on a supported site."""

    number: int
    url: str
    episode_id: Optional[str] = None
    title: str = ""
    season_number: int = 1

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass
class SeasonData:
    """Normalized season container holding an ordered list of episodes."""

    season_number: int
    season_title: str
    episodes: List[EpisodeInfo]
    anime_id: Optional[str] = None
    url: str = ""

    @property
    def episode_count(self) -> int:
        """Return total number of episodes in this season."""
        return len(self.episodes)

    @property
    def min_episode(self) -> int:
        """Return lowest episode number in this season (default 1)."""
        return min((ep.number for ep in self.episodes), default=1)

    @property
    def max_episode(self) -> int:
        """Return highest episode number in this season (default 1)."""
        return max((ep.number for ep in self.episodes), default=1)

    @property
    def episode_urls_map(self) -> Dict[int, str]:
        """Return mapping of episode number to canonical episode URL."""
        return {ep.number: ep.url for ep in self.episodes}

    @property
    def episode_titles_map(self) -> Dict[int, str]:
        """Return mapping of episode number to episode title."""
        return {ep.number: ep.title for ep in self.episodes if ep.title}

    @property
    def episode_ids_map(self) -> Dict[int, str]:
        """Return mapping of episode number to site episode/post ID."""
        return {ep.number: ep.episode_id for ep in self.episodes if ep.episode_id}

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "season_number": self.season_number,
            "season_title": self.season_title,
            "anime_id": self.anime_id,
            "url": self.url,
            "episode_count": self.episode_count,
            "episodes": [ep.to_dict() for ep in self.episodes],
        }


@dataclass
class SeriesAnalysis:
    """Complete structured analysis result for a series or episode URL/query."""

    site_id: str
    url: str
    anime_id: Optional[str]
    title: str
    status: str
    is_completed: bool
    is_ongoing: bool
    total_episodes: int
    seasons: List[SeasonData]
    poster_url: Optional[str] = None
    genres: List[str] = field(default_factory=list)
    sub_count: Optional[int] = None
    dub_count: Optional[int] = None
    related_arcs: List[Dict[str, Any]] = field(default_factory=list)
    raw_meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "site_id": self.site_id,
            "url": self.url,
            "anime_id": self.anime_id,
            "title": self.title,
            "status": self.status,
            "is_completed": self.is_completed,
            "is_ongoing": self.is_ongoing,
            "total_episodes": self.total_episodes,
            "seasons": [s.to_dict() for s in self.seasons],
            "poster_url": self.poster_url,
            "genres": list(self.genres),
            "sub_count": self.sub_count,
            "dub_count": self.dub_count,
            "related_arcs": list(self.related_arcs),
            "raw_meta": dict(self.raw_meta),
        }


@dataclass
class ServerOption:
    """Single video server/embed entry for an episode."""

    name: str
    audio_type: str
    embed_url: str
    priority: int = 10

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass
class ResolvedStream:
    """Resolved playable stream manifest, headers, subtitles, and metadata."""

    stream_url: Optional[str]
    title: str
    referer: str
    headers: Dict[str, str]
    subtitles: List[Dict[str, Any]] = field(default_factory=list)
    backup_urls: List[str] = field(default_factory=list)
    skip_segments: Dict[str, Any] = field(default_factory=dict)
    cookies: List[Dict[str, Any]] = field(default_factory=list)
    ip_version: Optional[int] = None
    manifest_text: Optional[str] = None
    cloudflare_challenge: bool = False

    def to_sniffer_dict(self) -> Dict[str, Any]:
        """
        Convert to the legacy ``stream_sniffer.sniff_stream`` dictionary contract
        consumed by ``download.py`` and ``workflow_engine``.
        """
        if not self.stream_url and self.cloudflare_challenge:
            return {
                "stream_url": None,
                "cloudflare_challenge": True,
                "title": self.title,
                "cookies": list(self.cookies),
            }
        payload: Dict[str, Any] = {
            "stream_url": self.stream_url,
            "title": self.title,
            "referer": self.referer,
            "headers": dict(self.headers or {}),
            "cookies": list(self.cookies or []),
            "ip_version": self.ip_version,
            "subtitles": list(self.subtitles or []),
            "manifest_text": self.manifest_text,
        }
        if self.backup_urls:
            payload["backup_urls"] = list(self.backup_urls)
        if self.skip_segments:
            payload["skip_segments"] = dict(self.skip_segments)
        if self.cloudflare_challenge:
            payload["cloudflare_challenge"] = True
        return payload


@dataclass
class SiteHealth:
    """Diagnostic health snapshot for a registered site adapter."""

    site_id: str
    base_url: str
    reachable: bool
    status_code: Optional[int]
    captcha_provider: str = "none"
    cache_header: Optional[str] = None
    details: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass
class HttpResponse:
    """Normalized HTTP response wrapper shared across site adapters."""

    status_code: int
    text: str
    headers: Dict[str, str]
    url: str
    cookies: Dict[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        """Parse response body as JSON."""
        return json.loads(self.text)


def sanitize_user_agent(ua: Optional[str]) -> str:
    """
    Ensure User-Agent never exposes HeadlessChrome or Brave tokens, because
    embed hosts such as megaplay.buzz explicitly reject Brave browsers.
    """
    if not ua or not isinstance(ua, str):
        return DEFAULT_CHROME_USER_AGENT
    cleaned = ua.replace("HeadlessChrome/", "Chrome/").strip()
    if "brave" in cleaned.lower():
        return DEFAULT_CHROME_USER_AGENT
    return cleaned or DEFAULT_CHROME_USER_AGENT


def sanitize_headers(
    raw_headers: Optional[Dict[str, str]],
    referer: Optional[str] = None,
    origin: Optional[str] = None,
) -> Dict[str, str]:
    """Return cleaned HTTP headers with optional isolated Referer and Origin."""
    cleaned: Dict[str, str] = {}
    for k, v in (raw_headers or {}).items():
        if not k or v is None:
            continue
        kl = k.strip().lower()
        sv = str(v)
        if kl == "user-agent":
            sv = sanitize_user_agent(sv)
        elif kl == "sec-ch-ua":
            sv = sv.replace('"HeadlessChrome"', '"Google Chrome"')
            if "brave" in sv.lower():
                continue
        cleaned[k.strip()] = sv

    eff_ref = referer or cleaned.get("Referer") or cleaned.get("referer")
    if eff_ref:
        # Remove conflicting case variants before setting canonical Referer
        for k in list(cleaned.keys()):
            if k.lower() == "referer":
                cleaned.pop(k)
        cleaned["Referer"] = eff_ref

    eff_origin = origin
    if not eff_origin and eff_ref:
        parsed = urlparse(eff_ref)
        if parsed.netloc:
            eff_origin = f"{parsed.scheme or 'https'}://{parsed.netloc}"
    if eff_origin:
        for k in list(cleaned.keys()):
            if k.lower() == "origin":
                cleaned.pop(k)
        cleaned["Origin"] = eff_origin

    if not any(k.lower() == "user-agent" for k in cleaned):
        cleaned["User-Agent"] = DEFAULT_CHROME_USER_AGENT
    return cleaned


def origin_from_url(url: str) -> str:
    """Extract ``scheme://netloc`` origin from a URL, or empty string if invalid."""
    if not url:
        return ""
    parsed = urlparse(url)
    if not parsed.netloc:
        return ""
    return f"{parsed.scheme or 'https'}://{parsed.netloc}"


def origin_referer_from_url(url: str) -> str:
    """Extract ``scheme://netloc/`` origin referer from a URL."""
    origin = origin_from_url(url)
    return f"{origin}/" if origin else ""


def _is_ip_or_local(host: str) -> bool:
    """Return True for localhost or IP literals that do not need DoH lookup."""
    if not host:
        return True
    low = host.lower().strip("[]")
    if low in ("localhost", "127.0.0.1", "::1"):
        return True
    if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", low):
        return True
    return ":" in low


def resolve_doh_ip(domain: str) -> Optional[str]:
    """
    Resolve a hostname via Cloudflare DNS-over-HTTPS (1.1.1.1), reusing any
    already-loaded ``series_detector.resolve_doh_ip`` cache without introducing
    circular module imports.
    """
    if not domain:
        return None
    clean_domain = domain.split(":")[0].strip().lower()
    if _is_ip_or_local(clean_domain):
        return None

    with _DOH_LOCK:
        if clean_domain in _DOH_CACHE:
            return _DOH_CACHE[clean_domain]

    sd_mod = sys.modules.get("series_detector")
    if sd_mod is not None and hasattr(sd_mod, "resolve_doh_ip"):
        try:
            ip = sd_mod.resolve_doh_ip(clean_domain)
            if ip:
                with _DOH_LOCK:
                    _DOH_CACHE[clean_domain] = ip
            return ip
        except Exception:
            pass

    try:
        from curl_cffi import requests as c_requests

        doh_endpoints = (
            (f"https://1.1.1.1/dns-query?name={clean_domain}&type=A", {"Accept": "application/dns-json"}),
            (f"https://dns.google/resolve?name={clean_domain}&type=A", {"Accept": "application/dns-json"}),
        )
        for endpoint, doh_headers in doh_endpoints:
            try:
                resp = c_requests.get(endpoint, headers=doh_headers, timeout=3)
                data = resp.json()
                ips = [
                    ans.get("data")
                    for ans in (data.get("Answer") or [])
                    if ans.get("type") == 1 and ans.get("data")
                ]
                if ips:
                    ips.sort(key=lambda addr: (0 if addr.startswith("104.") else 1, addr))
                    chosen = ips[0]
                    with _DOH_LOCK:
                        _DOH_CACHE[clean_domain] = chosen
                    return chosen
            except Exception:
                continue
    except Exception:
        pass
    return None


def _get_domain_cookies(host: str) -> Dict[str, str]:
    """Merge local adapter cookies with any loaded ``series_detector`` cookies."""
    merged: Dict[str, str] = {}
    sd_mod = sys.modules.get("series_detector")
    if sd_mod is not None and hasattr(sd_mod, "_domain_cookies"):
        lock = getattr(sd_mod, "_COOKIE_LOCK", None)
        try:
            if hasattr(sd_mod, "_load_domain_cookies"):
                sd_mod._load_domain_cookies()
            if lock:
                with lock:
                    snapshot = dict(sd_mod._domain_cookies)
            else:
                snapshot = dict(sd_mod._domain_cookies)
            for dom, cks in snapshot.items():
                if host == dom or host.endswith("." + dom):
                    if isinstance(cks, dict):
                        merged.update(cks)
        except Exception:
            pass
    with _COOKIE_LOCK:
        for dom, cks in _SITE_COOKIES.items():
            if host == dom or host.endswith("." + dom):
                merged.update(cks)
    return merged


def _store_domain_cookies(host: str, cookies: Dict[str, str]) -> None:
    """Persist response cookies in memory and sync to ``series_detector`` if loaded."""
    if not host or not cookies:
        return
    with _COOKIE_LOCK:
        _SITE_COOKIES.setdefault(host, {}).update(cookies)
    sd_mod = sys.modules.get("series_detector")
    if sd_mod is not None and hasattr(sd_mod, "_domain_cookies"):
        lock = getattr(sd_mod, "_COOKIE_LOCK", None)
        try:
            if lock:
                with lock:
                    sd_mod._domain_cookies.setdefault(host, {}).update(cookies)
            else:
                sd_mod._domain_cookies.setdefault(host, {}).update(cookies)
            if hasattr(sd_mod, "_save_domain_cookies"):
                sd_mod._save_domain_cookies()
        except Exception:
            pass


def http_get(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    cookies: Optional[Dict[str, str]] = None,
    timeout: float = 12.0,
    allow_redirects: bool = True,
    use_doh: bool = True,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[HttpResponse]:
    """
    Perform an HTTP GET with ``curl_cffi`` Chrome TLS impersonation and DoH
    resolution, falling back to ``urllib.request`` if ``curl_cffi`` is missing.
    Returns ``None`` on cancellation or transport failure.
    """
    if not url or (cancel_event and cancel_event.is_set()):
        return None

    _set_last_http_error("")
    parsed = urlparse(url)
    host = (parsed.netloc or "").split(":")[0].lower()
    port = parsed.port or (443 if (parsed.scheme or "https").lower() == "https" else 80)

    req_headers = sanitize_headers(headers)
    merged_cookies = _get_domain_cookies(host)
    if cookies:
        merged_cookies.update(cookies)

    try:
        from curl_cffi import requests as c_requests
        from curl_cffi.curl import CurlOpt

        curl_opts: Dict[Any, Any] = {}
        if use_doh and host:
            dip = resolve_doh_ip(host)
            if dip:
                curl_opts[CurlOpt.RESOLVE] = [f"{host}:{port}:{dip}"]

        def _do_cffi(opts: Dict[Any, Any]):
            kwargs: Dict[str, Any] = {
                "headers": req_headers,
                "cookies": merged_cookies or None,
                "impersonate": "chrome",
                "timeout": timeout,
                "allow_redirects": allow_redirects,
            }
            if opts:
                kwargs["curl_options"] = opts
            return c_requests.get(url, **kwargs)

        resp = None
        last_exc: Optional[Exception] = None
        attempt_opts = [curl_opts, {}] if curl_opts else [{}, {}]
        for idx, opts in enumerate(attempt_opts):
            if cancel_event and cancel_event.is_set():
                return None
            try:
                candidate = _do_cffi(opts)
                code = int(getattr(candidate, "status_code", 0) or 0)
                if candidate is not None:
                    resp = candidate
                    if code != 200:
                        _set_last_http_error(f"HTTP {code} from {url}")
                    # Retry once (without DoH pinning if applicable) on edge/challenge transient status
                    if (code in (403, 429) or code >= 500) and idx < len(attempt_opts) - 1:
                        continue
                    break
            except Exception as exc:
                last_exc = exc
                _set_last_http_error(f"curl_cffi {type(exc).__name__}: {exc}")
                if idx < len(attempt_opts) - 1:
                    continue

        if resp is None and last_exc is not None:
            resp = None

        if resp is not None:
            resp_cookies: Dict[str, str] = {}
            raw_cks = getattr(resp, "cookies", None)
            if raw_cks:
                try:
                    resp_cookies = raw_cks.get_dict() if hasattr(raw_cks, "get_dict") else dict(raw_cks)
                except Exception:
                    resp_cookies = {}
            if resp_cookies and host:
                _store_domain_cookies(host, resp_cookies)

            resp_headers_raw = getattr(resp, "headers", None) or {}
            resp_headers = {str(k): str(v) for k, v in dict(resp_headers_raw).items()}
            resp_text = getattr(resp, "text", None)
            if resp_text is None:
                # Some simple test doubles implement .json() without .text
                try:
                    resp_text = json.dumps(resp.json())
                except Exception:
                    resp_text = ""

            code_val = int(getattr(resp, "status_code", 0) or 0)
            if code_val == 200:
                _set_last_http_error("")
            return HttpResponse(
                status_code=code_val,
                text=str(resp_text),
                headers=resp_headers,
                url=str(getattr(resp, "url", None) or url),
                cookies=resp_cookies,
            )
    except ImportError:
        pass
    except Exception as exc:
        _set_last_http_error(f"curl_cffi {type(exc).__name__}: {exc}")

    # Standard-library urllib fallback when curl_cffi is not installed or transport failed
    try:
        fb_headers = dict(req_headers)
        if merged_cookies and not any(k.lower() == "cookie" for k in fb_headers):
            fb_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in merged_cookies.items())
        req = urllib.request.Request(url, headers=fb_headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", errors="replace")
            status_val = int(getattr(r, "status", 200))
            if status_val == 200:
                _set_last_http_error("")
            else:
                _set_last_http_error(f"HTTP {status_val} from {url}")
            return HttpResponse(
                status_code=status_val,
                text=body,
                headers={str(k): str(v) for k, v in r.headers.items()},
                url=str(r.geturl() or url),
            )
    except Exception as exc:
        prev = get_last_http_error()
        err_msg = f"urllib {type(exc).__name__}: {exc}"
        _set_last_http_error(f"{prev}; {err_msg}" if prev else err_msg)
        return None


def http_get_json(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 12.0,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[Any]:
    """Fetch a URL and parse JSON when HTTP 200 OK is returned."""
    req_headers = dict(headers or {})
    if not any(k.lower() == "accept" for k in req_headers):
        req_headers["Accept"] = "application/json, text/plain, */*"
    resp = http_get(url, headers=req_headers, timeout=timeout, cancel_event=cancel_event)
    if not resp or resp.status_code != 200 or not resp.text:
        return None
    try:
        return json.loads(resp.text)
    except Exception:
        return None


def make_soup(raw_html: str) -> BeautifulSoup:
    """Create a BeautifulSoup document preferring ``lxml`` with ``html.parser`` fallback."""
    try:
        return BeautifulSoup(raw_html, "lxml")
    except Exception:
        return BeautifulSoup(raw_html, "html.parser")


_NON_SUB_TOKENS = (
    "thumbnail",
    "thumbnails",
    "storyboard",
    "sprite",
    "sprites",
    "preview",
    "trickplay",
    ".bif",
    "chapters",
    "metadata",
)
_SUB_LANG_MAP = (
    ("en", "English", ("en", "eng", "english", "en-us", "en-gb", "en-orig")),
    ("id", "Indonesian", ("id", "ind", "indo", "indonesian", "bahasa")),
    ("es", "Spanish", ("es", "spa", "esp", "spanish", "espanol", "lat")),
    ("fr", "French", ("fr", "fra", "fre", "french", "francais")),
    ("de", "German", ("de", "deu", "ger", "german", "deutsch")),
    ("pt", "Portuguese", ("pt", "por", "pt-br", "portuguese", "portugues")),
    ("ar", "Arabic", ("ar", "ara", "arab", "arabic")),
    ("th", "Thai", ("th", "tha", "thai")),
    ("vi", "Vietnamese", ("vi", "vie", "viet", "vietnamese")),
    ("ja", "Japanese", ("ja", "jpn", "jp", "japanese")),
    ("ko", "Korean", ("ko", "kor", "kr", "korean")),
    ("zh", "Chinese", ("zh", "chi", "zho", "zh-cn", "zh-tw", "chinese")),
    ("hi", "Hindi", ("hi", "hin", "hindi")),
    ("it", "Italian", ("it", "ita", "italian", "italiano")),
    ("ru", "Russian", ("ru", "rus", "russian")),
    ("tr", "Turkish", ("tr", "tur", "turkish")),
    ("pl", "Polish", ("pl", "pol", "polish")),
    ("nl", "Dutch", ("nl", "nld", "dut", "dutch")),
    ("ms", "Malay", ("ms", "msa", "may", "malay")),
    ("fil", "Filipino", ("fil", "tl", "tgl", "filipino", "tagalog")),
)


def get_token_ip_version(stream_url: str) -> Optional[int]:
    """Inspect JWT ``token=`` query parameter to detect IPv4 (4) or IPv6 (6) binding."""
    if not stream_url or "token=" not in stream_url:
        return None
    try:
        token_part = stream_url.split("token=", 1)[1].split("&", 1)[0]
        parts = token_part.split(".")
        if len(parts) >= 2 and parts[1]:
            payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(payload_b64))
            cidr = str(payload.get("ip_cidr") or payload.get("ip") or "")
            if ":" in cidr:
                return 6
            if "." in cidr:
                return 4
    except Exception:
        pass
    return None


def is_non_subtitle(url: str, label: str = "", kind: str = "") -> bool:
    """Return True if a track is a storyboard/thumbnail/chapters track rather than captions."""
    if (kind or "").strip().lower() in ("thumbnails", "thumbnail", "metadata", "chapters"):
        return True
    combined = f"{url or ''} {label or ''}".lower()
    return any(tok in combined for tok in _NON_SUB_TOKENS)


def normalize_subtitle_lang_label(
    url: str = "",
    raw_lang: str = "",
    raw_label: str = "",
) -> Tuple[str, str]:
    """Normalize subtitle ISO language code and human-readable label."""
    lbl = (raw_label or "").strip()
    lang = (raw_lang or "").strip().lower().replace("_", "-")
    lbl_low = lbl.lower()

    if lang:
        base = lang.split("-")[0]
        for code, default_lbl, aliases in _SUB_LANG_MAP:
            if lang in aliases or base == code:
                return code, (lbl or default_lbl)
    if lbl_low:
        for code, default_lbl, aliases in _SUB_LANG_MAP:
            if lbl_low == code or lbl_low in aliases or default_lbl.lower() in lbl_low:
                return code, lbl
    url_low = (url or "").split("#", 1)[0].lower()
    for code, default_lbl, aliases in _SUB_LANG_MAP:
        for alias in aliases:
            if re.search(rf"(?:^|[/_.\-=&?]){re.escape(alias)}(?:[/_.\-=&?]|$)", url_low):
                return code, (lbl or default_lbl)
    if lang:
        return lang[:3], (lbl or lang.upper())
    if lbl:
        return lbl_low[:3], lbl
    return "en", "English"


def merge_subtitle_entry(subs: List[Dict[str, Any]], entry: Dict[str, Any]) -> None:
    """Insert or enrich a subtitle entry in ``subs`` deduplicated by URL."""
    url = entry.get("url")
    if not url or str(url).lower().startswith(("blob:", "data:")):
        return
    existing = next((item for item in subs if item.get("url") == url), None)
    if existing:
        for k in ("label", "lang", "referer", "headers", "content"):
            if entry.get(k) and not existing.get(k):
                existing[k] = entry[k]
        if entry.get("default"):
            existing["default"] = True
        if entry.get("forced"):
            existing["forced"] = True
    else:
        subs.append(entry)


def extract_subtitles_from_m3u8(
    manifest_text: str,
    manifest_url: str,
    embed_referer: str,
    cdn_headers: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Parse ``#EXT-X-MEDIA:TYPE=SUBTITLES`` entries from an HLS master playlist."""
    if not manifest_text or "#EXT-X-MEDIA" not in manifest_text:
        return []
    subs: List[Dict[str, Any]] = []
    attr_re = re.compile(r'([A-Z0-9-]+)=("([^"]*)"|([^,\s]*))')
    for line in manifest_text.splitlines():
        s = line.strip()
        if not s.startswith("#EXT-X-MEDIA:"):
            continue
        attrs: Dict[str, str] = {}
        for m in attr_re.finditer(s[len("#EXT-X-MEDIA:"):]):
            attrs[m.group(1).upper()] = m.group(3) if m.group(3) is not None else (m.group(4) or "")
        if attrs.get("TYPE", "").upper() != "SUBTITLES":
            continue
        raw_uri = (attrs.get("URI") or "").strip()
        if not raw_uri:
            continue
        abs_uri = urljoin(manifest_url, raw_uri)
        raw_name = attrs.get("NAME") or ""
        raw_lang = attrs.get("LANGUAGE") or ""
        if is_non_subtitle(abs_uri, raw_name):
            continue
        lang, label = normalize_subtitle_lang_label(abs_uri, raw_lang, raw_name)
        is_forced = attrs.get("FORCED", "").upper() == "YES"
        is_def = attrs.get("DEFAULT", "").upper() == "YES" or (lang == "en" and not is_forced)
        merge_subtitle_entry(
            subs,
            {
                "url": abs_uri,
                "lang": lang,
                "label": label,
                "default": is_def,
                "forced": is_forced,
                "referer": embed_referer,
                "headers": dict(cdn_headers),
            },
        )
    return subs


def detect_non_brave_channel() -> Optional[str]:
    """Select Chrome or Edge Playwright channel via ``browser_launcher``, never Brave."""
    try:
        from browser_launcher import find_browser_executable

        if find_browser_executable("chrome"):
            return "chrome"
        if find_browser_executable("edge"):
            return "msedge"
    except Exception:
        pass
    return None


class SiteAdapter(ABC):
    """
    Abstract base adapter contract for site-specific discovery, analysis, stream
    extraction, update checking, schedule fetching, and health checks.
    """

    site_id: str = ""
    display_name: str = ""
    base_url: str = ""
    domains: Sequence[str] = ()
    ad_blocklist: Sequence[str] = ()

    def can_handle(self, url: str) -> bool:
        """Return True if ``url`` targets one of this adapter's supported domains."""
        if not url or not isinstance(url, str):
            return False
        try:
            parsed = urlparse(url.strip())
            if parsed.scheme and parsed.scheme.lower() not in ("http", "https"):
                return False
            host = (parsed.netloc or "").split(":")[0].lower().strip(".")
            if not host:
                return False
            for dom in self.domains:
                d = str(dom or "").split(":")[0].lower().strip(".")
                if not d:
                    continue
                if host == d or host.endswith("." + d):
                    return True
        except Exception:
            return False
        return False

    @abstractmethod
    def search(self, query: str) -> List[Dict[str, Any]]:
        """Search series on the site by keyword."""

    @abstractmethod
    def analyze_series(
        self,
        url_or_query: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> SeriesAnalysis:
        """Analyze a series URL, episode URL, or keyword into a ``SeriesAnalysis``."""

    @abstractmethod
    def get_episode_servers(
        self,
        episode_url: str,
        episode_id: Optional[str] = None,
    ) -> List[ServerOption]:
        """Return ranked available embed server options for an episode."""

    @abstractmethod
    def resolve_stream(
        self,
        episode_url: str,
        audio_pref: str = "sub",
        episode_id: Optional[str] = None,
        browser_mode: str = "auto",
        timeout: int = 35,
        custom_headers: Optional[Dict[str, str]] = None,
        cookie_file: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[ResolvedStream]:
        """Resolve an episode page to a playable stream manifest and headers."""

    @abstractmethod
    def check_new_episodes(
        self,
        anime_id: str,
        known_episode_numbers: Iterable[int],
        series_url: str = "",
    ) -> List[EpisodeInfo]:
        """Return newly released episodes not present in ``known_episode_numbers``."""

    def get_schedule(
        self,
        date_str: Optional[str] = None,
        tz_offset: int = -330,
    ) -> List[Dict[str, Any]]:
        """Return scheduled airing entries for the given date (default empty list)."""
        return []

    @abstractmethod
    def check_health(self) -> SiteHealth:
        """Probe site reachability, cache headers, and anti-bot/CAPTCHA posture."""


class SiteRegistry:
    """Thread-safe registry mapping site IDs and URLs to ``SiteAdapter`` instances."""

    _lock = threading.RLock()
    _adapters: Dict[str, SiteAdapter] = {}

    @classmethod
    def register(cls, adapter: SiteAdapter, replace: bool = True) -> SiteAdapter:
        """Register a ``SiteAdapter`` instance under its ``site_id``."""
        if not isinstance(adapter, SiteAdapter):
            raise TypeError(f"Expected SiteAdapter instance, got {type(adapter).__name__}")
        site_id = (getattr(adapter, "site_id", "") or "").strip()
        if not site_id:
            raise ValueError("SiteAdapter must define a non-empty site_id")
        with cls._lock:
            if not replace and site_id in cls._adapters:
                return cls._adapters[site_id]
            cls._adapters[site_id] = adapter
        return adapter

    @classmethod
    def unregister(cls, site_id: str) -> bool:
        """Remove an adapter by ``site_id``. Returns True if it existed."""
        with cls._lock:
            return cls._adapters.pop(site_id, None) is not None

    @classmethod
    def get_adapter(cls, site_id: str) -> Optional[SiteAdapter]:
        """Look up a registered adapter by its ``site_id``."""
        if not site_id:
            return None
        with cls._lock:
            return cls._adapters.get(site_id.strip())

    @classmethod
    def get_adapter_for_url(cls, url: str) -> Optional[SiteAdapter]:
        """Return the first registered adapter whose ``can_handle(url)`` is True."""
        if not url or not isinstance(url, str):
            return None
        with cls._lock:
            adapters = list(cls._adapters.values())
        for adapter in adapters:
            try:
                if adapter.can_handle(url):
                    return adapter
            except Exception:
                continue
        return None

    @classmethod
    def list_adapters(cls) -> List[SiteAdapter]:
        """Return all registered ``SiteAdapter`` instances."""
        with cls._lock:
            return list(cls._adapters.values())
