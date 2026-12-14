#!/usr/bin/env python3
"""
Universal Video Downloader - Web GUI & REST API Backend
Provides REST endpoints for local/remote web interfaces and Appsmith integration,
and serves the built-in modern dark-mode Web GUI.
"""

import os
import sys
import shutil
import uuid
import fnmatch
import threading
import subprocess
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional, List, Dict, Any
from urllib.parse import urlparse, quote

_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_PACKAGE_DIR)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from workflow_engine.redirect import (
    activate_workflow_redirection,
    get_adapter_base_url,
    is_redirection_active,
)
from workflow_engine.workflows import DEFAULT_CHECK_INTERVAL_MINUTES

# Activate workflow module redirection BEFORE importing download.py
activate_workflow_redirection(bind_download=False)

# Safe UTF-8 console output on Windows
if sys.platform == 'win32':
    try:
        if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

from fastapi import FastAPI, HTTPException, BackgroundTasks, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from download import (
    parse_multiple_urls,
    parse_curl_command,
    sanitize_folder_name,
    sanitize_path,
    download_single_video,
    DEFAULT_CONCURRENT_WORKERS,
    get_available_formats,
)
from cleanup_downloads import (
    cleanup_incomplete_downloads,
    MEDIA_EXTENSIONS,
    INTERMEDIATE_STREAM,
    CLEANUP_PATTERNS
)

# Now that download.py is loaded, bind module attributes & register adapter domains at import time
activate_workflow_redirection(bind_download=True)

BASE_DIR = _REPO_ROOT
DOWNLOADS_DIR = os.path.join(BASE_DIR, 'downloads')
WORKFLOW_WEB_DIR = os.path.join(_PACKAGE_DIR, 'web')
WEB_DIR = os.path.join(BASE_DIR, 'web')

os.makedirs(DOWNLOADS_DIR, exist_ok=True)

# In-memory thread-safe log stream buffer
logs_lock = threading.Lock()
logs_store = deque(maxlen=600)


def append_system_log(msg: str):
    """Appends a timestamped log entry to the in-memory stream buffer."""
    if not msg:
        return
    clean = msg.rstrip()
    if not clean:
        return
    ts = datetime.now().strftime("%H:%M:%S")
    with logs_lock:
        logs_store.append(f"[{ts}] {clean}")


class LogTeeRedirector:
    """Tees stdout/stderr to console and web log stream buffer."""
    def __init__(self, original_stream):
        while isinstance(original_stream, LogTeeRedirector):
            original_stream = original_stream.original_stream
        self.original_stream = original_stream
        self._tls = threading.local()

    def isatty(self):
        if hasattr(self.original_stream, 'isatty'):
            return self.original_stream.isatty()
        return False

    def fileno(self):
        if hasattr(self.original_stream, 'fileno'):
            return self.original_stream.fileno()
        raise OSError("fileno not available")

    def write(self, text: str):
        if getattr(self._tls, 'in_write', False):
            return
        self._tls.in_write = True
        try:
            if self.original_stream:
                try:
                    self.original_stream.write(text)
                    self.original_stream.flush()
                except Exception:
                    pass
            if text and text.strip():
                for line in text.splitlines():
                    if line.strip():
                        append_system_log(line.strip())
        finally:
            self._tls.in_write = False

    def flush(self):
        if self.original_stream:
            try:
                self.original_stream.flush()
            except Exception:
                pass

    def __getattr__(self, name):
        return getattr(self.original_stream, name)



# Redirect stdout and stderr safely for web log streaming
sys.stdout = LogTeeRedirector(sys.stdout)
sys.stderr = LogTeeRedirector(sys.stderr)

append_system_log("Universal Video Downloader Web Engine initialized")


_watcher_lock = threading.RLock()
_watcher_stop_event = threading.Event()
_watcher_thread: Optional[threading.Thread] = None


def is_background_watcher_running() -> bool:
    """Return True if the workflow subscription watcher thread is alive."""
    with _watcher_lock:
        return bool(_watcher_thread is not None and _watcher_thread.is_alive())


def _watcher_loop(poll_interval_seconds: float) -> None:
    """Periodically poll active ongoing-series subscriptions for newly released episodes."""
    from workflow_engine.workflows import check_subscriptions_and_queue

    interval = max(5.0, float(poll_interval_seconds))
    while not _watcher_stop_event.is_set():
        if _watcher_stop_event.wait(interval):
            break
        try:
            res = check_subscriptions_and_queue(queue_callback=_queue_subscription_episodes, force=False)
            if res.get("new_episodes_found", 0) > 0:
                append_system_log(
                    f"[Workflow Watcher] Queued {res['new_episodes_found']} new episode(s) across {len(res['queued_tasks'])} subscription(s)."
                )
        except Exception as exc:
            append_system_log(f"[Workflow Watcher] Check cycle note: {exc}")


def start_background_watcher(poll_interval_seconds: Optional[float] = None) -> bool:
    """Start the background subscription watcher thread if not already running or disabled."""
    global _watcher_thread
    if os.environ.get("WORKFLOW_DISABLE_WATCHER", "").strip() == "1":
        return False
    interval = poll_interval_seconds
    if interval is None:
        try:
            interval = float(os.environ.get("WORKFLOW_WATCHER_INTERVAL", "60"))
        except ValueError:
            interval = 60.0
    with _watcher_lock:
        if _watcher_thread is not None and _watcher_thread.is_alive():
            return False
        _watcher_stop_event.clear()
        _watcher_thread = threading.Thread(
            target=_watcher_loop,
            args=(interval,),
            daemon=True,
            name="WorkflowSubscriptionWatcher",
        )
        _watcher_thread.start()
        return True


def stop_background_watcher(timeout: float = 2.0) -> None:
    """Signal the background subscription watcher thread to stop and wait briefly for exit."""
    global _watcher_thread
    with _watcher_lock:
        _watcher_stop_event.set()
        t = _watcher_thread
        _watcher_thread = None
    if t is not None and t.is_alive():
        t.join(timeout=timeout)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Ensure redirection is active on startup and shut down background watcher cleanly."""
    activate_workflow_redirection()
    start_background_watcher()
    try:
        yield
    finally:
        stop_background_watcher()


app = FastAPI(
    title="Universal Video Downloader Workflow Studio API",
    description="REST API with SiteRegistry adapter workflows, ongoing series auto-watch, and redirected download engine",
    version="2.1.0",
    lifespan=lifespan,
)

# Enable CORS for Appsmith (local Docker or cloud) and web clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory thread-safe task store
tasks_lock = threading.RLock()
tasks_store: Dict[str, Dict[str, Any]] = {}
task_cancel_events: Dict[str, threading.Event] = {}


def _get_header_ci(headers: Optional[Dict[str, str]], name: str) -> Optional[str]:
    """Case-insensitive header lookup."""
    if not headers:
        return None
    target = name.lower()
    for k, v in headers.items():
        if k.lower() == target:
            return v
    return None


def _prune_old_tasks_locked(max_keep: int = 50) -> None:
    """Prune oldest finished tasks when tasks_store exceeds max_keep (caller holds tasks_lock)."""
    if len(tasks_store) <= max_keep:
        return
    finished = sorted(
        (
            (tid, t.get("created_at", ""))
            for tid, t in tasks_store.items()
            if t.get("status") not in ("queued", "running")
        ),
        key=lambda item: item[1],
    )
    to_remove = len(tasks_store) - max_keep
    for tid, _ in finished[:to_remove]:
        tasks_store.pop(tid, None)
        task_cancel_events.pop(tid, None)


def format_bytes(num_bytes: int) -> str:
    """Format bytes into a human-readable string (KB, MB, GB)."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    elif num_bytes < 1024 ** 2:
        return f"{num_bytes / 1024:.1f} KB"
    elif num_bytes < 1024 ** 3:
        return f"{num_bytes / (1024 ** 2):.1f} MB"
    else:
        return f"{num_bytes / (1024 ** 3):.2f} GB"


