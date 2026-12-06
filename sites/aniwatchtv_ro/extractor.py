"""
Tiered stream & subtitle extractor for ``aniwatchtv.ro``.

Extraction pipeline:
1. Resolve ``episodeId`` (``post_id``) from SSR watch HTML (if not pre-supplied).
2. Fetch ``/wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}`` and
   Base64-decode ``data-hash`` embed URLs.
3. Filter out dead hosts (``vidtube.site``) and redundant wrapper hops
   (``gogoanime.me.uk`` when ``megaplay.buzz`` exists for the same audio type).
4. **Tier 1 (Zero-browser HTTP via curl_cffi + DoH)**:
   - ``zokoanime.video``: decode ``window.__P`` (Base64 + cyclic XOR
     ``otaku-embed-v1``), resolve ``edges.hosts`` failover + ``backup_src``,
     extract ``.vtt`` subtitles + ``skip`` intro/outro segments.
   - ``megaplay.su`` / ``vidmoly.org``: parse inline JWPlayer / stream configs.
5. **Tier 2 (Direct-embed Playwright fallback)**:
   - Navigate directly to ``megaplay.buzz`` (with ``Referer: https://aniwatchtv.ro/``),
     using a non-Brave browser, popup auto-close, and ad/tracker route blocking.
6. Enforce strict per-embed-origin ``Referer`` and ``Origin`` isolation on all
   downstream HLS/subtitle URLs so CDNs never receive ``aniwatchtv.ro`` referers.
"""

from __future__ import annotations

import base64
import html as html_lib
import json
import os
import re
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

from sites.base import (
    ResolvedStream,
    ServerOption,
    detect_non_brave_channel,
    extract_subtitles_from_m3u8,
    get_token_ip_version,
    http_get,
    http_get_json,
    is_non_subtitle,
    make_soup,
    merge_subtitle_entry,
    normalize_subtitle_lang_label,
    origin_from_url,
    origin_referer_from_url,
    resolve_doh_ip,
    sanitize_headers,
    sanitize_user_agent,
)
from sites.aniwatchtv_ro.catalog import (
    extract_ids_from_html,
    extract_rest_url_from_html,
    fetch_html_page,
    is_soft_404_or_home,
    parse_anime_detail_html,
)
from sites.aniwatchtv_ro.config import (
    EMBED_HOST_PRIORITY,
    ZOKO_XOR_KEY,
    AniwatchConfig,
    get_config,
    is_ad_url,
)

try:
    from browser_launcher import _BROWSER_SEMAPHORE as _SHARED_BROWSER_SEMAPHORE
except Exception:
    _SHARED_BROWSER_SEMAPHORE = threading.Semaphore(1)

_STREAM_URL_RE = re.compile(
    r'https?://[^\s\'"<>\\]+?(?:\.m3u8|\.mpd|master\.txt)(?:[?#][^\s\'"<>\\]*)?',
    re.I,
)
_JW_FILE_RE = re.compile(
    r"""(?:["']?file["']?\s*:\s*|["']?src["']?\s*:\s*)["'](https?://[^"']+)["']""",
    re.I,
)


def _decode_base64_str(encoded: str) -> str:
    """Base64-decode a string safely with automatic padding."""
    raw = (encoded or "").strip()
    if not raw:
        return ""
    padded = raw + "=" * (-len(raw) % 4)
    return base64.b64decode(padded).decode("utf-8", errors="ignore").strip()


def _host_of(url: str) -> str:
    """Return lowercase hostname without port."""
    try:
        return (urlparse(url).netloc or "").split(":")[0].lower()
    except Exception:
        return ""


def _server_priority(embed_url: str, server_name: str = "") -> int:
    """Assign lower numeric priority to Tier 1 HTTP embeds ahead of Tier 2 JS embeds."""
    host = _host_of(embed_url)
    for known_host, prio in EMBED_HOST_PRIORITY.items():
        if host == known_host or host.endswith("." + known_host):
            return prio
    name_low = (server_name or "").lower()
    if "fast" in name_low or "zoko" in host:
        return EMBED_HOST_PRIORITY.get("zokoanime.video", 1)
    if "vidstream" in name_low or "megaplay" in host:
        return EMBED_HOST_PRIORITY.get("megaplay.buzz", 5)
    return 10


def _apply_audio_pref_title(title: str, audio_pref: str) -> str:
    """Update misleading SUB markers in scraped titles when DUB was resolved."""
    if not title or (audio_pref or "sub").lower() != "dub":
        return title
    if re.search(r"\bEnglish\s+SUB\b", title, re.I):
        return re.sub(r"\bEnglish\s+SUB\b", "English DUB", title, flags=re.I)
    if re.search(r"\bSUB\b", title, re.I):
        return re.sub(r"\bSUB\b", "DUB", title, flags=re.I)
    return title


