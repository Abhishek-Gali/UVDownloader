#!/usr/bin/env python3
"""
Universal Video Downloader - Native Desktop Studio
Obsidian & Amber Console interface built with PyQt6.
Features live metadata & poster preview, multi-season series probing,
interactive format inspection, local downloads library, and real-time console telemetry.
"""

import os
import re
import sys
import time
import shutil
import subprocess
import threading
from datetime import datetime
from typing import Optional, List, Dict, Tuple, Any
from urllib.parse import urlparse

# Safe UTF-8 console output on Windows (handles windowed PyInstaller builds where stdout/stderr may be None)
if sys.platform == 'win32':
    try:
        if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

from PyQt6 import QtWidgets, QtCore, QtGui
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QObject, QTimer, QSize, QRectF
from PyQt6.QtGui import (
    QFont, QPixmap, QImage, QPainter, QPainterPath, QColor,
    QPen, QBrush, QLinearGradient, QIcon, QTextCursor, QTextCharFormat
)
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QGridLayout, QLabel, QTextEdit, QLineEdit, QPushButton, QComboBox,
    QRadioButton, QButtonGroup, QSlider, QProgressBar, QFileDialog,
    QFrame, QSplitter, QMessageBox, QSpinBox, QCheckBox, QScrollArea,
    QListWidget, QListWidgetItem, QAbstractItemView, QTabWidget,
    QTableWidget, QTableWidgetItem, QHeaderView, QDialog, QSizePolicy
)

import download
from download import (
    parse_multiple_urls,
    parse_curl_command,
    download_single_video,
    MAX_CONCURRENT_WORKERS,
    DEFAULT_CONCURRENT_WORKERS,
    get_available_formats,
    sanitize_folder_name,
    sanitize_path
)
from cleanup_downloads import (
    cleanup_incomplete_downloads,
    MEDIA_EXTENSIONS,
    INTERMEDIATE_STREAM
)

try:
    from series_detector import (
        detect_episode_pattern,
        detect_series_from_page,
        probe_series_range,
        EpisodePattern,
        expand_multilink_series,
    )
except ImportError:
    detect_episode_pattern = None
    detect_series_from_page = None
    probe_series_range = None
    EpisodePattern = None
    expand_multilink_series = None


def _get_header_ci(headers: Optional[Dict[str, str]], name: str) -> Optional[str]:
    if not headers:
        return None
    target = name.lower()
    for k, v in headers.items():
        if k.lower() == target:
            return v
    return None


# ---------------------------------------------------------------------------
# Design Tokens (Obsidian & Amber Console - aligned with Web Studio)
# ---------------------------------------------------------------------------
PALETTE = {
    "bg": "#0D1017",
    "surface": "#141821",
    "surface_alt": "#1A1F2B",
    "well": "#0A0D13",
    "border": "#232A38",
    "border_strong": "#333D52",
    "ink": "#F1F4F9",
    "ink_2": "#CBD5E1",
    "muted": "#8B95A8",
    "faint": "#5A6478",
    "amber": "#E5A93C",
    "amber_hover": "#F0B954",
    "amber_ink": "#151108",
    "cool": "#5CA8FF",
    "cool_soft": "#17253B",
    "ok": "#4ADE80",
    "ok_soft": "#122B1E",
    "bad": "#F87171",
    "bad_soft": "#2E161A",
    "warn": "#FBBF24",
    "warn_soft": "#2D220F",
}


def create_app_icon(size: int = 256) -> QIcon:
    """Create a crisp vector application icon using QPainter (or load assets/app.ico)."""
    base_dir = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    ico_path = os.path.join(base_dir, "assets", "app.ico")
    if os.path.isfile(ico_path):
        icon = QIcon(ico_path)
        if not icon.isNull():
            return icon

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Rounded Obsidian tile
    margin = size * 0.06
    rect = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#1C2230"))
    grad.setColorAt(1.0, QColor("#0D1017"))
    p.setBrush(QBrush(grad))
    p.setPen(QPen(QColor("#333D52"), max(2.0, size * 0.025)))
    p.drawRoundedRect(rect, size * 0.22, size * 0.22)

    # Subtle amber accent ring / tray
    cx = size / 2.0
    cy = size / 2.0
    stroke = max(3.0, size * 0.085)
    pen = QPen(QColor(PALETTE["amber"]), stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)

    # Downward arrow shaft
    p.drawLine(QtCore.QPointF(cx, size * 0.26), QtCore.QPointF(cx, size * 0.60))
    # Arrow chevron
    p.drawLine(QtCore.QPointF(cx - size * 0.16, size * 0.46), QtCore.QPointF(cx, size * 0.62))
    p.drawLine(QtCore.QPointF(cx + size * 0.16, size * 0.46), QtCore.QPointF(cx, size * 0.62))
    # Base tray line
    p.drawLine(QtCore.QPointF(size * 0.28, size * 0.74), QtCore.QPointF(size * 0.72, size * 0.74))
    p.end()
    return QIcon(pixmap)