class DownloadRequest(BaseModel):
    urls: str = Field(..., description="Single URL, comma-separated URLs, newline-separated URLs, or cURL command")
    format: str = Field("mp4", description="'mp4' for video or 'mp3' for audio only")
    max_resolution: Optional[int] = Field(None, description="Max resolution height (e.g. 2160, 1440, 1080, 720, 480)")
    workers: int = Field(4, ge=1, le=10, description="Concurrent download workers")
    concurrent_fragments: Optional[int] = Field(None, ge=1, le=32, description="Concurrent HLS fragments per worker")
    force_redownload: bool = Field(False, description="Re-download episodes even if files already exist")
    output_dir: Optional[str] = Field(None, description="Custom base download directory on local system")
    subfolder: Optional[str] = Field(None, description="Optional custom subfolder inside output_dir")
    embed_subtitles: bool = Field(True, description="Whether to embed English subtitles into MP4")
    cookies_browser: Optional[str] = Field(None, description="Browser to extract cookies from (chrome, edge, firefox, brave, opera, safari, chromium, vivaldi)")
    cookie_file: Optional[str] = Field(None, description="Path to Netscape-format cookies.txt file")
    referer: Optional[str] = Field(None, description="Custom HTTP Referer header or stream embed website")
    browser_mode: str = Field("auto", description="Stream extraction mode: 'auto', 'http_only', 'headless', 'visible'")
    series_scope: Optional[str] = Field(None, description="Series scope: 'single', 'season', 'all_seasons', 'range'")
    range_start: Optional[int] = Field(None, description="Custom range start episode")
    range_end: Optional[int] = Field(None, description="Custom range end episode")
    audio_pref: str = Field("sub", description="Audio track preference for anime portals: 'sub' or 'dub'")


class WorkflowSearchRequest(BaseModel):
    query: Optional[str] = Field(None, description="Search keyword")
    keyword: Optional[str] = Field(None, description="Alias for search keyword")
    site_id: Optional[str] = Field(None, description="Optional target site adapter ID")
    limit: int = Field(20, ge=1, le=100, description="Maximum results to return")


class WorkflowAnalyzeRequest(BaseModel):
    target: Optional[str] = Field(None, description="Series URL, episode URL, or search keyword")
    url: Optional[str] = Field(None, description="Alias for target URL")
    query: Optional[str] = Field(None, description="Alias for target keyword")
    site_id: Optional[str] = Field(None, description="Optional target site adapter ID")


class WorkflowDownloadSeriesRequest(BaseModel):
    target: Optional[str] = Field(None, description="Series URL, episode URL, or search keyword")
    url: Optional[str] = Field(None, description="Alias for target URL")
    query: Optional[str] = Field(None, description="Alias for target keyword")
    site_id: Optional[str] = Field(None, description="Optional target site adapter ID")
    scope: str = Field("all", description="Episode selection scope: 'all', 'season', 'range', 'single', 'none'")
    season_number: Optional[int] = Field(None, description="Target season number when scope='season'")
    range_start: Optional[int] = Field(None, description="Start episode when scope='range'")
    range_end: Optional[int] = Field(None, description="End episode when scope='range'")
    episode_numbers: Optional[List[int]] = Field(None, description="Explicit episode numbers when scope='range'")
    auto_watch_new_episodes: Optional[bool] = Field(
        None,
        description="For ongoing series: True enables auto-watch, False downloads current only, None triggers confirmation prompt",
    )
    audio_pref: str = Field("sub", description="'sub' or 'dub'")
    format: str = Field("mp4", description="'mp4' or 'mp3'")
    max_resolution: Optional[int] = Field(1080, description="Maximum video resolution height")
    workers: int = Field(4, ge=1, le=10, description="Concurrent download workers")
    concurrent_fragments: Optional[int] = Field(None, ge=1, le=32, description="Concurrent HLS fragments per worker")
    force_redownload: bool = Field(False, description="Re-download episodes even if files already exist")
    output_dir: Optional[str] = Field(None, description="Custom base download directory")
    subfolder: Optional[str] = Field(None, description="Optional subfolder name")
    embed_subtitles: bool = Field(True, description="Whether to embed subtitles")
    cookies_browser: Optional[str] = None
    cookie_file: Optional[str] = None
    referer: Optional[str] = None
    browser_mode: str = Field("auto", description="'auto', 'http_only', 'headless', 'visible'")
    check_interval_minutes: int = Field(DEFAULT_CHECK_INTERVAL_MINUTES, ge=5, le=1440, description="Watcher poll interval in minutes")


class ToggleSubscriptionRequest(BaseModel):
    enabled: Optional[bool] = None


class CheckSubscriptionsRequest(BaseModel):
    sub_id: Optional[str] = None


class OpenBrowserRequest(BaseModel):
    browser: str = Field(..., description="Browser ID to launch (chrome, edge, firefox, brave, etc.)")
    url: Optional[str] = Field(None, description="Optional URL to open in browser")


class SelectFolderRequest(BaseModel):
    initial_dir: Optional[str] = None


class SelectFileRequest(BaseModel):
    initial_dir: Optional[str] = None


class OpenFolderRequest(BaseModel):
    path: Optional[str] = None


class FormatCheckRequest(BaseModel):
    url: str = Field(..., description="YouTube/stream URL or cURL command to inspect")
    cookies_browser: Optional[str] = None
    cookie_file: Optional[str] = None
    referer: Optional[str] = None


class SeriesProbeRequest(BaseModel):
    url: str = Field(..., description="URL or cURL command to probe for series or multi-episode patterns")


class MetadataRequest(BaseModel):
    url: str = Field(..., description="URL or cURL command to retrieve metadata, title, and thumbnail")
    cookies_browser: Optional[str] = None
    cookie_file: Optional[str] = None
    referer: Optional[str] = None


