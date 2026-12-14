"""
Shared Workflow Orchestration Helpers.

Provides adapter-agnostic orchestration over `sites.SiteRegistry` for both
`workflow_engine.server` and `workflow_engine.cli` so series search, analysis,
episode selection, batch execution, health checks, schedule queries, and
subscription updates share one single code path.
"""

import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from workflow_engine.redirect import (
    activate_workflow_redirection,
    get_adapter_base_url,
    get_site_adapter_for_url,
)

DEFAULT_CHECK_INTERVAL_MINUTES = 30

_NATIVE_BATCH_DOMAINS = (
    "youtube.com", "youtu.be", "vimeo.com", "twitch.tv",
    "twitter.com", "x.com", "tiktok.com", "instagram.com", "soundcloud.com",
)


def _get_registry():
    """Import and return `sites.SiteRegistry` lazily."""
    from sites import SiteRegistry
    return SiteRegistry


def resolve_adapter(target: Optional[str] = None, site_id: Optional[str] = None) -> Optional[Any]:
    """
    Resolve the appropriate SiteAdapter for a URL, keyword, or explicit `site_id`.

    - If `target` is an HTTP(S) URL, strictly use `SiteRegistry.get_adapter_for_url(target)`.
    - Otherwise, resolve by `site_id` or return the first registered adapter.
    """
    cleaned = (target or "").strip()
    if cleaned.lower().startswith(("http://", "https://")):
        return get_site_adapter_for_url(cleaned)

    registry = _get_registry()
    if site_id:
        return registry.get_adapter(site_id)

    adapters = registry.list_adapters()
    return adapters[0] if adapters else None


def list_registered_sites() -> List[Dict[str, Any]]:
    """Return metadata dicts for every adapter currently registered in SiteRegistry."""
    registry = _get_registry()
    return [
        {
            "site_id": getattr(adapter, "site_id", ""),
            "display_name": getattr(adapter, "display_name", getattr(adapter, "site_id", "")),
            "domains": list(getattr(adapter, "domains", None) or []),
            "base_url": get_adapter_base_url(adapter),
        }
        for adapter in registry.list_adapters()
    ]


def build_ongoing_prompt(title: str, total_episodes: int) -> str:
    """Build the canonical user confirmation prompt for ongoing series."""
    return (
        f"'{title}' is currently ongoing ({total_episodes} episode(s) available so far). "
        "Would you like to download current episodes and automatically watch for & download new episodes as they release?"
    )


def serialize_episode(ep: Any, season_title: str = "") -> Dict[str, Any]:
    """Serialize a `sites.base.EpisodeInfo` dataclass or dict into a JSON-friendly dict."""
    if isinstance(ep, dict):
        return {
            "number": int(ep.get("number", 0) or 0),
            "url": str(ep.get("url", "") or ""),
            "episode_id": ep.get("episode_id"),
            "title": str(ep.get("title", "") or ""),
            "season_number": int(ep.get("season_number", 1) or 1),
            "season_title": season_title or str(ep.get("season_title", "") or ""),
        }
    return {
        "number": int(getattr(ep, "number", 0) or 0),
        "url": str(getattr(ep, "url", "") or ""),
        "episode_id": getattr(ep, "episode_id", None),
        "title": str(getattr(ep, "title", "") or ""),
        "season_number": int(getattr(ep, "season_number", 1) or 1),
        "season_title": season_title,
    }


