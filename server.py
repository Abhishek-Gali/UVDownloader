#!/usr/bin/env python3
"""
Universal Video Downloader - Web GUI & REST API Backend
Provides REST endpoints for local/remote web interfaces and Appsmith integration,
and serves the built-in modern dark-mode Web GUI.
"""

import os
import sys
import shutil
import time
import uuid
import threading
import subprocess
from collections import deque
from datetime import datetime
from typing import Optional, List, Dict, Any
from pathlib import Path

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
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from download import (
    parse_multiple_urls,
    parse_curl_command,
    sanitize_folder_name,
    sanitize_path,
    download_single_video,
    MAX_CONCURRENT_WORKERS,
    DEFAULT_CONCURRENT_WORKERS,
    get_available_formats,
    get_content_type
)
from cleanup_downloads import (
    cleanup_incomplete_downloads,
    MEDIA_EXTENSIONS,
    INTERMEDIATE_STREAM,
    CLEANUP_PATTERNS
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOADS_DIR = os.path.join(BASE_DIR, 'downloads')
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
        self.original_stream = original_stream

    def isatty(self):
        if hasattr(self.original_stream, 'isatty'):
            return self.original_stream.isatty()
        return False

    def fileno(self):
        if hasattr(self.original_stream, 'fileno'):
            return self.original_stream.fileno()
        raise OSError("fileno not available")

    def write(self, text: str):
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


app = FastAPI(
    title="Universal Video Downloader API",
    description="REST API for downloading YouTube videos, audio, playlists and channels",
    version="2.0.0"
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
tasks_lock = threading.Lock()
tasks_store: Dict[str, Dict[str, Any]] = {}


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
    workers: int = Field(DEFAULT_CONCURRENT_WORKERS, ge=1, le=10, description="Concurrent download workers")
    output_dir: Optional[str] = Field(None, description="Custom base download directory on local system")
    subfolder: Optional[str] = Field(None, description="Optional custom subfolder inside output_dir")
    embed_subtitles: bool = Field(True, description="Whether to embed English subtitles into MP4")
    cookies_browser: Optional[str] = Field(None, description="Browser to extract cookies from (chrome, edge, firefox, brave, opera, safari, chromium, vivaldi)")
    cookie_file: Optional[str] = Field(None, description="Path to Netscape-format cookies.txt file")
    referer: Optional[str] = Field(None, description="Custom HTTP Referer header or stream embed website")
    series_scope: Optional[str] = Field(None, description="Series scope: 'single', 'season', 'all_seasons', 'range'")
    range_start: Optional[int] = Field(None, description="Custom range start episode")
    range_end: Optional[int] = Field(None, description="Custom range end episode")


class SelectFolderRequest(BaseModel):
    initial_dir: Optional[str] = None


class SelectFileRequest(BaseModel):
    initial_dir: Optional[str] = None


class OpenFolderRequest(BaseModel):
    path: Optional[str] = None


class FormatCheckRequest(BaseModel):
    url: str = Field(..., description="YouTube/stream URL to inspect")


class SeriesProbeRequest(BaseModel):
    url: str = Field(..., description="URL to probe for series or multi-episode patterns")


class MetadataRequest(BaseModel):
    url: str = Field(..., description="URL to retrieve metadata, title, and thumbnail")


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
    custom_headers: Optional[Dict[str, str]] = None
):
    """Executes the download job in a background worker thread and updates task state."""
    with tasks_lock:
        if task_id in tasks_store:
            tasks_store[task_id]["status"] = "running"
            tasks_store[task_id]["started_at"] = datetime.now().isoformat()

    append_system_log(f"Starting task {task_id}: {len(urls)} target URL(s)")
    results = []
    from concurrent.futures import ThreadPoolExecutor, as_completed

    temp_cookie_file = None
    effective_cookie_file = cookie_file
    effective_cookies_browser = cookies_browser
    if cookies_browser and not cookie_file:
        try:
            from download import extract_and_export_browser_cookies
            append_system_log(f"Closing {cookies_browser.title()} & caching session cookies...")
            temp_cookie_file = extract_and_export_browser_cookies(cookies_browser)
            if temp_cookie_file:
                effective_cookie_file = temp_cookie_file
                effective_cookies_browser = None
        except Exception as exc:
            append_system_log(f"Cookie extraction note: {exc}")

    def _worker(idx: int, item: Any):
        if isinstance(item, tuple):
            single_url, subfolder = item
            clean_sub = sanitize_folder_name(subfolder) if subfolder else None
            item_dir = sanitize_path(os.path.join(target_dir, clean_sub)) if clean_sub else target_dir
        else:
            single_url = item
            item_dir = target_dir
        os.makedirs(item_dir, exist_ok=True)
        try:
            append_system_log(f"Worker #{idx + 1} processing: {single_url}")
            return download_single_video(
                url=single_url,
                output_path=item_dir,
                thread_id=idx + 1,
                audio_only=audio_only,
                max_resolution=max_resolution,
                cookie_file=effective_cookie_file,
                cookies_from_browser=effective_cookies_browser,
                referer=referer,
                custom_headers=custom_headers,
                embed_subtitles=embed_subtitles,
                max_workers=max_workers
            )
        except Exception as exc:
            append_system_log(f"Worker #{idx + 1} error: {str(exc)}")
            return {
                "url": single_url,
                "success": False,
                "count": 0,
                "message": f"Unexpected error: {str(exc)}"
            }

    first_u = urls[0][0] if (urls and isinstance(urls[0], tuple)) else (urls[0] if urls else "")
    first_domain = (urlparse(first_u).netloc or "").split(":")[0].lower()
    is_native_batch = any(d in first_domain for d in (
        "youtube.com", "youtu.be", "vimeo.com", "twitch.tv",
        "twitter.com", "x.com", "tiktok.com", "instagram.com", "soundcloud.com"
    ))
    effective_workers = min(max_workers, 2) if (len(urls) > 3 and not is_native_batch) else max_workers
    if effective_workers != max_workers:
        append_system_log(f"Long series ({len(urls)} items) on streaming host: pacing to {effective_workers} workers.")

    try:
        import time
        with ThreadPoolExecutor(max_workers=effective_workers) as executor:
            future_to_url = {}
            for i, u in enumerate(urls):
                if i > 0 and len(urls) > 1:
                    time.sleep(1.5 if (len(urls) > 3 and not is_native_batch) else 0.35)
                fut = executor.submit(_worker, i, u)
                future_to_url[fut] = (u[0] if isinstance(u, tuple) else u)
            for future in as_completed(future_to_url):
                res = future.result()
                results.append(res)
                with tasks_lock:
                    if task_id in tasks_store:
                        tasks_store[task_id]["results"].append(res)
                        tasks_store[task_id]["completed_count"] = len(results)

        with tasks_lock:
            if task_id in tasks_store:
                successful = sum(1 for r in results if r.get("success"))
                failed = len(results) - successful
                tasks_store[task_id]["status"] = "completed" if failed == 0 else "partial" if successful > 0 else "failed"
                tasks_store[task_id]["finished_at"] = datetime.now().isoformat()
                tasks_store[task_id]["summary"] = {
                    "total": len(urls),
                    "successful": successful,
                    "failed": failed
                }

    except Exception as exc:
        with tasks_lock:
            if task_id in tasks_store:
                tasks_store[task_id]["status"] = "failed"
                tasks_store[task_id]["error"] = str(exc)
                tasks_store[task_id]["finished_at"] = datetime.now().isoformat()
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


@app.get("/api/stats")
def get_system_stats():
    """Returns disk space usage, completed files count, and incomplete fragments count."""
    total_bytes = 0
    completed_files = 0
    incomplete_files = 0

    if os.path.exists(DOWNLOADS_DIR):
        for root, _dirs, files in os.walk(DOWNLOADS_DIR):
            for f in files:
                filepath = os.path.join(root, f)
                try:
                    size = os.path.getsize(filepath)
                except OSError:
                    continue

                if f.endswith(MEDIA_EXTENSIONS) and not INTERMEDIATE_STREAM.search(f):
                    completed_files += 1
                    total_bytes += size
                elif any(f.endswith(ext.replace("*", "")) for ext in CLEANUP_PATTERNS) or INTERMEDIATE_STREAM.search(f):
                    incomplete_files += 1

    try:
        disk_total, disk_used, disk_free = shutil.disk_usage(DOWNLOADS_DIR)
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
def list_downloads(search: Optional[str] = None, filter_type: Optional[str] = None):
    """
    Returns the list of completed media files in downloads/ with metadata.
    Supports filtering by search query and type ('video' or 'audio').
    """
    items = []

    if os.path.exists(DOWNLOADS_DIR):
        for root, _dirs, files in os.walk(DOWNLOADS_DIR):
            for name in files:
                if not name.endswith(MEDIA_EXTENSIONS) or INTERMEDIATE_STREAM.search(name):
                    continue

                full_path = os.path.join(root, name)
                rel_path = os.path.relpath(full_path, DOWNLOADS_DIR).replace("\\", "/")

                try:
                    stat = os.stat(full_path)
                    size_bytes = stat.st_size
                    mod_time = datetime.fromtimestamp(stat.st_mtime).isoformat()
                except OSError:
                    continue

                is_audio = name.endswith('.mp3')
                media_type = "audio" if is_audio else "video"

                if filter_type and filter_type.lower() != "all" and filter_type.lower() != media_type:
                    continue

                if search and search.lower() not in name.lower():
                    continue

                from urllib.parse import quote
                items.append({
                    "name": name,
                    "relative_path": rel_path,
                    "type": media_type,
                    "extension": os.path.splitext(name)[1].lower(),
                    "size_bytes": size_bytes,
                    "size_formatted": format_bytes(size_bytes),
                    "modified_at": mod_time,
                    "stream_url": f"/api/stream/{quote(rel_path, safe='/')}"
                })

    items.sort(key=lambda x: x["modified_at"], reverse=True)
    return {"count": len(items), "downloads": items}


def _resolve_safe_download_path(file_path: str) -> Optional[str]:
    """Resolve a relative path inside DOWNLOADS_DIR, returning None on traversal."""
    base_dir = os.path.abspath(DOWNLOADS_DIR)
    target_path = os.path.abspath(os.path.join(base_dir, file_path))
    try:
        if os.path.commonpath([base_dir, target_path]) != base_dir or target_path == base_dir:
            return None
    except ValueError:
        return None
    return target_path


@app.delete("/api/downloads/{file_path:path}")
def delete_download(file_path: str):
    """Deletes a file from the downloads folder safely, preventing directory traversal."""
    target_path = _resolve_safe_download_path(file_path)
    if target_path is None:
        raise HTTPException(status_code=403, detail="Invalid path traversal attempted")

    if not os.path.isfile(target_path):
        raise HTTPException(status_code=404, detail="File not found")

    try:
        os.remove(target_path)
        # Clean empty parent directory if inside a subfolder
        parent = os.path.dirname(target_path)
        if parent != os.path.abspath(DOWNLOADS_DIR) and not os.listdir(parent):
            os.rmdir(parent)
        return {"success": True, "message": f"Successfully deleted {os.path.basename(target_path)}"}
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to delete file: {str(exc)}")


@app.get("/api/stream/{file_path:path}")
def stream_media(file_path: str):
    """Streams a downloaded audio/video file for browser in-line preview."""
    target_path = _resolve_safe_download_path(file_path)
    if target_path is None or not os.path.isfile(target_path):
        raise HTTPException(status_code=404, detail="Media file not found")

    ext = os.path.splitext(target_path)[1].lower()
    media_type = "audio/mpeg" if ext == ".mp3" else "video/mp4" if ext == ".mp4" else "video/webm" if ext == ".webm" else "application/octet-stream"

    return FileResponse(target_path, media_type=media_type, filename=os.path.basename(target_path))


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
        referer = payload.referer or curl_headers.get('Referer')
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
            pattern = series_detector.detect_episode_pattern(valid_urls[0])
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

    # 3. Output directory resolution
    base_dir = DOWNLOADS_DIR
    if payload.output_dir and payload.output_dir.strip():
        chosen_dir = os.path.abspath(payload.output_dir.strip())
        base_dir = chosen_dir

    target_dir = base_dir
    if payload.subfolder and payload.subfolder.strip():
        clean_sub = sanitize_folder_name(payload.subfolder.strip())
        if clean_sub:
            target_dir = os.path.join(base_dir, clean_sub)

    target_dir = sanitize_path(target_dir)
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Cannot create destination directory '{target_dir}': {str(exc)}")

    # 4. Cookie authentication resolution
    cookie_file = None
    if payload.cookie_file and payload.cookie_file.strip():
        c_path = os.path.abspath(payload.cookie_file.strip())
        if os.path.isfile(c_path):
            cookie_file = c_path
        else:
            append_system_log(f"⚠️ Cookie file '{payload.cookie_file}' not found. Continuing without it.")

    task_id = str(uuid.uuid4())[:8]
    audio_only = payload.format.lower() == "mp3"

    task_record = {
        "id": task_id,
        "status": "queued",
        "urls": valid_urls,
        "format": "mp3" if audio_only else "mp4",
        "max_resolution": payload.max_resolution,
        "workers": payload.workers,
        "output_dir": target_dir,
        "created_at": datetime.now().isoformat(),
        "started_at": None,
        "finished_at": None,
        "completed_count": 0,
        "results": [],
        "error": None
    }

    with tasks_lock:
        tasks_store[task_id] = task_record

    # Dispatch to background thread
    threading.Thread(
        target=run_download_job,
        args=(
            task_id,
            download_items,
            target_dir,
            audio_only,
            payload.max_resolution,
            payload.workers,
            payload.embed_subtitles,
            payload.cookies_browser if not cookie_file else None,
            cookie_file,
            referer,
            custom_headers
        ),
        daemon=True
    ).start()

    return {
        "success": True,
        "task_id": task_id,
        "status": "queued",
        "urls_count": len(valid_urls),
        "target_dir": target_dir,
        "message": f"Queued {len(valid_urls)} item(s) for download."
    }


@app.get("/api/tasks")
def list_tasks():
    """Returns list of recent download tasks and their progress."""
    with tasks_lock:
        tasks_list = sorted(tasks_store.values(), key=lambda t: t["created_at"], reverse=True)
    return {"tasks": tasks_list[:20]}


@app.get("/api/tasks/{task_id}")
def get_task_status(task_id: str):
    """Returns status and results for a specific download task."""
    with tasks_lock:
        task = tasks_store.get(task_id)

    if not task:
        raise HTTPException(status_code=404, detail="Task ID not found")
    return task


@app.post("/api/cleanup")
def run_cleanup():
    """Runs cleanup to remove incomplete fragments and orphaned .part files."""
    try:
        cleaned, remaining = cleanup_incomplete_downloads(DOWNLOADS_DIR)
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
    """Inspects available video and audio formats for a given URL."""
    try:
        formats = get_available_formats(payload.url)
        return {"success": True, "formats": formats}
    except Exception as exc:
        return {"success": False, "error": str(exc), "formats": []}


@app.post("/api/probe-series")
def probe_series_endpoint(payload: SeriesProbeRequest):
    """Probes episode pattern and available range for anime/movie/series sites."""
    try:
        import series_detector
        pattern = series_detector.detect_episode_pattern(payload.url)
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
        from download import get_url_info
        content_type, info = get_url_info(payload.url)
        if info:
            return {
                "success": True,
                "title": info.get("title") or "Unknown Media",
                "thumbnail": info.get("thumbnail"),
                "duration": info.get("duration"),
                "uploader": info.get("uploader"),
                "content_type": content_type
            }
        return {"success": False, "message": "No metadata found"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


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



# Mount static web frontend if directory exists
if os.path.exists(WEB_DIR):
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")


def run_server(host: str = "127.0.0.1", port: int = 8000, open_browser: bool = False):
    """Starts the Uvicorn web server."""
    import uvicorn

    print("=" * 65)
    print("🚀 Universal Video Downloader - Web GUI & REST API")
    print("=" * 65)
    print(f"🌐 Web GUI:        http://{host}:{port}")
    print(f"📡 API Health:     http://{host}:{port}/api/health")
    print(f"📁 Downloads Dir:  {DOWNLOADS_DIR}")
    print(f"🧩 Appsmith Ready: Yes (CORS enabled for http://{host}:{port}/api)")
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
    parser = argparse.ArgumentParser(description="Universal Video Downloader GUI Server")
    parser.add_argument("--host", default="127.0.0.1", help="Host address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open the browser")

    args = parser.parse_args()
    run_server(host=args.host, port=args.port, open_browser=not args.no_browser)