def ask_directory_dialog(initial_dir: Optional[str] = None) -> Optional[str]:
    """Opens a native OS folder selection dialog safely in an isolated sub-process."""
    init_dir = os.path.abspath(initial_dir) if initial_dir and os.path.isdir(initial_dir) else ""
    script = f"""
import sys, os
try:
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    folder = filedialog.askdirectory(title="Select Download Directory", initialdir={repr(init_dir)})
    root.destroy()
    if folder:
        print(os.path.normpath(folder))
except Exception:
    pass
"""
    try:
        res = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=120
        )
        output = res.stdout.strip()
        return output if output else None
    except Exception:
        return None


def ask_file_dialog(initial_dir: Optional[str] = None) -> Optional[str]:
    """Opens a native OS file selection dialog safely for cookies.txt in an isolated sub-process."""
    init_dir = os.path.abspath(initial_dir) if initial_dir and os.path.isdir(initial_dir) else ""
    script = f"""
import sys, os
try:
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    file_path = filedialog.askopenfilename(
        title="Select Cookies File",
        initialdir={repr(init_dir)},
        filetypes=[("Text files", "*.txt"), ("All files", "*.*")]
    )
    root.destroy()
    if file_path:
        print(os.path.normpath(file_path))
except Exception:
    pass
"""
    try:
        res = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=120
        )
        output = res.stdout.strip()
        return output if output else None
    except Exception:
        return None


def run_download_job(
    task_id: str,
    urls: List[Any],
    target_dir: str,
    audio_only: bool,
    max_resolution: Optional[int],
    max_workers: int,
    embed_subtitles: bool = True,
    cookies_browser: Optional[str] = None,
    cookie_file: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    cancel_event: Optional[threading.Event] = None,
    browser_mode: str = "auto",
    audio_pref: str = "sub",
):
    """Executes the download job in a background worker thread and updates task state."""
    if cancel_event is None:
        with tasks_lock:
            cancel_event = task_cancel_events.get(task_id)
    if cancel_event is None:
        cancel_event = threading.Event()

    with tasks_lock:
        if task_id in tasks_store:
            tasks_store[task_id]["status"] = "running"
            tasks_store[task_id]["started_at"] = datetime.now().isoformat()

    append_system_log(f"Starting task {task_id}: {len(urls)} target URL(s)")
    from workflow_engine.workflows import run_batch_download_items

    temp_cookie_file = None
    effective_cookie_file = cookie_file
    effective_cookies_browser = cookies_browser
    if cookies_browser and not cookie_file:
        try:
            from download import extract_and_export_browser_cookies
            append_system_log(f"Caching session cookies from {cookies_browser.title()}...")
            temp_cookie_file = extract_and_export_browser_cookies(cookies_browser)
            if temp_cookie_file:
                effective_cookie_file = temp_cookie_file
            effective_cookies_browser = None
        except Exception as exc:
            append_system_log(f"Cookie extraction note: {exc}")
            effective_cookies_browser = None

    def _make_pcb(single_url: str):
        def _progress_cb(data: dict):
            if cancel_event.is_set():
                return
            dl = data.get("downloaded_bytes") or 0
            tot = data.get("total_bytes") or 0
            frag_idx = data.get("fragment_index")
            frag_cnt = data.get("fragment_count")
            pct = None
            if tot > 0:
                pct = round(min(100.0, (dl / tot) * 100.0), 1)
            elif frag_cnt and frag_idx:
                pct = round(min(100.0, (frag_idx / frag_cnt) * 100.0), 1)
            with tasks_lock:
                t = tasks_store.get(task_id)
                if t and t.get("status") == "running":
                    t["progress"] = {
                        "status": data.get("status"),
                        "title": data.get("title") or os.path.basename(data.get("filename") or "") or single_url,
                        "percent": pct,
                        "speed": data.get("speed"),
                        "eta": data.get("eta"),
                        "fragment_index": frag_idx,
                        "fragment_count": frag_cnt,
                    }
        return _progress_cb

    def _on_complete(res: Dict[str, Any], completed_count: int):
        with tasks_lock:
            if task_id in tasks_store:
                tasks_store[task_id]["results"].append(res)
                tasks_store[task_id]["completed_count"] = completed_count

    def _on_speed(snap: Dict[str, float]):
        with tasks_lock:
            t = tasks_store.get(task_id)
            if t and t.get("status") == "running":
                prog = t.setdefault("progress", {})
                prog["aggregate_speed"] = snap.get("bytes_per_sec", 0.0)
                prog["aggregate_mbps"] = snap.get("mbps", 0.0)
                prog["active_workers"] = int(snap.get("active_workers", 0))

    try:
        results = run_batch_download_items(
            items=urls,
            target_dir=target_dir,
            audio_only=audio_only,
            max_resolution=max_resolution,
            max_workers=max_workers,
            embed_subtitles=embed_subtitles,
            cookies_browser=effective_cookies_browser,
            cookie_file=effective_cookie_file,
            referer=referer,
            custom_headers=custom_headers,
            cancel_event=cancel_event,
            browser_mode=browser_mode,
            audio_pref=audio_pref,
            progress_callback_factory=_make_pcb,
            speed_callback=_on_speed,
            on_item_complete=_on_complete,
            log_callback=append_system_log,
            download_fn=download_single_video,
        )

        with tasks_lock:
            if task_id in tasks_store:
                if cancel_event.is_set():
                    tasks_store[task_id]["status"] = "cancelled"
                else:
                    successful = sum(1 for r in results if r.get("success"))
                    partial_frags = sum(
                        1 for r in results
                        if r.get("success") and isinstance(r.get("fragments"), dict) and r["fragments"].get("skipped")
                    )
                    failed = len(results) - successful
                    if failed == 0 and partial_frags == 0 and len(results) == len(urls):
                        status_val = "completed"
                    elif successful > 0:
                        status_val = "partial"
                    else:
                        status_val = "failed"
                    tasks_store[task_id]["status"] = status_val
                    tasks_store[task_id]["summary"] = {
                        "total": len(urls),
                        "successful": successful,
                        "failed": failed,
                        "partial_fragments": partial_frags,
                    }
                tasks_store[task_id]["finished_at"] = datetime.now().isoformat()
                _prune_old_tasks_locked()

    except Exception as exc:
        with tasks_lock:
            if task_id in tasks_store:
                tasks_store[task_id]["status"] = "failed"
                tasks_store[task_id]["error"] = str(exc)
                tasks_store[task_id]["finished_at"] = datetime.now().isoformat()
                _prune_old_tasks_locked()
    finally:
        if temp_cookie_file and os.path.exists(temp_cookie_file):
            try:
                os.remove(temp_cookie_file)
            except OSError:
                pass


@app.get("/api/browsers")
def get_detected_browsers():
    """Return only the browsers installed on the host system."""
    from browser_launcher import detect_installed_browsers
    return {
        "browsers": [
            {"id": b["id"], "name": b["name"]}
            for b in detect_installed_browsers()
        ]
    }