def serialize_series_analysis(analysis: Any) -> Dict[str, Any]:
    """Convert a `sites.base.SeriesAnalysis` into the unified API/CLI response payload."""
    seasons_out: List[Dict[str, Any]] = []
    flat_episodes: List[Dict[str, Any]] = []

    for s in getattr(analysis, "seasons", None) or []:
        s_num = int(getattr(s, "season_number", 1) or 1)
        s_title = str(getattr(s, "season_title", None) or f"Season {s_num}")
        ep_dicts = [serialize_episode(ep, season_title=s_title) for ep in (getattr(s, "episodes", None) or [])]
        flat_episodes.extend(ep_dicts)
        seasons_out.append({
            "season_number": s_num,
            "season_title": s_title,
            "anime_id": getattr(s, "anime_id", None),
            "url": getattr(s, "url", ""),
            "episode_count": len(ep_dicts),
            "episodes": ep_dicts,
        })

    is_ongoing = bool(getattr(analysis, "is_ongoing", False))
    is_completed = bool(getattr(analysis, "is_completed", False))
    total_eps = int(getattr(analysis, "total_episodes", len(flat_episodes)) or len(flat_episodes))
    title = str(getattr(analysis, "title", "Unknown Series") or "Unknown Series")
    sub_count = getattr(analysis, "sub_count", None)
    dub_count = getattr(analysis, "dub_count", None)

    return {
        "success": True,
        "site_id": getattr(analysis, "site_id", ""),
        "url": getattr(analysis, "url", ""),
        "anime_id": getattr(analysis, "anime_id", None),
        "title": title,
        "status": str(getattr(analysis, "status", "unknown") or "unknown"),
        "is_completed": is_completed,
        "is_ongoing": is_ongoing,
        "requires_auto_watch_prompt": is_ongoing,
        "prompt_message": build_ongoing_prompt(title, total_eps) if is_ongoing else None,
        "total_episodes": total_eps,
        "poster_url": getattr(analysis, "poster_url", None),
        "genres": list(getattr(analysis, "genres", None) or []),
        "sub_count": sub_count,
        "dub_count": dub_count,
        "sub_available": bool((sub_count is not None and sub_count > 0) or total_eps > 0),
        "dub_available": bool(dub_count is not None and dub_count > 0),
        "related_arcs": list(getattr(analysis, "related_arcs", None) or []),
        "seasons": seasons_out,
        "episodes": flat_episodes,
        "raw_meta": dict(getattr(analysis, "raw_meta", None) or {}),
    }


def serialize_site_health(health: Any) -> Dict[str, Any]:
    """Convert a `sites.base.SiteHealth` object into a plain JSON-serializable dict."""
    if isinstance(health, dict):
        return dict(health)
    if hasattr(health, "to_dict"):
        return health.to_dict()
    return {
        "site_id": getattr(health, "site_id", ""),
        "base_url": getattr(health, "base_url", ""),
        "reachable": bool(getattr(health, "reachable", False)),
        "status_code": getattr(health, "status_code", None),
        "captcha_provider": getattr(health, "captcha_provider", "none"),
        "cache_header": getattr(health, "cache_header", None),
        "details": getattr(health, "details", ""),
    }


def select_episodes_from_analysis(
    analysis: Any,
    scope: str = "all",
    season_number: Optional[int] = None,
    range_start: Optional[int] = None,
    range_end: Optional[int] = None,
    episode_numbers: Optional[List[int]] = None,
    series_folder: Optional[str] = None,
) -> List[Tuple[str, str]]:
    """
    Build `[(episode_url, relative_subfolder)]` pairs from a `SeriesAnalysis`
    according to requested scope (`all`, `season`, `range`, `single`, `none`).
    """
    norm_scope = (scope or "all").strip().lower()
    if norm_scope == "none":
        return []

    from download import sanitize_folder_name

    seasons = list(getattr(analysis, "seasons", None) or [])
    if not seasons:
        return []

    clean_series = sanitize_folder_name(series_folder or getattr(analysis, "title", "Series") or "Series")

    if norm_scope == "season":
        target_s = None
        if season_number is not None:
            target_s = next((s for s in seasons if int(getattr(s, "season_number", 0)) == int(season_number)), None)
        if target_s is None:
            aid = str(getattr(analysis, "anime_id", "") or "")
            if aid:
                target_s = next((s for s in seasons if str(getattr(s, "anime_id", "") or "") == aid), None)
        if target_s is None:
            target_s = seasons[0]
        chosen_seasons = [target_s]
    else:
        chosen_seasons = seasons

    use_season_sub = len(chosen_seasons) > 1
    items: List[Tuple[str, str]] = []
    seen_urls = set()

    ep_num_filter = set(int(x) for x in episode_numbers) if episode_numbers else None
    r_start = range_start
    r_end = range_end
    if r_start is not None and r_end is not None and r_start > r_end:
        r_start, r_end = r_end, r_start

    raw_meta = getattr(analysis, "raw_meta", None) or {}
    target_single_norm = str(raw_meta.get("resolved_url") or raw_meta.get("input_url") or "").strip().rstrip("/").lower()

    for s in chosen_seasons:
        s_title = sanitize_folder_name(getattr(s, "season_title", None) or f"Season {getattr(s, 'season_number', 1)}")
        sub_path = os.path.join(clean_series, s_title) if use_season_sub else clean_series
        for ep in getattr(s, "episodes", None) or []:
            ep_url = str(getattr(ep, "url", "") or "").strip()
            if not ep_url or ep_url in seen_urls:
                continue
            ep_num = int(getattr(ep, "number", 0) or 0)
            if norm_scope == "range":
                if ep_num_filter is not None and ep_num not in ep_num_filter:
                    continue
                if r_start is not None and ep_num < r_start:
                    continue
                if r_end is not None and ep_num > r_end:
                    continue
            seen_urls.add(ep_url)
            items.append((ep_url, sub_path))

    if norm_scope == "single" and items:
        if target_single_norm:
            for pair in items:
                if pair[0].strip().rstrip("/").lower() == target_single_norm:
                    return [pair]
        return [items[0]]

    return items


