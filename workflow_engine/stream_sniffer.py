"""
Universal Stream Sniffer
Extracts .m3u8 / .mpd / media stream URLs and required headers from ANY
arbitrary streaming webpage using a lightweight headless browser.
"""

import os
import re
import time
import json
import base64
import threading
from typing import Optional, Dict, Any, List, Tuple

# Limit concurrent browser instances to 1 to eliminate RAM exhaustion, CPU contention, and Cloudflare concurrency flags
try:
    from browser_launcher import _BROWSER_SEMAPHORE as _SNIFFER_SEMAPHORE
except Exception:
    _SNIFFER_SEMAPHORE = threading.Semaphore(1)


def get_token_ip_version(stream_url: str) -> Optional[int]:
    """Check if stream URL token is bound to an IPv4 or IPv6 CIDR."""
    if not stream_url or "token=" not in stream_url:
        return None
    try:
        token_part = stream_url.split("token=")[1].split("&")[0]
        parts = token_part.split(".")
        if len(parts) >= 2:
            payload_b64 = parts[1]
            payload_b64 += "=" * ((4 - len(payload_b64) % 4) % 4)
            payload = json.loads(base64.urlsafe_b64decode(payload_b64))
            cidr = payload.get("ip_cidr") or payload.get("ip") or ""
            if ":" in cidr:
                return 6
            elif "." in cidr:
                return 4
    except Exception:
        pass
    return None


def is_browser_sniffer_available() -> bool:
    """Check if Playwright is installed for browser-based stream sniffing."""
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


def is_sniffer_available() -> bool:
    """Check if stream sniffing (Playwright browser or curl_cffi HTTP extractor) is ready."""
    if is_browser_sniffer_available():
        return True
    try:
        import curl_cffi  # noqa: F401
        return True
    except ImportError:
        return False


_browser_channel_cache: Optional[str] = None
_browser_channel_resolved: bool = False


def _find_browser_channel() -> Optional[str]:
    """Find an available Chromium browser channel on the system (Chrome, Edge, or None)."""
    global _browser_channel_cache, _browser_channel_resolved
    if _browser_channel_resolved:
        return _browser_channel_cache

    result = None
    try:
        from browser_launcher import find_browser_executable
        if find_browser_executable("chrome"):
            result = "chrome"
        elif find_browser_executable("edge"):
            result = "msedge"
    except Exception:
        pass

    _browser_channel_cache = result
    _browser_channel_resolved = True
    return result


_SITE_NAMES = r'(?:Aniwatch|HiAnime|9anime|Gogoanime|Zoro|KissAnime|Flixtor|Cineb)'
_LEADING_WATCH_RE = re.compile(r'^(?:Watch\s+)', re.I)
_SITE_SUFFIX_RE = re.compile(
    rf'\s*[|\-–—:]\s*(?:Watch\s+(?:on|at)\s+)?(?:{_SITE_NAMES}|Watch Free|Watch Online|Streaming|Full HD|English Sub|Sub & Dub).*$',
    re.I
)
_TRAILING_ON_SITE_RE = re.compile(
    rf'\s+(?:Online Free|Free Online|Online HD|in HD|TV Online)?\s*(?:on\s+{_SITE_NAMES}(?:\.[a-z]+)?)?\s*$',
    re.I
)
_FREE_PHRASES_RE = re.compile(r'\b(?:Online Free|Free Online|Online HD|in HD|TV Online)\b', re.I)
_TRAILING_HD_RE = re.compile(r'\s+HD\s*$', re.I)
_MULTI_SPACE_RE = re.compile(r'\s+')

_AD_BLOCKLIST = (
    "google-analytics", "doubleclick", "adservice", "popads",
    "clarity.ms", "adnxs", "taboola", "outbrain", "scorecardresearch",
    "jwpltx.com", "/ads/", "/ad/"
)

_DIRECT_VIDEO_EXTS = (".mp4", ".webm", ".m4v")
_SEGMENT_EXTS = (
    ".ts", ".m4s", ".aac", ".key", ".vtt", ".srt", ".css", ".js",
    ".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".ico", ".bmp",
    ".woff", ".woff2"
)
_STREAM_URL_RE = re.compile(r'https?://[^\s\'"<>\\]+?(?:\.m3u8|\.mpd|master\.txt)(?:[?#][^\s\'"<>\\]*)?', re.I)


def _classify_stream_url(url: str) -> Optional[int]:
    """
    Classify a candidate URL as a media stream and return its priority (lower is better),
    or None if the URL is not a stream manifest/video.
    Priority: 1 = master/playlist m3u8, 2 = variant m3u8/HLS, 3 = mpd/DASH, 4 = direct video, 8 = audio/sub m3u8.
    """
    if not url or not isinstance(url, str):
        return None
    lower_url = url.lower().strip()
    if not lower_url.startswith(("http://", "https://")):
        return None
    if any(bad in lower_url for bad in _AD_BLOCKLIST):
        return None

    path_part = lower_url.split("#", 1)[0].split("?", 1)[0]
    if any(path_part.endswith(ext) for ext in _SEGMENT_EXTS):
        return None

    is_m3u8 = (
        ".m3u8" in lower_url
        or path_part.endswith(".m3u")
        or "master.txt" in lower_url
        or ("/hls3/" in lower_url and any(x in lower_url for x in [".txt", ".m3u8", ".urlset"]))
        or any(q in lower_url for q in ("format=m3u8", "type=m3u8", "type=hls", "mime=application/x-mpegurl"))
    )
    is_mpd = ".mpd" in lower_url or "format=mpd" in lower_url or "type=dash" in lower_url
    is_direct_video = any(
        path_part.endswith(ext) or f"{ext}?" in lower_url or f"{ext}#" in lower_url
        for ext in _DIRECT_VIDEO_EXTS
    ) or "mime=video/mp4" in lower_url or "mime=video/webm" in lower_url

    if is_m3u8:
        if "master.m3u8" in lower_url or "playlist.m3u8" in lower_url or "master.txt" in lower_url:
            return 1
        tail_and_query = "/".join(path_part.split("/")[-2:]) + ("?" + lower_url.split("?", 1)[1] if "?" in lower_url else "")
        if any(tag in tail_and_query for tag in ("audio", "sound", "sub", "caption")):
            return 8
        return 2
    if is_mpd:
        return 3
    if is_direct_video:
        return 4
    return None


def _origin_referer_for_cross_origin(stream_url: str, source_url: str) -> str:
    """
    Return origin-only Referer (e.g. 'https://embed.host/') when stream_url is cross-origin
    relative to source_url, matching Chromium's strict-origin-when-cross-origin default.
    """
    if not source_url:
        return source_url
    try:
        from urllib.parse import urlparse
        ps = urlparse(stream_url or "")
        pr = urlparse(source_url)
        s_host = (ps.netloc or "").split(":")[0].lower()
        r_host = (pr.netloc or "").split(":")[0].lower()
        if s_host and r_host and s_host != r_host:
            return f"{pr.scheme or 'https'}://{pr.netloc}/"
    except Exception:
        pass
    return source_url