@app.get("/api/health")
def health_check():
    """Health check endpoint for API and Appsmith connectivity."""
    return {
        "status": "online",
        "service": "Universal Video Downloader",
        "version": "2.0.0",
        "downloads_dir": DOWNLOADS_DIR,
        "timestamp": datetime.now().isoformat()
    }


def _resolve_active_dir(output_dir: Optional[str] = None) -> str:
    """Resolve the active downloads directory, defaulting to DOWNLOADS_DIR."""
    if isinstance(output_dir, str) and output_dir.strip():
        cand = os.path.abspath(output_dir.strip())
        if os.path.isdir(cand):
            return cand
    return DOWNLOADS_DIR


@app.get("/api/stats")
def get_system_stats(output_dir: Optional[str] = Query(None)):
    """Returns disk space usage, completed files count, and incomplete fragments count."""
    active_dir = _resolve_active_dir(output_dir)
    total_bytes = 0
    completed_files = 0
    incomplete_files = 0

    if os.path.exists(active_dir):
        for root, _dirs, files in os.walk(active_dir):
            for f in files:
                filepath = os.path.join(root, f)
                try:
                    size = os.path.getsize(filepath)
                except OSError:
                    continue

                f_lower = f.lower()
                if f_lower.endswith(MEDIA_EXTENSIONS) and not INTERMEDIATE_STREAM.search(f):
                    completed_files += 1
                    total_bytes += size
                elif any(fnmatch.fnmatch(f_lower, pat.lower()) for pat in CLEANUP_PATTERNS) or INTERMEDIATE_STREAM.search(f):
                    incomplete_files += 1

    try:
        disk_total, disk_used, disk_free = shutil.disk_usage(active_dir)
    except OSError:
        disk_total, disk_used, disk_free = 0, 0, 0

    with tasks_lock:
        active_tasks = sum(1 for t in tasks_store.values() if t.get("status") in ("queued", "running"))

    return {
        "total_files": completed_files,
        "total_size_bytes": total_bytes,
        "total_size_formatted": format_bytes(total_bytes),
        "incomplete_files": incomplete_files,
        "active_tasks": active_tasks,
        "disk": {
            "total_bytes": disk_total,
            "total_formatted": format_bytes(disk_total),
            "free_bytes": disk_free,
            "free_formatted": format_bytes(disk_free),
            "used_percent": round((disk_used / disk_total) * 100, 1) if disk_total > 0 else 0
        }
    }


@app.get("/api/downloads")
def list_downloads(
    search: Optional[str] = None,
    filter_type: Optional[str] = None,
    output_dir: Optional[str] = Query(None)
):
    """
    Returns the list of completed media files in downloads/ (or output_dir) with metadata.
    Supports filtering by search query and type ('video' or 'audio').
    """
    active_dir = _resolve_active_dir(output_dir)
    items = []

    if os.path.exists(active_dir):
        for root, _dirs, files in os.walk(active_dir):
            for name in files:
                name_lower = name.lower()
                if not name_lower.endswith(MEDIA_EXTENSIONS) or INTERMEDIATE_STREAM.search(name):
                    continue

                full_path = os.path.join(root, name)
                rel_path = os.path.relpath(full_path, active_dir).replace("\\", "/")

                try:
                    stat = os.stat(full_path)
                    size_bytes = stat.st_size
                    mod_time = datetime.fromtimestamp(stat.st_mtime).isoformat()
                except OSError:
                    continue

                is_audio = name_lower.endswith('.mp3')
                media_type = "audio" if is_audio else "video"

                if filter_type and filter_type.lower() != "all" and filter_type.lower() != media_type:
                    continue

                if search and search.lower() not in name.lower():
                    continue

                stream_q = f"?output_dir={quote(active_dir)}" if output_dir and output_dir.strip() else ""
                items.append({
                    "name": name,
                    "relative_path": rel_path,
                    "type": media_type,
                    "extension": os.path.splitext(name)[1].lower(),
                    "size_bytes": size_bytes,
                    "size_formatted": format_bytes(size_bytes),
                    "modified_at": mod_time,
                    "stream_url": f"/api/stream/{quote(rel_path, safe='/')}{stream_q}"
                })

    items.sort(key=lambda x: x["modified_at"], reverse=True)
    return {"count": len(items), "downloads": items}


def _resolve_safe_download_path(file_path: str, base_root: Optional[str] = None) -> Optional[str]:
    """Resolve a relative path inside base_root (default DOWNLOADS_DIR), returning None on traversal."""
    base_dir = os.path.abspath(base_root or DOWNLOADS_DIR)
    target_path = os.path.abspath(os.path.join(base_dir, file_path))
    try:
        if os.path.commonpath([base_dir, target_path]) != base_dir or target_path == base_dir:
            return None
    except ValueError:
        return None
    return target_path


@app.delete("/api/downloads/{file_path:path}")
def delete_download(file_path: str, output_dir: Optional[str] = Query(None)):
    """Deletes a file from the downloads folder safely, preventing directory traversal."""
    active_dir = _resolve_active_dir(output_dir)
    target_path = _resolve_safe_download_path(file_path, active_dir)
    if target_path is None:
        raise HTTPException(status_code=403, detail="Invalid path traversal attempted")

    if not os.path.isfile(target_path):
        raise HTTPException(status_code=404, detail="File not found")

    try:
        os.remove(target_path)
        parent = os.path.dirname(target_path)
        if parent != os.path.abspath(active_dir) and not os.listdir(parent):
            os.rmdir(parent)
        return {"success": True, "message": f"Successfully deleted {os.path.basename(target_path)}"}
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to delete file: {str(exc)}")


@app.get("/api/stream/{file_path:path}")
def stream_media(file_path: str, output_dir: Optional[str] = Query(None)):
    """Streams a downloaded audio/video file for browser in-line preview."""
    active_dir = _resolve_active_dir(output_dir)
    target_path = _resolve_safe_download_path(file_path, active_dir)
    if target_path is None or not os.path.isfile(target_path):
        raise HTTPException(status_code=404, detail="Media file not found")

    fname = os.path.basename(target_path)
    ext = os.path.splitext(target_path)[1].lower()
    if ext not in MEDIA_EXTENSIONS or INTERMEDIATE_STREAM.search(fname):
        raise HTTPException(status_code=403, detail="File type not streamable")

    media_type = "audio/mpeg" if ext == ".mp3" else "video/mp4" if ext == ".mp4" else "video/webm" if ext == ".webm" else "video/x-matroska" if ext == ".mkv" else "application/octet-stream"
    return FileResponse(target_path, media_type=media_type)