def collect_known_episode_numbers(analysis: Any) -> List[int]:
    """Collect sorted unique episode numbers from the primary/first season of a SeriesAnalysis."""
    seasons = list(getattr(analysis, "seasons", None) or [])
    if not seasons:
        return []
    aid = str(getattr(analysis, "anime_id", "") or "")
    target_s = next((s for s in seasons if aid and str(getattr(s, "anime_id", "") or "") == aid), seasons[0])
    return sorted({
        int(getattr(ep, "number", 0))
        for ep in (getattr(target_s, "episodes", None) or [])
        if getattr(ep, "number", None) is not None
    })


_VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov"}
_AUDIO_EXTS = {".mp3", ".m4a", ".opus", ".aac"}
_EP_FILE_RE = re.compile(
    r"(?:\b(?:episode|ep)\s*[-_.]?\s*|S\d+E|\bE)(\d{1,4})\b|[-_\s\[](\d{1,4})\]?$",
    re.I,
)
_EP_URL_RE = re.compile(r"(?:-episode-|episode[-_/]?)(\d{1,4})(?:-\d+)?/?(?:[?#]|$)", re.I)


def _extract_ep_num_from_filename(filename: str) -> Optional[int]:
    """Extract an episode number from a downloaded media filename stem."""
    stem = os.path.splitext(os.path.basename(filename or ""))[0]
    if not stem:
        return None
    m = _EP_FILE_RE.search(stem)
    if not m:
        return None
    num_str = m.group(1) or m.group(2)
    try:
        return int(num_str) if num_str else None
    except ValueError:
        return None


def _extract_ep_num_from_url(url: str) -> Optional[int]:
    """Extract an episode number from a series episode URL when present."""
    if not url:
        return None
    m = _EP_URL_RE.search(url)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None
    return None


def _index_completed_episodes_in_dir(directory: str, audio_only: bool = False) -> Dict[int, str]:
    """Return ``{episode_number: filepath}`` for valid completed media files in ``directory``."""
    found: Dict[int, str] = {}
    if not directory or not os.path.isdir(directory):
        return found
    allowed_exts = _AUDIO_EXTS if audio_only else _VIDEO_EXTS
    try:
        entries = os.listdir(directory)
    except OSError:
        return found
    entry_set = {e.lower() for e in entries}
    for name in entries:
        ext = os.path.splitext(name)[1].lower()
        if ext not in allowed_exts:
            continue
        lower_name = name.lower()
        stem_lower = os.path.splitext(lower_name)[0]
        # Skip incomplete downloads still holding .part / .ytdl / .temp.<ext> markers
        if (
            f"{lower_name}.part" in entry_set
            or f"{lower_name}.ytdl" in entry_set
            or f"{stem_lower}.temp{ext}" in entry_set
        ):
            continue
        full_path = os.path.join(directory, name)
        try:
            if not os.path.isfile(full_path) or os.path.getsize(full_path) <= 1024 * 1024:
                continue
        except OSError:
            continue
        ep_num = _extract_ep_num_from_filename(name)
        if ep_num is not None and ep_num not in found:
            found[ep_num] = full_path
    return found


def scan_existing_episodes(
    items: List[Any],
    target_dir: str,
    audio_only: bool = False,
    force_redownload: bool = False,
) -> Tuple[List[Any], List[Dict[str, Any]]]:
    """
    Inspect destination folders before stream sniffing and split ``items`` into
    ``(pending_items, skipped_records)`` so already-downloaded episodes are skipped.
    """
    if force_redownload or not items:
        return list(items), []

    dir_cache: Dict[str, Dict[int, str]] = {}
    pending: List[Any] = []
    skipped: List[Dict[str, Any]] = []

    for item in items:
        ep_url = item[0] if isinstance(item, tuple) else item
        subfolder = item[1] if isinstance(item, tuple) and len(item) > 1 else ""
        item_dir = os.path.join(target_dir, subfolder) if subfolder else target_dir
        ep_num = _extract_ep_num_from_url(str(ep_url or ""))

        matched_file: Optional[str] = None
        if ep_num is not None:
            if item_dir not in dir_cache:
                dir_cache[item_dir] = _index_completed_episodes_in_dir(item_dir, audio_only=audio_only)
            matched_file = dir_cache[item_dir].get(ep_num)

        if matched_file:
            skipped.append({
                "url": str(ep_url),
                "episode": ep_num,
                "file": matched_file,
                "success": True,
                "skipped": True,
                "count": 1,
                "message": f"Skipped already-downloaded Episode {ep_num}: {os.path.basename(matched_file)}",
            })
        else:
            pending.append(item)

    return pending, skipped