def parse_episode_servers_html(
    servers_html: str,
    config: Optional[AniwatchConfig] = None,
) -> List[ServerOption]:
    """
    Decode Base64 ``data-hash`` attributes from ``episode/servers`` HTML into
    ranked ``ServerOption`` entries, filtering dead hosts (``vidtube.site``)
    and redundant ``gogoanime.me.uk`` wrappers when ``megaplay.buzz`` exists.
    """
    if not servers_html or not servers_html.strip():
        return []

    cfg = config or get_config()
    soup = make_soup(servers_html)

    raw_options: List[ServerOption] = []
    seen_urls = set()

    for item in soup.select(".server-item"):
        b64_hash = (item.get("data-hash") or "").strip()
        if not b64_hash:
            continue
        try:
            embed_url = _decode_base64_str(b64_hash)
        except Exception:
            continue
        if not embed_url.startswith(("http://", "https://")):
            continue

        host = _host_of(embed_url)
        if any(host == dead or host.endswith("." + dead) for dead in cfg.dead_embed_hosts):
            continue

        audio_type = (item.get("data-type") or "").strip().lower()
        if not audio_type:
            parent_dub = item.find_parent(class_=re.compile(r"servers-dub", re.I))
            audio_type = "dub" if parent_dub else "sub"
        if audio_type not in ("sub", "dub"):
            audio_type = "sub"

        name = (item.get("data-server-name") or item.get_text(" ", strip=True) or host or "Server").strip()
        dedup_key = (audio_type, embed_url)
        if dedup_key in seen_urls:
            continue
        seen_urls.add(dedup_key)

        raw_options.append(
            ServerOption(
                name=name,
                audio_type=audio_type,
                embed_url=embed_url,
                priority=_server_priority(embed_url, name),
            )
        )

    # Skip redundant gogoanime.me.uk 2-hop wrapper when megaplay.buzz is present for same audio
    has_megaplay_by_audio = {
        opt.audio_type
        for opt in raw_options
        if _host_of(opt.embed_url) == "megaplay.buzz" or _host_of(opt.embed_url).endswith(".megaplay.buzz")
    }
    filtered = [
        opt
        for opt in raw_options
        if not (
            (_host_of(opt.embed_url) == "gogoanime.me.uk" or _host_of(opt.embed_url).endswith(".gogoanime.me.uk"))
            and opt.audio_type in has_megaplay_by_audio
        )
    ]

    filtered.sort(key=lambda o: (o.priority, o.audio_type, o.name.lower()))
    return filtered