@app.post("/api/download")
def start_download_task(payload: DownloadRequest, background_tasks: BackgroundTasks):
    """
    Queues a download task for one or more YouTube/stream URLs, playlists, series, or cURL commands.
    Runs asynchronously with live task tracking.
    """
    # 1. DevTools cURL command check
    curl_url, curl_headers = parse_curl_command(payload.urls)
    if curl_url:
        valid_urls = [curl_url]
        custom_headers = curl_headers
        referer = payload.referer or _get_header_ci(curl_headers, 'Referer')
        append_system_log(f"Detected browser DevTools cURL command targeting: {curl_url}")
    else:
        valid_urls = parse_multiple_urls(payload.urls)
        custom_headers = None
        referer = payload.referer

    if not valid_urls:
        raise HTTPException(status_code=400, detail="No valid URLs provided.")

    # 2. Multi-Episode / Series expansion if requested
    download_items: List[Any] = list(valid_urls)
    if len(valid_urls) == 1 and payload.series_scope and payload.series_scope != "single":
        try:
            import series_detector
            detector = getattr(series_detector, "detect_series_from_page", None) or series_detector.detect_episode_pattern
            pattern = detector(valid_urls[0])
            if pattern:
                multi = None
                try:
                    multi = series_detector.probe_all_seasons(pattern)
                except Exception:
                    pass

                series_folder = sanitize_folder_name(
                    (multi.main_title if multi else None)
                    or pattern.main_series_title
                    or pattern.series_title
                )

                if payload.series_scope == "season":
                    if multi:
                        curr_s = multi.get_current_season()
                        if curr_s:
                            download_items = [
                                (ep_url, os.path.join(series_folder, sub) if sub else series_folder)
                                for ep_url, sub in curr_s.get_episode_urls()
                            ]
                    else:
                        probed = series_detector.probe_series_range(pattern)
                        start_ep = probed[0] if probed else 1
                        end_ep = probed[1] if probed else pattern.current_episode
                        download_items = [
                            (pattern.format_url(ep), series_folder)
                            for ep in range(start_ep, end_ep + 1)
                        ]
                elif payload.series_scope == "all_seasons":
                    if multi and len(multi.seasons) > 1:
                        download_items = [
                            (ep_url, os.path.join(series_folder, sub) if sub else series_folder)
                            for ep_url, sub in multi.get_all_episodes()
                        ]
                    else:
                        probed = series_detector.probe_series_range(pattern)
                        start_ep = probed[0] if probed else 1
                        end_ep = probed[1] if probed else pattern.current_episode
                        download_items = [
                            (pattern.format_url(ep), series_folder)
                            for ep in range(start_ep, end_ep + 1)
                        ]
                elif payload.series_scope == "range":
                    start_ep = payload.range_start if payload.range_start is not None else pattern.current_episode
                    end_ep = payload.range_end if payload.range_end is not None else pattern.current_episode
                    if start_ep > end_ep:
                        start_ep, end_ep = end_ep, start_ep
                    download_items = [
                        (pattern.format_url(ep), series_folder)
                        for ep in range(start_ep, end_ep + 1)
                    ]

                valid_urls = [item[0] if isinstance(item, tuple) else item for item in download_items]
                append_system_log(f"Expanded series scope '{payload.series_scope}' to {len(valid_urls)} episode(s)")
        except Exception as exc:
            append_system_log(f"Series expansion note: {exc}")
    elif len(valid_urls) > 1 and payload.series_scope != "single":
        try:
            import series_detector
            multilink_scope = payload.series_scope if payload.series_scope in ("season", "all_seasons") else "all_seasons"
            expanded_items, series_summaries = series_detector.expand_multilink_series(
                valid_urls,
                scope=multilink_scope,
                include_subfolders=True,
            )
            if series_summaries:
                download_items = expanded_items
                valid_urls = [item[0] if isinstance(item, tuple) else item for item in download_items]
                append_system_log(
                    f"Multilink series expansion: {len(series_summaries)} series detected -> {len(valid_urls)} total item(s)"
                )
        except Exception as exc:
            append_system_log(f"Multilink series expansion note: {exc}")

    # 3. Output directory resolution & task dispatch
    target_dir = _resolve_target_directory(payload.output_dir, payload.subfolder)
    cookie_file = _resolve_cookie_file(payload.cookie_file)
    audio_only = payload.format.lower() == "mp3"

    task_id = _enqueue_download_task(
        download_items=download_items,
        valid_urls=valid_urls,
        target_dir=target_dir,
        audio_only=audio_only,
        max_resolution=payload.max_resolution,
        workers=payload.workers,
        embed_subtitles=payload.embed_subtitles,
        cookies_browser=payload.cookies_browser,
        cookie_file=cookie_file,
        referer=referer,
        custom_headers=custom_headers,
        browser_mode=payload.browser_mode,
        audio_pref=payload.audio_pref,
    )

    return {
        "success": True,
        "task_id": task_id,
        "status": "queued",
        "urls_count": len(valid_urls),
        "target_dir": target_dir,
        "message": f"Queued {len(valid_urls)} item(s) for download."
    }


def _resolve_target_directory(output_dir: Optional[str] = None, subfolder: Optional[str] = None) -> str:
    """Resolve and create destination download directory safely."""
    base_dir = DOWNLOADS_DIR
    if output_dir and output_dir.strip():
        base_dir = os.path.abspath(output_dir.strip())
    target_dir = base_dir
    if subfolder and subfolder.strip():
        clean_sub = sanitize_folder_name(subfolder.strip())
        if clean_sub:
            target_dir = os.path.join(base_dir, clean_sub)
    target_dir = sanitize_path(target_dir)
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Cannot create destination directory '{target_dir}': {str(exc)}")
    return target_dir


def _resolve_cookie_file(cookie_file_path: Optional[str]) -> Optional[str]:
    """Validate an optional cookie file path, logging if missing."""
    if cookie_file_path and cookie_file_path.strip():
        c_path = os.path.abspath(cookie_file_path.strip())
        if os.path.isfile(c_path):
            return c_path
        append_system_log(f"⚠️ Cookie file '{cookie_file_path}' not found. Continuing without it.")
    return None


def _enqueue_download_task(
    download_items: List[Any],
    valid_urls: List[str],
    target_dir: str,
    audio_only: bool = False,
    max_resolution: Optional[int] = 1080,
    workers: int = DEFAULT_CONCURRENT_WORKERS,
    embed_subtitles: bool = True,
    cookies_browser: Optional[str] = None,
    cookie_file: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    browser_mode: str = "auto",
    audio_pref: str = "sub",
) -> str:
    """Create a task record and dispatch `run_download_job` on a daemon worker thread."""
    activate_workflow_redirection()
    task_id = str(uuid.uuid4())[:8]
    task_record = {
        "id": task_id,
        "status": "queued",
        "urls": valid_urls,
        "format": "mp3" if audio_only else "mp4",
        "max_resolution": max_resolution,
        "workers": workers,
        "output_dir": target_dir,
        "audio_pref": audio_pref,
        "created_at": datetime.now().isoformat(),
        "started_at": None,
        "finished_at": None,
        "completed_count": 0,
        "results": [],
        "error": None
    }
    cancel_ev = threading.Event()
    with tasks_lock:
        tasks_store[task_id] = task_record
        task_cancel_events[task_id] = cancel_ev

    threading.Thread(
        target=run_download_job,
        args=(
            task_id,
            download_items,
            target_dir,
            audio_only,
            max_resolution,
            workers,
            embed_subtitles,
            cookies_browser if not cookie_file else None,
            cookie_file,
            referer,
            custom_headers,
            cancel_ev,
            browser_mode,
        ),
        kwargs={"audio_pref": audio_pref},
        daemon=True,
    ).start()
    return task_id