class AggregateSpeedTracker:
    """Thread-safe aggregate download speed tracker across concurrent workers."""

    def __init__(self, stale_seconds: float = 5.0) -> None:
        self._lock = threading.RLock()
        self._stale_seconds = float(stale_seconds)
        self._workers: Dict[Any, Tuple[float, float]] = {}

    def update(self, worker_key: Any, speed_bps: Optional[float]) -> None:
        now = time.monotonic()
        val = float(speed_bps) if speed_bps and speed_bps > 0 else 0.0
        with self._lock:
            self._workers[worker_key] = (val, now)

    def finish(self, worker_key: Any) -> None:
        with self._lock:
            self._workers.pop(worker_key, None)

    def snapshot(self) -> Dict[str, float]:
        now = time.monotonic()
        total_bps = 0.0
        active = 0
        with self._lock:
            stale_keys = [
                k for k, (_, ts) in self._workers.items()
                if (now - ts) > self._stale_seconds
            ]
            for k in stale_keys:
                self._workers.pop(k, None)
            for spd, _ in self._workers.values():
                if spd > 0:
                    total_bps += spd
                    active += 1
        return {
            "bytes_per_sec": total_bps,
            "mb_per_sec": total_bps / 1_000_000.0,
            "mib_per_sec": total_bps / (1024.0 * 1024.0),
            "mbps": (total_bps * 8.0) / 1_000_000.0,
            "active_workers": float(active),
        }