def apply_windows_dark_titlebar(hwnd: int) -> None:
    """Enable native Windows 10/11 dark titlebar on the main window."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        val = ctypes.c_int(1)
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10 2004+), 19 = older Win10
        for attr in (20, 19):
            res = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
            if res == 0:
                break
    except Exception:
        pass


def format_file_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 ** 2:
        return f"{num_bytes / 1024:.1f} KB"
    if num_bytes < 1024 ** 3:
        return f"{num_bytes / (1024 ** 2):.1f} MB"
    return f"{num_bytes / (1024 ** 3):.2f} GB"


def format_speed_str(speed: Optional[float]) -> str:
    """Format speed in human-readable units (e.g. 5.2 MB/s)."""
    if not speed or speed <= 0:
        return "0.0 KB/s"
    sp = float(speed)
    for unit in ['B/s', 'KB/s', 'MB/s', 'GB/s']:
        if sp < 1024.0 or unit == 'GB/s':
            return f"{sp:.1f} {unit}"
        sp /= 1024.0
    return f"{sp:.1f} MB/s"


def format_eta_str(seconds: Optional[int]) -> str:
    """Format estimated time remaining as MM:SS or HH:MM:SS."""
    if seconds is None or seconds < 0:
        return "--:--"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_size_str(dl: int, tot: int, frag_idx: Optional[int], frag_cnt: Optional[int]) -> str:
    """Format downloaded size or fragment progress cleanly."""
    if tot > 0:
        dl_mb = dl / (1024 * 1024)
        tot_mb = tot / (1024 * 1024)
        return f"{dl_mb:.1f} / {tot_mb:.1f} MB"
    elif frag_cnt and frag_cnt > 0 and frag_idx:
        return f"Frag {frag_idx}/{frag_cnt}"
    elif dl > 0:
        dl_mb = dl / (1024 * 1024)
        return f"{dl_mb:.1f} MB"
    return "0.0 / 0.0 MB"


# ---------------------------------------------------------------------------
# Stream Redirection & Background Threads
# ---------------------------------------------------------------------------
class StreamEmitter(QObject):
    """Emits text captured from stdout/stderr to the GUI thread."""
    text_written = pyqtSignal(str)


class ConsoleRedirector:
    """Redirects stdout/stderr to both native terminal (if present) and GUI console."""
    def __init__(self, original_stream, emitter: StreamEmitter):
        while isinstance(original_stream, ConsoleRedirector):
            original_stream = original_stream.original_stream
        self.original_stream = original_stream
        self.emitter = emitter
        self._tls = threading.local()

    def isatty(self):
        if self.original_stream and hasattr(self.original_stream, 'isatty'):
            return self.original_stream.isatty()
        return False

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
            if text:
                try:
                    self.emitter.text_written.emit(text)
                except Exception:
                    pass
        finally:
            self._tls.in_write = False

    def flush(self):
        if self.original_stream:
            try:
                self.original_stream.flush()
            except Exception:
                pass

    def __getattr__(self, name):
        if self.original_stream is not None:
            return getattr(self.original_stream, name)
        if name == "encoding":
            return "utf-8"
        raise AttributeError(name)


class ThumbnailLoaderThread(QThread):
    """Loads poster or video thumbnail in background with cooperative request IDs."""
    pixmap_loaded = pyqtSignal(int, QPixmap)

    def __init__(self, image_url: str, request_id: int = 0):
        super().__init__()
        self.image_url = image_url
        self.request_id = request_id

    def run(self):
        if self.isInterruptionRequested():
            return
        try:
            import urllib.request
            req = urllib.request.Request(
                self.image_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read()
            if self.isInterruptionRequested():
                return
            pixmap = QPixmap()
            if pixmap.loadFromData(data):
                self.pixmap_loaded.emit(self.request_id, pixmap)
        except Exception:
            pass


class UrlMetadataThread(QThread):
    """Background worker that identifies title, thumbnail, stream, and series pages for any URL."""
    metadata_ready = pyqtSignal(int, dict)
    series_detected = pyqtSignal(int, object)

    def __init__(
        self,
        url: str,
        request_id: int = 0,
        cookie_file: Optional[str] = None,
        cookies_from_browser: Optional[str] = None,
        referer: Optional[str] = None,
        check_series: bool = False,
    ):
        super().__init__()
        self.url = url
        self.request_id = request_id
        self.cookie_file = cookie_file
        self.cookies_from_browser = cookies_from_browser
        self.referer = referer
        self.check_series = check_series
        self.cancel_event = threading.Event()

    def requestInterruption(self):
        self.cancel_event.set()
        super().requestInterruption()

    def run(self):
        if self.isInterruptionRequested() or self.cancel_event.is_set():
            return
        try:
            cookie_opts = {}
            if self.cookie_file and os.path.isfile(self.cookie_file):
                cookie_opts["cookiefile"] = self.cookie_file
            elif self.cookies_from_browser:
                cookie_opts["cookiesfrombrowser"] = (self.cookies_from_browser,)
            extra_opts = {"referer": self.referer} if self.referer else None

            meta_fn = getattr(download, "identify_url_metadata", None)
            if callable(meta_fn):
                meta = meta_fn(self.url, cookie_opts=cookie_opts or None, extra_opts=extra_opts)
                if self.isInterruptionRequested() or self.cancel_event.is_set():
                    return
                if isinstance(meta, dict) and meta.get("success"):
                    payload = dict(meta)
                    payload.setdefault("_resolved_content_type", meta.get("content_type") or "video")
                    self.metadata_ready.emit(self.request_id, payload)
            else:
                content_type, info = download.get_url_info(self.url, cookie_opts or None, extra_opts)
                if self.isInterruptionRequested() or self.cancel_event.is_set():
                    return
                if isinstance(info, dict) and info:
                    payload = dict(info)
                    payload.setdefault("_resolved_content_type", content_type)
                    self.metadata_ready.emit(self.request_id, payload)

            if self.check_series and detect_series_from_page and not self.isInterruptionRequested() and not self.cancel_event.is_set():
                try:
                    pat = detect_series_from_page(self.url, cancel_event=self.cancel_event)
                except TypeError:
                    pat = detect_series_from_page(self.url)
                if pat and not self.isInterruptionRequested() and not self.cancel_event.is_set():
                    self.series_detected.emit(self.request_id, pat)
        except Exception:
            pass


class SeriesProbeThread(QThread):
    """Background worker that probes series episodes and seasons without freezing the GUI."""
    probe_finished = pyqtSignal(object, object)  # pattern, multi_season_series
    probe_status = pyqtSignal(str)

    def __init__(self, pattern):
        super().__init__()
        self.pattern = pattern
        self.cancel_event = threading.Event()

    def requestInterruption(self):
        self.cancel_event.set()
        super().requestInterruption()

    def run(self):
        if not self.pattern or self.isInterruptionRequested() or self.cancel_event.is_set():
            return
        self.probe_status.emit(f"Probing episodes & seasons for '{self.pattern.series_title}'...")
        try:
            from series_detector import probe_all_seasons
            try:
                multi = probe_all_seasons(self.pattern, cancel_event=self.cancel_event)
            except TypeError:
                multi = probe_all_seasons(self.pattern)
        except Exception:
            try:
                try:
                    min_ep, max_ep = probe_series_range(self.pattern, cancel_event=self.cancel_event)
                except TypeError:
                    min_ep, max_ep = probe_series_range(self.pattern)
            except Exception:
                min_ep, max_ep = 1, self.pattern.current_episode
            from series_detector import SeasonInfo, MultiSeasonSeries
            s_num = self.pattern.season_number or 1
            s_info = SeasonInfo(
                season_number=s_num,
                season_title=f"Season {s_num}",
                pattern=self.pattern,
                min_episode=min_ep,
                max_episode=max_ep
            )
            multi = MultiSeasonSeries(
                main_title=self.pattern.main_series_title or self.pattern.series_title,
                current_season_number=s_num,
                seasons=[s_info]
            )

        if self.isInterruptionRequested() or self.cancel_event.is_set():
            return

        # Scrape anime / series poster if possible and not already discovered
        try:
            page_html = None
            if not getattr(multi, 'poster_url', None):
                from series_detector import fetch_page_html
                import html as html_lib
                ep_url = self.pattern.format_url(self.pattern.current_episode)
                try:
                    page_html = fetch_page_html(ep_url, cancel_event=self.cancel_event)
                except TypeError:
                    page_html = fetch_page_html(ep_url)
            if page_html:
                poster_url = None
                m_film = re.search(r'<img[^>]+class=[\'"][^\'"]*film-poster-img[^\'"]*[\'"][^>]+(?:data-src|src)=[\'"]([^\'"]+)[\'"]', page_html, re.I)
                if not m_film:
                    m_film = re.search(r'<img[^>]+(?:data-src|src)=[\'"]([^\'"]+)[\'"][^>]+class=[\'"][^\'"]*film-poster-img[^\'"]*[\'"]', page_html, re.I)
                if not m_film:
                    m_film = re.search(r'<img[^>]+class=[\'"][^\'"]*poster[^\'"]*[\'"][^>]+(?:data-src|src)=[\'"]([^\'"]+)[\'"]', page_html, re.I)
                if m_film:
                    poster_url = html_lib.unescape(m_film.group(1).strip())
                else:
                    og_match = re.search(r'<meta[^>]+property=[\'"]og:image[\'"][^>]+content=[\'"]([^\'"]+)[\'"]', page_html, re.I)
                    if not og_match:
                        og_match = re.search(r'<meta[^>]+content=[\'"]([^\'"]+)[\'"][^>]+property=[\'"]og:image[\'"]', page_html, re.I)
                    if not og_match:
                        og_match = re.search(r'<meta[^>]+name=[\'"]twitter:image[\'"][^>]+content=[\'"]([^\'"]+)[\'"]', page_html, re.I)
                    if og_match:
                        poster_url = html_lib.unescape(og_match.group(1).strip())

                if poster_url and multi:
                    setattr(multi, 'poster_url', poster_url)
        except Exception:
            pass

        if not self.isInterruptionRequested():
            self.probe_finished.emit(self.pattern, multi)


class DownloadWorkerThread(QThread):
    """Runs downloads in background with cooperative cancellation."""
    progress_signal = pyqtSignal(int, int)  # current, total
    finished_signal = pyqtSignal(dict)      # summary dict
    status_signal = pyqtSignal(str)
    telemetry_signal = pyqtSignal(dict)     # real-time live telemetry

    def __init__(
        self,
        urls: list,
        output_dir: str,
        audio_only: bool,
        max_resolution: Optional[int],
        max_workers: int,
        custom_headers: Optional[Dict[str, str]] = None,
        cookies_from_browser: Optional[str] = None,
        cookie_file: Optional[str] = None,
        referer: Optional[str] = None,
        embed_subtitles: bool = True,
        browser_mode: str = "auto",
    ):
        super().__init__()
        self.urls = urls
        self.output_dir = output_dir
        self.audio_only = audio_only
        self.max_resolution = max_resolution
        self.max_workers = max_workers
        self.custom_headers = custom_headers or {}
        self.cookies_from_browser = cookies_from_browser
        self.cookie_file = cookie_file
        self.referer = referer or _get_header_ci(self.custom_headers, 'Referer')
        self.embed_subtitles = embed_subtitles
        self.browser_mode = browser_mode or "auto"
        self.cancel_event = threading.Event()
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True
        self.cancel_event.set()
        try:
            with download._STREAM_CACHE_LOCK:
                download._STREAM_CACHE_COND.notify_all()
        except Exception:
            pass

    def run(self):
        from concurrent.futures import ThreadPoolExecutor, as_completed

        if (
            len(self.urls) > 1
            and expand_multilink_series
            and all(isinstance(u, str) for u in self.urls)
        ):
            self.status_signal.emit("Checking multilink targets for series...")
            try:
                expanded_items, series_summaries = expand_multilink_series(
                    self.urls,
                    scope="all_seasons",
                    include_subfolders=True,
                    cancel_event=self.cancel_event,
                    status_callback=self.status_signal.emit,
                )
                if series_summaries and not self.cancel_event.is_set():
                    self.urls = expanded_items
                    self.status_signal.emit(
                        f"Expanded {len(series_summaries)} series into {len(self.urls)} total item(s)"
                    )
            except Exception as exc:
                print(f"Multilink series check note: {exc}")

        if self.cancel_event.is_set():
            self.finished_signal.emit([])
            return

        total = len(self.urls)
        results = []
        self.output_dir = sanitize_path(self.output_dir)
        os.makedirs(self.output_dir, exist_ok=True)

        self.status_signal.emit(f"Starting download of {total} item(s)...")

        temp_cookie_file = None
        effective_cookie_file = self.cookie_file
        effective_cookies_from_browser = self.cookies_from_browser

        if self.cookies_from_browser and not self.cookie_file:
            self.status_signal.emit(f"Caching session cookies from {self.cookies_from_browser.title()}...")
            try:
                from download import extract_and_export_browser_cookies
                temp_cookie_file = extract_and_export_browser_cookies(self.cookies_from_browser)
                if temp_cookie_file:
                    effective_cookie_file = temp_cookie_file
            except Exception:
                pass
            effective_cookies_from_browser = None

        prefetcher = None
        try:
            first_u = self.urls[0][0] if isinstance(self.urls[0], tuple) else self.urls[0]
            first_domain = (urlparse(first_u).netloc or '').split(':')[0].lower()
            is_native_batch = any(d in first_domain for d in (
                'youtube.com', 'youtu.be', 'vimeo.com', 'twitch.tv',
                'twitter.com', 'x.com', 'tiktok.com', 'instagram.com', 'soundcloud.com'
            ))
            effective_workers = min(self.max_workers, 2) if (len(self.urls) > 3 and not is_native_batch) else self.max_workers

            def _worker(index: int, item):
                if self.cancel_event.is_set():
                    u_str = item[0] if isinstance(item, tuple) else item
                    return {"url": u_str, "success": False, "cancelled": True, "message": "Cancelled"}

                if isinstance(item, tuple):
                    single_url, subfolder = item
                    out_path = os.path.join(self.output_dir, subfolder) if subfolder else self.output_dir
                else:
                    single_url = item
                    out_path = self.output_dir

                out_path = sanitize_path(out_path)
                os.makedirs(out_path, exist_ok=True)

                def _telemetry_hook(data: dict):
                    if self.cancel_event.is_set():
                        return
                    payload = dict(data)
                    payload['item_index'] = index + 1
                    payload['total_items'] = total
                    payload['url'] = single_url
                    self.telemetry_signal.emit(payload)

                try:
                    return download_single_video(
                        url=single_url,
                        output_path=out_path,
                        thread_id=index + 1,
                        audio_only=self.audio_only,
                        max_resolution=self.max_resolution,
                        cookies_from_browser=effective_cookies_from_browser,
                        cookie_file=effective_cookie_file,
                        referer=self.referer,
                        custom_headers=self.custom_headers,
                        max_workers=effective_workers,
                        embed_subtitles=self.embed_subtitles,
                        progress_callback=_telemetry_hook,
                        cancel_event=self.cancel_event,
                        browser_mode=self.browser_mode,
                    )
                except Exception as exc:
                    return {"url": single_url, "success": False, "message": f"Error: {exc}"}

            try:
                from download import StreamPrefetcher, is_sniffer_available
                if len(self.urls) > 1 and is_sniffer_available() and not is_native_batch:
                    prefetcher = StreamPrefetcher(
                        self.urls,
                        max_workers=effective_workers,
                        buffer_size=2,
                        browser_mode=self.browser_mode,
                    )
                    prefetcher.start()
            except Exception:
                prefetcher = None

            executor = ThreadPoolExecutor(max_workers=effective_workers)
            try:
                future_to_url = {}
                for i, u in enumerate(self.urls):
                    if self.cancel_event.is_set():
                        break
                    if i > 0 and len(self.urls) > 1:
                        delay = 1.5 if (len(self.urls) > 3 and not is_native_batch) else 0.35
                        if self.cancel_event.wait(delay):
                            break
                    fut = executor.submit(_worker, i, u)
                    future_to_url[fut] = (u[0] if isinstance(u, tuple) else u)

                completed_count = 0
                for future in as_completed(future_to_url):
                    if self.cancel_event.is_set():
                        break
                    res = future.result()
                    results.append(res)
                    completed_count += 1
                    self.progress_signal.emit(completed_count, total)
                    self.status_signal.emit(f"Completed {completed_count}/{total}")
            finally:
                if self.cancel_event.is_set():
                    executor.shutdown(wait=False, cancel_futures=True)
                else:
                    executor.shutdown(wait=True)

            successful = sum(1 for r in results if r.get("success"))
            partial_frags = sum(
                1 for r in results
                if isinstance(r.get("fragments"), dict) and r["fragments"].get("skipped")
            )
            failed = len(results) - successful
            self.finished_signal.emit({
                "total": total,
                "successful": successful,
                "failed": failed,
                "partial_fragments": partial_frags,
                "cancelled": self.cancel_event.is_set(),
                "results": results
            })
        finally:
            if prefetcher:
                prefetcher.stop()
            if temp_cookie_file and os.path.exists(temp_cookie_file):
                try:
                    os.remove(temp_cookie_file)
                except Exception:
                    pass


class FormatInspectorThread(QThread):
    """Inspects video formats in background and returns structured list."""
    formats_ready = pyqtSignal(str, list, str)  # url, formats, error_msg
    finished_signal = pyqtSignal()

    def __init__(
        self,
        url: str,
        cookie_file: Optional[str] = None,
        cookies_from_browser: Optional[str] = None,
        referer: Optional[str] = None,
        custom_headers: Optional[Dict[str, str]] = None,
    ):
        super().__init__()
        self.url = url
        self.cookie_file = cookie_file
        self.cookies_from_browser = cookies_from_browser
        self.referer = referer
        self.custom_headers = custom_headers

    def run(self):
        try:
            formats = get_available_formats(
                self.url,
                cookie_file=self.cookie_file,
                cookies_from_browser=self.cookies_from_browser,
                referer=self.referer,
                custom_headers=self.custom_headers,
            )
            self.formats_ready.emit(self.url, formats or [], "")
        except Exception as exc:
            self.formats_ready.emit(self.url, [], str(exc))
        finally:
            self.finished_signal.emit()


class EnvCheckThread(QThread):
    """Checks presence of ffmpeg, deno, and playwright sniffer without blocking UI."""
    env_ready = pyqtSignal(dict)

    def run(self):
        find_ffmpeg = getattr(download, "_find_ffmpeg_binary", None)
        find_ffprobe = getattr(download, "_find_ffprobe_binary", None)
        has_ffmpeg = bool(
            (find_ffmpeg() if callable(find_ffmpeg) else shutil.which("ffmpeg"))
            and (find_ffprobe() if callable(find_ffprobe) else shutil.which("ffprobe"))
        )
        has_deno = bool(shutil.which("deno"))
        try:
            from stream_sniffer import is_sniffer_available
            has_sniffer = is_sniffer_available()
        except Exception:
            has_sniffer = False
        self.env_ready.emit({
            "ffmpeg": has_ffmpeg,
            "deno": has_deno,
            "sniffer": has_sniffer,
        })


# ---------------------------------------------------------------------------
# UI Components
# ---------------------------------------------------------------------------
class FormatInspectorDialog(QDialog):
    """Clean tabular modal showing available video/audio formats."""
    def __init__(self, url: str, formats: List[Dict[str, Any]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Available Stream Formats")
        self.resize(740, 460)
        self.setStyleSheet(parent.styleSheet() if parent else "")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        header = QLabel("AVAILABLE STREAM FORMATS")
        header.setObjectName("CardHeader")
        layout.addWidget(header)

        url_lbl = QLabel(url)
        url_lbl.setStyleSheet(f"color: {PALETTE['muted']}; font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 11px;")
        url_lbl.setWordWrap(True)
        layout.addWidget(url_lbl)

        table = QTableWidget(len(formats), 4)
        table.setObjectName("FormatsTable")
        table.setHorizontalHeaderLabels(["Format ID", "Ext", "Resolution", "Codec / Details"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)

        hdr = table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)

        for row, fmt in enumerate(formats):
            fid = str(fmt.get("format_id") or "--")
            ext = str(fmt.get("ext") or "--").upper()
            res = str(fmt.get("resolution") or (f"{fmt['height']}p" if fmt.get("height") else "audio only"))
            details_parts = [
                p for p in (
                    fmt.get("note"),
                    fmt.get("vcodec") if fmt.get("vcodec") not in (None, "none") else None,
                    fmt.get("acodec") if fmt.get("acodec") not in (None, "none") else None,
                    f"{int(fmt['fps'])}fps" if fmt.get("fps") else None,
                    format_file_size(fmt["filesize"]) if fmt.get("filesize") else None,
                )
                if p
            ]
            details = " · ".join(details_parts) or "--"

            for col, val in enumerate((fid, ext, res, details)):
                item = QTableWidgetItem(val)
                if col in (0, 2):
                    item.setFont(QFont("Cascadia Mono", 9))
                table.setItem(row, col, item)

        layout.addWidget(table)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton("Close")
        close_btn.setObjectName("GhostButton")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)


class MediaPreviewCard(QFrame):
    """
    Dedicated Media Preview Card.
    Displays 16:9 thumbnail/poster, title, metadata badge row,
    stream preview via ffplay, and detected episodes/streams mini-list.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MediaPreviewCard")
        self.thumbnail_thread: Optional[ThumbnailLoaderThread] = None
        self.preview_process: Optional[subprocess.Popen] = None
        self.current_stream_url: Optional[str] = None
        self.current_title: str = "No Media Selected"
        self._thumb_req_id: int = 0

        self.preview_timer = QTimer(self)
        self.preview_timer.setInterval(800)
        self.preview_timer.timeout.connect(self._check_preview_process)

        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        header_row = QHBoxLayout()
        header_lbl = QLabel("MEDIA PREVIEW")
        header_lbl.setObjectName("CardHeader")

        self.live_badge = QLabel("IDLE")
        self.live_badge.setObjectName("PreviewLiveBadge")

        header_row.addWidget(header_lbl)
        header_row.addStretch()
        header_row.addWidget(self.live_badge)
        layout.addLayout(header_row)

        self.poster_viewport = QLabel()
        self.poster_viewport.setObjectName("PosterViewport")
        self.poster_viewport.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.poster_viewport.setFixedHeight(180)
        self.poster_viewport.setMinimumWidth(280)
        layout.addWidget(self.poster_viewport)

        self.title_label = QLabel("No Media Selected")
        self.title_label.setObjectName("PreviewTitleLabel")
        self.title_label.setWordWrap(True)
        self.title_label.setMaximumHeight(44)
        layout.addWidget(self.title_label)

        badges_layout = QHBoxLayout()
        badges_layout.setSpacing(6)
        self.badge_domain = QLabel("IDLE")
        self.badge_domain.setObjectName("MetaBadge")
        self.badge_info = QLabel("WAITING FOR INPUT")
        self.badge_info.setObjectName("MetaBadge")
        self.badge_quality = QLabel("1080P MP4")
        self.badge_quality.setObjectName("MetaBadge")

        badges_layout.addWidget(self.badge_domain)
        badges_layout.addWidget(self.badge_info)
        badges_layout.addWidget(self.badge_quality)
        badges_layout.addStretch()
        layout.addLayout(badges_layout)

        self.preview_btn = QPushButton("Preview Stream")
        self.preview_btn.setObjectName("PreviewStreamBtn")
        self.preview_btn.setEnabled(False)
        self.preview_btn.clicked.connect(self.toggle_stream_preview)
        layout.addWidget(self.preview_btn)

        list_header_row = QHBoxLayout()
        list_header = QLabel("DETECTED EPISODES & STREAMS")
        list_header.setObjectName("BentoSubHeader")
        self.list_count_badge = QLabel("0 items")
        self.list_count_badge.setObjectName("ListCountBadge")
        list_header_row.addWidget(list_header)
        list_header_row.addStretch()
        list_header_row.addWidget(self.list_count_badge)
        layout.addLayout(list_header_row)

        self.preview_list = QListWidget()
        self.preview_list.setObjectName("PreviewListWidget")
        self.preview_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self.preview_list, stretch=1)

        self.set_placeholder()

    def set_placeholder(self):
        """Reset preview card to clean placeholder state."""
        self._thumb_req_id += 1
        self.current_title = "No Media Selected"
        self.current_stream_url = None
        self.title_label.setText("Paste a URL or probe to preview")
        self.title_label.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 13px; font-weight: 600;")
        self.badge_domain.setText("IDLE")
        self.badge_info.setText("WAITING FOR INPUT")
        self.badge_quality.setText("1080P MP4")
        self.live_badge.setText("READY")
        self.live_badge.setStyleSheet(
            f"color: {PALETTE['muted']}; background: {PALETTE['well']}; border: 1px solid {PALETTE['border']};"
        )
        self.preview_btn.setEnabled(False)
        self.preview_btn.setText("Preview Stream")
        self.preview_list.clear()
        self.list_count_badge.setText("0 items")

        w = max(300, self.poster_viewport.width() or 336)
        h = 180
        pixmap = QPixmap(w, h)
        pixmap.fill(QColor(PALETTE["well"]))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(PALETTE["border"]), 1, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(2, 2, w - 4, h - 4, 8, 8)

        # Clean vector play-frame icon
        cx, cy = w // 2, 68
        painter.setPen(QPen(QColor(PALETTE["border_strong"]), 1.8))
        painter.drawRoundedRect(cx - 20, cy - 14, 40, 28, 5, 5)
        tri = QtGui.QPolygonF([
            QtCore.QPointF(cx - 5, cy - 7),
            QtCore.QPointF(cx + 8, cy),
            QtCore.QPointF(cx - 5, cy + 7),
        ])
        painter.setBrush(QBrush(QColor(PALETTE["faint"])))
        painter.drawPolygon(tri)

        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        painter.setPen(QColor(PALETTE["muted"]))
        painter.drawText(0, 96, w, 24, Qt.AlignmentFlag.AlignCenter, "No Media Loaded")
        painter.setFont(QFont("Segoe UI", 9))
        painter.setPen(QColor(PALETTE["faint"]))
        painter.drawText(0, 120, w, 20, Qt.AlignmentFlag.AlignCenter, "Paste a URL or cURL command to inspect")
        painter.end()
        self.poster_viewport.setPixmap(pixmap)

    def update_preview(
        self,
        title: str,
        thumbnail_url: Optional[str] = None,
        domain: str = "WEB",
        info: str = "SINGLE VIDEO",
        quality: str = "BEST QUALITY",
        stream_url: Optional[str] = None,
        items: Optional[List[str]] = None
    ):
        """Update preview card with probed metadata."""
        self.current_title = title
        self.current_stream_url = stream_url
        self.title_label.setText(title)
        self.title_label.setStyleSheet(f"color: {PALETTE['ink']}; font-size: 13px; font-weight: 700;")

        self.badge_domain.setText(domain.upper()[:14])
        self.badge_info.setText(info.upper()[:24])
        self.badge_quality.setText(quality.upper()[:16])
        self.live_badge.setText("PROBED")
        self.live_badge.setStyleSheet(
            f"color: {PALETTE['cool']}; background: {PALETTE['cool_soft']}; border: 1px solid {PALETTE['cool']};"
        )

        if stream_url:
            self.preview_btn.setEnabled(True)
            self.preview_btn.setToolTip(f"Preview with ffplay: {stream_url}")
        else:
            self.preview_btn.setEnabled(False)
            self.preview_btn.setToolTip("")

        self.preview_list.clear()
        if items:
            for itm in items:
                self.preview_list.addItem(itm)
            self.list_count_badge.setText(f"{len(items)} item{'s' if len(items) != 1 else ''}")
        else:
            self.preview_list.addItem(title)
            self.list_count_badge.setText("1 item")

        self._thumb_req_id += 1
        req_id = self._thumb_req_id
        if thumbnail_url:
            if self.thumbnail_thread and self.thumbnail_thread.isRunning():
                old_t = self.thumbnail_thread
                old_t.requestInterruption()
                if not hasattr(self, "_retired_thumb_threads"):
                    self._retired_thumb_threads = []
                self._retired_thumb_threads.append(old_t)
                old_t.finished.connect(lambda t=old_t: self._retired_thumb_threads.remove(t) if t in self._retired_thumb_threads else None)
            self.thumbnail_thread = ThumbnailLoaderThread(thumbnail_url, request_id=req_id)
            self.thumbnail_thread.pixmap_loaded.connect(self._on_pixmap_loaded)
            self.thumbnail_thread.start()
        else:
            self._render_text_poster(title, domain)

    def _render_text_poster(self, title: str, domain: str):
        """Render a clean editorial poster card when no thumbnail image is available."""
        w = max(300, self.poster_viewport.width() or 336)
        h = 180
        pixmap = QPixmap(w, h)
        pixmap.fill(QColor(PALETTE["well"]))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor("#121722"))
        grad.setColorAt(1.0, QColor("#0A0D13"))
        painter.setBrush(QBrush(grad))
        painter.setPen(QPen(QColor(PALETTE["border"]), 1))
        painter.drawRoundedRect(1, 1, w - 2, h - 2, 8, 8)

        painter.setFont(QFont("Cascadia Mono", 9, QFont.Weight.Bold))
        painter.setPen(QColor(PALETTE["amber"]))
        painter.drawText(16, 36, w - 32, 22, Qt.AlignmentFlag.AlignCenter, domain.upper())

        painter.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
        painter.setPen(QColor(PALETTE["ink"]))
        words = title[:64] + ("..." if len(title) > 64 else "")
        painter.drawText(20, 68, w - 40, 54, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, words)

        painter.setFont(QFont("Segoe UI", 8))
        painter.setPen(QColor(PALETTE["faint"]))
        painter.drawText(16, 134, w - 32, 20, Qt.AlignmentFlag.AlignCenter, "Ready for capture")
        painter.end()
        self.poster_viewport.setPixmap(pixmap)

    def _on_pixmap_loaded(self, request_id: int, pixmap: QPixmap):
        if request_id != self._thumb_req_id or pixmap.isNull():
            return
        target_w = max(300, self.poster_viewport.width() or 336)
        target_h = 180

        scaled = pixmap.scaled(
            target_w, target_h,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation
        )

        rounded = QPixmap(target_w, target_h)
        rounded.fill(Qt.GlobalColor.transparent)
        painter = QPainter(rounded)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(0, 0, target_w, target_h, 8, 8)
        painter.setClipPath(path)

        x_off = (target_w - scaled.width()) // 2
        y_off = (target_h - scaled.height()) // 2
        painter.drawPixmap(x_off, y_off, scaled)
        painter.end()

        self.poster_viewport.setPixmap(rounded)

    def toggle_stream_preview(self):
        """Launch or stop ffplay stream preview."""
        if self.preview_process and self.preview_process.poll() is None:
            self.preview_process.terminate()
            self.preview_btn.setText("Preview Stream")
            self.preview_timer.stop()
            return

        if not self.current_stream_url:
            return

        cmd = [
            "ffplay",
            "-hwaccel", "auto",
            "-x", "854",
            "-y", "480",
            "-autoexit",
            "-window_title", f"Preview: {self.current_title}",
            self.current_stream_url
        ]
        try:
            self.preview_process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            self.preview_btn.setText("Stop Preview")
            self.preview_timer.start()
        except Exception:
            self.preview_btn.setText("ffplay Not Found")

    def _check_preview_process(self):
        if self.preview_process and self.preview_process.poll() is not None:
            self.preview_btn.setText("Preview Stream")
            self.preview_timer.stop()

    def stop_preview(self):
        if self.preview_process and self.preview_process.poll() is None:
            try:
                self.preview_process.terminate()
            except Exception:
                pass
        self.preview_timer.stop()