def _queue_subscription_episodes(sub: Dict[str, Any], download_items: List[Any]) -> Optional[str]:
    """Queue newly discovered subscription episodes onto the redirected download engine."""
    if not download_items:
        return None
    target_dir = _resolve_target_directory(sub.get("output_dir") or None, None)
    valid_urls = [it[0] if isinstance(it, tuple) else it for it in download_items]
    return _enqueue_download_task(
        download_items=download_items,
        valid_urls=valid_urls,
        target_dir=target_dir,
        audio_only=False,
        max_resolution=1080,
        workers=min(2, DEFAULT_CONCURRENT_WORKERS),
        embed_subtitles=True,
        audio_pref=sub.get("audio_pref") or "sub",
    )


# =============================================================================
# Automated Site Workflow Endpoints (/api/workflow/*)
# =============================================================================


@app.get("/api/workflow/sites")
def workflow_list_sites():
    """Return all registered SiteRegistry adapters."""
    from workflow_engine.workflows import list_registered_sites
    sites = list_registered_sites()
    return {"sites": sites, "count": len(sites)}


@app.post("/api/workflow/search")
def workflow_search(payload: WorkflowSearchRequest):
    """Search a registered site adapter by keyword."""
    from workflow_engine.workflows import resolve_adapter

    query_text = (payload.query or payload.keyword or "").strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")

    adapter = resolve_adapter(target=None, site_id=payload.site_id)
    if adapter is None:
        raise HTTPException(status_code=404, detail="No matching site adapter registered.")

    try:
        results = adapter.search(query_text) or []
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Search failed: {exc}")
    limited = list(results)[:payload.limit]
    return {
        "success": True,
        "site_id": adapter.site_id,
        "query": query_text,
        "count": len(limited),
        "results": limited,
    }


def _resolve_and_analyze_target(target_raw: Optional[str], site_id: Optional[str]):
    """Validate input target, resolve its SiteAdapter, and run analyze_series with clean HTTP errors."""
    from workflow_engine.workflows import resolve_adapter

    target = (target_raw or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="Target URL or keyword is required.")

    adapter = resolve_adapter(target=target, site_id=site_id)
    if adapter is None:
        raise HTTPException(status_code=400, detail=f"No registered site adapter handles '{target}'.")

    try:
        analysis = adapter.analyze_series(target)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Series analysis failed: {exc}")
    if analysis is None:
        raise HTTPException(status_code=404, detail=f"Could not resolve series for '{target}'.")
    return adapter, analysis


@app.post("/api/workflow/analyze")
def workflow_analyze(payload: WorkflowAnalyzeRequest):
    """Analyze a URL or keyword into full series metadata, status, episodes, and arcs."""
    from workflow_engine.workflows import serialize_series_analysis

    _adapter, analysis = _resolve_and_analyze_target(
        payload.target or payload.url or payload.query,
        payload.site_id,
    )
    return serialize_series_analysis(analysis)


@app.post("/api/workflow/download-series")
def workflow_download_series(payload: WorkflowDownloadSeriesRequest):
    """
    Execute the automated series workflow:
    - Completed series -> queue selected/all episodes immediately via redirected download engine.
    - Ongoing series:
      * If `auto_watch_new_episodes` is None -> return `needs_confirmation: true` asking user.
      * If `auto_watch_new_episodes` is True -> queue current episodes AND register subscription.
      * If `auto_watch_new_episodes` is False -> queue current episodes once without subscribing.
    """
    from workflow_engine.workflows import (
        add_subscription_record,
        build_ongoing_prompt,
        collect_known_episode_numbers,
        scan_existing_episodes,
        select_episodes_from_analysis,
    )

    _adapter, analysis = _resolve_and_analyze_target(
        payload.target or payload.url or payload.query,
        payload.site_id,
    )

    if analysis.is_ongoing and payload.auto_watch_new_episodes is None:
        return {
            "success": True,
            "needs_confirmation": True,
            "status": analysis.status,
            "is_ongoing": True,
            "is_completed": False,
            "site_id": analysis.site_id,
            "anime_id": analysis.anime_id,
            "title": analysis.title,
            "total_episodes": analysis.total_episodes,
            "prompt_message": build_ongoing_prompt(analysis.title, analysis.total_episodes),
            "task_id": None,
            "subscription": None,
        }

    download_items = select_episodes_from_analysis(
        analysis=analysis,
        scope=payload.scope,
        season_number=payload.season_number,
        range_start=payload.range_start,
        range_end=payload.range_end,
        episode_numbers=payload.episode_numbers,
        series_folder=analysis.title,
    )

    target_dir = _resolve_target_directory(payload.output_dir, payload.subfolder)
    pending_items, skipped_existing = scan_existing_episodes(
        download_items,
        target_dir,
        audio_only=(payload.format or "mp4").lower() == "mp3",
        force_redownload=payload.force_redownload,
    )
    cookie_file = _resolve_cookie_file(payload.cookie_file)
    task_id = None
    if pending_items:
        valid_urls = [it[0] if isinstance(it, tuple) else it for it in pending_items]
        task_id = _enqueue_download_task(
            download_items=pending_items,
            valid_urls=valid_urls,
            target_dir=target_dir,
            audio_only=(payload.format or "mp4").lower() == "mp3",
            max_resolution=payload.max_resolution,
            workers=payload.workers,
            embed_subtitles=payload.embed_subtitles,
            cookies_browser=payload.cookies_browser,
            cookie_file=cookie_file,
            referer=payload.referer,
            browser_mode=payload.browser_mode,
            audio_pref=payload.audio_pref,
        )

    subscription = None
    if analysis.is_ongoing and payload.auto_watch_new_episodes is True:
        known_nums = collect_known_episode_numbers(analysis)
        subscription = add_subscription_record(
            site_id=analysis.site_id,
            anime_id=str(analysis.anime_id or analysis.title),
            title=analysis.title,
            series_url=analysis.url,
            known_episodes=known_nums,
            status=analysis.status,
            audio_pref=payload.audio_pref,
            output_dir=target_dir,
            auto_download=True,
            check_interval_minutes=payload.check_interval_minutes,
            poster_url=getattr(analysis, "poster_url", None),
        )

    if analysis.is_ongoing:
        mode = "ongoing_auto_watch" if payload.auto_watch_new_episodes else "ongoing_once"
    else:
        mode = "completed_batch"

    return {
        "success": True,
        "needs_confirmation": False,
        "mode": mode,
        "site_id": analysis.site_id,
        "anime_id": analysis.anime_id,
        "title": analysis.title,
        "status": analysis.status,
        "is_ongoing": analysis.is_ongoing,
        "is_completed": analysis.is_completed,
        "task_id": task_id,
        "queued_episodes": len(pending_items),
        "skipped_existing_count": len(skipped_existing),
        "skipped_episodes": [r.get("episode") for r in skipped_existing if r.get("episode") is not None],
        "target_dir": target_dir,
        "subscription": subscription,
    }