def get_episode_servers(
    episode_url: str,
    episode_id: Optional[str] = None,
    config: Optional[AniwatchConfig] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[List[ServerOption], str]:
    """
    Fetch and decode ranked ``ServerOption`` objects for an episode URL or ID.
    Returns ``(servers, resolved_title)``.
    """
    cfg = config or get_config()
    eff_ep_id = str(episode_id).strip() if episode_id else ""
    rest_base = cfg.rest_base
    page_title = ""

    if not eff_ep_id and episode_url:
        fetched = fetch_html_page(episode_url, config=cfg, cancel_event=cancel_event)
        if not fetched:
            return [], ""
        html_text, final_url = fetched
        if is_soft_404_or_home(html_text, episode_url, final_url=final_url):
            return [], ""
        _anime_id, post_id = extract_ids_from_html(html_text, final_url)
        eff_ep_id = post_id or ""
        rest_base = extract_rest_url_from_html(html_text, config=cfg)
        meta = parse_anime_detail_html(html_text, final_url)
        page_title = meta.get("title") or ""

    if not eff_ep_id or (cancel_event and cancel_event.is_set()):
        return [], page_title

    api_url = f"{rest_base.rstrip('/')}/episode/servers?episodeId={eff_ep_id}"
    headers = cfg.build_headers(
        referer=episode_url or f"{cfg.effective_base_url}/",
        extra={"Accept": "application/json, text/plain, */*"},
    )
    payload = http_get_json(api_url, headers=headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
    if not isinstance(payload, dict):
        return [], page_title

    servers = parse_episode_servers_html(payload.get("html") or "", config=cfg)
    return servers, page_title


def decode_zoko_payload(encoded_b64: str) -> Optional[Dict[str, Any]]:
    """Decode ``zokoanime.video`` ``window.__P`` Base64 + XOR ``otaku-embed-v1`` payload."""
    raw_b64 = (encoded_b64 or "").strip()
    if not raw_b64:
        return None
    try:
        padded = raw_b64 + "=" * (-len(raw_b64) % 4)
        raw_bytes = base64.b64decode(padded)
        xored = bytes(b ^ ZOKO_XOR_KEY[i % len(ZOKO_XOR_KEY)] for i, b in enumerate(raw_bytes))
        data = json.loads(xored.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _rewrite_edge_url(source_url: str, edge_base: str) -> Optional[str]:
    """Rewrite ``source_url`` scheme and host to an alternate ``edges`` CDN base."""
    if not source_url or not edge_base:
        return None
    try:
        p_src = urlparse(source_url.strip())
        raw_base = edge_base.strip()
        if "://" not in raw_base:
            raw_base = "https://" + raw_base
        p_edge = urlparse(raw_base)
        if not p_edge.netloc:
            return None
        return urlunparse(p_src._replace(scheme=p_edge.scheme or p_src.scheme, netloc=p_edge.netloc))
    except Exception:
        return None


def build_zoko_candidate_urls(p_data: Dict[str, Any]) -> List[str]:
    """
    Build ordered stream candidate URLs from decoded ``window.__P`` JSON:
    primary ``src`` -> alternate ``edges.hosts`` / ``edges.known`` -> ``backup_src``.
    """
    candidates: List[str] = []
    seen = set()

    def _add(u: Optional[str]) -> None:
        if u and isinstance(u, str):
            cu = u.strip()
            if cu.startswith(("http://", "https://")) and cu not in seen:
                seen.add(cu)
                candidates.append(cu)

    primary = p_data.get("src")
    _add(primary)

    edges = p_data.get("edges") or {}
    if primary and isinstance(edges, dict) and edges.get("enabled", True) is not False:
        edge_bases: List[str] = []
        for host_obj in edges.get("hosts") or []:
            if isinstance(host_obj, dict) and host_obj.get("base"):
                edge_bases.append(str(host_obj["base"]))
        for known_base in edges.get("known") or []:
            if isinstance(known_base, str):
                edge_bases.append(known_base)
        for base_u in edge_bases:
            rewritten = _rewrite_edge_url(primary, base_u)
            _add(rewritten)

    _add(p_data.get("backup_src"))
    return candidates


def _extract_zoko_skip_segments(p_data: Dict[str, Any]) -> Dict[str, Any]:
    """Extract normalized intro/outro skip segments from decoded ``window.__P``."""
    raw_skip = p_data.get("skip")
    if not isinstance(raw_skip, dict):
        return {}
    clean: Dict[str, Any] = {}
    for seg_key in ("intro", "outro"):
        seg = raw_skip.get(seg_key)
        if isinstance(seg, dict) and seg.get("start") is not None and seg.get("end") is not None:
            clean[seg_key] = {"start": seg["start"], "end": seg["end"]}
    return clean


def _verify_manifest_url(
    stream_url: str,
    cdn_headers: Dict[str, str],
    timeout: float,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """Verify a stream manifest returns HTTP 200 with HLS/DASH signature."""
    resp = http_get(
        stream_url,
        headers=cdn_headers,
        timeout=min(8.0, timeout),
        cancel_event=cancel_event,
    )
    if not resp or resp.status_code != 200 or not resp.text:
        return None
    stripped = resp.text.lstrip()
    if stripped.startswith("#EXTM3U") or "<MPD" in stripped[:400]:
        return resp.text
    return None


def _extract_zoko_embed(
    embed_url: str,
    embed_html: str,
    fallback_title: str,
    audio_pref: str,
    cfg: AniwatchConfig,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[ResolvedStream]:
    """Extract stream, failover edges, subtitles, and skip timestamps from ``zokoanime.video``."""
    m_p = re.search(r'window\.__P\s*=\s*["\']([A-Za-z0-9+/=]+)["\']', embed_html)
    if not m_p:
        return None
    p_data = decode_zoko_payload(m_p.group(1))
    if not p_data:
        return None

    candidates = build_zoko_candidate_urls(p_data)
    if not candidates:
        return None

    embed_origin = origin_from_url(embed_url)
    embed_ref = origin_referer_from_url(embed_url)
    cdn_headers = sanitize_headers(
        {"User-Agent": sanitize_user_agent(cfg.user_agent)},
        referer=embed_ref,
        origin=embed_origin,
    )

    chosen_url: Optional[str] = None
    manifest_text: Optional[str] = None
    for cand in candidates:
        if cancel_event and cancel_event.is_set():
            return None
        m_txt = _verify_manifest_url(cand, cdn_headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
        if m_txt is not None:
            chosen_url = cand
            manifest_text = m_txt
            break

    if not chosen_url:
        return None

    backup_urls = [u for u in candidates if u != chosen_url]

    subtitles: List[Dict[str, Any]] = []
    if manifest_text:
        for m_sub in extract_subtitles_from_m3u8(manifest_text, chosen_url, embed_ref, cdn_headers):
            merge_subtitle_entry(subtitles, m_sub)

    for sub in p_data.get("subtitles") or []:
        if not isinstance(sub, dict) or not sub.get("src"):
            continue
        sub_u = urljoin(embed_url, str(sub["src"]).strip())
        if is_non_subtitle(sub_u, str(sub.get("label") or "")):
            continue
        lang, label = normalize_subtitle_lang_label(sub_u, str(sub.get("lang") or ""), str(sub.get("label") or ""))
        merge_subtitle_entry(
            subtitles,
            {
                "url": sub_u,
                "lang": lang,
                "label": label,
                "default": bool(sub.get("default", False) or lang == "en"),
                "referer": embed_ref,
                "headers": dict(cdn_headers),
            },
        )

    return ResolvedStream(
        stream_url=chosen_url,
        title=_apply_audio_pref_title(fallback_title, audio_pref),
        referer=embed_ref,
        headers=cdn_headers,
        subtitles=subtitles,
        backup_urls=backup_urls,
        skip_segments=_extract_zoko_skip_segments(p_data),
        cookies=[],
        ip_version=get_token_ip_version(chosen_url),
        manifest_text=manifest_text,
        cloudflare_challenge=False,
    )


def _extract_inline_player_embed(
    embed_url: str,
    embed_html: str,
    fallback_title: str,
    audio_pref: str,
    cfg: AniwatchConfig,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[ResolvedStream]:
    """Extract inline JWPlayer / ``.m3u8`` configs from legacy ``megaplay.su`` or ``vidmoly.org``."""
    if not embed_html or "error - megaplay" in embed_html.lower():
        return None

    unescaped = embed_html.replace("\\/", "/")
    stream_candidates: List[str] = []
    for cand in _JW_FILE_RE.findall(unescaped) + _STREAM_URL_RE.findall(unescaped):
        cu = html_lib.unescape(cand.strip())
        if any(ext in cu.lower() for ext in (".m3u8", ".mpd", "master.txt")) and not is_ad_url(cu, cfg):
            if cu not in stream_candidates:
                stream_candidates.append(cu)

    if not stream_candidates:
        return None

    embed_origin = origin_from_url(embed_url)
    embed_ref = origin_referer_from_url(embed_url)
    cdn_headers = sanitize_headers(
        {"User-Agent": sanitize_user_agent(cfg.user_agent)},
        referer=embed_ref,
        origin=embed_origin,
    )

    chosen_url: Optional[str] = None
    manifest_text: Optional[str] = None
    for cand in stream_candidates:
        if cancel_event and cancel_event.is_set():
            return None
        m_txt = _verify_manifest_url(cand, cdn_headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
        if m_txt is not None:
            chosen_url = cand
            manifest_text = m_txt
            break

    if not chosen_url:
        return None

    subtitles: List[Dict[str, Any]] = []
    if manifest_text:
        for m_sub in extract_subtitles_from_m3u8(manifest_text, chosen_url, embed_ref, cdn_headers):
            merge_subtitle_entry(subtitles, m_sub)

    for tr_m in re.finditer(r'["\']file["\']\s*:\s*["\']([^"\']+\.(?:vtt|srt))["\']', unescaped, re.I):
        sub_u = urljoin(embed_url, tr_m.group(1).strip())
        if not is_non_subtitle(sub_u):
            lang, label = normalize_subtitle_lang_label(sub_u)
            merge_subtitle_entry(
                subtitles,
                {
                    "url": sub_u,
                    "lang": lang,
                    "label": label,
                    "default": (lang == "en"),
                    "referer": embed_ref,
                    "headers": dict(cdn_headers),
                },
            )

    return ResolvedStream(
        stream_url=chosen_url,
        title=_apply_audio_pref_title(fallback_title, audio_pref),
        referer=embed_ref,
        headers=cdn_headers,
        subtitles=subtitles,
        backup_urls=[u for u in stream_candidates if u != chosen_url],
        skip_segments={},
        cookies=[],
        ip_version=get_token_ip_version(chosen_url),
        manifest_text=manifest_text,
        cloudflare_challenge=False,
    )


def _unwrap_gogoanime_wrapper(
    wrapper_url: str,
    cfg: AniwatchConfig,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """Unwrap ``gogoanime.me.uk/newplayer.php`` HTML to its inner ``megaplay.buzz`` iframe."""
    headers = cfg.build_headers(referer=f"{cfg.effective_base_url}/")
    resp = http_get(wrapper_url, headers=headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
    if not resp or resp.status_code != 200 or not resp.text:
        return None
    m_if = re.search(r'<iframe[^>]+src=["\']([^"\']+)["\']', resp.text, re.I)
    if not m_if:
        return None
    inner = urljoin(wrapper_url, html_lib.unescape(m_if.group(1).strip()))
    return inner if inner.startswith(("http://", "https://")) and not is_ad_url(inner, cfg) else None


def _extract_from_json_payload(
    data: Any,
    embed_ref: str,
    cdn_headers: Dict[str, str],
) -> Tuple[List[str], List[Dict[str, Any]], Dict[str, Any]]:
    """Scan ``getSources``-style JSON payloads for stream URLs, subtitles, and skip timestamps."""
    streams: List[str] = []
    subs: List[Dict[str, Any]] = []
    skip_segments: Dict[str, Any] = {}

    if isinstance(data, dict):
        for seg_key in ("intro", "outro"):
            seg = data.get(seg_key)
            if isinstance(seg, dict) and seg.get("start") is not None and seg.get("end") is not None:
                skip_segments[seg_key] = {"start": seg["start"], "end": seg["end"]}

    def _walk(node: Any, in_tracks: bool = False) -> None:
        if isinstance(node, dict):
            u_val = node.get("file") or node.get("src") or node.get("url")
            kind = str(node.get("kind") or node.get("type") or "")
            label_raw = str(node.get("label") or node.get("name") or "")
            lang_raw = str(node.get("lang") or node.get("language") or "")
            if isinstance(u_val, str) and u_val.strip().startswith(("http://", "https://")):
                cu = u_val.strip()
                low = cu.lower()
                if any(ext in low for ext in (".m3u8", ".mpd", "master.txt")):
                    if cu not in streams:
                        streams.append(cu)
                elif (
                    kind.lower() in ("captions", "subtitles", "subtitle")
                    or in_tracks
                    or any(ext in low.split("?", 1)[0] for ext in (".vtt", ".srt", ".ass"))
                ) and not is_non_subtitle(cu, label_raw, kind):
                    lang, label = normalize_subtitle_lang_label(cu, lang_raw, label_raw)
                    merge_subtitle_entry(
                        subs,
                        {
                            "url": cu,
                            "lang": lang,
                            "label": label,
                            "default": bool(node.get("default", False) or lang == "en"),
                            "referer": embed_ref,
                            "headers": dict(cdn_headers),
                        },
                    )
            for k, v in node.items():
                kl = str(k).lower()
                if isinstance(v, (dict, list)):
                    _walk(v, in_tracks=in_tracks or kl in ("tracks", "subtitles", "captions"))
        elif isinstance(node, list):
            for item in node:
                _walk(item, in_tracks=in_tracks)

    _walk(data)
    return streams, subs, skip_segments


def _extract_tier2_playwright(
    embed_url: str,
    fallback_title: str,
    audio_pref: str,
    cfg: AniwatchConfig,
    browser_mode: str = "auto",
    timeout: int = 35,
    custom_headers: Optional[Dict[str, str]] = None,
    cookie_file: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[ResolvedStream]:
    """
    Tier 2 Playwright direct-embed extractor.

    Navigates directly to the embed URL (e.g. ``https://megaplay.buzz/stream/...``)
    with ``Referer: https://aniwatchtv.ro/``, avoiding host-page LiteSpeed JS
    delays and popunders while blocking ad networks and auto-closing popups.
    """
    if cancel_event and cancel_event.is_set():
        return None
    if browser_mode == "visible" and sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return None

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None

    acquired = False
    deadline = time.monotonic() + max(30.0, float(timeout) * 2.0)
    while time.monotonic() < deadline:
        if cancel_event and cancel_event.is_set():
            return None
        if _SHARED_BROWSER_SEMAPHORE.acquire(timeout=0.5):
            acquired = True
            break
    if not acquired:
        return None

    embed_origin = origin_from_url(embed_url)
    embed_ref = origin_referer_from_url(embed_url)
    user_ua = None
    if custom_headers:
        for k, v in custom_headers.items():
            if k.lower() == "user-agent" and v:
                user_ua = sanitize_user_agent(v)
                break
    eff_ua = user_ua or sanitize_user_agent(cfg.user_agent)
    cdn_headers = sanitize_headers({"User-Agent": eff_ua}, referer=embed_ref, origin=embed_origin)

    captured_streams: List[Dict[str, Any]] = []
    captured_subs: List[Dict[str, Any]] = []
    captured_skip: Dict[str, Any] = {}
    captured_cookies: List[Dict[str, Any]] = []
    cf_challenge = False

    try:
        with sync_playwright() as p:
            channel = detect_non_brave_channel()
            browser_args = [
                "--disable-blink-features=AutomationControlled",
                "--autoplay-policy=no-user-gesture-required",
                "--enable-features=DnsOverHttps",
                "--dns-over-https-mode=secure",
                "--dns-over-https-templates=https://dns.google/dns-query{?dns}",
            ]
            embed_host = _host_of(embed_url)
            if embed_host:
                hip = resolve_doh_ip(embed_host)
                if hip:
                    browser_args.append(f"--host-resolver-rules=MAP {embed_host} {hip}")

            launch_kwargs: Dict[str, Any] = {
                "headless": (browser_mode != "visible"),
                "args": browser_args,
            }
            if channel:
                launch_kwargs["channel"] = channel

            try:
                browser = p.chromium.launch(**launch_kwargs)
            except Exception:
                launch_kwargs.pop("channel", None)
                browser = p.chromium.launch(**launch_kwargs)

            try:
                context = browser.new_context(
                    viewport={"width": 1280, "height": 720},
                    user_agent=eff_ua,
                    accept_downloads=False,
                    permissions=[],
                    bypass_csp=True,
                    ignore_https_errors=True,
                )
                if cookie_file and os.path.isfile(cookie_file):
                    try:
                        from http.cookiejar import MozillaCookieJar

                        mjar = MozillaCookieJar(cookie_file)
                        mjar.load(ignore_discard=True, ignore_expires=True)
                        pw_cks = [
                            {
                                "name": c.name,
                                "value": str(c.value),
                                "domain": (c.domain or "").lstrip("."),
                                "path": c.path or "/",
                            }
                            for c in mjar
                            if c.domain and c.name and c.value is not None
                        ]
                        if pw_cks:
                            context.add_cookies(pw_cks)
                    except Exception:
                        pass

                context.add_init_script(
                    """
                    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                    window.disableDevtool = { isRunning: false, stop: () => {}, disable: () => {} };
                    window.DisableDevtool = function() {};
                    window.close = () => {};
                    """
                )

                page = context.new_page()

                def _close_popup_safely(popup) -> None:
                    try:
                        if not popup.is_closed():
                            popup.close()
                    except Exception:
                        pass

                page.on("popup", _close_popup_safely)

                def _route_filter(route) -> None:
                    req_u = route.request.url
                    if is_ad_url(req_u, cfg):
                        try:
                            route.abort()
                        except Exception:
                            pass
                        return
                    try:
                        route.continue_()
                    except Exception:
                        pass

                page.route("**/*", _route_filter)

                def _on_request(request) -> None:
                    ru = request.url
                    if is_ad_url(ru, cfg):
                        return
                    low = ru.lower()
                    if any(ext in low for ext in (".m3u8", ".mpd", "master.txt")):
                        prio = 1 if ("master" in low or "playlist" in low or ".mpd" in low) else 2
                        if not any(s["url"] == ru for s in captured_streams):
                            captured_streams.append({"url": ru, "priority": prio, "manifest_text": None})

                def _on_response(response) -> None:
                    nonlocal cf_challenge
                    try:
                        ru = response.url
                        low = ru.lower()
                        if is_ad_url(ru, cfg):
                            return
                        if response.status in (403, 503):
                            if "challenges.cloudflare.com" in low:
                                cf_challenge = True
                        if response.status not in (200, 206):
                            return
                        ctype = (response.headers.get("content-type") or "").lower()
                        if any(k in ctype for k in ("mpegurl", "m3u8", "dash+xml")) or any(
                            ext in low for ext in (".m3u8", ".mpd", "master.txt")
                        ):
                            body = response.text()
                            stripped = body.lstrip()
                            if stripped.startswith("#EXTM3U") or "<MPD" in stripped[:400]:
                                prio = 1 if ("#EXT-X-STREAM-INF" in body or "<MPD" in stripped[:400]) else 2
                                existing = next((s for s in captured_streams if s["url"] == ru), None)
                                if existing:
                                    existing["manifest_text"] = body
                                    existing["priority"] = min(existing["priority"], prio)
                                else:
                                    captured_streams.append({"url": ru, "priority": prio, "manifest_text": body})
                                for m_sub in extract_subtitles_from_m3u8(body, ru, embed_ref, cdn_headers):
                                    merge_subtitle_entry(captured_subs, m_sub)
                        elif "json" in ctype or "getsources" in low or "/sources" in low:
                            txt = response.text()
                            if any(tok in txt for tok in (".m3u8", ".mpd", "sources", "tracks", ".vtt")):
                                data = json.loads(txt)
                                st_list, sub_list, skip_map = _extract_from_json_payload(data, embed_ref, cdn_headers)
                                for su in st_list:
                                    if not any(s["url"] == su for s in captured_streams):
                                        captured_streams.append({"url": su, "priority": 1, "manifest_text": None})
                                for sb in sub_list:
                                    merge_subtitle_entry(captured_subs, sb)
                                if skip_map:
                                    captured_skip.update(skip_map)
                        elif any(ext in low.split("?", 1)[0] for ext in (".vtt", ".srt", ".ass")) or "text/vtt" in ctype:
                            if not is_non_subtitle(ru):
                                sub_body = response.text()
                                lang, label = normalize_subtitle_lang_label(ru)
                                merge_subtitle_entry(
                                    captured_subs,
                                    {
                                        "url": ru,
                                        "lang": lang,
                                        "label": label,
                                        "default": (lang == "en"),
                                        "referer": embed_ref,
                                        "headers": dict(cdn_headers),
                                        "content": sub_body if len(sub_body) > 20 else None,
                                    },
                                )
                    except Exception:
                        pass

                page.on("request", _on_request)
                page.on("response", _on_response)

                try:
                    page.goto(
                        embed_url,
                        timeout=min(20000, max(5000, int(timeout * 1000))),
                        wait_until="domcontentloaded",
                        referer=f"{cfg.effective_base_url}/",
                    )
                except Exception:
                    pass

                start_ts = time.monotonic()
                last_click = 0.0
                while (time.monotonic() - start_ts) < float(timeout):
                    if (cancel_event and cancel_event.is_set()) or page.is_closed():
                        break
                    if any(s["priority"] <= 1 for s in captured_streams):
                        page.wait_for_timeout(800)
                        break
                    if (time.monotonic() - last_click) >= 1.5:
                        last_click = time.monotonic()
                        try:
                            page.evaluate(
                                """() => {
                                    const sels = ['#bigPlay', '.jw-bigplay', 'button[aria-label*="play" i]', '.vjs-big-play-button', 'video'];
                                    for (const sel of sels) {
                                        const el = document.querySelector(sel);
                                        if (el) { try { el.click(); break; } catch(e) {} }
                                    }
                                }"""
                            )
                        except Exception:
                            pass
                    page.wait_for_timeout(500)

                try:
                    captured_cookies = context.cookies() or []
                except Exception:
                    captured_cookies = []
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception:
        return None
    finally:
        _SHARED_BROWSER_SEMAPHORE.release()

    if cancel_event and cancel_event.is_set():
        return None

    if not captured_streams:
        if cf_challenge:
            return ResolvedStream(
                stream_url=None,
                title=_apply_audio_pref_title(fallback_title, audio_pref),
                referer=embed_ref,
                headers=cdn_headers,
                cookies=captured_cookies,
                cloudflare_challenge=True,
            )
        return None

    captured_streams.sort(key=lambda s: s["priority"])
    chosen = captured_streams[0]
    backup_urls = [s["url"] for s in captured_streams[1:]]

    return ResolvedStream(
        stream_url=chosen["url"],
        title=_apply_audio_pref_title(fallback_title, audio_pref),
        referer=embed_ref,
        headers=cdn_headers,
        subtitles=captured_subs,
        backup_urls=backup_urls,
        skip_segments=captured_skip,
        cookies=captured_cookies,
        ip_version=get_token_ip_version(chosen["url"]),
        manifest_text=chosen.get("manifest_text"),
        cloudflare_challenge=False,
    )


def _fallback_title_from_url(episode_url: str) -> str:
    """Derive a readable fallback episode title from an episode URL slug."""
    if not episode_url:
        return "Episode"
    m = re.search(r"/([^/]+?)-episode-(\d+)(?:-\d+)?/?$", urlparse(episode_url).path or "", re.I)
    if m:
        series_name = m.group(1).replace("-", " ").strip().title()
        return f"{series_name} - Episode {int(m.group(2))}"
    return "Episode"


def _resolve_server_group(
    group_servers: List[ServerOption],
    fallback_title: str,
    cfg: AniwatchConfig,
    mode: str,
    timeout: int,
    custom_headers: Optional[Dict[str, str]],
    cookie_file: Optional[str],
    cancel_event: Optional[threading.Event],
) -> Optional[ResolvedStream]:
    """Run Tier 1 HTTP extraction then Tier 2 direct-embed Playwright for one audio group."""
    tier2_candidates: List[ServerOption] = []

    if mode in ("auto", "http_only"):
        for opt in group_servers:
            if cancel_event and cancel_event.is_set():
                return None
            host = _host_of(opt.embed_url)

            if host == "gogoanime.me.uk" or host.endswith(".gogoanime.me.uk"):
                unwrapped = _unwrap_gogoanime_wrapper(opt.embed_url, cfg, cancel_event=cancel_event)
                if unwrapped:
                    tier2_candidates.append(
                        ServerOption(
                            name=opt.name,
                            audio_type=opt.audio_type,
                            embed_url=unwrapped,
                            priority=opt.priority,
                        )
                    )
                continue

            if host == "megaplay.buzz" or host.endswith(".megaplay.buzz"):
                tier2_candidates.append(opt)
                continue

            embed_headers = cfg.build_headers(
                referer=f"{cfg.effective_base_url}/",
                extra=custom_headers,
            )
            resp = http_get(
                opt.embed_url,
                headers=embed_headers,
                timeout=min(cfg.http_timeout, float(timeout)),
                cancel_event=cancel_event,
            )
            if not resp or resp.status_code != 200 or not resp.text:
                continue

            if host == "zokoanime.video" or host.endswith(".zokoanime.video") or "window.__P" in resp.text:
                res = _extract_zoko_embed(
                    opt.embed_url,
                    resp.text,
                    fallback_title=fallback_title,
                    audio_pref=opt.audio_type,
                    cfg=cfg,
                    cancel_event=cancel_event,
                )
                if res and res.stream_url:
                    return res
            else:
                res = _extract_inline_player_embed(
                    opt.embed_url,
                    resp.text,
                    fallback_title=fallback_title,
                    audio_pref=opt.audio_type,
                    cfg=cfg,
                    cancel_event=cancel_event,
                )
                if res and res.stream_url:
                    return res
                tier2_candidates.append(opt)
    else:
        for opt in group_servers:
            host = _host_of(opt.embed_url)
            if host == "gogoanime.me.uk" or host.endswith(".gogoanime.me.uk"):
                unwrapped = _unwrap_gogoanime_wrapper(opt.embed_url, cfg, cancel_event=cancel_event)
                if unwrapped:
                    tier2_candidates.append(
                        ServerOption(name=opt.name, audio_type=opt.audio_type, embed_url=unwrapped, priority=opt.priority)
                    )
            else:
                tier2_candidates.append(opt)

    if mode == "http_only":
        return None

    for opt in tier2_candidates:
        if cancel_event and cancel_event.is_set():
            return None
        res = _extract_tier2_playwright(
            opt.embed_url,
            fallback_title=fallback_title,
            audio_pref=opt.audio_type,
            cfg=cfg,
            browser_mode=mode,
            timeout=timeout,
            custom_headers=custom_headers,
            cookie_file=cookie_file,
            cancel_event=cancel_event,
        )
        if res and (res.stream_url or res.cloudflare_challenge):
            return res

    return None


def resolve_stream(
    episode_url: str,
    audio_pref: str = "sub",
    episode_id: Optional[str] = None,
    browser_mode: str = "auto",
    timeout: int = 35,
    custom_headers: Optional[Dict[str, str]] = None,
    cookie_file: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    config: Optional[AniwatchConfig] = None,
) -> Optional[ResolvedStream]:
    """
    Resolve an ``aniwatchtv.ro`` episode to a ``ResolvedStream`` using Tier 1
    HTTP extraction first and Tier 2 direct-embed Playwright fallback second.
    """
    if cancel_event and cancel_event.is_set():
        return None

    cfg = config or get_config()
    pref = (audio_pref or "sub").strip().lower()
    if pref not in ("sub", "dub"):
        pref = "sub"

    servers, page_title = get_episode_servers(
        episode_url,
        episode_id=episode_id,
        config=cfg,
        cancel_event=cancel_event,
    )
    if not servers or (cancel_event and cancel_event.is_set()):
        return None

    fallback_title = page_title or _fallback_title_from_url(episode_url)
    if page_title and episode_url:
        m_ep = re.search(r"-episode-(\d+)(?:-\d+)?/?$", urlparse(episode_url).path or "", re.I)
        if m_ep and not re.search(r"\b(?:episode|ep)\s*\d+\b", page_title, re.I):
            fallback_title = f"{page_title} - Episode {int(m_ep.group(1))}"

    mode = (browser_mode or "auto").strip().lower()
    preferred_group = sorted(
        [s for s in servers if s.audio_type == pref],
        key=lambda o: (o.priority, o.name.lower()),
    )
    fallback_group = sorted(
        [s for s in servers if s.audio_type != pref],
        key=lambda o: (o.priority, o.name.lower()),
    )

    for group in (preferred_group, fallback_group):
        if not group:
            continue
        res = _resolve_server_group(
            group,
            fallback_title=fallback_title,
            cfg=cfg,
            mode=mode,
            timeout=timeout,
            custom_headers=custom_headers,
            cookie_file=cookie_file,
            cancel_event=cancel_event,
        )
        if res is not None:
            return res

    return None