def _extract_streams_from_json(
    data: Any,
    referer: str,
    headers: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Recursively scan JSON API payloads for embedded .m3u8 / .mpd / direct video stream URLs."""
    found: List[Dict[str, Any]] = []
    seen: set = set()

    def _walk(node: Any, hint_hls: bool = False):
        if isinstance(node, dict):
            node_type = str(node.get("type") or node.get("format") or "").lower()
            is_hls_hint = hint_hls or node_type in ("hls", "m3u8", "application/x-mpegurl", "application/vnd.apple.mpegurl")
            for k, v in node.items():
                kl = str(k).lower()
                if isinstance(v, str) and v.startswith(("http://", "https://")):
                    prio = _classify_stream_url(v)
                    if prio is None and (is_hls_hint or kl in ("hls", "m3u8", "manifest", "playlist", "stream_url")):
                        prio = 2
                    if prio is not None and v not in seen:
                        seen.add(v)
                        eff_ref = _origin_referer_for_cross_origin(v, referer)
                        cand_hdrs = {
                            hk: hv for hk, hv in (headers or {}).items()
                            if hk.lower() not in ("referer", "origin", "x-requested-with", "content-type", "content-length")
                        }
                        if eff_ref:
                            cand_hdrs["referer"] = eff_ref
                        cand_hdrs = _sanitize_captured_headers(cand_hdrs, referer=eff_ref)
                        found.append({
                            "url": v,
                            "priority": prio,
                            "referer": eff_ref,
                            "headers": cand_hdrs,
                            "from_network": False,
                        })
                elif isinstance(v, (dict, list)):
                    _walk(v, hint_hls=is_hls_hint or kl in ("sources", "streams", "hls", "files"))
        elif isinstance(node, list):
            for item in node:
                _walk(item, hint_hls=hint_hls)

    _walk(data)
    return found


_SUB_LANG_TABLE: List[Tuple[str, str, Tuple[str, ...]]] = [
    ("en", "English", ("en", "eng", "english", "en-us", "en-gb", "en-orig")),
    ("id", "Indonesian", ("id", "ind", "indo", "indonesian", "bahasa")),
    ("es", "Spanish", ("es", "spa", "esp", "spanish", "espanol", "lat")),
    ("fr", "French", ("fr", "fra", "fre", "french", "francais")),
    ("th", "Thai", ("th", "tha", "thai")),
    ("ar", "Arabic", ("ar", "ara", "arab", "arabic")),
    ("pt", "Portuguese", ("pt", "por", "pt-br", "portuguese", "portugues")),
    ("de", "German", ("de", "deu", "ger", "german", "deutsch")),
    ("it", "Italian", ("it", "ita", "italian", "italiano")),
    ("ru", "Russian", ("ru", "rus", "russian")),
    ("vi", "Vietnamese", ("vi", "vie", "viet", "vietnamese")),
    ("ja", "Japanese", ("ja", "jpn", "jp", "japanese")),
    ("ko", "Korean", ("ko", "kor", "kr", "korean")),
    ("zh", "Chinese", ("zh", "chi", "zho", "zh-cn", "zh-tw", "chinese")),
    ("hi", "Hindi", ("hi", "hin", "hindi")),
    ("tr", "Turkish", ("tr", "tur", "turkish")),
    ("pl", "Polish", ("pl", "pol", "polish")),
    ("nl", "Dutch", ("nl", "nld", "dut", "dutch")),
    ("ms", "Malay", ("ms", "msa", "may", "malay")),
    ("fil", "Filipino", ("fil", "tl", "tgl", "filipino", "tagalog")),
]

_SUB_URL_LANG_PATTERNS: List[Tuple[str, str, re.Pattern]] = [
    (
        code,
        label,
        re.compile(
            r"(?:^|[/_.\-=&?])(?:" + "|".join(re.escape(a) for a in aliases) + r")(?:[/_.\-=&?]|$)",
            re.I,
        ),
    )
    for code, label, aliases in _SUB_LANG_TABLE
]

_NON_SUBTITLE_MARKERS = (
    "thumbnail", "thumbnails", "storyboard", "sprite", "sprites",
    "preview", "trickplay", ".bif", "chapters", "metadata",
)


def _is_thumbnail_or_non_subtitle(url: str, label: str = "", kind: str = "") -> bool:
    """Return True if a track/URL is a storyboard thumbnail, sprite, or metadata track rather than captions."""
    kind_l = (kind or "").strip().lower()
    if kind_l in ("thumbnails", "thumbnail", "metadata", "chapters"):
        return True
    combined = f"{url or ''} {label or ''}".lower()
    return any(tok in combined for tok in _NON_SUBTITLE_MARKERS)


def _infer_subtitle_lang_and_label(
    url: str = "",
    raw_lang: str = "",
    raw_label: str = "",
) -> Tuple[str, str]:
    """Normalize subtitle language code and human-readable label from metadata or URL tokens."""
    lbl_clean = (raw_label or "").strip()
    lang_clean = (raw_lang or "").strip().lower().replace("_", "-")
    lbl_low = lbl_clean.lower()

    # 1. Check explicit language code first
    if lang_clean:
        base_lang = lang_clean.split("-")[0]
        for code, label, aliases in _SUB_LANG_TABLE:
            if lang_clean in aliases or base_lang == code:
                return code, (lbl_clean or label)

    # 2. Check label text
    if lbl_low:
        for code, label, aliases in _SUB_LANG_TABLE:
            if lbl_low == code or lbl_low in aliases or label.lower() in lbl_low:
                return code, lbl_clean

    # 3. Infer from URL path/query token boundaries (avoids false positives like 'index.vtt' -> 'ind')
    url_path = (url or "").split("#", 1)[0]
    for code, label, pat in _SUB_URL_LANG_PATTERNS:
        if pat.search(url_path):
            return code, (lbl_clean or label)

    # 4. Fallback
    if lang_clean:
        return lang_clean[:3], (lbl_clean or lang_clean.upper())
    if lbl_clean:
        return lbl_low[:3], lbl_clean
    return "en", "English"


def _merge_subtitle_entry(
    target_list: List[Dict[str, Any]],
    entry: Dict[str, Any],
) -> None:
    """Insert or enrich a subtitle entry in target_list deduplicated by URL."""
    url = entry.get("url")
    if not url or str(url).lower().startswith(("blob:", "data:")):
        return
    existing = next((s for s in target_list if s.get("url") == url), None)
    if existing:
        if entry.get("label") and existing.get("label") in ("", "English", existing.get("lang")):
            existing["label"] = entry["label"]
        if entry.get("lang") and not existing.get("lang"):
            existing["lang"] = entry["lang"]
        if entry.get("default"):
            existing["default"] = True
        if entry.get("forced"):
            existing["forced"] = True
        if entry.get("referer") and not existing.get("referer"):
            existing["referer"] = entry["referer"]
        if entry.get("headers") and not existing.get("headers"):
            existing["headers"] = entry["headers"]
        if entry.get("content") and not existing.get("content"):
            existing["content"] = entry["content"]
    else:
        target_list.append(entry)


def _extract_subtitles_from_m3u8(
    manifest_text: str,
    manifest_url: str,
    referer: str,
    headers: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Parse #EXT-X-MEDIA:TYPE=SUBTITLES entries from an HLS master playlist."""
    if not manifest_text or "#EXT-X-MEDIA" not in manifest_text:
        return []
    from urllib.parse import urljoin

    subs: List[Dict[str, Any]] = []
    attr_re = re.compile(r'([A-Z0-9-]+)=("([^"]*)"|([^,\s]*))')
    for line in manifest_text.splitlines():
        line_s = line.strip()
        if not line_s.startswith("#EXT-X-MEDIA:"):
            continue
        attrs: Dict[str, str] = {}
        for m in attr_re.finditer(line_s[len("#EXT-X-MEDIA:"):]):
            k = m.group(1).upper()
            v = m.group(3) if m.group(3) is not None else (m.group(4) or "")
            attrs[k] = v
        if attrs.get("TYPE", "").upper() != "SUBTITLES":
            continue
        raw_uri = (attrs.get("URI") or "").strip()
        if not raw_uri:
            continue
        abs_uri = urljoin(manifest_url, raw_uri)
        raw_name = attrs.get("NAME") or ""
        raw_lang = attrs.get("LANGUAGE") or ""
        if _is_thumbnail_or_non_subtitle(abs_uri, raw_name):
            continue
        lang, label = _infer_subtitle_lang_and_label(abs_uri, raw_lang, raw_name)
        is_default = attrs.get("DEFAULT", "").upper() == "YES" or (lang == "en" and attrs.get("FORCED", "").upper() != "YES")
        _merge_subtitle_entry(subs, {
            "url": abs_uri,
            "lang": lang,
            "label": label,
            "default": is_default,
            "forced": attrs.get("FORCED", "").upper() == "YES",
            "referer": referer,
            "headers": headers,
        })
    return subs


def _extract_subtitles_from_json(
    data: Any,
    referer: str,
    headers: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Recursively scan JSON API payloads for subtitle/caption track URLs and metadata."""
    from urllib.parse import urljoin

    found: List[Dict[str, Any]] = []
    sub_exts = (".vtt", ".srt", ".ass", ".ssa")
    sub_hints = ("sub", "caption", "/subs/", "/subtitles/")

    def _is_sub_url(u: str, in_sub_container: bool = False) -> bool:
        ul = u.lower().split("#", 1)[0]
        path_only = ul.split("?", 1)[0]
        if any(path_only.endswith(ext) or ext in ul for ext in sub_exts):
            return True
        if in_sub_container and any(h in ul for h in sub_hints):
            return True
        return False

    def _resolve(u: str) -> str:
        u = u.strip()
        if u.startswith(("http://", "https://")):
            return u
        if referer and referer.startswith(("http://", "https://")) and (u.startswith("/") or any(ext in u.lower() for ext in sub_exts)):
            return urljoin(referer, u)
        return u

    def _walk(node: Any, in_sub_container: bool = False):
        if isinstance(node, dict):
            tr_url = node.get("file") or node.get("src") or node.get("url") or node.get("link")
            tr_kind = str(node.get("kind") or node.get("type") or "")
            tr_lbl = str(node.get("label") or node.get("name") or node.get("title") or "")
            tr_lang = str(node.get("lang") or node.get("language") or node.get("srclang") or "")
            if isinstance(tr_url, str) and tr_url.strip():
                abs_url = _resolve(tr_url)
                if abs_url.startswith(("http://", "https://")) and not _is_thumbnail_or_non_subtitle(abs_url, tr_lbl, tr_kind):
                    if tr_kind.lower() in ("captions", "subtitles", "subtitle") or _is_sub_url(abs_url, in_sub_container):
                        lang, label = _infer_subtitle_lang_and_label(abs_url, tr_lang, tr_lbl)
                        is_def = bool(node.get("default", False)) or (lang == "en")
                        _merge_subtitle_entry(found, {
                            "url": abs_url,
                            "lang": lang,
                            "label": label,
                            "default": is_def,
                            "referer": referer,
                            "headers": headers,
                        })

            for k, v in node.items():
                kl = str(k).lower()
                child_sub = in_sub_container or kl in ("tracks", "subtitles", "captions", "subs", "texttracks", "text_tracks")
                if isinstance(v, (dict, list)):
                    _walk(v, in_sub_container=child_sub)
                elif isinstance(v, str) and child_sub and v.strip():
                    abs_url = _resolve(v)
                    if abs_url.startswith(("http://", "https://")) and not _is_thumbnail_or_non_subtitle(abs_url, kl):
                        if _is_sub_url(abs_url, True):
                            lang, label = _infer_subtitle_lang_and_label(abs_url)
                            _merge_subtitle_entry(found, {
                                "url": abs_url,
                                "lang": lang,
                                "label": label,
                                "default": (lang == "en"),
                                "referer": referer,
                                "headers": headers,
                            })
        elif isinstance(node, list):
            for item in node:
                _walk(item, in_sub_container=in_sub_container)

    _walk(data)
    return found


def clean_page_title(title: str) -> str:
    """Clean common website suffixes and prefixes from a page title for file naming."""
    if not title:
        return ""
    t = _LEADING_WATCH_RE.sub('', title)
    t = _SITE_SUFFIX_RE.sub('', t)
    t = _TRAILING_ON_SITE_RE.sub('', t)
    t = _FREE_PHRASES_RE.sub('', t)
    t = _TRAILING_HD_RE.sub('', t)
    t = re.sub(r'[\ufffd\u2022\u00b7]', '-', t)
    t = _MULTI_SPACE_RE.sub(' ', t).strip(' -')
    return t or title.strip()


def _resolve_vidsrc_player_url(page_url: str) -> Optional[Tuple[str, str]]:
    """Directly resolve clean player embed URL for FlixHub / Vidsrc-backed streaming sites to bypass nested ad iframes."""
    try:
        from urllib.parse import urlparse, parse_qs
        p = urlparse(page_url)
        domain = p.netloc.split(':')[0].lower()
        if 'flixhub' not in domain and 'vidsrc' not in domain:
            return None

        from curl_cffi import requests as c_requests
        from series_detector import resolve_doh_ip, _domain_cookies, _load_domain_cookies
        from curl_cffi.curl import CurlOpt

        def _cffi_get(req_url: str, **kwargs):
            last_err = None
            for attempt in range(3):
                try:
                    return c_requests.get(req_url, impersonate="chrome", timeout=8, **kwargs)
                except Exception as exc:
                    last_err = exc
                    if attempt < 2:
                        time.sleep(0.35 * (attempt + 1))
            if last_err:
                raise last_err
            return None

        _load_domain_cookies()
        doh_ip = resolve_doh_ip(domain)
        c_opts = {CurlOpt.RESOLVE: [f"{domain}:443:{doh_ip}"]} if doh_ip else {}
        cookies = _domain_cookies.get(domain, {})

        vidsrc_embed = None
        s = "1"
        e = "1"
        if "flixhub" in domain:
            qs = parse_qs(p.query)
            s = qs.get("s", ["1"])[0]
            e = qs.get("e", ["1"])[0]
            x_req = qs.get("x", ["0"])[0]
            segments = [seg for seg in p.path.strip("/").split("/") if seg]
            slug = segments[-1] if segments else ""
            t = "tv" if ("tv-" in slug or "s=" in p.query) else "movie"
            x_candidates = [x_req] if x_req == "0" else [x_req, "0"]
            for x_val in x_candidates:
                api_go_url = f"https://{domain}/api/go?t={t}&slug={slug}&x={x_val}&s={s}&e={e}"
                try:
                    r_go = _cffi_get(api_go_url, cookies=cookies, curl_options=c_opts)
                    m_url = re.search(r'url=([^\s"\'\>]+)', r_go.text)
                    if m_url:
                        cand = m_url.group(1).replace("&amp;", "&")
                        if re.search(r"/embed/(tv|movie)/(\d+)", cand):
                            vidsrc_embed = cand
                            break
                except Exception:
                    continue
        else:
            vidsrc_embed = page_url

        if not vidsrc_embed:
            return None

        m_id = re.search(r"/embed/(tv|movie)/(\d+)", vidsrc_embed)
        if not m_id:
            return None
        media_type, media_id = m_id.group(1), m_id.group(2)

        h_vs = "vsembed.ru"
        hip_vs = resolve_doh_ip(h_vs)
        c_opts_vs = {CurlOpt.RESOLVE: [f"{h_vs}:443:{hip_vs}"]} if hip_vs else {}
        vs_api = f"https://vsembed.ru/vs_src.php?type={media_type}&id={media_id}&season={s}&episode={e}"
        ref_header = f"https://vsembed.ru/embed/{media_type}/{media_id}-{s}" if media_type == "tv" else f"https://vsembed.ru/embed/{media_type}/{media_id}"
        r_vs = _cffi_get(vs_api, curl_options=c_opts_vs, headers={"Referer": ref_header})
        if r_vs.status_code != 200:
            return None
        src_url = r_vs.json().get("src")
        if not src_url:
            return None

        h_sc = urlparse(src_url).netloc.split(':')[0] or "stellarconductornexus.com"
        hip_sc = resolve_doh_ip(h_sc)
        c_opts_sc = {CurlOpt.RESOLVE: [f"{h_sc}:443:{hip_sc}"]} if hip_sc else {}
        r_sc = _cffi_get(src_url, curl_options=c_opts_sc, headers={"Referer": "https://vsembed.ru/"})
        m_cfg = re.search(r"window\.CFG\s*=\s*(\{.*?\});", r_sc.text)
        if m_cfg:
            cfg = json.loads(m_cfg.group(1))
            player_path = cfg.get("playerUrl")
            if player_path:
                base_origin = f"{urlparse(src_url).scheme or 'https'}://{h_sc}"
                full_player = player_path if player_path.startswith("http") else f"{base_origin}{player_path}"
                return full_player, src_url
    except Exception:
        pass
    return None


def _resolve_netout_stream(page_url: str) -> Optional[Dict[str, Any]]:
    """Directly resolve clean stream manifest and metadata for netout.pages.dev / vidout.pages.dev."""
    try:
        from urllib.parse import urlparse, parse_qs
        import urllib.request
        p = urlparse(page_url)
        domain = p.netloc.split(':')[0].lower()
        if not any(k in domain for k in ('netout', 'vidout', 'watchout')):
            return None

        path = p.path or ''
        qs = parse_qs(p.query)

        movie_id = None
        series_id = None
        season_num = 1
        episode_num = 1

        # Check for movie patterns
        m_movie = re.search(r'(?:watch/)?movie/(\d+)', path, re.I)
        if m_movie:
            movie_id = m_movie.group(1)
        elif 'movie' in qs and qs['movie'] and qs['movie'][0].isdigit():
            movie_id = qs['movie'][0]

        # Check for TV patterns
        m_tv = re.search(r'(?:watch/)?tv/(\d+)(?:/S(\d+)/E(\d+)|/(\d+)/(\d+))', path, re.I)
        if m_tv:
            g = m_tv.groups()
            series_id = g[0]
            season_num = int(g[1] or g[3] or 1)
            episode_num = int(g[2] or g[4] or 1)
        elif 'tv' in qs and qs['tv'] and qs['tv'][0].isdigit():
            series_id = qs['tv'][0]
            season_num = int(qs.get('s', ['1'])[0]) if qs.get('s', ['1'])[0].isdigit() else 1
            episode_num = int(qs.get('e', ['1'])[0]) if qs.get('e', ['1'])[0].isdigit() else 1

        if not movie_id and not series_id:
            return None

        stream_url = None
        title = ""
        captured_subtitles: List[Dict[str, Any]] = []

        headers = {
            'Referer': 'https://vidout.pages.dev/',
            'Origin': 'https://vidout.pages.dev'
        }

        def _http_get_text(u: str, req_headers: Optional[Dict[str, str]] = None, req_timeout: float = 5.0) -> Optional[str]:
            try:
                from curl_cffi import requests as c_requests
                r = c_requests.get(u, headers=req_headers or {}, impersonate="chrome", timeout=req_timeout)
                if r.status_code == 200:
                    return r.text
            except Exception:
                pass
            try:
                req = urllib.request.Request(u, headers=req_headers or {'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=req_timeout) as r:
                    if r.status == 200:
                        return r.read().decode('utf-8', errors='ignore')
            except Exception:
                pass
            return None

        if movie_id:
            gh_url = f'https://raw.githubusercontent.com/Watchout2025/api/refs/heads/main/hls/movie/{movie_id}'
            raw_key = _http_get_text(gh_url, req_timeout=6.0)
            if raw_key:
                raw_key = raw_key.strip()
                if raw_key.startswith('http'):
                    stream_url = raw_key
                else:
                    stream_url = f'https://watchout.live/#{raw_key}&api=all'

            if not stream_url:
                stream_url = f'https://vidy.st/movie/{movie_id}?autoplay=true'

            # TMDB title
            for tmdb_url in [
                f'https://db.wecollege.net/3/movie/{movie_id}',
                f'https://api.cinewave.qzz.io/api/tmdb?path=/movie/{movie_id}'
            ]:
                txt = _http_get_text(tmdb_url, req_timeout=4.0)
                if txt:
                    try:
                        td = json.loads(txt)
                        t_val = td.get('title') or td.get('original_title')
                        if t_val:
                            title = t_val.strip()
                            break
                    except Exception:
                        pass

        elif series_id:
            gh_url = f'https://raw.githubusercontent.com/Watchout2025/api/refs/heads/main/hls/tv/{series_id}/S{season_num}.json'
            txt = _http_get_text(gh_url, req_timeout=6.0)
            if txt and txt.strip():
                try:
                    ep_map = json.loads(txt)
                    s_u = ep_map.get(str(episode_num)) or ep_map.get(f'E{episode_num}') or ep_map.get(episode_num)
                    if s_u and isinstance(s_u, str):
                        stream_url = s_u.strip()
                except Exception:
                    pass

            if not stream_url:
                stream_url = f'https://vidy.st/tv/{series_id}/{season_num}/{episode_num}?autoplay=true'

            for tmdb_url in [
                f'https://db.wecollege.net/3/tv/{series_id}',
                f'https://api.cinewave.qzz.io/api/tmdb?path=/tv/{series_id}'
            ]:
                txt = _http_get_text(tmdb_url, req_timeout=4.0)
                if txt:
                    try:
                        td = json.loads(txt)
                        s_name = td.get('name') or td.get('original_name') or td.get('title')
                        if s_name:
                            title = f"{s_name.strip()} - S{season_num:02d}E{episode_num:02d}"
                            break
                    except Exception:
                        pass

        # Probe for subtitles if HLS / urlset stream
        if stream_url and '/hls3/' in stream_url:
            m_hls = re.search(r'/([^/]+)/hls3/([^/]+)/([^/]+)/([^/]+)_(?:,|[nhl]/)', stream_url)
            if m_hls:
                srv, prefix, folder_id, file_prefix = m_hls.groups()
                cdn_domains = ['acek-cdn.com', 'dramiyos-cdn.com']
                sub_targets = [
                    ('eng', 'en', 'English'),
                    ('hin', 'hi', 'Hindi'),
                    ('spa', 'es', 'Spanish'),
                    ('fre', 'fr', 'French'),
                    ('ger', 'de', 'German')
                ]
                for code, lang, label in sub_targets:
                    for cdn in cdn_domains:
                        vtt_u = f"https://{srv}.{cdn}/vtt/{prefix}/{folder_id}/{file_prefix}_{code}.vtt"
                        if _http_get_text(vtt_u, req_headers=headers, req_timeout=1.5):
                            captured_subtitles.append({
                                "url": vtt_u,
                                "lang": lang,
                                "label": label,
                                "default": (lang == 'en'),
                                "referer": "https://vidout.pages.dev/",
                                "headers": headers
                            })
                            break

        # Return direct stream info if direct manifest
        if stream_url and any(x in stream_url.lower() for x in ('.txt', '.m3u8', '.mp4', '/hls3/')) and not stream_url.startswith('https://vidy.st'):
            return {
                "stream_url": stream_url,
                "title": title or ("Movie" if movie_id else "Episode"),
                "referer": "https://vidout.pages.dev/",
                "headers": headers,
                "ip_version": get_token_ip_version(stream_url),
                "subtitles": captured_subtitles
            }

        # Otherwise return player URL for sniffer navigation
        if stream_url:
            return {
                "player_nav_url": stream_url,
                "player_nav_referer": "https://netout.pages.dev/",
                "title": title
            }
    except Exception:
        pass
    return None


def _sanitize_captured_headers(raw_headers: Optional[Dict[str, str]], referer: Optional[str] = None) -> Dict[str, str]:
    """Clean Playwright request headers so downstream HTTP clients do not leak HeadlessChrome tokens."""
    cleaned: Dict[str, str] = {}
    for k, v in (raw_headers or {}).items():
        if not k or v is None:
            continue
        kl = k.lower()
        sv = str(v)
        if kl == "user-agent":
            sv = sv.replace("HeadlessChrome/", "Chrome/")
        elif kl == "sec-ch-ua":
            sv = sv.replace('"HeadlessChrome"', '"Google Chrome"')
        cleaned[k] = sv
    eff_ref = referer or cleaned.get("referer") or cleaned.get("Referer")
    if eff_ref:
        if not any(k.lower() == "referer" for k in cleaned):
            cleaned["referer"] = eff_ref
        if not any(k.lower() == "origin" for k in cleaned):
            from urllib.parse import urlparse
            pr = urlparse(eff_ref)
            if pr.netloc:
                cleaned["origin"] = f"{pr.scheme or 'https'}://{pr.netloc}"
    return cleaned


def _apply_audio_pref_to_title(title: str, audio_pref: str, resolved_ref: str = "") -> str:
    """Update misleading SUB labels in scraped page titles when a DUB stream is resolved."""
    if not title:
        return title
    is_dub = (audio_pref or "").lower() == "dub" or bool(re.search(r'(?:/dub\b|category=dub\b)', resolved_ref or "", re.I))
    if not is_dub:
        return title
    if re.search(r'\bEnglish\s+SUB\b', title, re.I):
        return re.sub(r'\bEnglish\s+SUB\b', 'English DUB', title, flags=re.I)
    if re.search(r'\bSUB\b', title, re.I):
        return re.sub(r'\bSUB\b', 'DUB', title, flags=re.I)
    return title


def _resolve_otakuthemes_servers(
    html_text: str,
    page_url: str,
    fetch_fn,
    audio_pref: str = "sub",
) -> List[Tuple[str, str, int]]:
    """Extract sorted server embed URLs from OtakuThemes / HiAnime WordPress episode pages."""
    results: List[Tuple[str, str, int]] = []
    m_rest = re.search(r'"rest_url"\s*:\s*"([^"]+)"', html_text)
    m_post = re.search(r'"post_id"\s*:\s*"?(\d+)"?', html_text)
    if not (m_rest and m_post):
        return results
    rest_url = m_rest.group(1).replace("\\/", "/")
    post_id = m_post.group(1)
    from urllib.parse import urljoin, urlparse
    ep_api = urljoin(rest_url.rstrip("/") + "/", f"episode/servers?episodeId={post_id}")
    res = fetch_fn(ep_api, page_url)
    if not res:
        return results
    raw_json = res[0]
    try:
        payload = json.loads(raw_json)
        srv_html = payload.get("html") or ""
    except Exception:
        srv_html = raw_json
    for m_item in re.finditer(
        r'<div[^>]+class="[^"]*server-item[^"]*"[^>]*>',
        srv_html,
        re.I,
    ):
        tag = m_item.group(0)
        m_hash = re.search(r'data-hash="([^"]+)"', tag, re.I)
        if not m_hash:
            continue
        m_type = re.search(r'data-type="([^"]+)"', tag, re.I)
        m_name = re.search(r'data-server-name="([^"]+)"', tag, re.I)
        s_type = (m_type.group(1) if m_type else "sub").lower()
        s_name = (m_name.group(1) if m_name else "").lower()
        try:
            pad = m_hash.group(1) + "=" * (-len(m_hash.group(1)) % 4)
            embed_url = base64.b64decode(pad).decode("utf-8", errors="ignore").strip()
        except Exception:
            continue
        if not embed_url.startswith(("http://", "https://")):
            continue
        # Rank preferred audio type (sub vs dub) first, and direct window.__P embeds before JS challenge players
        pref = (audio_pref or "sub").lower()
        if pref == "dub":
            rank = (0 if s_type == "dub" else 10)
        else:
            rank = (0 if s_type == "sub" else 10)
        if "zoko" in embed_url.lower() or "fast" in s_name:
            rank += 0
        elif "mega" in embed_url.lower() or "hd-" in s_name:
            rank += 2
        else:
            rank += 4
        if not any(r[0] == embed_url for r in results):
            results.append((embed_url, s_type, rank))
    results.sort(key=lambda x: x[2])
    return results


def _http_sniff_stream(
    page_url: str,
    nav_url: Optional[str] = None,
    nav_referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    cookie_file: Optional[str] = None,
    timeout: float = 10.0,
    preserve_title: str = "",
    audio_pref: str = "sub",
) -> Optional[Dict[str, Any]]:
    """
    Fast, zero-browser HTTP stream extractor using curl_cffi TLS impersonation + DoH.
    Inspects player HTML, embedded JSON/JS, window.__P configs, and 1-hop player iframes
    for .m3u8 / .mpd / direct video streams before escalating to a headless browser.
    """
    try:
        from curl_cffi import requests as c_requests
        from curl_cffi.curl import CurlOpt
        from urllib.parse import urlparse, urljoin
        import html as html_lib
    except ImportError:
        return None

    target = nav_url or page_url
    base_ref = nav_referer or page_url
    found_streams: List[Dict[str, Any]] = []
    found_subs: List[Dict[str, Any]] = []
    captured_cookies: List[Dict[str, Any]] = []
    extracted_title = preserve_title
    cf_blocked = False

    # Load any user Netscape cookie_file or cached domain cookies
    cookie_jar_dict: Dict[str, Dict[str, str]] = {}
    if cookie_file and os.path.isfile(cookie_file):
        try:
            from http.cookiejar import MozillaCookieJar
            mjar = MozillaCookieJar(cookie_file)
            mjar.load(ignore_discard=True, ignore_expires=True)
            for c in mjar:
                dom = (c.domain or "").lstrip(".")
                cookie_jar_dict.setdefault(dom, {})[c.name] = c.value
        except Exception:
            pass

    try:
        import series_detector
        series_detector._load_domain_cookies()
    except Exception:
        series_detector = None

    def _get_cookies_for_host(host: str) -> Dict[str, str]:
        merged: Dict[str, str] = {}
        if series_detector is not None:
            with series_detector._COOKIE_LOCK:
                for d, cks in series_detector._domain_cookies.items():
                    if host == d or host.endswith("." + d):
                        merged.update(cks)
        for d, cks in cookie_jar_dict.items():
            if host == d or host.endswith("." + d):
                merged.update(cks)
        return merged

    def _fetch_html(fetch_url: str, ref: str) -> Optional[Tuple[str, str, Dict[str, str]]]:
        nonlocal cf_blocked
        p = urlparse(fetch_url)
        host = (p.netloc or "").split(":")[0].lower()
        if not host or any(bad in fetch_url.lower() for bad in _AD_BLOCKLIST):
            return None
        curl_opts = {}
        if series_detector is not None:
            try:
                dip = series_detector.resolve_doh_ip(host)
                if dip:
                    curl_opts[CurlOpt.RESOLVE] = [f"{host}:443:{dip}"]
            except Exception:
                pass
        hdrs = dict(custom_headers or {})
        if ref and not any(k.lower() == "referer" for k in hdrs):
            hdrs["Referer"] = ref
        try:
            r = c_requests.get(
                fetch_url,
                headers=hdrs,
                cookies=_get_cookies_for_host(host),
                impersonate="chrome",
                timeout=timeout,
                allow_redirects=True,
                curl_options=curl_opts,
            )
            if hasattr(r, "cookies") and r.cookies:
                ck_dict = r.cookies.get_dict()
                for ck_name, ck_val in ck_dict.items():
                    captured_cookies.append({"name": ck_name, "value": ck_val, "domain": host, "path": "/"})
                if series_detector is not None and ck_dict:
                    with series_detector._COOKIE_LOCK:
                        series_detector._domain_cookies.setdefault(host, {}).update(ck_dict)
                    series_detector._save_domain_cookies()

            if r.status_code in (403, 503):
                low = (r.text or "").lower()
                if any(tok in low for tok in ("just a moment", "cf-turnstile", "attention required", "verify you are human")):
                    cf_blocked = True
                return None
            if r.status_code != 200:
                return None

            ctype = (r.headers.get("content-type") or "").lower()
            final_url = str(r.url or fetch_url)
            if any(ct in ctype for ct in ("video/mp4", "video/webm", "video/x-m4v")):
                found_streams.append({"url": final_url, "priority": 4, "referer": ref, "headers": hdrs})
                return None
            txt = r.text or ""
            stripped = txt.lstrip()
            if stripped.startswith("#EXTM3U") or "<MPD" in stripped[:400]:
                prio = 1 if ("#EXT-X-STREAM-INF" in txt or "<MPD" in stripped[:400]) else 2
                found_streams.append({
                    "url": final_url,
                    "priority": prio,
                    "referer": ref,
                    "headers": hdrs,
                    "manifest_text": txt,
                })
                return None
            return txt, final_url, hdrs
        except Exception:
            return None

    def _scan_html(html_text: str, page_u: str, hdrs: Dict[str, str], depth: int = 0) -> None:
        nonlocal extracted_title
        if not html_text:
            return
        if not extracted_title:
            m_og = re.search(
                r'<meta[^>]+(?:property|name)=["\'](?:og:title|twitter:title)["\'][^>]+content=["\']([^"\']+)["\']',
                html_text,
                re.I,
            )
            m_t = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.I | re.S)
            raw_t = m_og.group(1) if m_og else (m_t.group(1) if m_t else "")
            if raw_t:
                ct = clean_page_title(html_lib.unescape(raw_t))
                if ct and ct.lower() not in ("quick check", "just a moment", "just a moment...", "player", "attention required"):
                    extracted_title = ct

        p_u = urlparse(page_u)
        frame_origin = f"{p_u.scheme or 'https'}://{p_u.netloc}" if p_u.netloc else ""
        frame_hdrs = {"referer": page_u}
        if frame_origin:
            frame_hdrs["origin"] = frame_origin

        # 1. Check window.__P encrypted payload
        m_p = re.search(r'window\.__P\s*=\s*["\']([A-Za-z0-9+/=]+)["\']', html_text)
        if m_p:
            try:
                raw = base64.b64decode(m_p.group(1))
                key = b"otaku-embed-v1"
                xored = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
                p_data = json.loads(xored.decode("utf-8"))
                p_src = p_data.get("src")
                if p_src:
                    # Verify stream URL returns valid manifest/200 OK with embed headers before accepting
                    manifest_txt = None
                    try:
                        p_m = urlparse(p_src)
                        m_host = (p_m.netloc or "").split(":")[0].lower()
                        m_opts = {}
                        if series_detector is not None and m_host:
                            mip = series_detector.resolve_doh_ip(m_host)
                            if mip:
                                m_opts[CurlOpt.RESOLVE] = [f"{m_host}:443:{mip}"]
                        v_hdrs = dict(frame_hdrs)
                        rm = c_requests.get(p_src, headers=v_hdrs, impersonate="chrome", timeout=min(6.0, timeout), allow_redirects=True, curl_options=m_opts)
                        if rm.status_code == 200:
                            rm_txt = rm.text or ""
                            if rm_txt.lstrip().startswith("#EXTM3U") or "<MPD" in rm_txt[:400]:
                                manifest_txt = rm_txt
                    except Exception:
                        pass
                    if manifest_txt is not None or depth == 0:
                        found_streams.append({
                            "url": p_src,
                            "priority": 1,
                            "referer": page_u,
                            "headers": frame_hdrs,
                            "manifest_text": manifest_txt,
                        })
                    if manifest_txt:
                        for m_sub in _extract_subtitles_from_m3u8(manifest_txt, p_src, page_u, frame_hdrs):
                            _merge_subtitle_entry(found_subs, m_sub)
                for sub in p_data.get("subtitles") or []:
                    if sub.get("src"):
                        sub_u = urljoin(page_u, str(sub["src"]).strip())
                        if _is_thumbnail_or_non_subtitle(sub_u, str(sub.get("label") or "")):
                            continue
                        s_lang, s_label = _infer_subtitle_lang_and_label(
                            sub_u, str(sub.get("lang") or ""), str(sub.get("label") or "")
                        )
                        _merge_subtitle_entry(found_subs, {
                            "url": sub_u,
                            "lang": s_lang,
                            "label": s_label,
                            "default": bool(sub.get("default", False) or s_lang == "en"),
                            "referer": page_u,
                            "headers": frame_hdrs,
                        })
            except Exception:
                pass

        # 2. Direct .m3u8 / .mpd / master.txt URLs in HTML/scripts
        for match_url in _STREAM_URL_RE.findall(html_text.replace("\\/", "/")):
            prio = _classify_stream_url(match_url)
            if prio is not None and not any(s["url"] == match_url for s in found_streams):
                found_streams.append({"url": match_url, "priority": prio, "referer": page_u, "headers": frame_hdrs})

        # 3. <video>/<source> and <track> tags
        for src_m in re.finditer(r'<(?:video|source)[^>]+src=["\']([^"\']+)["\']', html_text, re.I):
            cand = urljoin(page_u, html_lib.unescape(src_m.group(1).strip()))
            prio = _classify_stream_url(cand)
            if prio is not None and not any(s["url"] == cand for s in found_streams):
                found_streams.append({"url": cand, "priority": prio, "referer": page_u, "headers": frame_hdrs})
        for tr_m in re.finditer(r'<track\b([^>]+)>', html_text, re.I):
            attrs_str = tr_m.group(1)
            src_a = re.search(r'\bsrc=["\']([^"\']+)["\']', attrs_str, re.I)
            if not src_a:
                continue
            t_u = urljoin(page_u, html_lib.unescape(src_a.group(1).strip()))
            kind_a = re.search(r'\bkind=["\']([^"\']+)["\']', attrs_str, re.I)
            srclang_a = re.search(r'\bsrclang=["\']([^"\']+)["\']', attrs_str, re.I)
            label_a = re.search(r'\blabel=["\']([^"\']+)["\']', attrs_str, re.I)
            t_kind = html_lib.unescape(kind_a.group(1).strip()) if kind_a else ""
            t_lbl_raw = html_lib.unescape(label_a.group(1).strip()) if label_a else ""
            t_lang_raw = html_lib.unescape(srclang_a.group(1).strip()) if srclang_a else ""
            if _is_thumbnail_or_non_subtitle(t_u, t_lbl_raw, t_kind):
                continue
            t_lang, t_label = _infer_subtitle_lang_and_label(t_u, t_lang_raw, t_lbl_raw)
            is_def = bool(re.search(r'\bdefault\b', attrs_str, re.I)) or (t_lang == "en")
            _merge_subtitle_entry(found_subs, {
                "url": t_u,
                "lang": t_lang,
                "label": t_label,
                "default": is_def,
                "referer": page_u,
                "headers": frame_hdrs,
            })

        # 4. OtakuThemes / HiAnime REST server resolution (zero-browser)
        if depth == 0 and not any(s["priority"] <= 3 for s in found_streams):
            for embed_u, _s_type, _rank in _resolve_otakuthemes_servers(html_text, page_u, _fetch_html, audio_pref=audio_pref)[:4]:
                res_srv = _fetch_html(embed_u, page_u)
                if res_srv:
                    _scan_html(res_srv[0], res_srv[1], res_srv[2], depth=depth + 1)
                if any(s["priority"] <= 2 for s in found_streams):
                    break

        # 5. Follow up to 2 player iframes (depth <= 1) if no HLS/DASH manifest found yet
        if depth < 1 and not any(s["priority"] <= 3 for s in found_streams):
            iframes = re.findall(r'<iframe[^>]+(?:src|data-src|data-litespeed-src)=["\']([^"\']+)["\']', html_text, re.I)
            followed = 0
            for raw_if in iframes:
                if followed >= 2:
                    break
                abs_if = urljoin(page_u, html_lib.unescape(raw_if.strip()))
                if not abs_if.startswith(("http://", "https://")) or any(bad in abs_if.lower() for bad in _AD_BLOCKLIST):
                    continue
                followed += 1
                res_if = _fetch_html(abs_if, page_u)
                if res_if:
                    _scan_html(res_if[0], res_if[1], res_if[2], depth=depth + 1)

    res = _fetch_html(target, base_ref)
    if res:
        _scan_html(res[0], res[1], res[2], depth=0)

    if not found_streams:
        if cf_blocked:
            return {"stream_url": None, "cloudflare_challenge": True, "title": extracted_title, "cookies": captured_cookies}
        return None

    found_streams.sort(key=lambda s: s["priority"])
    chosen = found_streams[0]
    eff_ref = chosen.get("referer") or page_url
    return {
        "stream_url": chosen["url"],
        "title": _apply_audio_pref_to_title(extracted_title, audio_pref, eff_ref),
        "referer": eff_ref,
        "headers": chosen.get("headers") or {},
        "cookies": captured_cookies,
        "ip_version": get_token_ip_version(chosen["url"]),
        "subtitles": found_subs,
        "manifest_text": chosen.get("manifest_text"),
    }


from workflow_engine.redirect import get_site_adapter_for_url as _get_site_adapter


def _resolved_stream_to_sniffer_dict(
    resolved: Any,
    page_url: str,
) -> Optional[Dict[str, Any]]:
    """Convert a sites.base.ResolvedStream instance into the standard sniffer dictionary."""
    if resolved is None:
        return None
    if hasattr(resolved, "to_sniffer_dict"):
        out = dict(resolved.to_sniffer_dict())
    else:
        stream_u = getattr(resolved, "stream_url", None)
        if not stream_u and getattr(resolved, "cloudflare_challenge", False):
            return {
                "stream_url": None,
                "cloudflare_challenge": True,
                "title": getattr(resolved, "title", "") or "",
                "cookies": list(getattr(resolved, "cookies", None) or []),
            }
        out = {
            "stream_url": stream_u,
            "title": getattr(resolved, "title", "") or "",
            "referer": getattr(resolved, "referer", None) or page_url,
            "headers": dict(getattr(resolved, "headers", None) or {}),
            "cookies": list(getattr(resolved, "cookies", None) or []),
            "ip_version": getattr(resolved, "ip_version", None),
            "subtitles": list(getattr(resolved, "subtitles", None) or []),
            "manifest_text": getattr(resolved, "manifest_text", None),
        }
        if getattr(resolved, "skip_segments", None):
            out["skip_segments"] = dict(resolved.skip_segments)
        if getattr(resolved, "backup_urls", None):
            out["backup_urls"] = list(resolved.backup_urls)

    if out.get("cloudflare_challenge") and not out.get("stream_url"):
        return out
    stream_url = out.get("stream_url")
    if not stream_url:
        return None

    out["referer"] = out.get("referer") or page_url
    if not out.get("headers") and out["referer"]:
        out["headers"] = {"Referer": out["referer"]}
    if out.get("ip_version") is None:
        out["ip_version"] = get_token_ip_version(stream_url)
    return out


def sniff_stream(
    page_url: str,
    timeout: int = 35,
    cancel_event: Optional[threading.Event] = None,
    browser_mode: str = "auto",
    custom_headers: Optional[Dict[str, str]] = None,
    cookie_file: Optional[str] = None,
    referer: Optional[str] = None,
    audio_pref: str = "sub",
    is_prefetch: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Extract the underlying .m3u8 / .mpd media stream from any streaming webpage.

    browser_mode:
      - 'auto' (default): fast no-browser HTTP extraction first, then headless browser if needed
      - 'http_only': pure curl_cffi HTTP extraction (no browser launched)
      - 'headless': force headless Chromium sniffer
      - 'visible': launch visible Chromium window so user can interact/sign in directly
    """
    if cancel_event and cancel_event.is_set():
        return None

    mode = (browser_mode or "auto").lower().strip()

    # First check pluggable SiteRegistry adapters
    adapter_attempted = False
    adapter = _get_site_adapter(page_url)
    if adapter is not None:
        adapter_attempted = True
        try:
            resolved = adapter.resolve_stream(
                episode_url=page_url,
                audio_pref=audio_pref,
                browser_mode=browser_mode,
                timeout=timeout,
                custom_headers=custom_headers,
                cookie_file=cookie_file,
                cancel_event=cancel_event,
            )
            if cancel_event and cancel_event.is_set():
                return None
            mapped = _resolved_stream_to_sniffer_dict(resolved, page_url=page_url)
            if mapped is not None:
                return mapped
        except Exception:
            if cancel_event and cancel_event.is_set():
                return None

        if mode == "http_only":
            return None

    if cancel_event and cancel_event.is_set():
        return None

    if not is_sniffer_available():
        return None

    netout_info = _resolve_netout_stream(page_url)
    if netout_info:
        if netout_info.get("stream_url"):
            return netout_info

    direct_info = _resolve_vidsrc_player_url(page_url)
    resolved_title = ""
    preserve_resolved_title = False
    if not direct_info and netout_info and netout_info.get("player_nav_url"):
        direct_info = (netout_info["player_nav_url"], netout_info.get("player_nav_referer", page_url))
        if netout_info.get("title"):
            resolved_title = netout_info["title"]
            preserve_resolved_title = True

    nav_url = direct_info[0] if direct_info else page_url
    nav_referer = referer or (direct_info[1] if direct_info else page_url)

    if not adapter_attempted and mode in ("auto", "http_only"):
        http_res = _http_sniff_stream(
            page_url=page_url,
            nav_url=nav_url,
            nav_referer=nav_referer,
            custom_headers=custom_headers,
            cookie_file=cookie_file,
            timeout=min(10.0, float(timeout)),
            preserve_title=resolved_title,
            audio_pref=audio_pref,
        )
        if http_res and http_res.get("stream_url"):
            return http_res
        if mode == "http_only":
            return http_res

    if not is_browser_sniffer_available():
        return None

    from playwright.sync_api import sync_playwright
    from urllib.parse import urlparse

    captured_streams: List[Dict[str, Any]] = []
    captured_subtitles: List[Dict[str, Any]] = []
    all_cookies: List[Dict[str, Any]] = []
    page_title = resolved_title
    cloudflare_challenge_seen = False

    acquired = False
    sem_wait = 15.0 if is_prefetch else max(120.0, float(timeout) * 4.0)
    sem_deadline = time.monotonic() + sem_wait
    while time.monotonic() < sem_deadline:
        if cancel_event and cancel_event.is_set():
            return None
        if _SNIFFER_SEMAPHORE.acquire(timeout=0.5):
            acquired = True
            break
    if not acquired:
        if not is_prefetch:
            print("⚠️  Sniffer timed out waiting for another browser session to finish.")
        return None
    try:
        with sync_playwright() as p:
            channel = _find_browser_channel()
            launch_kwargs: Dict[str, Any] = {"headless": (mode != "visible")}
            if channel:
                launch_kwargs["channel"] = channel

            browser_args = [
                "--disable-blink-features=AutomationControlled",
                "--autoplay-policy=no-user-gesture-required",
                "--disable-features=msSmartScreenProtection",
                "--safebrowsing-disable-download-protection",
                "--safebrowsing-disable-extension-blacklist",
                "--disable-client-side-phishing-detection",
                "--enable-features=DnsOverHttps",
                "--dns-over-https-mode=secure",
                "--dns-over-https-templates=https://dns.google/dns-query{?dns}"
            ]
            try:
                from series_detector import resolve_doh_ip
                rules = []
                for h_raw in (urlparse(page_url).netloc, urlparse(nav_url).netloc):
                    h = (h_raw or "").split(":")[0]
                    if h:
                        hip = resolve_doh_ip(h)
                        if hip:
                            rules.append(f"MAP {h} {hip}")
                if rules:
                    browser_args.append(f"--host-resolver-rules={', '.join(dict.fromkeys(rules))}")
            except Exception:
                pass
            launch_kwargs["args"] = browser_args

            try:
                browser = p.chromium.launch(**launch_kwargs)
            except Exception:
                # Fallback to default without channel if specified channel failed
                launch_kwargs.pop("channel", None)
                browser = p.chromium.launch(**launch_kwargs)

            try:
                # Omit hardcoded Chrome/124 UA unless user supplied one via custom_headers
                ctx_kwargs: Dict[str, Any] = {
                    "viewport": {"width": 1280, "height": 720},
                    "bypass_csp": True,
                    "ignore_https_errors": True,
                }
                if custom_headers:
                    ua_hdr = next((v for k, v in custom_headers.items() if k.lower() == "user-agent" and v), None)
                    if ua_hdr:
                        ctx_kwargs["user_agent"] = ua_hdr
                context = browser.new_context(**ctx_kwargs)

                # Pre-seed all cached clearance cookies across known domains & user-supplied Cookie header
                try:
                    import series_detector
                    series_detector._load_domain_cookies()
                    cookie_lock = getattr(series_detector, "_COOKIE_LOCK", None)
                    if cookie_lock:
                        with cookie_lock:
                            ck_snapshot = {d: dict(v) for d, v in series_detector._domain_cookies.items()}
                    else:
                        ck_snapshot = dict(series_detector._domain_cookies)
                    pw_cookies = []
                    for dom, cks in ck_snapshot.items():
                        if dom and isinstance(cks, dict):
                            for k, v in cks.items():
                                if k and v:
                                    pw_cookies.append({"name": k, "value": str(v), "domain": dom, "path": "/"})
                    if custom_headers:
                        ck_hdr = next((v for k, v in custom_headers.items() if k.lower() == "cookie" and v), None)
                        nav_dom = (urlparse(nav_url).netloc or urlparse(page_url).netloc or "").split(":")[0].lower()
                        if ck_hdr and nav_dom:
                            for part in str(ck_hdr).split(";"):
                                part = part.strip()
                                if "=" in part:
                                    ck_n, ck_v = part.split("=", 1)
                                    if ck_n.strip():
                                        pw_cookies.append({"name": ck_n.strip(), "value": ck_v.strip(), "domain": nav_dom, "path": "/"})
                    if cookie_file and os.path.isfile(cookie_file):
                        try:
                            from http.cookiejar import MozillaCookieJar
                            mjar = MozillaCookieJar(cookie_file)
                            mjar.load(ignore_discard=True, ignore_expires=True)
                            for c in mjar:
                                dom = (c.domain or "").lstrip(".")
                                if dom and c.name and c.value is not None:
                                    pw_cookies.append({"name": c.name, "value": str(c.value), "domain": dom, "path": c.path or "/"})
                        except Exception:
                            pass
                    if pw_cookies:
                        context.add_cookies(pw_cookies)
                except Exception:
                    pass

                # Mask webdriver and prevent anti-devtool / self-close scripts from terminating playback
                context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                    window.chrome = window.chrome || { runtime: {} };
                    window.disableDevtool = { isRunning: false, stop: () => {}, disable: () => {} };
                    window.DisableDevtool = function() {};
                    window.close = () => {};
                """)

                page = context.new_page()

                def _safe_wait(ms: int) -> bool:
                    try:
                        if page.is_closed():
                            return False
                        page.wait_for_timeout(ms)
                        return True
                    except Exception:
                        return False

                # Abort aggressive anti-devtool blockers that terminate DOM on automation detection
                page.route("**/*disable-devtool*", lambda route: route.abort())

                # Automatically close popups/popunders spawned by ad networks
                page.on("popup", lambda popup: popup.close() if not popup.is_closed() else None)

                def handle_request(request):
                    req_url = request.url
                    lower_url = req_url.lower()

                    # Ignore ad trackers, telemetry, and common analytics
                    if any(bad in lower_url for bad in _AD_BLOCKLIST):
                        return

                    # Check for streaming manifests or video sources
                    stream_priority = _classify_stream_url(req_url)

                    # Check for subtitle files (.vtt / .srt / .ass / .ssa or subtitle tracks), ignoring storyboard thumbnails
                    is_sub = not _is_thumbnail_or_non_subtitle(req_url) and (
                        any(ext in lower_url for ext in [".vtt", ".srt", ".ass", ".ssa"]) or (
                            any(tag in lower_url for tag in ["/subs/", "/subtitles/", "sub_en", "eng.vtt", "caption"])
                            and stream_priority is None
                        )
                    )

                    if is_sub and stream_priority is None:
                        headers = dict(request.headers)
                        lang, label = _infer_subtitle_lang_and_label(req_url)
                        _merge_subtitle_entry(captured_subtitles, {
                            "url": req_url,
                            "lang": lang,
                            "label": label,
                            "referer": headers.get("referer"),
                            "headers": headers,
                            "default": (lang == "en"),
                        })

                    if stream_priority is not None:
                        headers = _sanitize_captured_headers(dict(request.headers))
                        net_ref = headers.get("referer") or headers.get("Referer")
                        existing_req = next((s for s in captured_streams if s["url"] == req_url), None)
                        if existing_req:
                            if not existing_req.get("from_network"):
                                existing_req["headers"] = headers
                                if net_ref:
                                    existing_req["referer"] = net_ref
                                existing_req["from_network"] = True
                                existing_req["priority"] = min(existing_req["priority"], stream_priority)
                        else:
                            captured_streams.append({
                                "url": req_url,
                                "priority": stream_priority,
                                "referer": net_ref,
                                "headers": headers,
                                "from_network": True,
                            })

                page.on("request", handle_request)

                def handle_response(response):
                    try:
                        raw_url = response.url
                        resp_url = raw_url.lower()
                        if any(bad in resp_url for bad in _AD_BLOCKLIST):
                            return

                        ctype = response.headers.get("content-type", "").lower()
                        path_part = resp_url.split("#", 1)[0].split("?", 1)[0]

                        # Detect direct video responses by Content-Type (mp4/webm)
                        if response.status in (200, 206) and any(ct in ctype for ct in ("video/mp4", "video/webm", "video/x-m4v")):
                            req_headers = dict(response.request.headers)
                            if not any(s["url"] == raw_url for s in captured_streams):
                                captured_streams.append({
                                    "url": raw_url,
                                    "priority": 4,
                                    "referer": req_headers.get("referer"),
                                    "headers": req_headers,
                                })

                        # Detect extensionless HLS (#EXTM3U) or DASH (<MPD) manifests by response content/type
                        is_static_asset = any(
                            path_part.endswith(ext)
                            for ext in _SEGMENT_EXTS
                        )
                        cl_header = response.headers.get("content-length")
                        too_large = cl_header and cl_header.isdigit() and int(cl_header) > 2_000_000
                        if response.status in (200, 206) and not is_static_asset and not too_large and (
                            any(k in ctype for k in ("mpegurl", "m3u8", "dash+xml"))
                            or ("text/plain" in ctype)
                            or ("application/octet-stream" in ctype)
                            or ("/pl/" in resp_url)
                        ):
                            try:
                                body = response.text()
                                stripped = body.lstrip()
                                if stripped.startswith("#EXTM3U") or "<MPD" in stripped[:400]:
                                    req_headers = _sanitize_captured_headers(dict(response.request.headers))
                                    is_master = ("#EXT-X-STREAM-INF" in body) or ("<MPD" in stripped[:400])
                                    priority = 1 if is_master else 2
                                    existing_stream = next((s for s in captured_streams if s["url"] == raw_url), None)
                                    net_ref = req_headers.get("referer") or req_headers.get("Referer")
                                    if existing_stream:
                                        existing_stream.setdefault("manifest_text", body)
                                        if req_headers:
                                            existing_stream["headers"] = req_headers
                                        if net_ref:
                                            existing_stream["referer"] = net_ref
                                        existing_stream["from_network"] = True
                                    else:
                                        captured_streams.append({
                                            "url": raw_url,
                                            "priority": priority,
                                            "referer": net_ref,
                                            "headers": req_headers,
                                            "manifest_text": body,
                                            "from_network": True,
                                        })
                                    if "#EXT-X-MEDIA" in body:
                                        for m_sub in _extract_subtitles_from_m3u8(
                                            body, raw_url, req_headers.get("referer") or nav_url, req_headers
                                        ):
                                            _merge_subtitle_entry(captured_subtitles, m_sub)
                            except Exception:
                                pass

                        # Capture subtitle response content directly from browser when available (avoids 403/token expiry later)
                        is_sub_resp_ct = any(
                            ct in ctype for ct in ("text/vtt", "application/x-subrip", "text/srt", "text/x-ssa", "text/x-ass")
                        )
                        is_sub_resp_url = any(ext in path_part for ext in (".vtt", ".srt", ".ass", ".ssa"))
                        if response.status == 200 and not too_large and not _is_thumbnail_or_non_subtitle(raw_url) and (is_sub_resp_ct or is_sub_resp_url):
                            try:
                                sub_body = response.text()
                                if sub_body and len(sub_body) > 30 and ("WEBVTT" in sub_body or "-->" in sub_body or "[Script Info]" in sub_body):
                                    req_headers = dict(response.request.headers)
                                    s_lang, s_label = _infer_subtitle_lang_and_label(raw_url)
                                    _merge_subtitle_entry(captured_subtitles, {
                                        "url": raw_url,
                                        "lang": s_lang,
                                        "label": s_label,
                                        "default": (s_lang == "en"),
                                        "referer": req_headers.get("referer"),
                                        "headers": req_headers,
                                        "content": sub_body,
                                    })
                            except Exception:
                                pass

                        # Extract stream URLs & subtitle tracks from player JSON API responses
                        if response.status == 200 and not too_large and ("json" in ctype or any(k in resp_url for k in ["/sources", "/servers", "/stream/", "/sub", "tracks", "/ajax/", "/embed/", "/api/", "/player"])):
                            if "json" in ctype or "text" in ctype:
                                text = response.text()
                                if any(tok in text for tok in (".m3u8", ".mpd", "master.txt", "sources", "tracks", "subtitles", "captions", ".vtt", ".srt", ".ass")):
                                    import json as json_mod
                                    try:
                                        data = json_mod.loads(text)
                                        req_headers = dict(response.request.headers)
                                        api_ref = req_headers.get("referer") or page.url or nav_url
                                        for stream_cand in _extract_streams_from_json(data, api_ref, req_headers):
                                            if not any(s["url"] == stream_cand["url"] for s in captured_streams):
                                                captured_streams.append(stream_cand)

                                        for sub_cand in _extract_subtitles_from_json(data, api_ref, req_headers):
                                            _merge_subtitle_entry(captured_subtitles, sub_cand)
                                    except Exception:
                                        pass
                    except Exception:
                        pass

                page.on("response", handle_response)

                nav_ok = False
                goto_timeout_ms = min(20000, max(5000, int(timeout * 1000)))
                overall_goto_deadline = time.time() + max(25.0, float(timeout))
                for goto_attempt in range(3):
                    if (cancel_event and cancel_event.is_set()) or page.is_closed():
                        break
                    if time.time() >= overall_goto_deadline:
                        break
                    try:
                        goto_kwargs = {"timeout": goto_timeout_ms, "wait_until": "domcontentloaded"}
                        if direct_info and nav_referer:
                            goto_kwargs["referer"] = nav_referer
                        page.goto(nav_url, **goto_kwargs)
                        if not (page.url or "").startswith("chrome-error://"):
                            nav_ok = True
                            break
                    except Exception:
                        curr_u = ""
                        try:
                            curr_u = page.url or ""
                        except Exception:
                            pass
                        if curr_u.startswith(("http://", "https://")) and not curr_u.startswith("chrome-error://"):
                            nav_ok = True
                            break
                    if not _safe_wait(1000):
                        break
                if not nav_ok and not captured_streams:
                    return None

                # Emit genuine pointer/scroll gestures to wake LiteSpeed lazy-loaded JS & delayed embeds
                try:
                    page.mouse.move(240, 240)
                    page.mouse.wheel(0, 120)
                    page.mouse.click(240, 240)
                except Exception:
                    pass

                if not preserve_resolved_title:
                    try:
                        raw_title = page.title()
                        page_title = clean_page_title(raw_title)
                    except Exception:
                        page_title = ""

                start_time = time.time()
                last_action_time = 0.0

                def click_interstitials():
                    clicked = False
                    try:
                        if page.url.startswith("chrome-error://"):
                            return False
                        for sel in [
                            'button:has-text("Continue to")', 'a:has-text("Continue to")',
                            'button:has-text("Continue")', 'a:has-text("Continue")',
                            'button:has-text("Proceed")', 'a:has-text("Proceed")',
                            '#b'
                        ]:
                            btn = page.locator(sel).first
                            if btn.is_visible(timeout=800) and btn.is_enabled(timeout=800):
                                btn.click(force=True, timeout=800)
                                _safe_wait(500)
                                clicked = True
                                break
                    except Exception:
                        pass
                    return clicked

                # Handle multi-step interstitials (e.g. Cineb 2-step quick checks)
                for _ in range(5):
                    if (cancel_event and cancel_event.is_set()) or page.is_closed():
                        break
                    if not click_interstitials():
                        if not _safe_wait(300):
                            break
                        if not click_interstitials():
                            break

                # If user requested DUB audio, switch from default SUB server to DUB server
                if (audio_pref or "sub").lower() == "dub" and not page.is_closed():
                    try:
                        for dub_sel in [
                            '.server-item[data-type="dub"]',
                            '[data-type="dub"]',
                            '.servers-dub .server-item',
                            '.servers-dub a',
                        ]:
                            dub_btn = page.locator(dub_sel).first
                            if dub_btn.is_visible(timeout=1500):
                                captured_streams.clear()
                                captured_subtitles.clear()
                                dub_btn.click(force=True, timeout=1500)
                                _safe_wait(1200)
                                break
                    except Exception:
                        pass

                # Neutralize transparent ad-clickjack overlays
                try:
                    page.evaluate("""() => {
                        const adSelectors = [
                            '#lkyib', '#xchmfb4', '[id^="container-"]',
                            'div[style*="z-index: 2147483647"]',
                            'div[style*="z-index: 999999"]',
                            'div[style*="z-index: 100000"]',
                            'a[target="_blank"][style*="position: fixed"]',
                            'a[target="_blank"][style*="position: absolute"]'
                        ];
                        document.querySelectorAll(adSelectors.join(',')).forEach(el => el.remove());
                    }""")
                except Exception:
                    pass

                def _sweep_frames(include_subtitles: bool = True):
                    """Sweep all frames (including Shadow DOM) for player streams, subtitles, and obfuscated configurations."""
                    for frame in page.frames:
                        frame_netloc = urlparse(frame.url).netloc
                        frame_headers = {"referer": frame.url, "origin": f"https://{frame_netloc}"} if frame_netloc else {"referer": frame.url}

                        try:
                            p_val = frame.evaluate("() => window.__P")
                            if p_val and isinstance(p_val, str):
                                raw = base64.b64decode(p_val)
                                key = b'otaku-embed-v1'
                                xored = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
                                p_data = json.loads(xored.decode('utf-8'))
                                p_src = p_data.get("src")
                                if p_src and not any(s["url"] == p_src for s in captured_streams):
                                    p_ref = _origin_referer_for_cross_origin(p_src, frame.url)
                                    p_hdrs = _sanitize_captured_headers({"referer": p_ref}, referer=p_ref)
                                    captured_streams.append({
                                        "url": p_src,
                                        "priority": 1,
                                        "referer": p_ref,
                                        "headers": p_hdrs,
                                        "from_network": False,
                                    })
                                if include_subtitles:
                                    for sub in p_data.get("subtitles") or []:
                                        sub_src = sub.get("src")
                                        if not sub_src:
                                            continue
                                        raw_lbl = str(sub.get("label") or "").strip()
                                        lbl_low = raw_lbl.lower()
                                        s_lang = str(sub.get("lang") or "").strip().lower()
                                        if not s_lang:
                                            if not lbl_low or lbl_low in ("eng", "en") or "english" in lbl_low:
                                                s_lang = "en"
                                            elif lbl_low in ("ind", "id") or "indonesia" in lbl_low:
                                                s_lang = "id"
                                            elif lbl_low in ("tha", "th") or "thai" in lbl_low:
                                                s_lang = "th"
                                            elif "portugu" in lbl_low:
                                                s_lang = "pt"
                                            elif "span" in lbl_low or "espa" in lbl_low:
                                                s_lang = "es"
                                            elif "french" in lbl_low or "fran" in lbl_low:
                                                s_lang = "fr"
                                            elif "arab" in lbl_low:
                                                s_lang = "ar"
                                            elif "german" in lbl_low or "deutsch" in lbl_low:
                                                s_lang = "de"
                                            else:
                                                s_lang = lbl_low[:3]
                                        is_def = sub.get("default", False) or (lbl_low in ("eng", "english"))
                                        sub_entry = {
                                            "url": sub_src,
                                            "lang": s_lang,
                                            "label": raw_lbl or "English",
                                            "default": bool(is_def),
                                            "referer": frame.url,
                                            "headers": frame_headers,
                                        }
                                        existing = next((s for s in captured_subtitles if s["url"] == sub_src), None)
                                        if existing:
                                            existing.update(sub_entry)
                                        else:
                                            captured_subtitles.append(sub_entry)
                        except Exception:
                            pass

                        try:
                            dom_info = frame.evaluate("""() => {
                                let streams = [];
                                let tracks = [];
                                function queryAllDeep(selector, root = document) {
                                    let res = Array.from(root.querySelectorAll(selector));
                                    root.querySelectorAll('*').forEach(el => {
                                        if (el.shadowRoot) {
                                            res = res.concat(queryAllDeep(selector, el.shadowRoot));
                                        }
                                    });
                                    return res;
                                }
                                if (window.jwplayer) {
                                    try {
                                        const pl = window.jwplayer().getPlaylist();
                                        if (pl && pl[0]) {
                                            if (pl[0].file) streams.push(pl[0].file);
                                            if (Array.isArray(pl[0].sources)) {
                                                for (const s of pl[0].sources) {
                                                    if (s && (s.file || s.src)) streams.push(s.file || s.src);
                                                }
                                            }
                                            if (Array.isArray(pl[0].tracks)) {
                                                for (const t of pl[0].tracks) {
                                                    if (t.file) tracks.push({src: t.file, label: t.label || '', default: !!t.default, kind: t.kind || ''});
                                                }
                                            }
                                        }
                                    } catch(e) {}
                                }
                                queryAllDeep('video, video source').forEach(el => {
                                    const src = el.currentSrc || el.src || el.getAttribute('src');
                                    if (src && !src.startsWith('blob:')) streams.push(src);
                                });
                                queryAllDeep('track').forEach(t => {
                                    if (t.src && !t.src.startsWith('blob:') && !t.src.startsWith('data:')) tracks.push({src: t.src, label: t.label || '', lang: t.srclang || '', default: t.default, kind: t.kind || ''});
                                });
                                let scriptText = '';
                                document.querySelectorAll('script:not([src])').forEach(sc => {
                                    if (sc.textContent && (sc.textContent.includes('.m3u8') || sc.textContent.includes('.mpd') || sc.textContent.includes('master.txt'))) {
                                        scriptText += '\\n' + sc.textContent;
                                    }
                                });
                                return {streams, tracks, scriptText};
                            }""")
                            if isinstance(dom_info, dict):
                                for st_url in dom_info.get("streams") or []:
                                    prio = _classify_stream_url(st_url)
                                    if prio is not None and not any(s["url"] == st_url for s in captured_streams):
                                        st_ref = _origin_referer_for_cross_origin(st_url, frame.url)
                                        st_hdrs = _sanitize_captured_headers({"referer": st_ref}, referer=st_ref)
                                        captured_streams.append({
                                            "url": st_url,
                                            "priority": prio,
                                            "referer": st_ref,
                                            "headers": st_hdrs,
                                            "from_network": False,
                                        })
                                script_text = dom_info.get("scriptText") or ""
                                if script_text:
                                    for match_url in _STREAM_URL_RE.findall(script_text):
                                        prio = _classify_stream_url(match_url)
                                        if prio is not None and not any(s["url"] == match_url for s in captured_streams):
                                            m_ref = _origin_referer_for_cross_origin(match_url, frame.url)
                                            m_hdrs = _sanitize_captured_headers({"referer": m_ref}, referer=m_ref)
                                            captured_streams.append({
                                                "url": match_url,
                                                "priority": prio,
                                                "referer": m_ref,
                                                "headers": m_hdrs,
                                                "from_network": False,
                                            })
                                if include_subtitles:
                                    for tr in dom_info.get("tracks") or []:
                                        t_src = tr.get("src")
                                        if not t_src:
                                            continue
                                        t_lbl_raw = str(tr.get("label") or "").strip()
                                        t_lang_raw = str(tr.get("lang") or "").strip()
                                        t_kind = str(tr.get("kind") or "").strip()
                                        if _is_thumbnail_or_non_subtitle(t_src, t_lbl_raw, t_kind):
                                            continue
                                        tr_lang, tr_label = _infer_subtitle_lang_and_label(t_src, t_lang_raw, t_lbl_raw)
                                        _merge_subtitle_entry(captured_subtitles, {
                                            "url": t_src,
                                            "lang": tr_lang,
                                            "label": tr_label,
                                            "default": bool(tr.get("default", False) or tr_lang == "en"),
                                            "referer": frame.url,
                                            "headers": {"referer": frame.url},
                                        })
                        except Exception:
                            pass

                priority2_seen_at: Optional[float] = None
                while time.time() - start_time < timeout:
                    if (cancel_event and cancel_event.is_set()) or page.is_closed():
                        break

                    has_master = any(s["priority"] <= 1 for s in captured_streams)
                    has_variant = any(s["priority"] <= 2 for s in captured_streams)

                    if has_master:
                        has_network_master = any(s["priority"] <= 1 and s.get("from_network") for s in captured_streams)
                        if has_network_master and captured_subtitles:
                            break
                        wait_iters = 4 if has_network_master else 5
                        for _ in range(wait_iters):
                            if (cancel_event and cancel_event.is_set()) or not _safe_wait(500):
                                break
                            has_network_master = any(s["priority"] <= 1 and s.get("from_network") for s in captured_streams)
                            if has_network_master and captured_subtitles:
                                break
                        break

                    if has_variant:
                        if priority2_seen_at is None:
                            priority2_seen_at = time.time()
                        elif time.time() - priority2_seen_at >= 2.0:
                            break

                    # Update page title if changed after interstitials, without clobbering resolved episode titles
                    if not preserve_resolved_title:
                        try:
                            raw_t = page.title()
                            raw_l = raw_t.lower()
                            if any(cf in raw_l for cf in ("just a moment", "attention required", "verify you are human", "quick check")):
                                cloudflare_challenge_seen = True
                            curr_title = clean_page_title(raw_t)
                            if curr_title and curr_title.lower() not in ("quick check", "just a moment...", "just a moment", "attention required", ""):
                                page_title = curr_title
                        except Exception:
                            pass

                        if not page_title or page_title.lower() in ("quick check", "just a moment...", "just a moment", "player"):
                            for frame in page.frames:
                                try:
                                    ft = frame.title()
                                    if ft and "player" not in ft.lower() and "quick check" not in ft.lower():
                                        cft = clean_page_title(ft)
                                        if cft:
                                            page_title = cft
                                            break
                                except Exception:
                                    pass

                    # Keep interacting & sweeping until at least a manifest (priority <= 2) is captured
                    # (so pre-roll ad .mp4 or audio-only streams do not stop playback triggering)
                    if not has_variant and (time.time() - last_action_time >= 1.5):
                        last_action_time = time.time()
                        click_interstitials()
                        _sweep_frames(include_subtitles=True)

                        for frame in page.frames:
                            try:
                                if "challenges.cloudflare.com" in (frame.url or "").lower():
                                    cloudflare_challenge_seen = True
                                    continue
                            except Exception:
                                pass

                            try:
                                prof_btn = frame.locator('.select-prof-btn, .user-one, button:has-text("Person 1")').first
                                if prof_btn.is_visible(timeout=80):
                                    prof_btn.click(timeout=500, force=True)
                            except Exception:
                                pass

                            try:
                                srcdoc_btn = frame.locator('#bigPlay, .jw-bigplay, button[aria-label="Play"], button[type="submit"], button:has-text("Play"), #modal-play, button:has-text("Resume"), button:has-text("Watch")').first
                                if srcdoc_btn.is_visible(timeout=150):
                                    srcdoc_btn.click(force=True, timeout=500)
                            except Exception:
                                pass

                            try:
                                frame.evaluate("""() => {
                                    const skip = document.querySelector('.pum-skip, button.pum-close');
                                    if (skip) skip.click();
                                    document.querySelectorAll('.pum-overlay, div[style*="2147483647"]').forEach(el => el.remove());
                                    const forms = document.querySelectorAll('form[action*="/api/go"], form[action*="player"], form[action*="embed"]');
                                    for (const f of forms) {
                                        try { f.submit(); return; } catch(e) {}
                                    }
                                    const selectors = [
                                        '#bigPlay', '.jw-bigplay', '#poster', '#player',
                                        '.jw-display-icon-display', '.jw-preview',
                                        'button[class*="play" i]', '[aria-label*="play" i]', '.vjs-big-play-button',
                                        '.play-btn', 'video'
                                    ];
                                    for (const sel of selectors) {
                                        const el = document.querySelector(sel);
                                        if (el) {
                                            try { el.click(); return; } catch(e) {}
                                        }
                                    }
                                }""")
                            except Exception:
                                pass

                            try:
                                p_btn = frame.locator(
                                    "#bigPlay, .jw-bigplay, button[class*='play' i], [aria-label*='play' i], "
                                    ".jw-display-icon-display, .vjs-big-play-button, "
                                    ".play-btn, #player, #iframe-embed, video"
                                ).first
                                if p_btn.is_visible(timeout=80):
                                    p_btn.click(timeout=500, force=True)
                            except Exception:
                                pass

                    if not _safe_wait(500):
                        break

                # Final sweep across all frames for late subtitles or embedded stream configs
                if not (cancel_event and cancel_event.is_set()):
                    _sweep_frames(include_subtitles=True)

                # Persist all newly resolved cookies across all domains and attach to return payload
                try:
                    all_cookies = context.cookies() or []
                    if all_cookies:
                        import series_detector
                        cookie_lock = getattr(series_detector, "_COOKIE_LOCK", None)
                        if cookie_lock:
                            with cookie_lock:
                                for ck in all_cookies:
                                    dom = (ck.get("domain") or "").lstrip(".")
                                    if dom and ck.get("name") and ck.get("value"):
                                        series_detector._domain_cookies.setdefault(dom, {})[ck["name"]] = ck["value"]
                            series_detector._save_domain_cookies()
                        else:
                            for ck in all_cookies:
                                dom = (ck.get("domain") or "").lstrip(".")
                                if dom and ck.get("name") and ck.get("value"):
                                    series_detector._domain_cookies.setdefault(dom, {})[ck["name"]] = ck["value"]
                            series_detector._save_domain_cookies()
                except Exception:
                    pass
            finally:
                try:
                    browser.close()
                except Exception:
                    pass

    except Exception as e:
        print(f"⚠️  Sniffer encountered an error: {e}")
        return None
    finally:
        _SNIFFER_SEMAPHORE.release()

    if cancel_event and cancel_event.is_set():
        return None

    if not captured_streams:
        if cloudflare_challenge_seen:
            return {
                "stream_url": None,
                "cloudflare_challenge": True,
                "title": page_title,
                "cookies": all_cookies,
            }
        return None

    # Pick the highest priority captured stream (e.g. master.m3u8 first)
    captured_streams.sort(key=lambda s: s["priority"])
    chosen = captured_streams[0]
    stream_url = chosen["url"]
    eff_hdrs = _sanitize_captured_headers(chosen.get("headers"), referer=chosen.get("referer") or page_url)
    eff_ref = eff_hdrs.get("referer") or eff_hdrs.get("Referer") or chosen.get("referer") or page_url
    if chosen.get("manifest_text") and "#EXT-X-MEDIA" in chosen["manifest_text"]:
        for m_sub in _extract_subtitles_from_m3u8(chosen["manifest_text"], stream_url, eff_ref, eff_hdrs):
            _merge_subtitle_entry(captured_subtitles, m_sub)

    return {
        "stream_url": stream_url,
        "title": _apply_audio_pref_to_title(page_title, audio_pref, eff_ref),
        "referer": eff_ref,
        "headers": eff_hdrs,
        "cookies": all_cookies,
        "ip_version": get_token_ip_version(stream_url),
        "subtitles": captured_subtitles,
        "manifest_text": chosen.get("manifest_text"),
    }
