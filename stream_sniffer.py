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

# Limit concurrent headless browser instances to 1 to eliminate RAM exhaustion, CPU contention, and Cloudflare concurrency flags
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


def is_sniffer_available() -> bool:
    """Check if Playwright is installed and ready."""
    try:
        import playwright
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
    "/ads/", "/ad/"
)

_DIRECT_VIDEO_EXTS = (".mp4", ".webm", ".m4v")
_SEGMENT_EXTS = (".ts", ".m4s", ".aac", ".key", ".vtt", ".srt", ".css", ".js", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".woff", ".woff2")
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
        if any(tag in lower_url for tag in ["audio", "sound", "sub", "caption"]):
            return 8
        return 2
    if is_mpd:
        return 3
    if is_direct_video:
        return 4
    return None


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
                        found.append({
                            "url": v,
                            "priority": prio,
                            "referer": referer,
                            "headers": headers,
                        })
                elif isinstance(v, (dict, list)):
                    _walk(v, hint_hls=is_hls_hint or kl in ("sources", "streams", "hls", "files"))
        elif isinstance(node, list):
            for item in node:
                _walk(item, hint_hls=hint_hls)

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
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
            'Referer': 'https://vidout.pages.dev/',
            'Origin': 'https://vidout.pages.dev'
        }

        if movie_id:
            gh_url = f'https://raw.githubusercontent.com/Watchout2025/api/refs/heads/main/hls/movie/{movie_id}'
            try:
                req = urllib.request.Request(gh_url, headers={'User-Agent': headers['User-Agent']})
                with urllib.request.urlopen(req, timeout=6) as r:
                    if r.status == 200:
                        raw_key = r.read().decode('utf-8', errors='ignore').strip()
                        if raw_key and raw_key.startswith('http'):
                            stream_url = raw_key
                        elif raw_key and not raw_key.startswith('http'):
                            stream_url = f'https://watchout.live/#{raw_key}&api=all'
            except Exception:
                pass

            if not stream_url:
                stream_url = f'https://vidy.st/movie/{movie_id}?autoplay=true'

            # TMDB title
            for tmdb_url in [
                f'https://db.wecollege.net/3/movie/{movie_id}',
                f'https://api.cinewave.qzz.io/api/tmdb?path=/movie/{movie_id}'
            ]:
                try:
                    treq = urllib.request.Request(tmdb_url, headers={'User-Agent': headers['User-Agent']})
                    with urllib.request.urlopen(treq, timeout=4) as tr:
                        td = json.loads(tr.read().decode('utf-8', errors='ignore'))
                        t_val = td.get('title') or td.get('original_title')
                        if t_val:
                            title = t_val.strip()
                            break
                except Exception:
                    pass

        elif series_id:
            gh_url = f'https://raw.githubusercontent.com/Watchout2025/api/refs/heads/main/hls/tv/{series_id}/S{season_num}.json'
            try:
                req = urllib.request.Request(gh_url, headers={'User-Agent': headers['User-Agent']})
                with urllib.request.urlopen(req, timeout=6) as r:
                    if r.status == 200:
                        ep_map = json.loads(r.read().decode('utf-8', errors='ignore'))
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
                try:
                    treq = urllib.request.Request(tmdb_url, headers={'User-Agent': headers['User-Agent']})
                    with urllib.request.urlopen(treq, timeout=4) as tr:
                        td = json.loads(tr.read().decode('utf-8', errors='ignore'))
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
                        try:
                            req = urllib.request.Request(vtt_u, headers=headers)
                            with urllib.request.urlopen(req, timeout=1.5) as r:
                                if r.status == 200:
                                    captured_subtitles.append({
                                        "url": vtt_u,
                                        "lang": lang,
                                        "label": label,
                                        "default": (lang == 'en'),
                                        "referer": "https://vidout.pages.dev/",
                                        "headers": headers
                                    })
                                    break
                        except Exception:
                            pass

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