def run_batch_download_items(
    items: List[Any],
    target_dir: str,
    audio_only: bool = False,
    max_resolution: Optional[int] = 1080,
    max_workers: int = 4,
    concurrent_fragments: Optional[int] = None,
    force_redownload: bool = False,
    embed_subtitles: bool = True,
    cookies_browser: Optional[str] = None,
    cookie_file: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    cancel_event: Optional[threading.Event] = None,
    browser_mode: str = "auto",
    audio_pref: str = "sub",
    progress_callback_factory: Optional[Callable[[str], Callable[[Dict[str, Any]], None]]] = None,
    speed_callback: Optional[Callable[[Dict[str, float]], None]] = None,
    on_item_complete: Optional[Callable[[Dict[str, Any], int], None]] = None,
    log_callback: Optional[Callable[[str], None]] = None,
    download_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Shared batch download executor for both `workflow_engine.server` and `workflow_engine.cli`.

    Scans existing downloaded episodes first, activates runtime redirection, scales
    worker and HLS fragment concurrency for high-bandwidth throughput, tracks live
    aggregate speed, and invokes `download.download_single_video`.
    """
    if not items:
        return []

    activate_workflow_redirection()
    from download import StreamPrefetcher, download_single_video, is_sniffer_available, sanitize_path
    eff_download_fn = download_fn or download_single_video

    ev = cancel_event or threading.Event()
    base_dir = sanitize_path(os.path.abspath(target_dir))
    os.makedirs(base_dir, exist_ok=True)

    pending_items, skipped_results = scan_existing_episodes(
        items,
        base_dir,
        audio_only=audio_only,
        force_redownload=force_redownload,
    )
    if skipped_results and log_callback:
        ep_labels = [str(r["episode"]) for r in skipped_results if r.get("episode") is not None]
        log_callback(
            f"Found {len(skipped_results)}/{len(items)} episode(s) already downloaded "
            f"(skipping {', '.join(ep_labels[:12])}{'...' if len(ep_labels) > 12 else ''})."
        )
    if not pending_items:
        return skipped_results

    first_u = pending_items[0][0] if isinstance(pending_items[0], tuple) else pending_items[0]
    first_domain = (urlparse(str(first_u)).netloc or "").split(":")[0].lower()
    is_native_batch = any(d in first_domain for d in _NATIVE_BATCH_DOMAINS)

    eff_workers = max(1, min(6, int(max_workers)))
    if concurrent_fragments is not None:
        eff_fragments = max(1, min(32, int(concurrent_fragments)))
    elif eff_workers <= 1:
        eff_fragments = 16
    elif eff_workers == 2:
        eff_fragments = 12
    elif eff_workers == 3:
        eff_fragments = 8
    else:
        eff_fragments = 6

    speed_tracker = AggregateSpeedTracker()

    prefetcher = None
    try:
        if len(pending_items) > 1 and is_sniffer_available() and not is_native_batch:
            prefetcher = StreamPrefetcher(
                pending_items,
                max_workers=eff_workers,
                buffer_size=max(4, eff_workers * 2),
                browser_mode=browser_mode,
                audio_pref=audio_pref,
                cookie_file=cookie_file,
            )
            prefetcher.start()
    except Exception:
        prefetcher = None

    def _worker(idx: int, item: Any) -> Dict[str, Any]:
        if ev.is_set():
            u_str = item[0] if isinstance(item, tuple) else item
            return {"url": u_str, "success": False, "cancelled": True, "count": 0, "message": "Cancelled by user"}
        if isinstance(item, tuple):
            single_url, subfolder = item
            item_dir = sanitize_path(os.path.join(base_dir, subfolder)) if subfolder else base_dir
        else:
            single_url = item
            item_dir = base_dir
        os.makedirs(item_dir, exist_ok=True)
        inner_pcb = progress_callback_factory(single_url) if progress_callback_factory else None

        def _wrapped_pcb(info: Dict[str, Any]) -> None:
            if isinstance(info, dict):
                st = info.get("status")
                if st == "downloading":
                    speed_tracker.update(idx, info.get("speed"))
                elif st == "finished":
                    speed_tracker.finish(idx)
                if speed_callback:
                    try:
                        speed_callback(speed_tracker.snapshot())
                    except Exception:
                        pass
            if inner_pcb:
                inner_pcb(info)

        dl_kwargs: Dict[str, Any] = {
            "url": single_url,
            "output_path": item_dir,
            "thread_id": idx + 1,
            "audio_only": audio_only,
            "max_resolution": max_resolution,
            "cookie_file": cookie_file,
            "cookies_from_browser": cookies_browser,
            "referer": referer,
            "custom_headers": custom_headers,
            "embed_subtitles": embed_subtitles,
            "max_workers": eff_workers,
            "concurrent_fragments": eff_fragments,
            "progress_callback": _wrapped_pcb if (inner_pcb or speed_callback) else None,
            "cancel_event": ev,
            "browser_mode": browser_mode,
            "audio_pref": audio_pref,
        }
        try:
            if log_callback:
                log_callback(f"Worker #{idx + 1} processing: {single_url}")
            try:
                return eff_download_fn(**dl_kwargs)
            except TypeError:
                dl_kwargs.pop("concurrent_fragments", None)
                return eff_download_fn(**dl_kwargs)
        except Exception as exc:
            if log_callback:
                log_callback(f"Worker #{idx + 1} error: {exc}")
            return {"url": single_url, "success": False, "count": 0, "message": f"Unexpected error: {exc}"}
        finally:
            speed_tracker.finish(idx)

    results: List[Dict[str, Any]] = list(skipped_results)
    executor = ThreadPoolExecutor(max_workers=eff_workers)
    try:
        future_to_url = {}
        for idx, item in enumerate(pending_items):
            if ev.is_set():
                break
            if idx > 0 and len(pending_items) > 1:
                delay = 0.15
                if ev.wait(delay):
                    break
            fut = executor.submit(_worker, idx, item)
            future_to_url[fut] = (item[0] if isinstance(item, tuple) else item)
        for fut in as_completed(future_to_url):
            if ev.is_set():
                break
            res = fut.result()
            results.append(res)
            if on_item_complete:
                on_item_complete(res, len(results))
    finally:
        if ev.is_set():
            executor.shutdown(wait=False, cancel_futures=True)
        else:
            executor.shutdown(wait=True)
        if prefetcher is not None:
            prefetcher.stop()

    return results


def _get_watcher():
    """Import the cross-site SQLite SubscriptionWatcher module from `sites.watcher`."""
    from sites import watcher
    return watcher


def _normalize_sub_dict(sub: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Ensure both `sub_id` and `id` keys are present on subscription dicts."""
    if not isinstance(sub, dict):
        return sub
    out = dict(sub)
    sid = out.get("sub_id") or out.get("id")
    if sid:
        out["sub_id"] = sid
        out["id"] = sid
    return out


def add_subscription_record(
    site_id: str,
    anime_id: str,
    title: str,
    series_url: str,
    known_episodes: List[int],
    status: str = "ongoing",
    audio_pref: str = "sub",
    output_dir: Optional[str] = None,
    auto_download: bool = True,
    check_interval_minutes: int = DEFAULT_CHECK_INTERVAL_MINUTES,
    poster_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Register or update an ongoing-series auto-watch subscription."""
    watcher = _get_watcher()
    res = watcher.add_subscription(
        anime_id=str(anime_id),
        title=title,
        series_url=series_url,
        known_episodes=list(known_episodes),
        status=status,
        audio_pref=audio_pref,
        output_dir=output_dir or "",
        auto_download=auto_download,
        enabled=auto_download,
        site_id=site_id,
        check_interval_minutes=check_interval_minutes,
        poster_url=poster_url,
    )
    return _normalize_sub_dict(res) or {}


def list_subscription_records() -> List[Dict[str, Any]]:
    """Return all registered auto-watch subscriptions."""
    watcher = _get_watcher()
    return [_normalize_sub_dict(s) for s in watcher.list_subscriptions() if isinstance(s, dict)]


def toggle_subscription_record(sub_id: str, enabled: Optional[bool] = None) -> Optional[Dict[str, Any]]:
    """Toggle or set enabled state on a subscription."""
    watcher = _get_watcher()
    return _normalize_sub_dict(watcher.toggle_subscription(sub_id, enabled=enabled))


def remove_subscription_record(sub_id: str) -> bool:
    """Remove a subscription by ID."""
    watcher = _get_watcher()
    return bool(watcher.remove_subscription(sub_id))


def check_subscriptions_and_queue(
    queue_callback: Callable[[Dict[str, Any], List[Tuple[str, str]]], Optional[str]],
    sub_id: Optional[str] = None,
    force: bool = True,
) -> Dict[str, Any]:
    """
    Check active subscriptions against their registered `SiteAdapter.check_new_episodes`,
    queue any newly discovered episodes via `queue_callback(sub_dict, new_ep_items)`,
    and persist updated `known_episodes` cleanly.
    """
    from download import sanitize_folder_name

    queued_tasks: List[Dict[str, Any]] = []

    def _enqueue_for_sub(sub_dict: Dict[str, Any], new_eps: List[Any]) -> Optional[str]:
        if not new_eps:
            return None
        title_folder = sanitize_folder_name(sub_dict.get("title") or f"Anime_{sub_dict.get('anime_id', '')}")
        download_items: List[Tuple[str, str]] = []
        ep_nums: List[int] = []
        for ep in new_eps:
            ep_url = str(ep.get("url", "") if isinstance(ep, dict) else getattr(ep, "url", "") or "").strip()
            ep_num = int(ep.get("number", 0) if isinstance(ep, dict) else getattr(ep, "number", 0) or 0)
            if ep_url:
                download_items.append((ep_url, title_folder))
                ep_nums.append(ep_num)
        if not download_items:
            return None
        task_id = queue_callback(sub_dict, download_items)
        queued_tasks.append({
            "sub_id": sub_dict.get("sub_id") or sub_dict.get("id"),
            "title": sub_dict.get("title"),
            "task_id": task_id,
            "episodes": ep_nums,
        })
        return task_id

    watcher = _get_watcher()
    if sub_id is not None:
        try:
            res_list = [watcher.check_subscription_updates(sub_id, enqueue_callback=_enqueue_for_sub)]
        except Exception as exc:
            res_list = [{
                "found": True,
                "sub_id": sub_id,
                "new_episodes": [],
                "new_count": 0,
                "queued": False,
                "error": str(exc),
            }]
    else:
        res_list = watcher.check_all_due(force=force, enqueue_callback=_enqueue_for_sub)

    checked = sum(1 for r in res_list if r.get("found", True))
    total_new = sum(int(r.get("new_count", 0) or 0) for r in res_list)
    errors = [{"sub_id": r.get("sub_id"), "error": r["error"]} for r in res_list if r.get("error")]

    out: Dict[str, Any] = {
        "success": True,
        "checked": checked,
        "new_episodes_found": total_new,
        "queued_tasks": queued_tasks,
        "subscriptions": list_subscription_records(),
    }
    if errors:
        out["errors"] = errors
    return out