class DownloadProgressCard(QFrame):
    """Live Download & Telemetry Hub displaying progress, speed, ETA, and batch status."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DownloadProgressCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        header_row = QHBoxLayout()
        header_row.setSpacing(10)

        self.state_badge = QLabel("ENGINE IDLE")
        self.state_badge.setObjectName("ProgressStateBadge")

        self.active_title = QLabel("Ready to download")
        self.active_title.setObjectName("ProgressActiveTitle")

        self.percent_label = QLabel("0.0%")
        self.percent_label.setObjectName("ProgressPercentLabel")

        header_row.addWidget(self.state_badge)
        header_row.addWidget(self.active_title, stretch=1)
        header_row.addWidget(self.percent_label)
        layout.addLayout(header_row)

        self.bar = QProgressBar()
        self.bar.setObjectName("LiveDownloadBar")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        layout.addWidget(self.bar)

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(8)

        self.speed_badge = QLabel("Speed: 0.0 KB/s")
        self.speed_badge.setObjectName("TelemetryMetricPill")

        self.eta_badge = QLabel("ETA: --:--")
        self.eta_badge.setObjectName("TelemetryMetricPill")

        self.size_badge = QLabel("Size: 0.0 / 0.0 MB")
        self.size_badge.setObjectName("TelemetryMetricPill")

        self.batch_badge = QLabel("Batch: 0/0")
        self.batch_badge.setObjectName("TelemetryMetricPill")

        metrics_row.addWidget(self.speed_badge)
        metrics_row.addWidget(self.eta_badge)
        metrics_row.addWidget(self.size_badge)
        metrics_row.addWidget(self.batch_badge)
        layout.addLayout(metrics_row)

        self.set_idle()

    def set_idle(self):
        self.state_badge.setText("ENGINE IDLE")
        self.state_badge.setStyleSheet(
            f"color: {PALETTE['muted']}; background: {PALETTE['well']}; border: 1px solid {PALETTE['border']};"
        )
        self.active_title.setText("Ready to download")
        self.percent_label.setText("0.0%")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.speed_badge.setText("Speed: 0.0 KB/s")
        self.eta_badge.setText("ETA: --:--")
        self.size_badge.setText("Size: 0.0 / 0.0 MB")
        self.batch_badge.setText("Batch: 0/0")

    def set_sniffing(self, title_msg: str):
        self.state_badge.setText("SNIFFING STREAM")
        self.state_badge.setStyleSheet(
            f"color: {PALETTE['warn']}; background: {PALETTE['warn_soft']}; border: 1px solid {PALETTE['warn']};"
        )
        self.active_title.setText(title_msg)
        self.percent_label.setText("PROBING")
        self.bar.setRange(0, 0)
        self.speed_badge.setText("Intercepting")
        self.eta_badge.setText("Handshake")
        self.size_badge.setText("Manifest")
        self.batch_badge.setText("Sniffer active")

    def set_progress(self, pct: float, speed_str: str, eta_str: str, size_str: str, title: str, current_item: int, total_items: int):
        self.state_badge.setText("DOWNLOADING")
        self.state_badge.setStyleSheet(
            f"color: {PALETTE['cool']}; background: {PALETTE['cool_soft']}; border: 1px solid {PALETTE['cool']};"
        )
        self.bar.setRange(0, 100)
        self.bar.setValue(max(0, min(100, int(pct))))
        self.percent_label.setText(f"{pct:5.1f}%")
        self.active_title.setText(title)
        self.speed_badge.setText(f"Speed: {speed_str}")
        self.eta_badge.setText(f"ETA: {eta_str}")
        self.size_badge.setText(f"Size: {size_str}")
        self.batch_badge.setText(f"Batch: {current_item}/{total_items}")

    def set_completed(self, summary: dict):
        succ = summary.get('successful', 0)
        tot = summary.get('total', 0)
        cancelled = summary.get('cancelled', False)
        if cancelled:
            self.state_badge.setText("CANCELLED")
            self.state_badge.setStyleSheet(
                f"color: {PALETTE['bad']}; background: {PALETTE['bad_soft']}; border: 1px solid {PALETTE['bad']};"
            )
            self.active_title.setText(f"Stopped ({succ}/{tot} completed)")
        else:
            self.state_badge.setText("COMPLETED")
            self.state_badge.setStyleSheet(
                f"color: {PALETTE['ok']}; background: {PALETTE['ok_soft']}; border: 1px solid {PALETTE['ok']};"
            )
            self.active_title.setText(f"Finished {succ}/{tot} item(s)")
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if not cancelled else self.bar.value())
        self.percent_label.setText("100%" if not cancelled else "STOPPED")
        self.speed_badge.setText("Done" if not cancelled else "Halted")
        self.eta_badge.setText("ETA: 00:00")
        self.size_badge.setText(f"{succ} saved")
        self.batch_badge.setText(f"Batch: {succ}/{tot}")


# ---------------------------------------------------------------------------
# Main Window
# ---------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Universal Video Downloader Studio")
        self.setWindowIcon(create_app_icon())
        self.resize(1240, 880)
        self.setMinimumSize(980, 700)

        self.default_output_dir = os.path.join(os.getcwd(), 'downloads')
        os.makedirs(self.default_output_dir, exist_ok=True)

        self.stream_emitter = StreamEmitter()
        self.stream_emitter.text_written.connect(self.append_terminal_text)

        self.stdout_redirector = ConsoleRedirector(sys.stdout, self.stream_emitter)
        self.stderr_redirector = ConsoleRedirector(sys.stderr, self.stream_emitter)
        sys.stdout = self.stdout_redirector
        sys.stderr = self.stderr_redirector

        self.worker_thread: Optional[DownloadWorkerThread] = None
        self.probe_thread: Optional[SeriesProbeThread] = None
        self.metadata_thread: Optional[UrlMetadataThread] = None
        self.inspector_thread: Optional[FormatInspectorThread] = None
        self.env_thread: Optional[EnvCheckThread] = None
        self._retired_threads: List[QThread] = []
        self._active_item_progress: Dict[int, float] = {}
        self._pending_probe_url: Optional[str] = None
        self._pending_meta_url: Optional[str] = None
        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(450)
        self._debounce_timer.timeout.connect(self._flush_debounced_url_tasks)

        self.current_pattern: Optional[object] = None
        self.probed_range: Optional[Tuple[int, int]] = None
        self.multi_season_series: Optional[object] = None
        self._meta_req_id: int = 0
        self._library_items: List[Dict[str, Any]] = []

        self.init_ui()
        self.apply_stylesheet()
        apply_windows_dark_titlebar(int(self.winId()))

        # Run non-blocking environment check + initial library scan
        self.env_thread = EnvCheckThread()
        self.env_thread.env_ready.connect(self._on_env_checked)
        self.env_thread.start()
        self.refresh_library()

        print("Universal Video Downloader Studio initialized.")
        print(f"Default output directory: {self.default_output_dir}")
        print("Ready for YouTube, playlists, channels, streaming portals (.m3u8/.mpd), and DevTools cURL.\n")

    def init_ui(self):
        central_widget = QWidget()
        central_widget.setObjectName("CentralWidget")
        self.setCentralWidget(central_widget)

        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(16, 14, 16, 12)
        main_layout.setSpacing(10)

        # -------------------------------------------------------------------
        # 1. Top Header Bar
        # -------------------------------------------------------------------
        header_bar = QFrame()
        header_bar.setObjectName("TopHeaderBar")
        header_layout = QHBoxLayout(header_bar)
        header_layout.setContentsMargins(14, 10, 14, 10)
        header_layout.setSpacing(12)

        brand_icon = QLabel()
        brand_icon.setPixmap(create_app_icon(64).pixmap(28, 28))

        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title_label = QLabel("Universal Video Downloader")
        title_label.setObjectName("mainTitle")
        subtitle_label = QLabel("Studio v2.1  ·  Video, Playlist, Series & Stream Engine")
        subtitle_label.setObjectName("subTitle")
        title_box.addWidget(title_label)
        title_box.addWidget(subtitle_label)

        header_layout.addWidget(brand_icon)
        header_layout.addLayout(title_box)
        header_layout.addStretch()

        # Runtime tool readiness chips
        self.env_ffmpeg_pill = QLabel("FFmpeg: ...")
        self.env_ffmpeg_pill.setObjectName("EnvChip")
        self.env_deno_pill = QLabel("Deno: ...")
        self.env_deno_pill.setObjectName("EnvChip")
        self.env_sniffer_pill = QLabel("Sniffer: ...")
        self.env_sniffer_pill.setObjectName("EnvChip")

        header_layout.addWidget(self.env_ffmpeg_pill)
        header_layout.addWidget(self.env_deno_pill)
        header_layout.addWidget(self.env_sniffer_pill)

        self.status_pill = QLabel("ENGINE READY")
        self.status_pill.setObjectName("statusPill")
        header_layout.addWidget(self.status_pill)
        main_layout.addWidget(header_bar)

        # -------------------------------------------------------------------
        # 2. Main Vertical Splitter (Workspace | Console & Library Tabs)
        # -------------------------------------------------------------------
        self.main_splitter = QSplitter(Qt.Orientation.Vertical)
        self.main_splitter.setHandleWidth(6)
        self.main_splitter.setObjectName("MainSplitter")

        workspace_widget = QWidget()
        workspace_layout = QHBoxLayout(workspace_widget)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(12)

        # Scrollable left controls column so nothing clips on smaller screens
        left_scroll = QScrollArea()
        left_scroll.setObjectName("ControlsScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)

        left_column = QWidget()
        left_column.setObjectName("ControlsContainer")
        left_layout = QVBoxLayout(left_column)
        left_layout.setContentsMargins(0, 0, 4, 0)
        left_layout.setSpacing(10)

        # Card 1: Target Input
        url_card = QFrame()
        url_card.setObjectName("BentoCard")
        url_card_layout = QVBoxLayout(url_card)
        url_card_layout.setContentsMargins(14, 12, 14, 12)
        url_card_layout.setSpacing(8)

        url_card_header = QLabel("TARGET VIDEO / STREAM URL(S) OR BROWSER CURL")
        url_card_header.setObjectName("CardHeader")
        url_card_layout.addWidget(url_card_header)

        self.url_text_edit = QTextEdit()
        self.url_text_edit.setObjectName("UrlInputBox")
        self.url_text_edit.setPlaceholderText(
            "Paste one or more URLs (YouTube, TikTok, Vimeo, Twitch, AniWatch, .m3u8/.mpd) or DevTools 'Copy as cURL'..."
        )
        self.url_text_edit.setMinimumHeight(68)
        self.url_text_edit.setMaximumHeight(88)
        self.url_text_edit.textChanged.connect(self.on_url_text_changed)
        url_card_layout.addWidget(self.url_text_edit)

        url_actions_layout = QHBoxLayout()
        self.url_counter_label = QLabel("0 URLs detected")
        self.url_counter_label.setObjectName("urlCounterLabel")
        url_actions_layout.addWidget(self.url_counter_label)
        url_actions_layout.addStretch()

        self.probe_btn = QPushButton("Re-Probe Episodes")
        self.probe_btn.setObjectName("probeBtn")
        self.probe_btn.clicked.connect(self.trigger_series_probe)
        self.probe_btn.setVisible(False)

        paste_btn = QPushButton("Paste")
        paste_btn.setObjectName("GhostButton")
        paste_btn.clicked.connect(self.paste_from_clipboard)

        clear_btn = QPushButton("Clear")
        clear_btn.setObjectName("GhostButton")
        clear_btn.clicked.connect(lambda: self.url_text_edit.clear())

        url_actions_layout.addWidget(self.probe_btn)
        url_actions_layout.addWidget(paste_btn)
        url_actions_layout.addWidget(clear_btn)
        url_card_layout.addLayout(url_actions_layout)
        left_layout.addWidget(url_card)

        # Card 2: Series & Multi-Episode Selector
        self.series_group = QFrame()
        self.series_group.setObjectName("SeriesCard")
        self.series_group.setVisible(False)
        series_layout = QVBoxLayout(self.series_group)
        series_layout.setContentsMargins(14, 12, 14, 12)
        series_layout.setSpacing(8)

        series_header = QLabel("SERIES & MULTI-EPISODE SELECTOR")
        series_header.setObjectName("CardHeader")
        series_layout.addWidget(series_header)

        self.series_info_label = QLabel("Detected series information")
        self.series_info_label.setObjectName("SeriesInfoBadge")
        self.series_info_label.setWordWrap(True)
        series_layout.addWidget(self.series_info_label)

        segmented_container = QFrame()
        segmented_container.setObjectName("SegmentedContainer")
        segmented_layout = QHBoxLayout(segmented_container)
        segmented_layout.setContentsMargins(4, 4, 4, 4)
        segmented_layout.setSpacing(6)

        self.series_mode_group = QButtonGroup(self)
        self.radio_single_ep = QRadioButton("Single Episode")
        self.radio_single_ep.setChecked(True)
        self.radio_all_eps = QRadioButton("Current Season")
        self.radio_all_seasons = QRadioButton("All Seasons")
        self.radio_all_seasons.setVisible(False)
        self.radio_custom_range = QRadioButton("Custom Range")

        self.series_mode_group.addButton(self.radio_single_ep)
        self.series_mode_group.addButton(self.radio_all_eps)
        self.series_mode_group.addButton(self.radio_all_seasons)
        self.series_mode_group.addButton(self.radio_custom_range)

        segmented_layout.addWidget(self.radio_single_ep)
        segmented_layout.addWidget(self.radio_all_eps)
        segmented_layout.addWidget(self.radio_all_seasons)
        segmented_layout.addWidget(self.radio_custom_range)
        series_layout.addWidget(segmented_container)

        series_sub_row = QHBoxLayout()
        series_sub_row.setSpacing(8)

        from_label = QLabel("Range:")
        from_label.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 11px; font-weight: 600;")
        self.spin_range_start = QSpinBox()
        self.spin_range_start.setRange(1, 9999)
        self.spin_range_start.setValue(1)
        self.spin_range_start.setEnabled(False)

        to_label = QLabel("to")
        to_label.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 11px;")

        self.spin_range_end = QSpinBox()
        self.spin_range_end.setRange(1, 9999)
        self.spin_range_end.setValue(1)
        self.spin_range_end.setEnabled(False)

        self.radio_custom_range.toggled.connect(self.toggle_range_spinners)
        self.radio_single_ep.toggled.connect(self._on_series_radio_changed)
        self.radio_all_eps.toggled.connect(self._on_series_radio_changed)
        self.radio_all_seasons.toggled.connect(self._on_series_radio_changed)
        self.radio_custom_range.toggled.connect(self._on_series_radio_changed)
        self.spin_range_start.valueChanged.connect(self._on_series_range_spin_changed)
        self.spin_range_end.valueChanged.connect(self._on_series_range_spin_changed)

        self.chk_series_subfolder = QCheckBox("Organize Series & Season Subfolders")
        self.chk_series_subfolder.setChecked(True)

        series_sub_row.addWidget(from_label)
        series_sub_row.addWidget(self.spin_range_start)
        series_sub_row.addWidget(to_label)
        series_sub_row.addWidget(self.spin_range_end)
        series_sub_row.addStretch()
        series_sub_row.addWidget(self.chk_series_subfolder)
        series_layout.addLayout(series_sub_row)
        left_layout.addWidget(self.series_group)

        # Card 3: 2x2 Configuration Bento Matrix
        config_grid_frame = QFrame()
        config_grid_frame.setObjectName("BentoGridFrame")
        config_grid = QGridLayout(config_grid_frame)
        config_grid.setContentsMargins(0, 0, 0, 0)
        config_grid.setSpacing(10)

        # [0, 0] Output Location
        loc_card = QFrame()
        loc_card.setObjectName("BentoSubCard")
        loc_layout = QVBoxLayout(loc_card)
        loc_layout.setContentsMargins(12, 10, 12, 10)
        loc_layout.setSpacing(6)

        loc_header = QLabel("OUTPUT LOCATION")
        loc_header.setObjectName("BentoSubHeader")
        loc_layout.addWidget(loc_header)

        self.location_input = QLineEdit(self.default_output_dir)
        self.location_input.setPlaceholderText("Downloads output directory...")
        self.location_input.editingFinished.connect(self.refresh_library)
        loc_layout.addWidget(self.location_input)

        loc_btn_row = QHBoxLayout()
        loc_btn_row.setSpacing(6)
        browse_btn = QPushButton("Browse...")
        browse_btn.setObjectName("GhostButton")
        browse_btn.clicked.connect(self.browse_folder)
        open_folder_btn = QPushButton("Open Folder")
        open_folder_btn.setObjectName("GhostButton")
        open_folder_btn.clicked.connect(self.open_current_folder)
        loc_btn_row.addWidget(browse_btn)
        loc_btn_row.addWidget(open_folder_btn)
        loc_layout.addLayout(loc_btn_row)
        config_grid.addWidget(loc_card, 0, 0)

        # [0, 1] Format & Quality
        format_card = QFrame()
        format_card.setObjectName("BentoSubCard")
        format_layout = QVBoxLayout(format_card)
        format_layout.setContentsMargins(12, 10, 12, 10)
        format_layout.setSpacing(6)

        format_header = QLabel("FORMAT & QUALITY")
        format_header.setObjectName("BentoSubHeader")
        format_layout.addWidget(format_header)

        format_radios = QHBoxLayout()
        format_radios.setSpacing(8)
        self.radio_mp4 = QRadioButton("MP4 Video")
        self.radio_mp4.setChecked(True)
        self.radio_mp4.toggled.connect(self.toggle_format_options)
        self.radio_mp3 = QRadioButton("MP3 Audio")
        format_radios.addWidget(self.radio_mp4)
        format_radios.addWidget(self.radio_mp3)
        format_radios.addStretch()
        format_layout.addLayout(format_radios)

        self.resolution_combo = QComboBox()
        self.resolution_combo.addItem("Best Available Quality", None)
        self.resolution_combo.addItem("4K (2160p Ultra HD)", 2160)
        self.resolution_combo.addItem("2K (1440p Quad HD)", 1440)
        self.resolution_combo.addItem("1080p (Full HD)", 1080)
        self.resolution_combo.addItem("720p (HD)", 720)
        self.resolution_combo.addItem("480p (SD)", 480)
        format_layout.addWidget(self.resolution_combo)

        self.chk_subtitles = QCheckBox("Embed English Subtitles (1 File)")
        self.chk_subtitles.setChecked(True)
        self.chk_subtitles.setToolTip(
            "Embeds English subtitle tracks directly inside the MP4 container."
        )
        format_layout.addWidget(self.chk_subtitles)
        config_grid.addWidget(format_card, 0, 1)

        # [1, 0] Cookie Auth & Stream Referer
        auth_card = QFrame()
        auth_card.setObjectName("BentoSubCard")
        auth_layout = QVBoxLayout(auth_card)
        auth_layout.setContentsMargins(12, 10, 12, 10)
        auth_layout.setSpacing(6)

        auth_header = QLabel("SESSION COOKIES & REFERER")
        auth_header.setObjectName("BentoSubHeader")
        auth_layout.addWidget(auth_header)

        cookie_select_row = QHBoxLayout()
        cookie_select_row.setSpacing(6)
        self.cookies_combo = QComboBox()
        self.cookies_combo.addItem("Cookies: None (No Browser)", None)
        try:
            from browser_launcher import detect_installed_browsers
            for b_info in detect_installed_browsers():
                self.cookies_combo.addItem(f"Browser: {b_info['name']}", b_info["id"])
        except Exception:
            pass
        self.cookies_combo.addItem("From Cookie File (cookies.txt)...", "file")
        self.cookies_combo.currentIndexChanged.connect(self.on_cookie_selection_changed)

        self.open_browser_btn = QPushButton("Open Browser")
        self.open_browser_btn.setObjectName("openBrowserBtn")
        self.open_browser_btn.setToolTip("Open browser to sign in or establish session cookies")
        self.open_browser_btn.clicked.connect(self.launch_selected_browser)
        self.open_browser_btn.setVisible(False)

        cookie_select_row.addWidget(self.cookies_combo, stretch=3)
        cookie_select_row.addWidget(self.open_browser_btn, stretch=2)
        auth_layout.addLayout(cookie_select_row)

        self.sniffer_mode_combo = QComboBox()
        self.sniffer_mode_combo.setToolTip("Choose how streaming sites are extracted when direct yt-dlp extractors do not apply")
        self.sniffer_mode_combo.addItem("Extractor: Auto (HTTP + Headless)", "auto")
        self.sniffer_mode_combo.addItem("Extractor: No Browser (HTTP Only)", "http_only")
        self.sniffer_mode_combo.addItem("Extractor: Visible Browser", "visible")
        auth_layout.addWidget(self.sniffer_mode_combo)

        self.cookie_file_row = QHBoxLayout()
        self.cookie_file_row.setSpacing(6)
        self.cookie_file_input = QLineEdit()
        self.cookie_file_input.setPlaceholderText("Path to Netscape cookies.txt...")
        self.cookie_file_btn = QPushButton("Browse...")
        self.cookie_file_btn.setObjectName("GhostButton")
        self.cookie_file_btn.clicked.connect(self.browse_cookie_file)
        self.cookie_file_row.addWidget(self.cookie_file_input)
        self.cookie_file_row.addWidget(self.cookie_file_btn)
        self.cookie_file_widget = QWidget()
        self.cookie_file_widget.setLayout(self.cookie_file_row)
        self.cookie_file_widget.setVisible(False)
        auth_layout.addWidget(self.cookie_file_widget)

        self.referer_input = QLineEdit()
        self.referer_input.setPlaceholderText("Optional Referer / Stream embed URL...")
        auth_layout.addWidget(self.referer_input)
        config_grid.addWidget(auth_card, 1, 0)

        # [1, 1] Concurrency & Performance
        perf_card = QFrame()
        perf_card.setObjectName("BentoSubCard")
        perf_layout = QVBoxLayout(perf_card)
        perf_layout.setContentsMargins(12, 10, 12, 10)
        perf_layout.setSpacing(6)

        perf_header = QLabel("CONCURRENCY & WORKERS")
        perf_header.setObjectName("BentoSubHeader")
        perf_layout.addWidget(perf_header)

        self.workers_label = QLabel(f"Parallel Workers: {DEFAULT_CONCURRENT_WORKERS}")
        self.workers_label.setObjectName("WorkersLabel")
        perf_layout.addWidget(self.workers_label)

        self.workers_slider = QSlider(Qt.Orientation.Horizontal)
        self.workers_slider.setRange(1, 5)
        self.workers_slider.setValue(DEFAULT_CONCURRENT_WORKERS)
        self.workers_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.workers_slider.setTickInterval(1)
        self.workers_slider.valueChanged.connect(
            lambda v: self.workers_label.setText(f"Parallel Workers: {v}")
        )
        perf_layout.addWidget(self.workers_slider)

        perf_note = QLabel("Parallelizes playlists, multi-URL batches, and series episodes.")
        perf_note.setStyleSheet(f"color: {PALETTE['faint']}; font-size: 11px;")
        perf_note.setWordWrap(True)
        perf_layout.addWidget(perf_note)
        config_grid.addWidget(perf_card, 1, 1)

        left_layout.addWidget(config_grid_frame)

        # Live Download & Telemetry Card
        self.progress_card = DownloadProgressCard()
        left_layout.addWidget(self.progress_card)

        # Primary Actions Row
        action_row = QHBoxLayout()
        action_row.setSpacing(8)

        self.start_btn = QPushButton("Start Download")
        self.start_btn.setObjectName("startBtn")
        self.start_btn.setMinimumHeight(42)
        self.start_btn.clicked.connect(self.start_download)

        self.inspect_btn = QPushButton("Inspect Formats")
        self.inspect_btn.setObjectName("GhostButton")
        self.inspect_btn.setMinimumHeight(42)
        self.inspect_btn.clicked.connect(self.inspect_formats)

        self.cleanup_btn = QPushButton("Clean Temp")
        self.cleanup_btn.setObjectName("GhostButton")
        self.cleanup_btn.setMinimumHeight(42)
        self.cleanup_btn.clicked.connect(self.cleanup_temp_files)

        self.cancel_btn = QPushButton("Stop")
        self.cancel_btn.setObjectName("cancelBtn")
        self.cancel_btn.setMinimumHeight(42)
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_download)

        action_row.addWidget(self.start_btn, stretch=5)
        action_row.addWidget(self.inspect_btn, stretch=2)
        action_row.addWidget(self.cleanup_btn, stretch=2)
        action_row.addWidget(self.cancel_btn, stretch=1)
        left_layout.addLayout(action_row)
        left_layout.addStretch()

        left_scroll.setWidget(left_column)
        workspace_layout.addWidget(left_scroll, stretch=64)

        # Right Column: Media Preview Card
        self.media_preview = MediaPreviewCard()
        self.media_preview.setMinimumWidth(330)
        self.media_preview.setMaximumWidth(450)
        self.media_preview.preview_list.itemDoubleClicked.connect(self.on_preview_item_double_clicked)
        workspace_layout.addWidget(self.media_preview, stretch=36)

        self.main_splitter.addWidget(workspace_widget)

        # -------------------------------------------------------------------
        # 3. Bottom Tabbed Drawer (Execution Console & Downloads Library)
        # -------------------------------------------------------------------
        bottom_drawer = QFrame()
        bottom_drawer.setObjectName("TerminalDrawer")
        drawer_layout = QVBoxLayout(bottom_drawer)
        drawer_layout.setContentsMargins(10, 8, 10, 10)
        drawer_layout.setSpacing(6)

        self.bottom_tabs = QTabWidget()
        self.bottom_tabs.setObjectName("BottomTabs")

        # Tab 1: Execution Console
        console_tab = QWidget()
        console_tab_layout = QVBoxLayout(console_tab)
        console_tab_layout.setContentsMargins(0, 6, 0, 0)
        console_tab_layout.setSpacing(6)

        term_header = QHBoxLayout()
        term_title = QLabel("EXECUTION STREAM")
        term_title.setObjectName("termTitle")

        clear_term_btn = QPushButton("Clear")
        clear_term_btn.setObjectName("GhostButtonSmall")
        clear_term_btn.clicked.connect(lambda: self.terminal_console.clear())

        copy_term_btn = QPushButton("Copy Logs")
        copy_term_btn.setObjectName("GhostButtonSmall")
        copy_term_btn.clicked.connect(self.copy_terminal_logs)

        term_header.addWidget(term_title)
        term_header.addStretch()
        term_header.addWidget(clear_term_btn)
        term_header.addWidget(copy_term_btn)
        console_tab_layout.addLayout(term_header)

        self.terminal_console = QTextEdit()
        self.terminal_console.setReadOnly(True)
        self.terminal_console.setObjectName("terminalConsole")
        self.terminal_console.setFont(QFont("Cascadia Mono", 9))
        self.terminal_console.document().setMaximumBlockCount(3000)
        console_tab_layout.addWidget(self.terminal_console)

        # Tab 2: Downloads Library
        library_tab = QWidget()
        library_tab_layout = QVBoxLayout(library_tab)
        library_tab_layout.setContentsMargins(0, 6, 0, 0)
        library_tab_layout.setSpacing(6)

        lib_toolbar = QHBoxLayout()
        lib_toolbar.setSpacing(8)
        self.lib_search_input = QLineEdit()
        self.lib_search_input.setPlaceholderText("Filter downloaded files...")
        self.lib_search_input.textChanged.connect(self._render_library_rows)

        self.lib_refresh_btn = QPushButton("Refresh")
        self.lib_refresh_btn.setObjectName("GhostButtonSmall")
        self.lib_refresh_btn.clicked.connect(self.refresh_library)

        self.lib_play_btn = QPushButton("Play Selected")
        self.lib_play_btn.setObjectName("GhostButtonSmall")
        self.lib_play_btn.clicked.connect(self.play_selected_library_item)

        self.lib_count_label = QLabel("0 files")
        self.lib_count_label.setObjectName("ListCountBadge")

        lib_toolbar.addWidget(self.lib_search_input, stretch=1)
        lib_toolbar.addWidget(self.lib_count_label)
        lib_toolbar.addWidget(self.lib_play_btn)
        lib_toolbar.addWidget(self.lib_refresh_btn)
        library_tab_layout.addLayout(lib_toolbar)

        self.library_table = QTableWidget(0, 4)
        self.library_table.setObjectName("LibraryTable")
        self.library_table.setHorizontalHeaderLabels(["File", "Type", "Size", "Saved"])
        self.library_table.verticalHeader().setVisible(False)
        self.library_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.library_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.library_table.itemDoubleClicked.connect(lambda _item: self.play_selected_library_item())
        lib_hdr = self.library_table.horizontalHeader()
        lib_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        lib_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        lib_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        lib_hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        library_tab_layout.addWidget(self.library_table)

        self.bottom_tabs.addTab(console_tab, "Execution Console")
        self.bottom_tabs.addTab(library_tab, "Downloads Library")
        drawer_layout.addWidget(self.bottom_tabs)

        self.main_splitter.addWidget(bottom_drawer)
        self.main_splitter.setSizes([560, 210])
        main_layout.addWidget(self.main_splitter)

        # -------------------------------------------------------------------
        # 4. Footer Status Bar
        # -------------------------------------------------------------------
        footer_layout = QHBoxLayout()
        footer_layout.setContentsMargins(4, 2, 4, 0)
        footer_layout.setSpacing(12)

        self.status_label = QLabel("Ready.")
        self.status_label.setObjectName("statusLabel")

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setObjectName("mainProgressBar")

        footer_layout.addWidget(self.status_label, stretch=2)
        footer_layout.addWidget(self.progress_bar, stretch=3)
        main_layout.addLayout(footer_layout)

    # -----------------------------------------------------------------------
    # Environment & Library Handlers
    # -----------------------------------------------------------------------
    def _on_env_checked(self, status: dict):
        def _style_chip(lbl: QLabel, name: str, ok: bool):
            lbl.setText(f"{name}: {'OK' if ok else 'Missing'}")
            color = PALETTE["ok"] if ok else PALETTE["warn"]
            bg = PALETTE["ok_soft"] if ok else PALETTE["warn_soft"]
            lbl.setStyleSheet(
                f"color: {color}; background: {bg}; border: 1px solid {PALETTE['border']}; "
                f"border-radius: 4px; padding: 3px 8px; font-size: 10px; font-weight: 600;"
            )

        _style_chip(self.env_ffmpeg_pill, "FFmpeg", bool(status.get("ffmpeg")))
        _style_chip(self.env_deno_pill, "Deno", bool(status.get("deno")))
        _style_chip(self.env_sniffer_pill, "Sniffer", bool(status.get("sniffer")))

    def refresh_library(self):
        out_dir = self.location_input.text().strip() or self.default_output_dir
        items = []
        if os.path.isdir(out_dir):
            for root, _dirs, files in os.walk(out_dir):
                for name in files:
                    if not name.lower().endswith(MEDIA_EXTENSIONS) or INTERMEDIATE_STREAM.search(name):
                        continue
                    full_path = os.path.join(root, name)
                    try:
                        st = os.stat(full_path)
                    except OSError:
                        continue
                    rel = os.path.relpath(full_path, out_dir)
                    ext = os.path.splitext(name)[1].lstrip(".").upper()
                    items.append({
                        "name": rel,
                        "path": full_path,
                        "ext": ext or "MEDIA",
                        "size": format_file_size(st.st_size),
                        "mtime": st.st_mtime,
                        "date": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    })
        items.sort(key=lambda x: x["mtime"], reverse=True)
        self._library_items = items
        self._render_library_rows()

    def _render_library_rows(self):
        query = self.lib_search_input.text().strip().lower()
        filtered = [i for i in self._library_items if not query or query in i["name"].lower()]
        self.lib_count_label.setText(f"{len(filtered)} file{'s' if len(filtered) != 1 else ''}")
        self.library_table.setRowCount(len(filtered))
        for row, entry in enumerate(filtered):
            name_item = QTableWidgetItem(entry["name"])
            name_item.setData(Qt.ItemDataRole.UserRole, entry["path"])
            ext_item = QTableWidgetItem(entry["ext"])
            size_item = QTableWidgetItem(entry["size"])
            date_item = QTableWidgetItem(entry["date"])
            for col, item in enumerate((name_item, ext_item, size_item, date_item)):
                if col in (2, 3):
                    item.setFont(QFont("Cascadia Mono", 9))
                self.library_table.setItem(row, col, item)

    def play_selected_library_item(self):
        row = self.library_table.currentRow()
        if row < 0:
            return
        item = self.library_table.item(row, 0)
        if not item:
            return
        file_path = item.data(Qt.ItemDataRole.UserRole)
        if not file_path or not os.path.isfile(file_path):
            return
        if sys.platform == 'win32':
            os.startfile(file_path)
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', file_path])
        else:
            subprocess.Popen(['xdg-open', file_path])

    # -----------------------------------------------------------------------
    # Control Handlers
    # -----------------------------------------------------------------------
    def toggle_format_options(self):
        is_mp4 = self.radio_mp4.isChecked()
        self.resolution_combo.setEnabled(is_mp4)
        self.chk_subtitles.setEnabled(is_mp4)

    def toggle_range_spinners(self):
        is_custom = self.radio_custom_range.isChecked()
        self.spin_range_start.setEnabled(is_custom)
        self.spin_range_end.setEnabled(is_custom)

    def get_first_target_url(self) -> Optional[str]:
        """Extract first valid target URL from text edit or cURL command."""
        text = self.url_text_edit.toPlainText().strip()
        if not text:
            return None
        if text.lower().startswith(('curl ', 'curl.exe ')):
            curl_url, _ = parse_curl_command(text)
            return curl_url
        urls = parse_multiple_urls(text, quiet=True)
        return urls[0] if urls else None

    def on_cookie_selection_changed(self):
        data = self.cookies_combo.currentData()
        is_file = data == "file"
        self.cookie_file_widget.setVisible(is_file)

        if data and data != "file":
            self.open_browser_btn.setText(f"Open {data.title()}")
            self.open_browser_btn.setVisible(True)
        else:
            self.open_browser_btn.setVisible(False)

    def launch_selected_browser(self):
        """Open selected browser to target URL to establish active cookies."""
        data = self.cookies_combo.currentData()
        if not data or data == "file":
            return
        target_url = self.get_first_target_url()
        try:
            from browser_launcher import launch_browser
            success = launch_browser(data, target_url)
            if success:
                dest = f" at {target_url}" if target_url else ""
                self.status_label.setText(f"Launched {data.title()}{dest}")
                print(f"Launched {data.title()}{dest} for cookie & login setup.")
            else:
                self.status_label.setText(f"Could not locate {data.title()} binary.")
                print(f"Could not locate {data.title()} on this machine. Please launch it manually.")
        except Exception as exc:
            print(f"Error launching browser '{data}': {exc}")

    def browse_cookie_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select Netscape cookies.txt File", "", "Cookie Files (*.txt);;All Files (*)"
        )
        if file_path:
            self.cookie_file_input.setText(os.path.normpath(file_path))

    def _retire_thread(self, thread_obj: Optional[QThread]) -> None:
        """Keep a reference to an interrupted QThread until it finishes so PyQt6 never crashes."""
        if thread_obj and thread_obj.isRunning():
            thread_obj.requestInterruption()
            self._retired_threads.append(thread_obj)
            thread_obj.finished.connect(
                lambda t=thread_obj: self._retired_threads.remove(t) if t in self._retired_threads else None
            )

    def _flush_debounced_url_tasks(self):
        if self._pending_probe_url and self.current_pattern:
            self._pending_probe_url = None
            self.trigger_series_probe()
        elif self._pending_meta_url:
            u = self._pending_meta_url
            self._pending_meta_url = None
            self._start_metadata_fetch(u)

    def on_url_text_changed(self):
        self._meta_req_id += 1
        self._pending_probe_url = None
        self._pending_meta_url = None
        self._debounce_timer.stop()

        text = self.url_text_edit.toPlainText().strip()
        if not text:
            self.url_counter_label.setText("0 URLs detected")
            self.url_counter_label.setStyleSheet(f"color: {PALETTE['muted']};")
            self.series_group.setVisible(False)
            self.probe_btn.setVisible(False)
            self.current_pattern = None
            self.media_preview.set_placeholder()
            return

        if text.lower().startswith(('curl ', 'curl.exe ')):
            curl_url, headers = parse_curl_command(text)
            if curl_url:
                self.url_counter_label.setText("DevTools cURL command detected")
                self.url_counter_label.setStyleSheet(f"color: {PALETTE['cool']}; font-weight: 700;")
                ref_val = _get_header_ci(headers, 'Referer')
                if ref_val and not self.referer_input.text():
                    self.referer_input.setText(ref_val)
                self.series_group.setVisible(False)
                self.probe_btn.setVisible(False)

                domain = urlparse(curl_url).netloc.replace("www.", "")
                self.media_preview.update_preview(
                    title="DevTools Stream Capture",
                    thumbnail_url=None,
                    domain=domain or "CURL",
                    info="CURL STREAM",
                    quality="CUSTOM HEADERS",
                    stream_url=curl_url,
                    items=[f"Target: {curl_url[:52]}...", f"Referer: {ref_val or 'None'}"]
                )
                return

        urls = parse_multiple_urls(text, quiet=True)
        count = len(urls)
        is_all_yt = count > 0 and all(('youtube.com' in u or 'youtu.be' in u) for u in urls)
        if is_all_yt:
            self.url_counter_label.setText(f"{count} YouTube URL{'s' if count != 1 else ''} detected")
        else:
            self.url_counter_label.setText(f"{count} Video URL{'s' if count != 1 else ''} detected")

        if count > 0:
            self.url_counter_label.setStyleSheet(f"color: {PALETTE['ok']}; font-weight: 700;")
        else:
            self.url_counter_label.setStyleSheet(f"color: {PALETTE['muted']};")

        if count == 1:
            single_url = urls[0]
            domain = urlparse(single_url).netloc.replace("www.", "")

            if detect_episode_pattern:
                pattern = detect_episode_pattern(single_url)
                if pattern:
                    self.current_pattern = pattern
                    self.probe_btn.setVisible(True)
                    self.series_group.setVisible(True)
                    self.series_info_label.setText(
                        f"Detected Series: {pattern.series_title} (Current Episode: {pattern.current_episode})"
                    )
                    self.radio_single_ep.setText(f"Single Episode (Ep {pattern.current_episode})")
                    self.spin_range_start.setValue(1)
                    self.spin_range_end.setValue(pattern.current_episode)

                    self.media_preview.update_preview(
                        title=pattern.series_title,
                        thumbnail_url=None,
                        domain=domain or "STREAM",
                        info=f"EPISODE {pattern.current_episode}",
                        quality="SERIES PROBE",
                        stream_url=single_url if (".m3u8" in single_url or ".mpd" in single_url) else None,
                        items=[f"Episode {pattern.current_episode}"]
                    )
                    self._pending_probe_url = single_url
                    self._debounce_timer.start()
                    return

            if ".m3u8" in single_url or ".mpd" in single_url:
                self.series_group.setVisible(False)
                self.probe_btn.setVisible(False)
                self.current_pattern = None
                self.media_preview.update_preview(
                    title="Direct Video Stream Manifest",
                    thumbnail_url=None,
                    domain=domain or "STREAM",
                    info="DIRECT STREAM",
                    quality="M3U8 / MPD",
                    stream_url=single_url,
                    items=["Master Playlist Manifest", "Adaptive Video Bitrates", "Audio Tracks"]
                )
                return

            yt_match = re.search(r'(?:v=|\/|youtu\.be\/)([0-9A-Za-z_-]{11})', single_url)
            if yt_match:
                vid_id = yt_match.group(1)
                thumb = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"
                self.series_group.setVisible(False)
                self.probe_btn.setVisible(False)
                self.current_pattern = None
                self.media_preview.update_preview(
                    title="YouTube Video",
                    thumbnail_url=thumb,
                    domain="YOUTUBE",
                    info="SINGLE VIDEO",
                    quality="BEST QUALITY",
                    stream_url=None,
                    items=["Dynamic Video Stream", "Original Audio Stream"]
                )
                self._pending_meta_url = single_url
                self._debounce_timer.start()
                return

            self.series_group.setVisible(False)
            self.probe_btn.setVisible(False)
            self.current_pattern = None
            self.media_preview.update_preview(
                title=f"Media from {domain}" if domain else "Single Media Item",
                thumbnail_url=None,
                domain=domain or "WEB",
                info="SINGLE ITEM",
                quality="AUTO SELECT",
                stream_url=None,
                items=[single_url]
            )
            self._pending_meta_url = single_url
            self._debounce_timer.start()
            return

        if count > 1:
            self.series_group.setVisible(False)
            self.probe_btn.setVisible(False)
            self.current_pattern = None
            self.media_preview.update_preview(
                title=f"Batch Queue ({count} URLs)",
                thumbnail_url=None,
                domain="MULTI-SOURCE",
                info=f"{count} VIDEOS QUEUED",
                quality="BATCH MODE",
                stream_url=None,
                items=[f"{i + 1}. {u[:52]}..." for i, u in enumerate(urls[:25])]
            )
            return

        self.series_group.setVisible(False)
        self.probe_btn.setVisible(False)
        self.current_pattern = None
        self.media_preview.set_placeholder()

    def _start_metadata_fetch(self, url: str):
        req_id = self._meta_req_id
        self._retire_thread(self.metadata_thread)
        cookie_sel = self.cookies_combo.currentData() if hasattr(self, "cookies_combo") else None
        c_file = (self.cookie_file_input.text().strip() or None) if cookie_sel == "file" else None
        c_browser = cookie_sel if (cookie_sel and cookie_sel != "file") else None
        ref_val = self.referer_input.text().strip() or None
        self.metadata_thread = UrlMetadataThread(
            url,
            request_id=req_id,
            cookie_file=c_file,
            cookies_from_browser=c_browser,
            referer=ref_val,
            check_series=True,
        )
        self.metadata_thread.metadata_ready.connect(self._on_metadata_ready)
        self.metadata_thread.series_detected.connect(self._on_series_detected_from_page)
        self.metadata_thread.start()

    def _on_series_detected_from_page(self, request_id: int, pattern):
        """Reveal series controls when a series landing page is identified in background."""
        if request_id != self._meta_req_id or not pattern:
            return
        self.current_pattern = pattern
        self.probe_btn.setVisible(True)
        self.series_group.setVisible(True)
        self.series_info_label.setText(
            f"Detected Series: {pattern.series_title} (Current Episode: {pattern.current_episode})"
        )
        self.radio_single_ep.setText(f"Single Episode (Ep {pattern.current_episode})")
        self.spin_range_start.setValue(1)
        self.spin_range_end.setValue(pattern.current_episode)
        self.trigger_series_probe()

    def _on_metadata_ready(self, request_id: int, info: dict):
        """Update preview card when background metadata retrieval completes."""
        if request_id != self._meta_req_id or not info:
            return
        title = info.get("title") or "Video"
        thumbnail = info.get("thumbnail")
        duration = info.get("duration")
        ctype = (info.get("_resolved_content_type") or "VIDEO").upper()
        dur_str = f"{int(duration // 60)}:{int(duration % 60):02d}" if duration else ctype
        uploader = (info.get("uploader") or info.get("extractor_key") or "WEB").upper()
        formats = info.get("formats") or []
        streams_list = []
        for f in formats[-6:]:
            note = f.get("format_note") or f.get("resolution") or f.get("ext")
            if note:
                streams_list.append(f"{note} ({f.get('ext', '')})")

        self.media_preview.update_preview(
            title=title,
            thumbnail_url=thumbnail,
            domain=uploader,
            info=dur_str,
            quality="UP TO 4K" if "YOUTUBE" in uploader else "AUTO",
            stream_url=None,
            items=streams_list or ["Best Video Stream", "Original Audio Stream"]
        )

    def trigger_series_probe(self):
        if not self.current_pattern or not probe_series_range:
            return
        self.probe_btn.setEnabled(False)
        self.probe_btn.setText("Probing...")
        self._retire_thread(self.probe_thread)
        self.probe_thread = SeriesProbeThread(self.current_pattern)
        self.probe_thread.probe_finished.connect(self.on_probe_finished)
        self.probe_thread.probe_status.connect(lambda s: self.status_label.setText(s))
        self.probe_thread.start()

    def on_probe_finished(self, pattern, multi):
        self.probe_btn.setEnabled(True)
        self.probe_btn.setText("Re-Probe Episodes")
        self.multi_season_series = multi

        curr_s = multi.get_current_season() if multi else None
        if curr_s:
            min_ep, max_ep = curr_s.min_episode, curr_s.max_episode
        else:
            min_ep, max_ep = 1, pattern.current_episode
        self.probed_range = (min_ep, max_ep)

        num_seasons = len(multi.seasons) if multi else 1
        domain = urlparse(pattern.parsed_url.geturl()).netloc.replace("www.", "")

        if multi and num_seasons > 1:
            season_desc = ", ".join(f"{s.season_title} ({s.min_episode}-{s.max_episode})" for s in multi.seasons)
            info_text = f"Series: {multi.main_title} | {num_seasons} Seasons [{season_desc}] ({multi.total_episodes} Episodes)"
            self.series_info_label.setText(info_text)

            curr_title = curr_s.season_title if curr_s else "Current Season"
            self.radio_single_ep.setText(f"Single Ep ({pattern.current_episode})")
            self.radio_single_ep.setToolTip(f"Single Episode only ({curr_title} - Ep {pattern.current_episode})")
            self.radio_all_eps.setText(f"{curr_title} ({min_ep}-{max_ep})")
            self.radio_all_eps.setToolTip(f"Current Season ({curr_title}: Ep {min_ep} to {max_ep})")
            self.radio_all_eps.setEnabled(True)

            self.radio_all_seasons.setText(f"All Seasons ({multi.total_episodes} eps)")
            self.radio_all_seasons.setToolTip(f"All {num_seasons} Seasons ({multi.total_episodes} total episodes)")
            self.radio_all_seasons.setVisible(True)
            self.radio_all_seasons.setEnabled(True)

            self.radio_custom_range.setText("Custom Range")
            self.radio_custom_range.setToolTip(f"Custom Episode Range ({curr_title})")
            self.spin_range_start.setValue(min_ep)
            self.spin_range_end.setValue(max_ep)

            ep_items = []
            for s in multi.seasons:
                for ep in range(s.min_episode, s.max_episode + 1):
                    ep_t = s.get_episode_title(ep)
                    if ep_t and ep_t.lower() != f"episode {ep}":
                        ep_items.append(f"{s.season_title} · Ep {ep}: {ep_t}")
                    else:
                        ep_items.append(f"{s.season_title} · Episode {ep}")

            poster = getattr(multi, 'poster_url', None)
            self.media_preview.update_preview(
                title=multi.main_title,
                thumbnail_url=poster,
                domain=domain or "STREAM",
                info=f"{num_seasons} SEASONS · {multi.total_episodes} EPS",
                quality="PROBED",
                stream_url=None,
                items=ep_items
            )

            print(f"[Series Detector] Identified {num_seasons} seasons ({multi.total_episodes} episodes) for '{multi.main_title}':")
            for s in multi.seasons:
                print(f"   {s.season_title}: Episodes {s.min_episode} to {s.max_episode} ({s.episode_count} episodes)")
        else:
            self.radio_all_seasons.setVisible(False)
            has_range = (max_ep > min_ep) or (min_ep < pattern.current_episode)
            if has_range:
                total_eps = max_ep - min_ep + 1
                info_text = f"Series: {pattern.series_title} | {total_eps} Episodes (Ep {min_ep} to {max_ep})"
                self.series_info_label.setText(info_text)
                self.radio_single_ep.setText(f"Single Ep ({pattern.current_episode})")
                self.radio_all_eps.setText(f"All Episodes ({min_ep}-{max_ep})")
                self.radio_all_eps.setEnabled(True)
                self.spin_range_start.setValue(min_ep)
                self.spin_range_end.setValue(max_ep)

                ep_items = []
                for ep in range(min_ep, max_ep + 1):
                    ep_t = curr_s.get_episode_title(ep) if curr_s else f"Episode {ep}"
                    if ep_t and ep_t.lower() != f"episode {ep}":
                        ep_items.append(f"Ep {ep}: {ep_t}")
                    else:
                        ep_items.append(f"Episode {ep}")

                poster = getattr(multi, 'poster_url', None) if multi else None
                self.media_preview.update_preview(
                    title=pattern.series_title,
                    thumbnail_url=poster,
                    domain=domain or "STREAM",
                    info=f"{total_eps} EPISODES",
                    quality="PROBED",
                    stream_url=None,
                    items=ep_items
                )
                print(f"[Series Detector] Identified episodes {min_ep} to {max_ep} for '{pattern.series_title}'")
            else:
                self.series_info_label.setText(f"Series: {pattern.series_title} (Episode {pattern.current_episode})")
                self.radio_all_eps.setEnabled(False)
                ep_t = curr_s.get_episode_title(pattern.current_episode) if curr_s else f"Episode {pattern.current_episode}"
                poster = getattr(multi, 'poster_url', None) if multi else None
                self.media_preview.update_preview(
                    title=pattern.series_title,
                    thumbnail_url=poster,
                    domain=domain or "STREAM",
                    info=f"EPISODE {pattern.current_episode}",
                    quality="PROBED",
                    stream_url=None,
                    items=[f"Ep {pattern.current_episode}: {ep_t}" if (ep_t and ep_t.lower() != f"episode {pattern.current_episode}") else f"Episode {pattern.current_episode}"]
                )

        self.status_label.setText(f"Episode probe complete for {pattern.series_title}.")

    def _on_series_radio_changed(self):
        """Update preview list and badges when user switches series download mode."""
        if not self.current_pattern:
            return
        pattern = self.current_pattern
        multi = self.multi_season_series
        curr_s = multi.get_current_season() if multi else None
        num_seasons = len(multi.seasons) if multi else 1
        domain = urlparse(pattern.parsed_url.geturl()).netloc.replace("www.", "")

        if self.radio_all_seasons.isChecked() and multi:
            ep_items = []
            for s in multi.seasons:
                for ep in range(s.min_episode, s.max_episode + 1):
                    ep_t = s.get_episode_title(ep)
                    if ep_t and ep_t.lower() != f"episode {ep}":
                        ep_items.append(f"{s.season_title} · Ep {ep}: {ep_t}")
                    else:
                        ep_items.append(f"{s.season_title} · Episode {ep}")
            self.media_preview.update_preview(
                title=multi.main_title,
                thumbnail_url=getattr(multi, 'poster_url', None),
                domain=domain or "STREAM",
                info=f"{num_seasons} SEASONS · {multi.total_episodes} EPS",
                quality="PROBED",
                stream_url=None,
                items=ep_items
            )
        elif self.radio_all_eps.isChecked():
            min_ep, max_ep = self.probed_range if self.probed_range else (1, pattern.current_episode)
            ep_items = []
            for ep in range(min_ep, max_ep + 1):
                ep_t = curr_s.get_episode_title(ep) if curr_s else f"Episode {ep}"
                if ep_t and ep_t.lower() != f"episode {ep}":
                    ep_items.append(f"Ep {ep}: {ep_t}")
                else:
                    ep_items.append(f"Episode {ep}")
            curr_title = curr_s.season_title if curr_s else f"Season {pattern.season_number or 1}"
            self.media_preview.update_preview(
                title=f"{pattern.main_series_title or pattern.series_title} ({curr_title})",
                thumbnail_url=getattr(multi, 'poster_url', None),
                domain=domain or "STREAM",
                info=f"{curr_title.upper()} · {len(ep_items)} EPS",
                quality="PROBED",
                stream_url=None,
                items=ep_items
            )
        elif self.radio_custom_range.isChecked():
            start_ep = self.spin_range_start.value()
            end_ep = self.spin_range_end.value()
            if start_ep > end_ep:
                start_ep, end_ep = end_ep, start_ep
            ep_items = []
            for ep in range(start_ep, end_ep + 1):
                ep_t = curr_s.get_episode_title(ep) if curr_s else f"Episode {ep}"
                if ep_t and ep_t.lower() != f"episode {ep}":
                    ep_items.append(f"Ep {ep}: {ep_t}")
                else:
                    ep_items.append(f"Episode {ep}")
            self.media_preview.update_preview(
                title=pattern.series_title,
                thumbnail_url=getattr(multi, 'poster_url', None),
                domain=domain or "STREAM",
                info=f"EPS {start_ep}-{end_ep} ({len(ep_items)} EPS)",
                quality="PROBED",
                stream_url=None,
                items=ep_items
            )
        elif self.radio_single_ep.isChecked():
            ep_t = curr_s.get_episode_title(pattern.current_episode) if curr_s else f"Episode {pattern.current_episode}"
            single_item = f"Ep {pattern.current_episode}: {ep_t}" if (ep_t and ep_t.lower() != f"episode {pattern.current_episode}") else f"Episode {pattern.current_episode}"
            self.media_preview.update_preview(
                title=pattern.series_title,
                thumbnail_url=getattr(multi, 'poster_url', None),
                domain=domain or "STREAM",
                info=f"EPISODE {pattern.current_episode}",
                quality="PROBED",
                stream_url=None,
                items=[single_item]
            )

    def _on_series_range_spin_changed(self):
        if self.radio_custom_range.isChecked():
            self._on_series_radio_changed()

    def on_preview_item_double_clicked(self, item):
        """Allow user to double-click any episode in the detected list to inspect/select it."""
        if not item or not self.current_pattern:
            return
        text = item.text()
        m_s = re.search(r'Season\s*(\d+)', text, re.I)
        m_ep = re.search(r'Ep\s*(\d+)|Episode\s*(\d+)', text, re.I)
        s_num = int(m_s.group(1)) if m_s else (self.current_pattern.season_number or 1)
        ep_num = int(m_ep.group(1) or m_ep.group(2)) if m_ep else None
        if ep_num is not None:
            new_url = self.current_pattern.format_season_url(s_num, ep_num)
            self.url_text_edit.setPlainText(new_url)

    def paste_from_clipboard(self):
        clipboard = QApplication.clipboard()
        text = clipboard.text()
        if text:
            # setText emits textChanged -> on_url_text_changed automatically
            self.url_text_edit.setText(text)

    def browse_folder(self):
        current = self.location_input.text().strip() or os.getcwd()
        folder = QFileDialog.getExistingDirectory(self, "Select Download Directory", current)
        if folder:
            self.location_input.setText(os.path.normpath(folder))
            self.refresh_library()

    def open_current_folder(self):
        folder = self.location_input.text().strip() or self.default_output_dir
        if not os.path.exists(folder):
            os.makedirs(folder, exist_ok=True)
        if sys.platform == 'win32':
            os.startfile(folder)
        elif sys.platform == 'darwin':
            subprocess.run(['open', folder])
        else:
            subprocess.run(['xdg-open', folder])

    def append_terminal_text(self, text: str):
        cursor = self.terminal_console.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        format_char = QTextCharFormat()

        if "Stream URL:" in text:
            m = re.search(r'Stream URL:\s*(https?://\S+)', text)
            if m:
                stream_u = m.group(1).rstrip('.')
                self.media_preview.current_stream_url = stream_u
                self.media_preview.preview_btn.setEnabled(True)

        lower = text.lower()
        if "✅" in text or "completed!" in lower:
            format_char.setForeground(QColor(PALETTE["ok"]))
        elif "[download]" in text or ("%" in text and any(w in lower for w in ("eta", "kib/s", "mib/s", "gib/s", "frag"))):
            format_char.setForeground(QColor(PALETTE["cool"]))
        elif "⚠️" in text or "warning" in lower or "retrying" in lower:
            format_char.setForeground(QColor(PALETTE["warn"]))
        elif "❌" in text or "error" in lower or "failed" in lower:
            format_char.setForeground(QColor(PALETTE["bad"]))
        elif "🎵" in text or "[ExtractAudio]" in text:
            format_char.setForeground(QColor(PALETTE["amber"]))
        else:
            format_char.setForeground(QColor(PALETTE["ink_2"]))

        cursor.insertText(text, format_char)
        self.terminal_console.setTextCursor(cursor)
        self.terminal_console.ensureCursorVisible()

    def copy_terminal_logs(self):
        clipboard = QApplication.clipboard()
        clipboard.setText(self.terminal_console.toPlainText())
        self.status_label.setText("Logs copied to clipboard.")

    def start_download(self):
        text = self.url_text_edit.toPlainText().strip()
        custom_headers = {}

        if text.lower().startswith(('curl ', 'curl.exe ')):
            curl_url, curl_headers = parse_curl_command(text)
            if not curl_url:
                QMessageBox.warning(self, "Invalid cURL Command", "Could not extract a valid target URL from the cURL command.")
                return
            target_urls = [curl_url]
            custom_headers = curl_headers
            print(f"DevTools cURL target: {curl_url}")
            if custom_headers:
                print(f"Attached {len(custom_headers)} custom header(s)")
        else:
            target_urls = parse_multiple_urls(text)

        if not target_urls:
            QMessageBox.warning(self, "No Valid URLs", "Please enter at least one valid video URL or cURL command.")
            return

        target_items = []
        target_series_folder = None
        use_subfolders = self.chk_series_subfolder.isChecked()
        if self.series_group.isVisible() and self.current_pattern and len(target_urls) == 1:
            pattern = self.current_pattern
            multi = self.multi_season_series

            if self.radio_all_seasons.isChecked() and multi:
                target_series_folder = multi.main_title
                raw_eps = multi.get_all_episodes()
                target_items = raw_eps if use_subfolders else [u for u, _sub in raw_eps]
                print(f"\nMulti-Season Mode: Queued {len(target_items)} episodes across {len(multi.seasons)} seasons for '{multi.main_title}'")
            elif self.radio_all_eps.isChecked() and self.probed_range:
                min_ep, max_ep = self.probed_range
                curr_s = multi.get_current_season() if multi else None
                curr_s_folder = curr_s.season_title if curr_s else (f"Season {pattern.season_number}" if pattern.season_number else "")
                target_items = (
                    [(pattern.format_url(ep), curr_s_folder) for ep in range(min_ep, max_ep + 1)]
                    if use_subfolders else
                    [pattern.format_url(ep) for ep in range(min_ep, max_ep + 1)]
                )
                target_series_folder = pattern.main_series_title or pattern.series_title
                print(f"\nSeason Mode: Queued {len(target_items)} episodes (Ep {min_ep} to {max_ep}) from '{pattern.series_title}'")
            elif self.radio_custom_range.isChecked():
                start_ep = self.spin_range_start.value()
                end_ep = self.spin_range_end.value()
                if start_ep > end_ep:
                    start_ep, end_ep = end_ep, start_ep
                curr_s = multi.get_current_season() if multi else None
                curr_s_folder = curr_s.season_title if curr_s else (f"Season {pattern.season_number}" if pattern.season_number else "")
                target_items = (
                    [(pattern.format_url(ep), curr_s_folder) for ep in range(start_ep, end_ep + 1)]
                    if use_subfolders else
                    [pattern.format_url(ep) for ep in range(start_ep, end_ep + 1)]
                )
                target_series_folder = pattern.main_series_title or pattern.series_title
                print(f"\nCustom Range Mode: Queued {len(target_items)} episodes (Ep {start_ep} to {end_ep}) from '{pattern.series_title}'")
            elif use_subfolders:
                curr_s = multi.get_current_season() if multi else None
                curr_s_folder = curr_s.season_title if curr_s else (f"Season {pattern.season_number}" if pattern.season_number else "")
                target_items = [(target_urls[0], curr_s_folder)]
                target_series_folder = pattern.main_series_title or pattern.series_title
            else:
                target_items = target_urls
        else:
            target_items = target_urls

        base_out_dir = self.location_input.text().strip() or self.default_output_dir
        base_out_dir = sanitize_path(base_out_dir)
        if target_series_folder and use_subfolders:
            clean_series_name = sanitize_folder_name(target_series_folder)
            final_out_dir = sanitize_path(os.path.join(base_out_dir, clean_series_name))
            print(f"Series output folder: {final_out_dir}")
        else:
            final_out_dir = base_out_dir

        os.makedirs(final_out_dir, exist_ok=True)

        audio_only = self.radio_mp3.isChecked()
        max_res = self.resolution_combo.currentData() if not audio_only else None
        workers = self.workers_slider.value()

        cookie_selection = self.cookies_combo.currentData()
        cookies_browser = None
        cookie_file = None
        if cookie_selection == "file":
            cookie_file = self.cookie_file_input.text().strip() or None
            if cookie_file and not os.path.exists(cookie_file):
                QMessageBox.warning(self, "Cookie File Not Found", f"Could not find cookie file:\n{cookie_file}")
                return
        elif cookie_selection:
            cookies_browser = cookie_selection

        referer_val = self.referer_input.text().strip() or None
        embed_subs = self.chk_subtitles.isChecked() if not audio_only else False

        browser_mode_val = self.sniffer_mode_combo.currentData() if hasattr(self, "sniffer_mode_combo") else "auto"

        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress_bar.setValue(0)
        self._active_item_progress.clear()
        self.status_pill.setText("DOWNLOADING")
        self.status_pill.setStyleSheet(
            f"background-color: {PALETTE['cool_soft']}; color: {PALETTE['cool']}; border-color: {PALETTE['cool']};"
        )

        self.progress_card.set_idle()
        self.worker_thread = DownloadWorkerThread(
            urls=target_items,
            output_dir=final_out_dir,
            audio_only=audio_only,
            max_resolution=max_res,
            max_workers=workers,
            custom_headers=custom_headers,
            cookies_from_browser=cookies_browser,
            cookie_file=cookie_file,
            referer=referer_val,
            embed_subtitles=embed_subs,
            browser_mode=browser_mode_val,
        )
        self.worker_thread.progress_signal.connect(self.on_worker_progress)
        self.worker_thread.status_signal.connect(self.on_worker_status)
        self.worker_thread.telemetry_signal.connect(self.on_worker_telemetry)
        self.worker_thread.finished_signal.connect(self.on_worker_finished)
        self.worker_thread.start()

    def on_worker_telemetry(self, data: dict):
        status = data.get('status')
        item_idx = data.get('item_index', 1)
        total_items = data.get('total_items', 1)
        title = data.get('title') or data.get('filename') or data.get('url', '')

        if status == 'sniffing':
            domain = urlparse(data.get('url', '')).netloc or 'streaming site'
            self.progress_card.set_sniffing(
                f"Sniffing stream from {domain} (Worker {item_idx}/{total_items})..."
            )
            self.status_label.setText(f"Sniffing stream for item {item_idx} of {total_items}...")

        elif status == 'stream_detected':
            clean_name = os.path.basename(title) if title else f"Item {item_idx}"
            self.progress_card.set_progress(
                pct=0.0,
                speed_str="0.0 KB/s",
                eta_str="--:--",
                size_str="Connecting...",
                title=clean_name,
                current_item=item_idx,
                total_items=total_items
            )

        elif status == 'downloading':
            dl = data.get('downloaded_bytes', 0)
            tot = data.get('total_bytes') or data.get('total_bytes_estimate') or 0
            frag_idx = data.get('fragment_index')
            frag_cnt = data.get('fragment_count')
            speed = data.get('speed')
            eta = data.get('eta')

            pct = 0.0
            if tot > 0:
                pct = (dl / tot) * 100.0
            elif frag_cnt and frag_cnt > 0 and frag_idx:
                pct = (frag_idx / frag_cnt) * 100.0

            speed_str = format_speed_str(speed)
            eta_str = format_eta_str(eta)
            size_str = format_size_str(dl, tot, frag_idx, frag_cnt)

            self._active_item_progress[item_idx] = pct
            clean_name = os.path.basename(title) if title else f"Item {item_idx}"
            self.progress_card.set_progress(
                pct=pct,
                speed_str=speed_str,
                eta_str=eta_str,
                size_str=size_str,
                title=clean_name,
                current_item=item_idx,
                total_items=total_items
            )
            agg_pct = int(sum(self._active_item_progress.values()) / max(1, total_items))
            self.progress_bar.setValue(min(100, max(0, agg_pct)))
            self.status_label.setText(f"[{item_idx}/{total_items}] {clean_name} ({pct:.1f}%) · {speed_str}")

        elif status == 'finished':
            self._active_item_progress[item_idx] = 100.0
            clean_name = os.path.basename(title) if title else f"Item {item_idx}"
            self.progress_card.set_progress(
                pct=100.0,
                speed_str="Done",
                eta_str="00:00",
                size_str="100%",
                title=clean_name,
                current_item=item_idx,
                total_items=total_items
            )

    def on_worker_progress(self, current: int, total: int):
        pct = int((current / total) * 100) if total > 0 else 0
        if pct > self.progress_bar.value():
            self.progress_bar.setValue(pct)

    def on_worker_status(self, msg: str):
        self.status_label.setText(msg)

    def on_worker_finished(self, summary: dict):
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.status_pill.setText("ENGINE READY")
        self.status_pill.setStyleSheet(
            f"background-color: {PALETTE['ok_soft']}; color: {PALETTE['ok']}; border-color: {PALETTE['ok']};"
        )
        if not summary.get("cancelled"):
            self.progress_bar.setValue(100)
        self.progress_card.set_completed(summary)
        self.status_label.setText(f"Finished: {summary['successful']}/{summary['total']} downloaded.")
        self.refresh_library()

        dest_loc = self.worker_thread.output_dir if self.worker_thread else self.location_input.text().strip()
        partial_frags = summary.get("partial_fragments", 0)
        frag_warn = f"\nIncomplete (missing fragments): {partial_frags} item(s)" if partial_frags else ""

        if summary.get("cancelled"):
            QMessageBox.information(
                self,
                "Download Cancelled",
                f"Download stopped.\n\nCompleted: {summary['successful']} item(s)\nLocation: {dest_loc}"
            )
        elif summary.get("failed", 0) > 0 or partial_frags > 0:
            QMessageBox.warning(
                self,
                "Downloads Finished with Issues",
                f"Finished with warnings/errors.\n\n"
                f"Successful: {summary['successful']} item(s)\n"
                f"Failed: {summary['failed']} item(s){frag_warn}\n\n"
                f"Location: {dest_loc}\nCheck the Execution Console for details."
            )
        else:
            QMessageBox.information(
                self,
                "Downloads Complete",
                f"Finished downloading.\n\n"
                f"Successful: {summary['successful']} item(s)\n"
                f"Failed: {summary['failed']} item(s)\n\n"
                f"Location: {dest_loc}"
            )

    def cancel_download(self):
        if self.worker_thread and self.worker_thread.isRunning():
            self.worker_thread.cancel()
            self.cancel_btn.setEnabled(False)
            self.status_label.setText("Stopping active downloads...")
            print("Download cancellation requested by user.")

    def inspect_formats(self):
        text = self.url_text_edit.toPlainText().strip()
        custom_headers = None
        if text.lower().startswith(('curl ', 'curl.exe ')):
            url, curl_headers = parse_curl_command(text)
            urls = [url] if url else []
            custom_headers = curl_headers or None
        else:
            urls = parse_multiple_urls(text, quiet=True)

        if not urls:
            QMessageBox.warning(self, "No URL", "Please enter a video URL to inspect formats.")
            return

        cookie_selection = self.cookies_combo.currentData()
        cookies_browser = None
        cookie_file = None
        if cookie_selection == "file":
            cookie_file = self.cookie_file_input.text().strip() or None
        elif cookie_selection:
            cookies_browser = cookie_selection
        referer_val = self.referer_input.text().strip() or _get_header_ci(custom_headers, "Referer")

        self.inspect_btn.setEnabled(False)
        self.inspect_btn.setText("Inspecting...")
        self.status_label.setText(f"Inspecting formats for {urls[0]}...")
        self._retire_thread(self.inspector_thread)
        self.inspector_thread = FormatInspectorThread(
            urls[0],
            cookie_file=cookie_file,
            cookies_from_browser=cookies_browser,
            referer=referer_val,
            custom_headers=custom_headers,
        )
        self.inspector_thread.formats_ready.connect(self._on_formats_ready)
        self.inspector_thread.finished_signal.connect(self._on_format_inspect_done)
        self.inspector_thread.start()

    def _on_formats_ready(self, url: str, formats: list, error_msg: str):
        if error_msg:
            QMessageBox.warning(self, "Format Inspection Failed", error_msg)
            return
        if not formats:
            QMessageBox.information(self, "No Formats Found", "No individual stream formats were returned for this URL.")
            return
        dlg = FormatInspectorDialog(url, formats, parent=self)
        dlg.exec()

    def _on_format_inspect_done(self):
        self.inspect_btn.setEnabled(True)
        self.inspect_btn.setText("Inspect Formats")
        self.status_label.setText("Format inspection finished.")

    def cleanup_temp_files(self):
        if self.worker_thread and self.worker_thread.isRunning():
            QMessageBox.warning(self, "Download Active", "Please stop or wait for active downloads before cleaning temp files.")
            return
        out_dir = self.location_input.text().strip() or self.default_output_dir
        cleaned, remaining = cleanup_incomplete_downloads(out_dir, min_age_seconds=120.0)
        self.status_label.setText(f"Cleaned {cleaned} temp file(s).")
        self.refresh_library()
        QMessageBox.information(
            self,
            "Cleanup Complete",
            f"Cleaned up {cleaned} incomplete file(s) (.part, .ytdl, temp fragments).\n"
            f"{remaining} completed downloads remain untouched."
        )

    def closeEvent(self, event):
        self._debounce_timer.stop()
        self.media_preview.stop_preview()
        if self.worker_thread and self.worker_thread.isRunning():
            self.worker_thread.cancel()
        for t in (
            self.metadata_thread,
            self.probe_thread,
            self.inspector_thread,
            self.env_thread,
            self.media_preview.thumbnail_thread,
            *self._retired_threads,
        ):
            if t and t.isRunning():
                t.requestInterruption()
                t.wait(400)
        if self.worker_thread and self.worker_thread.isRunning():
            self.worker_thread.wait(1500)
        if sys.stdout is self.stdout_redirector:
            sys.stdout = self.stdout_redirector.original_stream
        if sys.stderr is self.stderr_redirector:
            sys.stderr = self.stderr_redirector.original_stream
        super().closeEvent(event)

    # -----------------------------------------------------------------------
    # Stylesheet (Obsidian & Amber Console)
    # -----------------------------------------------------------------------
    def apply_stylesheet(self):
        p = PALETTE
        self.setStyleSheet(f"""
            QMainWindow, QWidget#CentralWidget, QDialog {{
                background-color: {p['bg']};
                color: {p['ink']};
                font-family: "Segoe UI Variable Display", "Segoe UI", "Inter", sans-serif;
            }}

            QScrollArea#ControlsScroll, QWidget#ControlsContainer {{
                background-color: transparent;
                border: none;
            }}

            /* --- Header --- */
            QFrame#TopHeaderBar {{
                background-color: {p['surface']};
                border: 1px solid {p['border']};
                border-radius: 8px;
            }}
            #mainTitle {{
                font-size: 15px;
                font-weight: 700;
                color: {p['ink']};
                letter-spacing: -0.2px;
            }}
            #subTitle {{
                font-size: 11px;
                color: {p['muted']};
                font-weight: 500;
            }}
            #statusPill {{
                background-color: {p['ok_soft']};
                border: 1px solid {p['ok']};
                border-radius: 4px;
                padding: 4px 10px;
                font-family: "Cascadia Mono", "Consolas", monospace;
                font-size: 10px;
                font-weight: 700;
                color: {p['ok']};
            }}

            /* --- Cards --- */
            QFrame#BentoCard, QFrame#SeriesCard, QFrame#MediaPreviewCard, QFrame#TerminalDrawer {{
                background-color: {p['surface']};
                border: 1px solid {p['border']};
                border-radius: 8px;
            }}
            QFrame#BentoSubCard {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border']};
                border-radius: 8px;
            }}
            QFrame#SegmentedContainer {{
                background-color: {p['well']};
                border: 1px solid {p['border']};
                border-radius: 6px;
            }}

            /* --- Typography --- */
            QLabel#CardHeader {{
                font-size: 10px;
                font-weight: 700;
                letter-spacing: 0.8px;
                color: {p['muted']};
            }}
            QLabel#BentoSubHeader {{
                font-size: 10px;
                font-weight: 700;
                letter-spacing: 0.7px;
                color: {p['muted']};
            }}
            QLabel#SeriesInfoBadge {{
                color: {p['cool']};
                font-size: 12px;
                font-weight: 600;
            }}
            QLabel#termTitle {{
                font-size: 10px;
                font-weight: 700;
                color: {p['muted']};
                letter-spacing: 0.8px;
            }}
            QLabel#WorkersLabel {{
                font-size: 12px;
                font-weight: 600;
                color: {p['ink']};
            }}
            QLabel#statusLabel {{
                font-size: 11px;
                color: {p['muted']};
            }}

            /* --- Inputs --- */
            QTextEdit, QLineEdit, QComboBox, QSpinBox {{
                background-color: {p['well']};
                border: 1px solid {p['border_strong']};
                border-radius: 6px;
                padding: 6px 10px;
                color: {p['ink']};
                font-size: 12px;
                selection-background-color: {p['amber']};
                selection-color: {p['amber_ink']};
            }}
            QTextEdit:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
                border: 1px solid {p['amber']};
            }}
            QComboBox::drop-down {{
                border: none;
                width: 20px;
            }}
            QComboBox::down-arrow {{
                image: none;
                width: 0;
                height: 0;
                border-left: 4px solid transparent;
                border-right: 4px solid transparent;
                border-top: 5px solid {p['muted']};
                margin-right: 8px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {p['surface']};
                border: 1px solid {p['border_strong']};
                color: {p['ink']};
                selection-background-color: {p['surface_alt']};
                selection-color: {p['amber']};
                padding: 4px;
            }}
            QSpinBox::up-button, QSpinBox::down-button {{
                background-color: {p['surface_alt']};
                border: none;
                width: 18px;
                border-radius: 3px;
            }}
            QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
                background-color: {p['border_strong']};
            }}

            /* --- Console --- */
            #terminalConsole {{
                background-color: {p['well']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                color: {p['ink_2']};
                font-family: "Cascadia Mono", "JetBrains Mono", "Consolas", monospace;
                font-size: 11px;
                padding: 10px 12px;
            }}

            /* --- Tabs & Tables --- */
            QTabWidget::pane {{
                border: none;
            }}
            QTabBar::tab {{
                background-color: {p['well']};
                color: {p['muted']};
                border: 1px solid {p['border']};
                border-bottom: none;
                border-top-left-radius: 5px;
                border-top-right-radius: 5px;
                padding: 5px 14px;
                margin-right: 4px;
                font-size: 11px;
                font-weight: 600;
            }}
            QTabBar::tab:selected {{
                background-color: {p['surface_alt']};
                color: {p['ink']};
                border-color: {p['border_strong']};
            }}
            QTableWidget {{
                background-color: {p['well']};
                alternate-background-color: {p['surface']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                color: {p['ink_2']};
                gridline-color: {p['border']};
                font-size: 11px;
            }}
            QTableWidget::item:selected {{
                background-color: {p['cool_soft']};
                color: {p['ink']};
            }}
            QHeaderView::section {{
                background-color: {p['surface_alt']};
                color: {p['muted']};
                border: none;
                border-bottom: 1px solid {p['border']};
                padding: 6px 8px;
                font-size: 10px;
                font-weight: 700;
            }}

            /* --- Buttons --- */
            QPushButton#startBtn {{
                background-color: {p['amber']};
                border: 1px solid {p['amber']};
                border-radius: 6px;
                font-size: 13px;
                font-weight: 700;
                color: {p['amber_ink']};
                padding: 8px 18px;
            }}
            QPushButton#startBtn:hover {{
                background-color: {p['amber_hover']};
                border-color: {p['amber_hover']};
            }}
            QPushButton#startBtn:disabled {{
                background-color: {p['surface_alt']};
                border-color: {p['border']};
                color: {p['faint']};
            }}

            QPushButton#GhostButton, QPushButton {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border_strong']};
                border-radius: 5px;
                padding: 6px 12px;
                color: {p['ink_2']};
                font-weight: 600;
                font-size: 11px;
            }}
            QPushButton#GhostButton:hover, QPushButton:hover {{
                background-color: {p['border']};
                border-color: {p['ink']};
                color: {p['ink']};
            }}
            QPushButton#GhostButtonSmall {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border']};
                border-radius: 4px;
                padding: 4px 10px;
                color: {p['muted']};
                font-weight: 600;
                font-size: 10px;
            }}
            QPushButton#GhostButtonSmall:hover {{
                border-color: {p['border_strong']};
                color: {p['ink']};
            }}
            QPushButton#cancelBtn {{
                background-color: {p['bad_soft']};
                border: 1px solid rgba(248, 113, 113, 0.45);
                border-radius: 6px;
                color: {p['bad']};
                font-weight: 700;
                font-size: 11px;
            }}
            QPushButton#cancelBtn:hover {{
                background-color: rgba(248, 113, 113, 0.25);
            }}
            QPushButton#cancelBtn:disabled {{
                background-color: {p['well']};
                border-color: {p['border']};
                color: {p['faint']};
            }}
            QPushButton#probeBtn {{
                background-color: {p['cool_soft']};
                border: 1px solid {p['cool']};
                border-radius: 5px;
                color: {p['cool']};
                font-weight: 700;
                font-size: 11px;
                padding: 6px 12px;
            }}
            QPushButton#openBrowserBtn {{
                background-color: {p['ok_soft']};
                border: 1px solid {p['ok']};
                border-radius: 5px;
                color: {p['ok']};
                font-weight: 600;
                font-size: 11px;
            }}

            /* --- Media Preview --- */
            QLabel#PosterViewport {{
                background-color: {p['well']};
                border: 1px solid {p['border']};
                border-radius: 8px;
            }}
            QLabel#PreviewLiveBadge {{
                font-family: "Cascadia Mono", "Consolas", monospace;
                font-size: 10px;
                font-weight: 700;
                border-radius: 4px;
                padding: 2px 8px;
            }}
            QLabel#MetaBadge {{
                background-color: {p['well']};
                border: 1px solid {p['border']};
                border-radius: 4px;
                color: {p['muted']};
                padding: 3px 8px;
                font-family: "Cascadia Mono", "Consolas", monospace;
                font-size: 10px;
                font-weight: 600;
            }}
            QLabel#ListCountBadge {{
                color: {p['faint']};
                font-family: "Cascadia Mono", "Consolas", monospace;
                font-size: 10px;
            }}
            QPushButton#PreviewStreamBtn {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border_strong']};
                border-radius: 6px;
                color: {p['ink']};
                font-weight: 600;
                font-size: 12px;
                padding: 8px 14px;
            }}
            QPushButton#PreviewStreamBtn:hover {{
                border-color: {p['amber']};
                color: {p['amber']};
            }}
            QPushButton#PreviewStreamBtn:disabled {{
                background-color: {p['well']};
                border-color: {p['border']};
                color: {p['faint']};
            }}
            QListWidget#PreviewListWidget {{
                background-color: {p['well']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                padding: 4px;
                color: {p['ink_2']};
                font-size: 11px;
            }}
            QListWidget#PreviewListWidget::item {{
                padding: 5px 8px;
                border-radius: 4px;
                color: {p['muted']};
            }}
            QListWidget#PreviewListWidget::item:hover {{
                background-color: {p['surface_alt']};
                color: {p['ink']};
            }}
            QListWidget#PreviewListWidget::item:selected {{
                background-color: {p['cool_soft']};
                color: {p['cool']};
            }}

            /* --- Radios, Checks, Sliders --- */
            QRadioButton {{
                background-color: transparent;
                padding: 4px 6px;
                color: {p['muted']};
                font-size: 11px;
                font-weight: 600;
            }}
            QRadioButton:hover {{
                color: {p['ink']};
            }}
            QRadioButton:checked {{
                color: {p['ink']};
                font-weight: 700;
            }}
            QRadioButton::indicator {{
                width: 12px;
                height: 12px;
                border-radius: 6px;
                border: 1px solid {p['border_strong']};
                background-color: {p['well']};
                margin-right: 4px;
            }}
            QRadioButton::indicator:checked {{
                background-color: {p['amber']};
                border: 2px solid {p['ink']};
            }}
            QCheckBox {{
                font-size: 11px;
                font-weight: 600;
                color: {p['ink_2']};
            }}
            QCheckBox::indicator {{
                width: 13px;
                height: 13px;
                border-radius: 3px;
                border: 1px solid {p['border_strong']};
                background-color: {p['well']};
            }}
            QCheckBox::indicator:checked {{
                background-color: {p['amber']};
                border: 1px solid {p['amber']};
            }}

            QSlider::groove:horizontal {{
                height: 5px;
                background: {p['well']};
                border-radius: 2px;
            }}
            QSlider::sub-page:horizontal {{
                background: {p['amber']};
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {p['ink']};
                border: 1px solid {p['border_strong']};
                width: 14px;
                margin-top: -5px;
                margin-bottom: -5px;
                border-radius: 7px;
            }}

            /* --- Progress & Telemetry --- */
            QProgressBar#mainProgressBar {{
                background-color: {p['surface']};
                border: 1px solid {p['border']};
                border-radius: 3px;
            }}
            QProgressBar#mainProgressBar::chunk {{
                background-color: {p['cool']};
                border-radius: 2px;
            }}
            QFrame#DownloadProgressCard {{
                background-color: {p['surface_alt']};
                border: 1px solid {p['border']};
                border-radius: 8px;
            }}
            QLabel#ProgressStateBadge {{
                font-family: "Cascadia Mono", "Consolas", monospace;
                font-size: 10px;
                font-weight: 700;
                padding: 3px 8px;
                border-radius: 4px;
            }}
            QLabel#ProgressActiveTitle {{
                font-size: 12px;
                font-weight: 600;
                color: {p['ink']};
            }}
            QLabel#ProgressPercentLabel {{
                font-size: 13px;
                font-weight: 700;
                color: {p['cool']};
                font-family: "Cascadia Mono", "Consolas", monospace;
            }}
            QProgressBar#LiveDownloadBar {{
                background-color: {p['well']};
                border: 1px solid {p['border']};
                border-radius: 4px;
            }}
            QProgressBar#LiveDownloadBar::chunk {{
                background-color: {p['cool']};
                border-radius: 3px;
            }}
            QLabel#TelemetryMetricPill {{
                background-color: {p['well']};
                border: 1px solid {p['border']};
                border-radius: 4px;
                color: {p['muted']};
                padding: 4px 8px;
                font-size: 11px;
                font-family: "Cascadia Mono", "Consolas", monospace;
            }}

            /* --- Scrollbars & Splitters --- */
            QScrollBar:vertical {{
                border: none;
                background: {p['well']};
                width: 7px;
                border-radius: 3px;
            }}
            QScrollBar::handle:vertical {{
                background: {p['border_strong']};
                min-height: 20px;
                border-radius: 3px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            QSplitter::handle {{
                background-color: {p['border']};
                border-radius: 2px;
            }}
        """)


def _ensure_windows_console():
    """Attach to parent console (or allocate one) when running CLI flags from a windowed EXE."""
    if sys.platform != "win32":
        return
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        if not kernel32.AttachConsole(-1):
            kernel32.AllocConsole()
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
    except Exception:
        pass


def main():
    try:
        download.disable_windows_quick_edit()
    except Exception:
        pass
    cli_mode = (
        len(sys.argv) > 1 and (
            any(arg in sys.argv for arg in ('--cli', '-c', '--help', '-h', '--list-formats'))
            or not sys.argv[1].startswith('-')
        )
    )
    if cli_mode:
        _ensure_windows_console()
        import download as dl_mod
        if '--list-formats' in sys.argv:
            idx = sys.argv.index('--list-formats')
            url = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else input("Enter video URL to list formats: ")
            dl_mod.download_content([url], list_formats=True)
            return

        if any(a in ('--help', '-h') for a in sys.argv):
            print("============================================================")
            print("Universal Video Downloader Studio")
            print("============================================================")
            print("Usage:")
            print("  UniversalVideoDownloader.exe                    Launch Desktop Studio GUI")
            print("  UniversalVideoDownloader.exe --cli              Launch Interactive CLI")
            print("  UniversalVideoDownloader.exe <url1> [url2]      Download specified URLs")
            print("  UniversalVideoDownloader.exe --list-formats <url> List available formats")
            print("============================================================")
            return

        cli_args = [a for a in sys.argv[1:] if a not in ('--cli', '-c')]
        if cli_args:
            urls = dl_mod.parse_multiple_urls(" ".join(cli_args))
            if urls:
                dl_mod.download_content(urls)
            else:
                print("No valid URLs provided.")
            return

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("Universal Video Downloader Studio")
    app.setWindowIcon(create_app_icon())
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