def sniff_stream(page_url: str, timeout: int = 35) -> Optional[Dict[str, Any]]:
    """
    Load any streaming webpage in a background headless browser,
    intercept the underlying .m3u8 / .mpd media stream, and capture its headers.

    Args:
        page_url (str): The URL of the video page on any website
        timeout (int): Maximum seconds to wait for a stream to appear

    Returns:
        Optional[Dict]: Dictionary containing stream_url, title, referer, headers,
                        or None if no stream was detected.
    """
    if not is_sniffer_available():
        return None

    netout_info = _resolve_netout_stream(page_url)
    if netout_info:
        if netout_info.get("stream_url"):
            return netout_info

    from playwright.sync_api import sync_playwright

    captured_streams: List[Dict[str, Any]] = []
    captured_subtitles: List[Dict[str, Any]] = []
    page_title = ""

    direct_info = _resolve_vidsrc_player_url(page_url)
    if not direct_info and netout_info and netout_info.get("player_nav_url"):
        direct_info = (netout_info["player_nav_url"], netout_info.get("player_nav_referer", page_url))
        if netout_info.get("title"):
            page_title = netout_info["title"]

    nav_url = direct_info[0] if direct_info else page_url
    nav_referer = direct_info[1] if direct_info else page_url

    _SNIFFER_SEMAPHORE.acquire()
    try:
        with sync_playwright() as p:
            channel = _find_browser_channel()
            launch_kwargs: Dict[str, Any] = {"headless": True}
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
            launch_kwargs["args"] = browser_args

            try:
                browser = p.chromium.launch(**launch_kwargs)
            except Exception:
                # Fallback to default without channel if specified channel failed
                launch_kwargs.pop("channel", None)
                browser = p.chromium.launch(**launch_kwargs)

            context = browser.new_context(
                viewport={"width": 1280, "height": 720},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                ),
                bypass_csp=True,
                ignore_https_errors=True,
            )

            # Pre-seed cached clearance cookies
            try:
                from series_detector import _domain_cookies, _load_domain_cookies
                _load_domain_cookies()
                from urllib.parse import urlparse
                orig_domain = urlparse(page_url).netloc.split(':')[0]
                cks = _domain_cookies.get(orig_domain, {})
                if cks:
                    pw_cookies = [
                        {"name": k, "value": v, "domain": orig_domain, "path": "/"}
                        for k, v in cks.items()
                    ]
                    context.add_cookies(pw_cookies)
            except Exception:
                pass

            # Mask webdriver and prevent anti-devtool scripts from terminating playback
            context.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                window.chrome = { runtime: {} };
                window.disableDevtool = { isRunning: false, stop: () => {}, disable: () => {} };
                window.DisableDevtool = function() {};
            """)

            page = context.new_page()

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

                # Check for subtitle files (.vtt / .srt or subtitle tracks), ignoring storyboard thumbnails
                is_thumbnail_vtt = "thumbnail" in lower_url or "sprite" in lower_url or "preview" in lower_url
                is_sub = not is_thumbnail_vtt and (
                    any(ext in lower_url for ext in [".vtt", ".srt"]) or (
                        any(tag in lower_url for tag in ["/subs/", "/subtitles/", "sub_en", "eng.vtt", "caption"])
                        and stream_priority is None
                    )
                )

                if is_sub and stream_priority is None:
                    headers = dict(request.headers)
                    lang = "en"
                    label = "English"
                    if any(x in lower_url for x in ["ind", "indo", "id."]):
                        lang, label = "id", "Indonesian"
                    elif any(x in lower_url for x in ["spa", "es."]):
                        lang, label = "es", "Spanish"
                    elif any(x in lower_url for x in ["fra", "fr."]):
                        lang, label = "fr", "French"
                    elif any(x in lower_url for x in ["tha", "th."]):
                        lang, label = "th", "Thai"
                    elif any(x in lower_url for x in ["ara", "ar."]):
                        lang, label = "ar", "Arabic"
                    elif any(x in lower_url for x in ["por", "pt."]):
                        lang, label = "pt", "Portuguese"
                    elif any(x in lower_url for x in ["ger", "de."]):
                        lang, label = "de", "German"
                    elif any(x in lower_url for x in ["ita", "it."]):
                        lang, label = "it", "Italian"
                    elif any(x in lower_url for x in ["rus", "ru."]):
                        lang, label = "ru", "Russian"
                    elif any(x in lower_url for x in ["vie", "vi."]):
                        lang, label = "vi", "Vietnamese"
                    elif any(x in lower_url for x in ["jpn", "ja.", "japan"]):
                        lang, label = "ja", "Japanese"

                    if not any(s["url"] == req_url for s in captured_subtitles):
                        captured_subtitles.append({
                            "url": req_url,
                            "lang": lang,
                            "label": label,
                            "referer": headers.get("referer"),
                            "headers": headers,
                            "default": (lang == "en")
                        })

                if stream_priority is not None and not any(s["url"] == req_url for s in captured_streams):
                    headers = dict(request.headers)
                    captured_streams.append({
                        "url": req_url,
                        "priority": stream_priority,
                        "referer": headers.get("referer"),
                        "headers": headers,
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
                    if response.status in (200, 206) and not is_static_asset and (
                        any(k in ctype for k in ("mpegurl", "m3u8", "dash+xml"))
                        or ("text/plain" in ctype)
                        or ("application/octet-stream" in ctype)
                        or ("/pl/" in resp_url)
                    ):
                        try:
                            body = response.text()
                            stripped = body.lstrip()
                            if stripped.startswith("#EXTM3U") or "<MPD" in stripped[:400]:
                                req_headers = dict(response.request.headers)
                                is_master = ("#EXT-X-STREAM-INF" in body) or ("<MPD" in stripped[:400])
                                priority = 1 if is_master else 2
                                if not any(s["url"] == raw_url for s in captured_streams):
                                    captured_streams.append({
                                        "url": raw_url,
                                        "priority": priority,
                                        "referer": req_headers.get("referer"),
                                        "headers": req_headers,
                                    })
                        except Exception:
                            pass

                    # Extract stream URLs & subtitle tracks from player JSON API responses
                    if response.status == 200 and ("json" in ctype or any(k in resp_url for k in ["/sources", "/servers", "/stream/", "/sub", "tracks", "/ajax/", "/embed/", "/api/", "/player"])):
                        if "json" in ctype or "text" in ctype:
                            text = response.text()
                            if any(tok in text for tok in (".m3u8", ".mpd", "master.txt", "sources", "tracks", "subtitles", ".vtt")):
                                import json as json_mod
                                try:
                                    data = json_mod.loads(text)
                                    req_headers = dict(response.request.headers)
                                    for stream_cand in _extract_streams_from_json(data, response.url, req_headers):
                                        if not any(s["url"] == stream_cand["url"] for s in captured_streams):
                                            captured_streams.append(stream_cand)

                                    tracks = data.get("tracks") or data.get("subtitles") or [] if isinstance(data, dict) else []
                                    if isinstance(tracks, list):
                                        for tr in tracks:
                                            if isinstance(tr, dict):
                                                tr_url = tr.get("file") or tr.get("src") or tr.get("url")
                                                if tr_url and any(ext in tr_url.lower() for ext in [".vtt", ".srt", "sub"]):
                                                    tr_lang = tr.get("lang") or tr.get("language") or tr.get("label") or "en"
                                                    tr_label = tr.get("label") or tr.get("name") or tr_lang
                                                    is_def = tr.get("default", False) or (str(tr_lang).lower() in ("en", "eng", "english"))
                                                    if not any(s["url"] == tr_url for s in captured_subtitles):
                                                        captured_subtitles.append({
                                                            "url": tr_url,
                                                            "lang": tr_lang,
                                                            "label": tr_label,
                                                            "referer": response.url,
                                                            "headers": req_headers,
                                                            "default": bool(is_def)
                                                        })
                                except Exception:
                                    pass
                except Exception:
                    pass

            page.on("response", handle_response)

            for goto_attempt in range(3):
                try:
                    goto_kwargs = {"timeout": timeout * 1000, "wait_until": "domcontentloaded"}
                    if direct_info and nav_referer:
                        goto_kwargs["referer"] = nav_referer
                    page.goto(nav_url, **goto_kwargs)
                    break
                except Exception:
                    if goto_attempt == 2:
                        pass
                    page.wait_for_timeout(1000)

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
                        'button:has-text("Verify")', 'button:has-text("Click to verify")',
                        '#b'
                    ]:
                        btn = page.locator(sel).first
                        if btn.is_visible(timeout=800) and btn.is_enabled(timeout=800):
                            btn.click(force=True, timeout=800)
                            page.wait_for_timeout(500)
                            clicked = True
                            break
                except Exception:
                    pass
                return clicked

            # Handle multi-step interstitials (e.g. Cineb 2-step quick checks)
            for _ in range(5):
                if not click_interstitials():
                    page.wait_for_timeout(300)
                    if not click_interstitials():
                        break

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
                """Sweep all frames for player streams, subtitles, and obfuscated configurations."""
                from urllib.parse import urlparse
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
                                captured_streams.append({
                                    "url": p_src,
                                    "priority": 1,
                                    "referer": frame.url,
                                    "headers": frame_headers,
                                })
                            if include_subtitles:
                                for sub in p_data.get("subtitles") or []:
                                    sub_src = sub.get("src")
                                    if not sub_src:
                                        continue
                                    raw_lbl = str(sub.get("label") or "").strip()
                                    s_lang = sub.get("lang") or "en"
                                    if raw_lbl.lower() in ("eng", "en"):
                                        s_lang = "en"
                                    elif raw_lbl.lower() in ("ind", "id"):
                                        s_lang = "id"
                                    elif raw_lbl.lower() in ("tha", "th"):
                                        s_lang = "th"
                                    is_def = sub.get("default", False) or (raw_lbl.lower() in ("eng", "english"))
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
                            document.querySelectorAll('video, video source').forEach(el => {
                                const src = el.currentSrc || el.src || el.getAttribute('src');
                                if (src && !src.startsWith('blob:')) streams.push(src);
                            });
                            document.querySelectorAll('track').forEach(t => {
                                if (t.src) tracks.push({src: t.src, label: t.label || '', lang: t.srclang || '', default: t.default, kind: t.kind || ''});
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
                                    captured_streams.append({
                                        "url": st_url,
                                        "priority": prio,
                                        "referer": frame.url,
                                        "headers": frame_headers,
                                    })
                            script_text = dom_info.get("scriptText") or ""
                            if script_text:
                                for match_url in _STREAM_URL_RE.findall(script_text):
                                    prio = _classify_stream_url(match_url)
                                    if prio is not None and not any(s["url"] == match_url for s in captured_streams):
                                        captured_streams.append({
                                            "url": match_url,
                                            "priority": prio,
                                            "referer": frame.url,
                                            "headers": frame_headers,
                                        })
                            if include_subtitles:
                                for tr in dom_info.get("tracks") or []:
                                    t_src = tr.get("src")
                                    if not t_src:
                                        continue
                                    existing = next((s for s in captured_subtitles if s["url"] == t_src), None)
                                    tr_label = tr.get("label") or "English"
                                    tr_lang = tr.get("lang") or "en"
                                    if existing:
                                        if tr.get("label"):
                                            existing["label"] = tr_label
                                        if tr.get("lang"):
                                            existing["lang"] = tr_lang
                                        if "default" in tr:
                                            existing["default"] = bool(tr.get("default"))
                                    else:
                                        captured_subtitles.append({
                                            "url": t_src,
                                            "lang": tr_lang,
                                            "label": tr_label,
                                            "default": bool(tr.get("default", False)),
                                            "referer": frame.url,
                                            "headers": {"referer": frame.url}
                                        })
                    except Exception:
                        pass

            priority2_seen_at: Optional[float] = None
            while time.time() - start_time < timeout:
                has_master = any(s["priority"] <= 1 for s in captured_streams)
                has_variant = any(s["priority"] <= 2 for s in captured_streams)

                if has_master:
                    if captured_subtitles:
                        break
                    for _ in range(4):
                        page.wait_for_timeout(500)
                        if captured_subtitles:
                            break
                    break

                if has_variant:
                    if priority2_seen_at is None:
                        priority2_seen_at = time.time()
                    elif time.time() - priority2_seen_at >= 2.0:
                        break

                # Update page title if changed after interstitials or within frames
                try:
                    curr_title = clean_page_title(page.title())
                    if curr_title and curr_title.lower() not in ("quick check", "just a moment...", ""):
                        page_title = curr_title
                except Exception:
                    pass

                if not page_title or page_title.lower() in ("quick check", "just a moment...", "player"):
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

                # Periodically trigger player forms / buttons and sweep DOM/JS every 1.5s across all frames
                if not captured_streams and (time.time() - last_action_time >= 1.5):
                    last_action_time = time.time()
                    click_interstitials()
                    _sweep_frames(include_subtitles=True)

                    for frame in page.frames:
                        try:
                            # Auto-dismiss profile modal on Netout / streaming portals
                            prof_btn = frame.locator('.select-prof-btn, .user-one, button:has-text("Person 1")').first
                            if prof_btn.is_visible(timeout=80):
                                prof_btn.click(timeout=500, force=True)
                        except Exception:
                            pass

                        # Directly click srcdoc / iframe / poster play buttons (e.g. Cineb/Flixhub player poster button)
                        try:
                            srcdoc_btn = frame.locator('#bigPlay, .jw-bigplay, button[aria-label="Play"], button[type="submit"], button:has-text("Play"), #modal-play, button:has-text("Resume"), button:has-text("Watch")').first
                            if srcdoc_btn.is_visible(timeout=150):
                                srcdoc_btn.click(force=True, timeout=500)
                        except Exception:
                            pass

                        try:
                            # Dismiss ad modals, submit player API forms, or click play buttons via JS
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

                        # Also attempt click with force=True to bypass transparent overlays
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

                page.wait_for_timeout(500)

            # Final sweep across all frames for late subtitles or embedded stream configs
            _sweep_frames(include_subtitles=True)

            # Persist any newly resolved cookies
            try:
                from series_detector import _domain_cookies, _save_domain_cookies
                from urllib.parse import urlparse
                orig_domain = urlparse(page_url).netloc.split(':')[0]
                cks = context.cookies()
                if cks and orig_domain:
                    _domain_cookies.setdefault(orig_domain, {}).update({
                        ck['name']: ck['value'] for ck in cks if ck.get('name') and ck.get('value')
                    })
                    _save_domain_cookies()
            except Exception:
                pass

            browser.close()

    except Exception as e:
        print(f"⚠️  Sniffer encountered an error: {e}")
        return None
    finally:
        _SNIFFER_SEMAPHORE.release()

    if not captured_streams:
        return None

    # Pick the highest priority captured stream (e.g. master.m3u8 first)
    captured_streams.sort(key=lambda s: s["priority"])
    chosen = captured_streams[0]
    stream_url = chosen["url"]

    return {
        "stream_url": stream_url,
        "title": page_title,
        "referer": chosen.get("referer") or page_url,
        "headers": chosen.get("headers") or {},
        "ip_version": get_token_ip_version(stream_url),
        "subtitles": captured_subtitles,
    }