@app.get("/api/workflow/subscriptions")
def workflow_list_subscriptions():
    """Return all registered ongoing-series auto-watch subscriptions."""
    from workflow_engine.workflows import list_subscription_records
    subs = list_subscription_records()
    return {"subscriptions": subs, "count": len(subs)}


@app.post("/api/workflow/subscriptions/{sub_id}/toggle")
def workflow_toggle_subscription(sub_id: str, payload: Optional[ToggleSubscriptionRequest] = None):
    """Pause or resume an auto-watch subscription."""
    from workflow_engine.workflows import toggle_subscription_record
    updated = toggle_subscription_record(sub_id, enabled=payload.enabled if payload else None)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Subscription '{sub_id}' not found.")
    return {"success": True, "subscription": updated}


@app.post("/api/workflow/subscriptions/check-now")
def workflow_check_subscriptions_now(payload: Optional[CheckSubscriptionsRequest] = None):
    """Trigger an immediate check for newly released episodes across active subscriptions."""
    from workflow_engine.workflows import check_subscriptions_and_queue
    return check_subscriptions_and_queue(
        queue_callback=_queue_subscription_episodes,
        sub_id=payload.sub_id if payload else None,
        force=True,
    )


@app.delete("/api/workflow/subscriptions/{sub_id}")
def workflow_delete_subscription(sub_id: str):
    """Remove an auto-watch subscription."""
    from workflow_engine.workflows import remove_subscription_record
    removed = remove_subscription_record(sub_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Subscription '{sub_id}' not found.")
    return {"success": True, "sub_id": sub_id}


@app.get("/api/workflow/schedule")
def workflow_get_schedule(
    site_id: Optional[str] = Query(None),
    date: Optional[str] = Query(None),
    tz_offset: int = Query(-330),
):
    """Fetch estimated airing schedule from the selected site adapter."""
    from workflow_engine.workflows import resolve_adapter

    adapter = resolve_adapter(target=None, site_id=site_id)
    if adapter is None:
        raise HTTPException(status_code=404, detail="No registered site adapter found.")
    try:
        items = adapter.get_schedule(date_str=date, tz_offset=tz_offset) or []
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Schedule lookup failed: {exc}")
    return {
        "success": True,
        "site_id": adapter.site_id,
        "date": date,
        "tz_offset": tz_offset,
        "count": len(items),
        "items": items,
    }


@app.get("/api/workflow/health")
def workflow_get_health(site_id: Optional[str] = Query(None)):
    """Check health & redirection status across registered site adapters."""
    from sites import SiteRegistry
    from workflow_engine.workflows import serialize_site_health

    adapters = [SiteRegistry.get_adapter(site_id)] if site_id else SiteRegistry.list_adapters()
    adapters = [a for a in adapters if a is not None]
    health_reports = []
    for adapter in adapters:
        try:
            health_reports.append(serialize_site_health(adapter.check_health()))
        except Exception as exc:
            health_reports.append({
                "site_id": getattr(adapter, "site_id", "unknown"),
                "base_url": get_adapter_base_url(adapter),
                "reachable": False,
                "status_code": None,
                "captcha_provider": "unknown",
                "cache_header": None,
                "details": str(exc),
            })

    return {
        "status": "online",
        "redirection_active": is_redirection_active(),
        "watcher_running": is_background_watcher_running(),
        "sites": health_reports,
        "timestamp": datetime.now().isoformat(),
    }


@app.get("/api/tasks")
def list_tasks():
    """Returns list of recent download tasks and their progress."""
    with tasks_lock:
        tasks_list = [
            dict(t, results=list(t.get("results") or []))
            for t in sorted(tasks_store.values(), key=lambda t: t["created_at"], reverse=True)[:20]
        ]
    return {"tasks": tasks_list}


@app.get("/api/tasks/{task_id}")
def get_task_status(task_id: str):
    """Returns status and results for a specific download task."""
    with tasks_lock:
        task = tasks_store.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task ID not found")
        return dict(task, results=list(task.get("results") or []))


@app.post("/api/tasks/{task_id}/cancel")
def cancel_task(task_id: str):
    """Requests cancellation of an active or queued download task."""
    with tasks_lock:
        task = tasks_store.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task ID not found")
        ev = task_cancel_events.get(task_id)
        if ev:
            ev.set()
        if task.get("status") in ("queued", "running"):
            task["status"] = "cancelling"
    try:
        import download as _dl_mod
        with _dl_mod._STREAM_CACHE_LOCK:
            _dl_mod._STREAM_CACHE_COND.notify_all()
    except Exception:
        pass
    return {"success": True, "task_id": task_id, "message": "Cancellation requested."}


@app.post("/api/cleanup")
def run_cleanup(output_dir: Optional[str] = Query(None)):
    """Runs cleanup to remove incomplete fragments and orphaned .part files."""
    with tasks_lock:
        has_active = any(t.get("status") in ("queued", "running") for t in tasks_store.values())
    if has_active:
        raise HTTPException(status_code=409, detail="Cannot clean temp files while downloads are actively running.")
    active_dir = _resolve_active_dir(output_dir)
    try:
        cleaned, remaining = cleanup_incomplete_downloads(active_dir, min_age_seconds=120.0)
        return {
            "success": True,
            "cleaned_files": cleaned,
            "remaining_files": remaining,
            "message": f"Cleaned up {cleaned} incomplete file(s). {remaining} complete files remaining."
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Cleanup failed: {str(exc)}")


@app.post("/api/inspect-formats")
def inspect_formats_endpoint(payload: FormatCheckRequest):
    """Inspects available video and audio formats for a given URL or cURL command."""
    try:
        curl_url, curl_headers = parse_curl_command(payload.url)
        target_url = curl_url or payload.url
        ref = payload.referer or _get_header_ci(curl_headers, "Referer")
        formats = get_available_formats(
            target_url,
            cookie_file=payload.cookie_file,
            cookies_from_browser=payload.cookies_browser,
            referer=ref,
            custom_headers=curl_headers or None,
        )
        return {"success": True, "formats": formats}
    except Exception as exc:
        return {"success": False, "error": str(exc), "formats": []}


@app.post("/api/probe-series")
def probe_series_endpoint(payload: SeriesProbeRequest):
    """Probes episode pattern and available range for anime/movie/series sites."""
    try:
        import series_detector
        curl_url, _ = parse_curl_command(payload.url)
        target_url = curl_url or payload.url
        detector = getattr(series_detector, "detect_series_from_page", None) or series_detector.detect_episode_pattern
        pattern = detector(target_url)
        if not pattern:
            return {"detected": False, "message": "No series or episode pattern detected in URL"}

        multi = None
        try:
            multi = series_detector.probe_all_seasons(pattern)
        except Exception:
            pass

        probed_range = series_detector.probe_series_range(pattern)
        start_ep = probed_range[0] if probed_range else pattern.current_episode
        end_ep = probed_range[1] if probed_range else pattern.current_episode

        has_multi = bool(multi and len(multi.seasons) > 1)
        total_detected = multi.total_episodes if has_multi else max(1, end_ep - start_ep + 1)
        seasons_info = [
            {"title": s.season_title, "min": s.min_episode, "max": s.max_episode, "count": s.episode_count}
            for s in multi.seasons
        ] if has_multi else []

        return {
            "detected": True,
            "series_title": multi.main_title if multi else pattern.series_title,
            "season_num": pattern.season_number,
            "current_episode": pattern.current_episode,
            "start_ep": start_ep,
            "end_ep": end_ep,
            "has_multi_seasons": has_multi,
            "seasons": seasons_info,
            "total_detected": total_detected
        }
    except Exception as exc:
        return {"detected": False, "error": str(exc)}


@app.post("/api/metadata")
def metadata_endpoint(payload: MetadataRequest):
    """Fetches video title, thumbnail, duration and uploader metadata."""
    try:
        from download import identify_url_metadata
        curl_url, curl_headers = parse_curl_command(payload.url)
        target_url = curl_url or payload.url
        cookie_opts = {}
        if payload.cookie_file and os.path.isfile(payload.cookie_file):
            cookie_opts["cookiefile"] = payload.cookie_file
        elif payload.cookies_browser:
            cookie_opts["cookiesfrombrowser"] = (payload.cookies_browser,)
        extra_opts = {}
        ref = payload.referer or _get_header_ci(curl_headers, "Referer")
        if ref:
            extra_opts["referer"] = ref
        if curl_headers:
            extra_opts["http_headers"] = curl_headers

        meta = identify_url_metadata(
            target_url,
            cookie_opts=cookie_opts or None,
            extra_opts=extra_opts or None,
        )
        if meta and meta.get("success"):
            return {
                "success": True,
                "title": meta.get("title") or "Unknown Media",
                "thumbnail": meta.get("thumbnail"),
                "duration": meta.get("duration"),
                "uploader": meta.get("uploader"),
                "content_type": meta.get("content_type") or "video",
            }
        return {"success": False, "message": "No metadata found"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@app.post("/api/open-browser")
def open_browser_endpoint(payload: OpenBrowserRequest):
    """Launches the selected browser at the target URL for login/Cloudflare cookie setup."""
    try:
        from browser_launcher import launch_browser
        ok = launch_browser(payload.browser, payload.url)
        if ok:
            return {"success": True, "message": f"Launched {payload.browser.title()}"}
        return {"success": False, "message": f"Could not locate {payload.browser.title()} binary"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/select-folder")
def select_folder_endpoint(payload: Optional[SelectFolderRequest] = None):
    """Opens native OS folder chooser dialog."""
    init_dir = payload.initial_dir if payload else None
    chosen = ask_directory_dialog(init_dir)
    if chosen:
        return {"success": True, "path": chosen, "cancelled": False}
    return {"success": False, "path": None, "cancelled": True}


@app.post("/api/select-file")
def select_file_endpoint(payload: Optional[SelectFileRequest] = None):
    """Opens native OS file chooser dialog for cookies.txt."""
    init_dir = payload.initial_dir if payload else None
    chosen = ask_file_dialog(init_dir)
    if chosen:
        return {"success": True, "path": chosen, "cancelled": False}
    return {"success": False, "path": None, "cancelled": True}


@app.post("/api/open-folder")
def open_folder_endpoint(payload: Optional[OpenFolderRequest] = None):
    """Opens the local downloads directory or custom directory in the native file manager."""
    try:
        target = DOWNLOADS_DIR
        if payload and payload.path and payload.path.strip():
            cand = os.path.abspath(payload.path.strip())
            if os.path.isdir(cand):
                target = cand
            elif os.path.exists(os.path.dirname(cand)):
                target = os.path.dirname(cand)

        if sys.platform == 'win32':
            os.startfile(target)
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', target])
        else:
            subprocess.Popen(['xdg-open', target])
        return {"success": True, "message": f"Folder opened: {target}"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/logs")
def get_logs_endpoint(limit: int = 150):
    """Streams recent system console and download execution logs."""
    with logs_lock:
        return {"logs": list(logs_store)[-limit:]}



@app.get("/tokens.css")
def serve_shared_tokens_css():
    """Serve shared Hallmark design tokens from root web/tokens.css."""
    token_path = os.path.join(WEB_DIR, "tokens.css")
    if os.path.isfile(token_path):
        return FileResponse(token_path, media_type="text/css")
    raise HTTPException(status_code=404, detail="tokens.css not found")


@app.get("/base.css")
def serve_shared_base_css():
    """Serve shared Hallmark base CSS from root web/base.css."""
    base_path = os.path.join(WEB_DIR, "base.css")
    if os.path.isfile(base_path):
        return FileResponse(base_path, media_type="text/css")
    raise HTTPException(status_code=404, detail="base.css not found")


# Mount Workflow Studio UI + classic Web Studio fallback
if os.path.exists(WORKFLOW_WEB_DIR):
    app.mount("/workflow", StaticFiles(directory=WORKFLOW_WEB_DIR, html=True), name="workflow_web")
if os.path.exists(WEB_DIR):
    app.mount("/studio", StaticFiles(directory=WEB_DIR, html=True), name="classic_web")
if os.path.exists(WORKFLOW_WEB_DIR):
    app.mount("/", StaticFiles(directory=WORKFLOW_WEB_DIR, html=True), name="web")
elif os.path.exists(WEB_DIR):
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")


def run_server(host: str = "127.0.0.1", port: int = 8001, open_browser: bool = False):
    """Starts the Workflow Studio Uvicorn web server."""
    import uvicorn
    activate_workflow_redirection()
    try:
        from download import disable_windows_quick_edit
        disable_windows_quick_edit()
    except Exception:
        pass

    print("=" * 65)
    print("🚀 Universal Video Downloader - Workflow Studio & REST API")
    print("=" * 65)
    print(f"🌐 Workflow UI:    http://{host}:{port}")
    print(f"📡 Workflow API:   http://{host}:{port}/api/workflow/health")
    print(f"📁 Downloads Dir:  {DOWNLOADS_DIR}")
    print(f"🔀 Redirection:    {is_redirection_active()}")
    print("=" * 65)
    print("Press Ctrl+C to stop the server.\n")

    if open_browser:
        try:
            import webbrowser
            threading.Timer(1.2, lambda: webbrowser.open(f"http://{host}:{port}")).start()
        except Exception:
            pass

    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Universal Video Downloader Workflow Studio Server")
    parser.add_argument("--host", default="127.0.0.1", help="Host address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8001, help="Port (default: 8001)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open the browser")

    args = parser.parse_args()
    run_server(host=args.host, port=args.port, open_browser=not args.no_browser)
