"""
Playwright-based stream extractor for ``cinejoy.pk``.

Cinejoy resolves streams through a client-side SvelteKit player + ``crush.wasm``
and serves unencrypted fMP4 HLS manifests (sometimes with ``Content-Type: image/jpeg``
and ``.jpg``/``.png``/``.jpeg`` segment extensions). Because local ISPs may block
``api.themoviedb.org``, this extractor resolves TMDB via DoH and passes
``--host-resolver-rules`` to Chromium without bypassing any CAPTCHA or DRM.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

from browser_launcher import _BROWSER_SEMAPHORE
from sites.base import (
    DEFAULT_CHROME_USER_AGENT,
    ResolvedStream,
    detect_non_brave_channel,
    is_non_subtitle,
    merge_subtitle_entry,
    normalize_subtitle_lang_label,
    resolve_doh_ip,
    sanitize_user_agent,
)
from sites.cinejoy_pk import catalog
from sites.cinejoy_pk.config import CinejoyConfig, TMDB_API_HOST, get_config

_CHALLENGE_MARKERS = (
    "just a moment",
    "cf-challenge",
    "verify you are human",
    "quick check",
    "not a bot",
    "checking your browser",
    "turnstile",
    "recaptcha",
    "hcaptcha",
)


def _has_anti_bot_gate(title: str, body_text: str) -> bool:
    """Detect whether the loaded page is an anti-bot/CAPTCHA gate (never bypassed)."""
    combined = f"{title or ''}\n{body_text or ''}".lower()
    return any(marker in combined for marker in _CHALLENGE_MARKERS)


def _guess_sub_entry_from_url(url: str, referer: str, headers: Dict[str, str]) -> Dict[str, Any]:
    """Build a normalized subtitle entry from an HLS VTT URL like ``sub_eng_2.vtt``."""
    lang, label = normalize_subtitle_lang_label(url=url)
    return {
        "url": url,
        "lang": lang,
        "label": label,
        "referer": referer,
        "headers": dict(headers),
        "default": lang == "en",
    }


def _close_popup_safely(popup: Any, main_page: Any) -> None:
    """Close unexpected ad/tracker popup tabs without failing extraction."""
    try:
        if popup != main_page:
            popup.close()
    except Exception:
        pass


def build_cinejoy_headers(config: Optional[CinejoyConfig] = None, user_agent: Optional[str] = None) -> Dict[str, str]:
    """
    Build strict playback headers for Cinejoy HLS CDNs.

    Live verification showed ``Referer: https://cinejoy.pk/`` returns ``200 OK``
    while rewriting ``Referer`` to the CDN origin returns ``404``.
    """
    cfg = config or get_config()
    base = cfg.effective_base_url.rstrip("/")
    return {
        "User-Agent": sanitize_user_agent(user_agent or DEFAULT_CHROME_USER_AGENT),
        "Referer": f"{base}/",
        "Origin": base,
    }


def _resolve_tmdb_host_rules() -> List[str]:
    """Return Chromium ``--host-resolver-rules`` mapping ``api.themoviedb.org`` via DoH."""
    tmdb_ip = resolve_doh_ip(TMDB_API_HOST)
    if tmdb_ip:
        return [f"--host-resolver-rules=MAP {TMDB_API_HOST} {tmdb_ip}"]
    return []


def resolve_stream(
    episode_url: str,
    audio_pref: str = "sub",
    episode_id: Optional[str] = None,
    browser_mode: str = "auto",
    timeout: int = 40,
    custom_headers: Optional[Dict[str, str]] = None,
    cookie_file: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    config: Optional[CinejoyConfig] = None,
) -> Optional[ResolvedStream]:
    """
    Resolve a ``cinejoy.pk`` movie or TV episode URL into a ``ResolvedStream``.

    - Returns ``None`` immediately when ``browser_mode == "http_only"`` because stream
      discovery relies on the SvelteKit player's client-side ``crush.wasm`` flow.
    - Never bypasses CAPTCHA/Turnstile/anti-bot/DRM gates; returns
      ``ResolvedStream(stream_url=None, cloudflare_challenge=True, ...)`` if gated.
    """
    del audio_pref, episode_id, cookie_file  # Unused by Cinejoy's public player
    if cancel_event and cancel_event.is_set():
        return None
    if (browser_mode or "auto").strip().lower() == "http_only":
        return None

    cfg = config or get_config()
    parsed = catalog.parse_cinejoy_url(episode_url)
    base_url = cfg.effective_base_url.rstrip("/")
    watch_url = f"{base_url}{parsed['watch_path']}" if parsed.get("watch_path") else episode_url

    headers = build_cinejoy_headers(
        config=cfg,
        user_agent=(custom_headers or {}).get("User-Agent") if custom_headers else None,
    )

    # Fetch external subtitle list concurrently/early as clean fallback & title hint.
    subs_payload: Dict[str, Any] = {}
    fallback_title = f"Cinejoy {parsed.get('tmdb_id') or 'Video'}"
    if parsed.get("tmdb_id"):
        subs_payload = catalog.fetch_subtitles_payload(
            media_type=parsed.get("media_type") or "movie",
            tmdb_id=parsed["tmdb_id"],
            season=parsed.get("season"),
            episode=parsed.get("episode"),
            config=cfg,
            cancel_event=cancel_event,
        )
        fallback_title = catalog.derive_title_from_subtitles(subs_payload, fallback=fallback_title)

    if cancel_event and cancel_event.is_set():
        return None

    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None

    headless = (browser_mode or "auto").strip().lower() != "visible"
    launch_args = _resolve_tmdb_host_rules()
    channel = detect_non_brave_channel()
    max_wait = max(12, int(timeout or cfg.playwright_timeout))

    found_manifests: List[Dict[str, Any]] = []
    found_subtitles: List[Dict[str, Any]] = []
    gate_detected = False
    page_title = fallback_title
    lock = threading.Lock()

    with _BROWSER_SEMAPHORE:
        if cancel_event and cancel_event.is_set():
            return None
        with sync_playwright() as p:
            launch_kwargs: Dict[str, Any] = {
                "headless": headless,
                "args": launch_args,
            }
            if channel:
                launch_kwargs["channel"] = channel
            try:
                browser = p.chromium.launch(**launch_kwargs)
            except Exception:
                launch_kwargs.pop("channel", None)
                browser = p.chromium.launch(**launch_kwargs)

            try:
                ctx = browser.new_context(
                    accept_downloads=False,
                    permissions=[],
                    user_agent=headers["User-Agent"],
                )
                page = ctx.new_page()
                ctx.on("page", lambda pop: _close_popup_safely(pop, page))

                def _route_filter(route: Any) -> None:
                    req_url = route.request.url
                    if cfg.is_ad_url(req_url):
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

                def _on_response(resp: Any) -> None:
                    try:
                        r_url = resp.url or ""
                        status = int(resp.status or 0)
                        if status not in (200, 206):
                            return
                        low_url = r_url.lower()
                        ct = (resp.headers.get("content-type") or "").lower()

                        if low_url.endswith(".vtt") or "text/vtt" in ct:
                            if not is_non_subtitle(r_url):
                                with lock:
                                    merge_subtitle_entry(
                                        found_subtitles,
                                        _guess_sub_entry_from_url(r_url, headers["Referer"], headers),
                                    )
                            return

                        looks_like_manifest = (
                            ".m3u8" in low_url
                            or ".mpd" in low_url
                            or "mpegurl" in ct
                            or "dash+xml" in ct
                        )
                        if not looks_like_manifest:
                            return
                        # Disguised HLS playlists arrive as Content-Type: image/jpeg; verify body header.
                        body_text = resp.text() or ""
                        stripped = body_text.lstrip()
                        if not (stripped.startswith("#EXTM3U") or stripped.startswith("<MPD") or "<?xml" in stripped[:64]):
                            return
                        is_master = "#EXT-X-STREAM-INF" in stripped or "<MPD" in stripped
                        with lock:
                            found_manifests.append(
                                {
                                    "url": r_url,
                                    "is_master": is_master,
                                    "manifest_text": body_text,
                                }
                            )
                    except Exception:
                        return

                page.on("response", _on_response)

                try:
                    page.goto(watch_url, wait_until="domcontentloaded", timeout=min(30000, max_wait * 1000))
                except Exception:
                    return None

                deadline = time.monotonic() + max_wait
                checked_gate = False
                while time.monotonic() < deadline:
                    if cancel_event and cancel_event.is_set():
                        return None
                    with lock:
                        has_master = any(m["is_master"] for m in found_manifests)
                        has_any = bool(found_manifests)
                    if has_master:
                        # Allow brief window for embedded HLS subtitle tracks to finish arriving.
                        page.wait_for_timeout(1500)
                        break
                    if has_any and (deadline - time.monotonic()) < (max_wait - 6):
                        break
                    if not checked_gate and (deadline - time.monotonic()) < (max_wait - 2):
                        checked_gate = True
                        try:
                            cur_title = page.title() or ""
                            body_snip = page.evaluate("() => ((document.body && document.body.innerText) || '').slice(0, 600)")
                            if _has_anti_bot_gate(cur_title, body_snip):
                                gate_detected = True
                                page_title = catalog.clean_page_title(cur_title, fallback=fallback_title)
                                break
                        except Exception:
                            pass
                    page.wait_for_timeout(500)

                try:
                    doc_title = page.title() or ""
                    page_title = catalog.clean_page_title(doc_title, fallback=fallback_title)
                except Exception:
                    pass
            finally:
                try:
                    browser.close()
                except Exception:
                    pass

    if gate_detected and not found_manifests:
        return ResolvedStream(
            stream_url=None,
            title=page_title,
            referer=headers["Referer"],
            headers=headers,
            cloudflare_challenge=True,
        )

    if not found_manifests:
        return None

    # Prefer master playlists (multi-resolution) over single-variant media playlists.
    chosen = next((m for m in found_manifests if m["is_master"]), found_manifests[0])
    backups = [m["url"] for m in found_manifests if m["url"] != chosen["url"]]

    # Merge external subs2.wing.st tracks after embedded HLS VTT tracks.
    for ext_sub in catalog.extract_subtitles_from_payload(subs_payload, max_per_language=1):
        ext_entry = dict(ext_sub)
        ext_entry.setdefault("referer", headers["Referer"])
        ext_entry.setdefault("headers", dict(headers))
        merge_subtitle_entry(found_subtitles, ext_entry)

    return ResolvedStream(
        stream_url=chosen["url"],
        title=page_title,
        referer=headers["Referer"],
        headers=headers,
        subtitles=found_subtitles,
        backup_urls=backups,
        manifest_text=chosen.get("manifest_text"),
    )
