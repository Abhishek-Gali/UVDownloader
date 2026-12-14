import sys

# Ensure UTF-8 output encoding for emojis and international titles on Windows consoles
if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
    try:
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor import PostProcessor
import base64
import json
import os
import subprocess
import re
import shlex
import time
import threading
import urllib.request
from typing import Optional, List, Dict, Tuple, Any
from urllib.parse import urlparse, parse_qs, urlencode
from concurrent.futures import ThreadPoolExecutor, as_completed

# ---------------------------------------------------------------------------
# Resilient Fragment Downloader & Stream Integrity Tracker
# ---------------------------------------------------------------------------
class FragmentStatsTracker:
    """Thread-safe stream fragment integrity and missing fragment tracker."""
    def __init__(self, max_entries: int = 200):
        self._lock = threading.Lock()
        self._streams = {}  # norm_key -> {'total': int, 'received_indices': set(), 'received': int, 'skipped': set(), 'title': str}
        self._max_entries = max_entries

    def _norm(self, key: Optional[str]) -> str:
        if not key:
            return ""
        return os.path.normpath(str(key)).lower()

    def start_stream(self, filename: Optional[str], total_frags: int, title: str = ""):
        if not filename or total_frags <= 0:
            return
        with self._lock:
            k = self._norm(filename)
            if len(self._streams) >= self._max_entries and k not in self._streams:
                oldest = next(iter(self._streams))
                self._streams.pop(oldest, None)
            self._streams[k] = {
                'total': total_frags,
                'received_indices': set(),
                'received': 0,
                'skipped': set(),
                'title': title or os.path.basename(filename)
            }

    def record_received(self, filename: Optional[str], frag_index: Optional[int]):
        if not filename:
            return
        with self._lock:
            k = self._norm(filename)
            st = self._streams.get(k)
            if st is None:
                return
            if frag_index is not None:
                if frag_index not in st['received_indices']:
                    st['received_indices'].add(frag_index)
                    st['received'] += 1
                st['skipped'].discard(frag_index)
            else:
                st['received'] += 1

    def record_skipped(self, filename: Optional[str], frag_index: int):
        with self._lock:
            if filename:
                k = self._norm(filename)
                if k in self._streams:
                    self._streams[k]['skipped'].add(frag_index)
                    return
            # Fallback to the most recent active stream only if no filename was supplied
            if self._streams:
                latest_k = list(self._streams.keys())[-1]
                self._streams[latest_k]['skipped'].add(frag_index)

    def _format_stats(self, st: dict) -> dict:
        return {
            'total': st['total'],
            'received': st['received'],
            'skipped': sorted(list(st['skipped'])),
            'title': st['title']
        }

    def get_stats(self, filename: Optional[str]) -> Optional[dict]:
        with self._lock:
            k = self._norm(filename)
            if k in self._streams:
                return self._format_stats(self._streams[k])
            if filename:
                b_target = os.path.basename(filename).lower()
                stem_target = os.path.splitext(b_target)[0]
                for key_name, st in reversed(list(self._streams.items())):
                    b_key = os.path.basename(key_name)
                    if b_key == b_target or b_target in key_name or key_name in b_target:
                        return self._format_stats(st)
                    if stem_target and stem_target in b_key:
                        return self._format_stats(st)
            if len(self._streams) == 1:
                st = next(iter(self._streams.values()))
                return self._format_stats(st)
            return None

    def clear_stream(self, filename: Optional[str]) -> None:
        if not filename:
            return
        with self._lock:
            k = self._norm(filename)
            self._streams.pop(k, None)

_STREAM_FRAGMENT_TRACKER = FragmentStatsTracker()
_FRAG_THREAD_LOCAL = threading.local()

try:
    from yt_dlp.downloader.fragment import FragmentFD, HttpQuietDownloader
    from yt_dlp.utils import DownloadError, DownloadCancelled

    def _is_cancel_exc(exc: BaseException) -> bool:
        return isinstance(exc, DownloadCancelled) or "Download cancelled by user" in str(exc)

    # 1. Thread-safe resilient HTTP quiet downloader for fragments
    _orig_quiet_real_download = HttpQuietDownloader.real_download
    _orig_quiet_report_error = getattr(HttpQuietDownloader, 'report_error', None)

    def _thread_safe_report_error(self, msg, *args, **kwargs):
        if getattr(_FRAG_THREAD_LOCAL, 'suppress_empty_blocks', False) and 'Did not get any data blocks' in str(msg):
            raise DownloadError(msg)
        if _orig_quiet_report_error:
            return _orig_quiet_report_error(self, msg, *args, **kwargs)
        return None

    if _orig_quiet_report_error:
        HttpQuietDownloader.report_error = _thread_safe_report_error

    def _resilient_quiet_real_download(self, filename, info_dict):
        max_retries = 2
        for attempt in range(1, max_retries + 1):
            _FRAG_THREAD_LOCAL.suppress_empty_blocks = (attempt < max_retries)
            try:
                tmp = self.temp_name(filename)
                if os.path.exists(tmp) and os.path.getsize(tmp) == 0:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass

                res = _orig_quiet_real_download(self, filename, info_dict)
                if res:
                    return True
            except Exception as exc:
                if _is_cancel_exc(exc) or attempt == max_retries:
                    raise
            finally:
                _FRAG_THREAD_LOCAL.suppress_empty_blocks = False

            if attempt < max_retries:
                time.sleep(0.35 * attempt)
        return False

    HttpQuietDownloader.real_download = _resilient_quiet_real_download

    # 2. Thread-safe resilient fragment downloader (short local transient retry; preserves non-empty .part for resume)
    _orig_download_fragment = FragmentFD._download_fragment

    def _resilient_download_fragment(self, ctx, frag_url, info_dict, headers=None, request_data=None):
        _FRAG_THREAD_LOCAL.current_filename = ctx.get('filename')
        max_attempts = 3
        frag_index = ctx.get('fragment_index', '?')
        fragment_filename = '%s-Frag%d' % (ctx['tmpfilename'], frag_index) if isinstance(frag_index, int) else None

        for attempt in range(1, max_attempts + 1):
            try:
                if fragment_filename:
                    tmp_fn = self.temp_name(fragment_filename)
                    if os.path.exists(tmp_fn) and os.path.getsize(tmp_fn) == 0:
                        try:
                            os.remove(tmp_fn)
                        except OSError:
                            pass

                ok = _orig_download_fragment(self, ctx, frag_url, info_dict, headers=headers, request_data=request_data)
                if ok:
                    return True
            except Exception as exc:
                if _is_cancel_exc(exc):
                    raise

            if attempt < max_attempts:
                if fragment_filename:
                    tmp_fn = self.temp_name(fragment_filename)
                    # Only remove empty 0-byte temp files so valid partial data can resume
                    if os.path.exists(tmp_fn) and os.path.getsize(tmp_fn) == 0:
                        try:
                            os.remove(tmp_fn)
                        except OSError:
                            pass
                backoff = 0.6
                try:
                    self.to_screen(
                        f"[download] Fragment {frag_index} failed / empty blocks; "
                        f"retrying in {backoff:.1f}s (attempt {attempt}/{max_attempts - 1})..."
                    )
                except Exception:
                    pass
                time.sleep(backoff)

        return False

    FragmentFD._download_fragment = _resilient_download_fragment

    # 3. Track fragment lifecycle using thread-local filename attribution
    _orig_prepare_frag_download = FragmentFD._prepare_frag_download
    def _tracked_prepare_frag_download(self, ctx):
        _FRAG_THREAD_LOCAL.current_filename = ctx.get('filename')
        tot = ctx.get('total_frags', 0)
        _STREAM_FRAGMENT_TRACKER.start_stream(ctx.get('filename'), tot)
        return _orig_prepare_frag_download(self, ctx)
    FragmentFD._prepare_frag_download = _tracked_prepare_frag_download

    _orig_append_fragment = FragmentFD._append_fragment
    def _tracked_append_fragment(self, ctx, frag_content):
        _STREAM_FRAGMENT_TRACKER.record_received(ctx.get('filename'), ctx.get('fragment_index'))
        return _orig_append_fragment(self, ctx, frag_content)
    FragmentFD._append_fragment = _tracked_append_fragment

    _orig_report_skip_fragment = FragmentFD.report_skip_fragment
    def _tracked_report_skip_fragment(self, frag_index, err=None):
        fn = getattr(_FRAG_THREAD_LOCAL, 'current_filename', None) or getattr(self, '_current_filename', None)
        _STREAM_FRAGMENT_TRACKER.record_skipped(fn, frag_index)
        return _orig_report_skip_fragment(self, frag_index, err=err)
    FragmentFD.report_skip_fragment = _tracked_report_skip_fragment

    _orig_finish_frag_download = FragmentFD._finish_frag_download
    def _tracked_finish_frag_download(self, ctx, info_dict):
        fn = ctx.get('filename')
        stats = _STREAM_FRAGMENT_TRACKER.get_stats(fn)
        if stats and stats.get('total', 0) > 0:
            info_dict['fragment_stats'] = stats
        return _orig_finish_frag_download(self, ctx, info_dict)
    FragmentFD._finish_frag_download = _tracked_finish_frag_download

except Exception:
    pass

_CONSOLE_LOCK = threading.Lock()

def safe_print(*args, **kwargs):
    """Thread-safe synchronized print to prevent output interleaving across parallel workers."""
    if sys.stdout is None:
        return
    with _CONSOLE_LOCK:
        try:
            print(*args, **kwargs)
        except Exception:
            pass

def sanitize_folder_name(name: str) -> str:
    """
    Sanitize folder/directory names by converting colons and removing
    illegal filesystem characters (\\ / : * ? " < > |).
    E.g. 'Avatar: The Last Airbender' -> 'Avatar - The Last Airbender'
    """
    if not name:
        return ""
    clean = re.sub(r'\s*:\s*', ' - ', str(name))
    clean = re.sub(r'[\\/*?"<>|]', '_', clean)
    clean = re.sub(r'\s+', ' ', clean).strip(' .')
    return clean or "Folder"

def sanitize_path(path: str) -> str:
    """
    Sanitize an absolute or relative directory path so every component
    is valid on Windows/Linux/macOS filesystems while preserving drive letters (e.g. E:)
    and relative traversal segments (. and ..).
    """
    if not path:
        return path
    norm = os.path.normpath(str(path))
    drive, rest = os.path.splitdrive(norm)
    is_posix_abs = not drive and norm.startswith(os.sep)
    parts = [p for p in re.split(r'[\\/]+', rest) if p]
    clean_parts = [p if p in ('.', '..') else sanitize_folder_name(p) for p in parts]
    if drive:
        return os.path.join(drive + os.sep, *clean_parts)
    if is_posix_abs:
        return os.path.join(os.sep, *clean_parts)
    return os.path.join(*clean_parts) if clean_parts else path

def extract_and_export_browser_cookies(browser_name: str) -> Optional[str]:
    """
    Extract browser cookies once before multi-threaded execution and save to a
    temporary Netscape-format cookie file. Tries non-destructive extraction first
    without killing the user's open browser windows.
    """
    if not browser_name:
        return None
    try:
        from yt_dlp.cookies import extract_cookies_from_browser
        import tempfile
        from http.cookiejar import MozillaCookieJar

        jar = None
        try:
            jar = extract_cookies_from_browser(browser_name)
        except Exception as first_exc:
            err_l = str(first_exc).lower()
            if any(k in err_l for k in ("database is locked", "could not copy", "permission", "being used by another process")):
                safe_print(
                    f"⚠️  [Cookie Auth] {browser_name.title()}'s cookie database is locked by an active browser process.\n"
                    f"   Tip: Close {browser_name.title()} manually, or use cookies.txt / Copy as cURL if extraction fails."
                )
                try:
                    from browser_launcher import close_browser
                    close_browser(browser_name, force_kill_all=False)
                except Exception:
                    pass
                jar = extract_cookies_from_browser(browser_name)
            else:
                raise

        if not jar or len(jar) == 0:
            return None
        fd, path = tempfile.mkstemp(prefix=f"uvd_cookies_{browser_name}_", suffix=".txt")
        os.close(fd)
        mjar = MozillaCookieJar(path)
        for c in jar:
            mjar.set_cookie(c)
        mjar.save(ignore_discard=True, ignore_expires=True)
        return path
    except Exception as exc:
        safe_print(f"⚠️  [Cookie Auth] Note: Could not extract cookies directly from {browser_name.title()} ({exc}). Continuing without cookies...")
        return None

_IS_TTY = sys.stdout.isatty() if (sys.stdout and hasattr(sys.stdout, 'isatty')) else False
_QUICK_EDIT_DISABLED = False


def disable_windows_quick_edit() -> bool:
    """
    Disable Windows Console QuickEdit Mode on interactive terminals so clicking
    inside cmd.exe/PowerShell never pauses stdout writes and freezes downloads.
    Restores the original console input mode cleanly on process exit.
    """
    global _QUICK_EDIT_DISABLED
    if os.name != 'nt' or _QUICK_EDIT_DISABLED:
        return False
    if not (sys.stdin and hasattr(sys.stdin, 'isatty') and sys.stdin.isatty()):
        return False
    try:
        import atexit
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        STD_INPUT_HANDLE = -10
        STD_OUTPUT_HANDLE = -11
        ENABLE_QUICK_EDIT_MODE = 0x0040
        ENABLE_EXTENDED_FLAGS = 0x0080
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004

        h_in = kernel32.GetStdHandle(STD_INPUT_HANDLE)
        orig_in_mode = wintypes.DWORD()
        if h_in and h_in != -1 and kernel32.GetConsoleMode(h_in, ctypes.byref(orig_in_mode)):
            new_in_mode = (orig_in_mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS
            if new_in_mode != orig_in_mode.value:
                if kernel32.SetConsoleMode(h_in, new_in_mode):
                    saved_mode = orig_in_mode.value
                    atexit.register(lambda: kernel32.SetConsoleMode(h_in, saved_mode))
            _QUICK_EDIT_DISABLED = True

        h_out = kernel32.GetStdHandle(STD_OUTPUT_HANDLE)
        orig_out_mode = wintypes.DWORD()
        if h_out and h_out != -1 and kernel32.GetConsoleMode(h_out, ctypes.byref(orig_out_mode)):
            if not (orig_out_mode.value & ENABLE_VIRTUAL_TERMINAL_PROCESSING):
                kernel32.SetConsoleMode(h_out, orig_out_mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING)
        return _QUICK_EDIT_DISABLED
    except Exception:
        return False


if os.name == 'nt' and _IS_TTY:
    try:
        if not disable_windows_quick_edit():
            os.system('')  # Fallback to enable VT100 virtual terminal processing
    except Exception:
        pass

C_BORDER = '\033[38;2;51;65;85m' if _IS_TTY else ''
C_CYAN = '\033[38;2;56;189;248m' if _IS_TTY else ''
C_PURPLE = '\033[38;2;129;140;248m' if _IS_TTY else ''
C_MINT = '\033[38;2;52;211;153m' if _IS_TTY else ''
C_AMBER = '\033[38;2;251;191;36m' if _IS_TTY else ''
C_ROSE = '\033[38;2;244;63;94m' if _IS_TTY else ''
C_DIM = '\033[38;2;148;163;184m' if _IS_TTY else ''
C_MUTED = '\033[38;2;100;116;139m' if _IS_TTY else ''
C_BOLD = '\033[1m' if _IS_TTY else ''
C_RESET = '\033[0m' if _IS_TTY else ''

def strip_ansi(s: str) -> str:
    """Strip ANSI escape sequences from string for character width calculations."""
    return re.sub(r'\033\[[0-9;]*m', '', str(s))

def format_bytes_speed(speed: Optional[float]) -> str:
    """Format download speed in human-readable units (e.g. 5.2 MB/s)."""
    if not speed or speed <= 0:
        return "0.0 B/s"
    sp = float(speed)
    for unit in ['B/s', 'KB/s', 'MB/s', 'GB/s']:
        if sp < 1024.0 or unit == 'GB/s':
            return f"{sp:.1f} {unit}"
        sp /= 1024.0
    return f"{sp:.1f} MB/s"

def format_bytes_size(num_bytes: Optional[int]) -> str:
    """Format byte size in human-readable units (e.g. 142.5 MB)."""
    if not num_bytes or num_bytes <= 0:
        return "0.0 MB"
    nb = float(num_bytes)
    for unit in ['B', 'KB', 'MB', 'GB']:
        if nb < 1024.0 or unit == 'GB':
            return f"{nb:.1f} {unit}"
        nb /= 1024.0
    return f"{nb:.1f} MB"

def format_eta(seconds: Optional[int]) -> str:
    """Format estimated time remaining as MM:SS or HH:MM:SS."""
    if seconds is None or seconds < 0:
        return "--:--"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"

def render_progress_bar(pct: float, width: int = 20) -> str:
    """Render a smooth Unicode block progress bar (Claude Code / OpenCode style)."""
    pct = max(0.0, min(100.0, float(pct)))
    filled = int(width * (pct / 100.0))
    bar = '█' * filled + '░' * (width - filled)
    return f"❲{C_CYAN}{bar}{C_RESET}❳ {pct:5.1f}%"

def print_claude_banner():
    """Print Claude Code / OpenCode style branded banner."""
    width = 76
    title = "◈ UNIVERSAL VIDEO DOWNLOADER"
    ver = "v2.5"
    sub = "Fast, resilient multi-source video extraction & stream sniffing engine"
    top = f"{C_BORDER}╭" + "─" * (width - 2) + f"╮{C_RESET}"
    head = f"{C_BORDER}│{C_RESET}  {C_BOLD}{C_PURPLE}{title}{C_RESET}" + " " * max(1, width - 6 - len(title) - len(ver)) + f"{C_DIM}{ver}{C_RESET}  {C_BORDER}│{C_RESET}"
    sub_line = f"{C_BORDER}│{C_RESET}  {C_DIM}{sub}{C_RESET}" + " " * max(1, width - 4 - len(sub)) + f"{C_BORDER}│{C_RESET}"
    bot = f"{C_BORDER}╰" + "─" * (width - 2) + f"╯{C_RESET}"
    print(f"\n{top}\n{head}\n{sub_line}\n{bot}")

def print_claude_card(title: str, lines: List[str], width: int = 76):
    """Print a rounded border information card (Claude Code aesthetic)."""
    clean_title = strip_ansi(title)
    t_str = f" {C_BOLD}{C_CYAN}{clean_title}{C_RESET} "
    top_bar = C_BORDER + "╭─" + t_str + C_BORDER + "─" * max(0, width - 4 - len(clean_title)) + "╮" + C_RESET
    print(top_bar)
    for line in lines:
        vis_len = len(strip_ansi(line))
        pad = width - 4 - vis_len
        print(f"{C_BORDER}│{C_RESET}  {line}" + " " * max(0, pad) + f"{C_BORDER}│{C_RESET}")
    print(C_BORDER + "╰" + "─" * (width - 2) + "╯" + C_RESET)

class ClaudeLiveProgressTracker:
    """Thread-safe live progress bar and telemetry renderer for multi-worker downloads."""
    def __init__(self, total_items: int = 1):
        self.total_items = max(1, total_items)
        self.lock = threading.Lock()
        self.is_tty = _IS_TTY
        self.active_threads: Dict[int, dict] = {}
        self.completed_items = 0
        self.last_render_time = 0.0

    def update(self, data: dict):
        with self.lock:
            tid = data.get('thread_id', 0)
            status = data.get('status')
            if status in ('sniffing', 'stream_detected'):
                self.active_threads[tid] = {
                    'phase': 'sniffing',
                    'title': data.get('title') or data.get('url', 'Stream Manifest'),
                    'pct': 0.0,
                    'speed': 0.0,
                    'eta': None
                }
            elif status == 'downloading':
                dl = data.get('downloaded_bytes', 0)
                tot = data.get('total_bytes') or data.get('total_bytes_estimate') or 0
                frag_idx = data.get('fragment_index')
                frag_cnt = data.get('fragment_count')
                pct = 0.0
                if tot > 0:
                    pct = (dl / tot) * 100.0
                elif frag_cnt and frag_cnt > 0 and frag_idx:
                    pct = (frag_idx / frag_cnt) * 100.0

                self.active_threads[tid] = {
                    'phase': 'downloading',
                    'title': data.get('title') or data.get('filename') or f'Item {tid}',
                    'pct': pct,
                    'speed': data.get('speed') or 0.0,
                    'eta': data.get('eta'),
                    'downloaded_bytes': dl,
                    'total_bytes': tot,
                    'frag_idx': frag_idx,
                    'frag_cnt': frag_cnt
                }
            elif status == 'finished':
                if tid in self.active_threads:
                    del self.active_threads[tid]

            now = time.time()
            if self.is_tty and (now - self.last_render_time > 0.08 or status == 'finished'):
                self._render()
                self.last_render_time = now

    def item_completed(
        self,
        thread_id: int,
        title: str,
        size_bytes: Optional[int] = None,
        fragments: Optional[dict] = None,
        success: bool = True,
    ):
        with self.lock:
            self.completed_items += 1
            if self.is_tty:
                with _CONSOLE_LOCK:
                    try:
                        sys.stdout.write('\r' + ' ' * 115 + '\r')
                        sys.stdout.flush()
                    except Exception:
                        pass
            sz_str = f" ({format_bytes_size(size_bytes)})" if size_bytes else ""
            clean_t = os.path.basename(title) if title else f"Item {self.completed_items}"
            frag_suffix = ""
            if isinstance(fragments, dict):
                tot = fragments.get('total')
                rec = fragments.get('received')
                skp = fragments.get('skipped') or []
                if isinstance(tot, int) and tot > 0:
                    if skp:
                        frag_suffix = f" {C_AMBER}[🧩 {rec}/{tot} frags, {len(skp)} skipped]{C_RESET}"
                    else:
                        frag_suffix = f" {C_MINT}[🧩 {tot}/{tot} frags 100%]{C_RESET}"
            icon = f"{C_MINT}✔{C_RESET}" if success else f"{C_ROSE}❌{C_RESET}"
            safe_print(f"  {icon} [{self.completed_items}/{self.total_items}] {clean_t}{sz_str}{frag_suffix}")
            if self.is_tty:
                self._render()

    def _render(self):
        if not self.is_tty or not self.active_threads:
            return
        primary = next(iter(self.active_threads.values()))
        phase = primary.get('phase')
        if phase == 'sniffing':
            msg = f"\r  {C_AMBER}⠋{C_RESET} Sniffing stream manifest & bypassing Cloudflare... {C_DIM}[{self.completed_items}/{self.total_items}]{C_RESET}"
            with _CONSOLE_LOCK:
                try:
                    sys.stdout.write(msg.ljust(95))
                    sys.stdout.flush()
                except Exception:
                    pass
            return

        pct = primary.get('pct', 0.0)
        speed_str = format_bytes_speed(primary.get('speed', 0.0))
        eta_str = format_eta(primary.get('eta'))
        raw_title = str(primary.get('title', ''))
        clean_name = os.path.basename(raw_title)[:26]
        bar = render_progress_bar(pct, width=20)
        frag_idx = primary.get('frag_idx')
        frag_cnt = primary.get('frag_cnt')
        frag_str = f" │ {C_CYAN}🧩 {frag_idx or 0}/{frag_cnt} frags{C_RESET}" if (frag_cnt and frag_cnt > 0) else ""
        line = f"\r  {bar} │ {C_MINT}⚡ {speed_str}{C_RESET} │ {C_DIM}⏳ {eta_str}{C_RESET}{frag_str} │ {C_PURPLE}[{self.completed_items + 1}/{self.total_items}]{C_RESET} {clean_name}"
        with _CONSOLE_LOCK:
            try:
                sys.stdout.write(line.ljust(115))
                sys.stdout.flush()
            except Exception:
                pass

    def finish(self, success_count: int, output_dir: str, stream_results: Optional[List[dict]] = None):
        if self.is_tty:
            with _CONSOLE_LOCK:
                try:
                    sys.stdout.write('\r' + ' ' * 115 + '\r')
                    sys.stdout.flush()
                except Exception:
                    pass
        safe_print()
        card_lines = [
            f"{C_MINT}● Success:{C_RESET}   {success_count} of {self.total_items} items downloaded successfully",
            f"{C_DIM}📁 Saved to:{C_RESET}  {output_dir}"
        ]
        if stream_results:
            missing_streams = [r for r in stream_results if r.get('fragments', {}).get('skipped')]
            if missing_streams:
                card_lines.append(f"{C_AMBER}⚠️ Fragments:{C_RESET} {len(missing_streams)} stream(s) had dropped fragments")
            else:
                card_lines.append(f"{C_MINT}🧩 Fragments:{C_RESET} All stream fragments verified intact (100%)")
        card_lines.append(f"{C_PURPLE}⚡ Status:{C_RESET}    All tasks finished cleanly")
        print_claude_card('✔ Batch Download Complete', card_lines)

try:
    from stream_sniffer import sniff_stream, is_sniffer_available
except ImportError:
    sniff_stream = None
    def is_sniffer_available() -> bool:
        return False

try:
    from series_detector import (
        detect_episode_pattern,
        detect_series_from_page,
        probe_series_range,
        parse_range_string,
        expand_multilink_series,
    )
except ImportError:
    detect_episode_pattern = None
    detect_series_from_page = None
    probe_series_range = None
    parse_range_string = None
    expand_multilink_series = None

# ext4 and most Linux filesystems cap a single filename at 255 bytes.
MAX_FILENAME_BYTES = 255

# While downloading, yt-dlp appends a per-stream suffix to the base name:
# ".f<format_id>.<ext>.part", plus "-Frag<n>" for fragmented streams.
# Titles are trimmed before format selection runs, so the format id and
# extension are not yet known -- reserve room for the longest such suffix
# instead of guessing them.
FILENAME_SUFFIX_RESERVE = 32

MAX_RETRIES = 3
RETRY_DELAY = 2
MAX_CONCURRENT_WORKERS = 5
DEFAULT_CONCURRENT_WORKERS = 3
DEFAULT_CONCURRENT_FRAGMENTS = 16

_known_sniff_domains: set = {
    'flixhub.cyou', 'flixhq.to', 'aniwatchtv.to', 'hianime.to', 'hianime.dk', 'hianime.sx', 'hianime.nz', 'kaido.to',
    'cineb.rs', 'cineb.net', 'cineb.sx', 'sflix.to', 'solarmovie.pe',
    '2kmovie.art', '2kmovie.cc', '2kmovies.cc', '2kmovies.to', '2kmovie.to',
    'netout.pages.dev', 'vidout.pages.dev'
}


def fast_detect_content_type(url: str) -> Optional[str]:
    """Fast non-blocking heuristic check for content type based on URL pattern."""
    if not url:
        return None
    try:
        parsed_url = urlparse(url)
        query_params = parse_qs(parsed_url.query)
        path = (parsed_url.path or '').lower()
        if (
            '/@' in url or
            '/channel/' in path or
            '/c/' in path or
            '/user/' in path
        ):
            return 'channel'
        if (
            'list' in query_params or
            '/playlist' in path or
            '/album/' in path or
            '/sets/' in path
        ):
            return 'playlist'
        if (
            '.m3u8' in path or
            '.mpd' in path or
            any(p in query_params for p in ('ep', 'e', 'episode', 'v'))
        ):
            return 'video'
    except Exception:
        pass
    return None


_META_CACHE_LOCK = threading.RLock()
_url_info_cache: Dict[Any, Tuple[str, Dict]] = {}


def _get_impersonate_opts(cookies_from_browser: Optional[str] = None) -> Dict[str, Any]:
    """Return yt-dlp curl_cffi TLS impersonation options when available."""
    try:
        from yt_dlp.networking.impersonate import ImpersonateTarget, ImpersonateRequestHandler
        try:
            import yt_dlp.networking._curlcffi  # noqa: F401
        except Exception:
            pass
        if ImpersonateRequestHandler.__subclasses__():
            b = (cookies_from_browser or '').lower().strip()
            target_name = b if b in ('firefox', 'safari') else 'chrome'
            return {
                'impersonate': ImpersonateTarget.from_str(target_name),
                'extractor_args': {'generic': {'impersonate': [target_name]}},
            }
    except Exception:
        pass
    return {}


def _is_curl_cffi_available() -> bool:
    """Return True if curl_cffi is importable for direct TLS-impersonated HLS relay."""
    try:
        from curl_cffi import requests as _cr  # noqa: F401
        return True
    except ImportError:
        return False


class _CurlCffiHlsRelay:
    """Localhost HTTP relay that proxies HLS manifests and segments through curl_cffi (Chrome TLS)."""

    def __init__(
        self,
        stream_url: str,
        headers: Optional[Dict[str, str]] = None,
        referer: Optional[str] = None,
        cookie_file: Optional[str] = None,
        source_address: Optional[str] = None,
    ):
        import base64
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import parse_qs, urljoin, urlparse
        from curl_cffi import requests as c_requests

        try:
            from curl_cffi.curl import CurlOpt
        except Exception:
            CurlOpt = None

        self._server = None
        self._thread = None

        base_headers: Dict[str, str] = {}
        for k, v in (headers or {}).items():
            if not k or v is None:
                continue
            if k.lower() in ('host', 'content-length', 'connection', 'accept-encoding'):
                continue
            base_headers[k] = str(v)

        if referer and not any(k.lower() == 'referer' for k in base_headers):
            base_headers['Referer'] = referer
        eff_ref = referer or next((v for k, v in base_headers.items() if k.lower() == 'referer'), None)
        if eff_ref and not any(k.lower() == 'origin' for k in base_headers):
            pr = urlparse(eff_ref)
            if pr.netloc:
                base_headers['Origin'] = f"{pr.scheme or 'https'}://{pr.netloc}"

        cookie_entries = []
        if cookie_file and os.path.isfile(cookie_file):
            try:
                from http.cookiejar import MozillaCookieJar
                mjar = MozillaCookieJar(cookie_file)
                mjar.load(ignore_discard=True, ignore_expires=True)
                for c in mjar:
                    cookie_entries.append((c.name, c.value, c.domain, c.path))
            except Exception:
                pass

        curl_opts: Dict[Any, Any] = {}
        if CurlOpt is not None:
            if source_address == '0.0.0.0':
                curl_opts[CurlOpt.IPRESOLVE] = 1
            elif source_address == '::':
                curl_opts[CurlOpt.IPRESOLVE] = 2

        thread_local = threading.local()

        def _get_session():
            sess = getattr(thread_local, 'session', None)
            if sess is None:
                sess_kwargs: Dict[str, Any] = {'impersonate': 'chrome', 'max_clients': 32}
                if curl_opts:
                    sess_kwargs['curl_options'] = curl_opts
                try:
                    sess = c_requests.Session(**sess_kwargs)
                except TypeError:
                    sess_kwargs.pop('max_clients', None)
                    sess = c_requests.Session(**sess_kwargs)
                for cname, cval, cdom, cpath in cookie_entries:
                    try:
                        sess.cookies.set(cname, cval, domain=cdom, path=cpath)
                    except Exception:
                        pass
                thread_local.session = sess
            return sess

        def _b64e(u: str) -> str:
            return base64.urlsafe_b64encode(u.encode('utf-8')).decode('ascii')

        def _b64d(b: str) -> str:
            pad = '=' * ((4 - len(b) % 4) % 4)
            return base64.urlsafe_b64decode((b + pad).encode('ascii')).decode('utf-8')

        relay_port_holder = [0]

        def _rewrite_m3u8(text: str, base_u: str) -> str:
            port = relay_port_holder[0]

            def _proxy_uri(raw_uri: str) -> str:
                abs_u = urljoin(base_u, raw_uri.strip())
                ext = 'stream.m3u8' if '.m3u8' in urlparse(abs_u).path.lower() else 'seg'
                return f"http://127.0.0.1:{port}/hls/{ext}?u={_b64e(abs_u)}"

            out_lines = []
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped:
                    out_lines.append(line)
                elif stripped.startswith('#'):
                    if 'URI="' in line:
                        line = re.sub(r'URI="([^"]+)"', lambda m: f'URI="{_proxy_uri(m.group(1))}"', line)
                    out_lines.append(line)
                else:
                    out_lines.append(_proxy_uri(stripped))
            return '\n'.join(out_lines) + ('\n' if text.endswith('\n') else '')

        class _RelayHandler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, format, *args):
                return

            def do_GET(self):
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                b64_u = (qs.get('u') or [None])[0]
                if not b64_u:
                    self.send_error(400, 'Missing u parameter')
                    return
                try:
                    target_u = _b64d(b64_u)
                except Exception:
                    self.send_error(400, 'Invalid u parameter')
                    return

                try:
                    sess = _get_session()
                    resp = sess.get(
                        target_u,
                        headers=base_headers,
                        allow_redirects=True,
                        timeout=25,
                    )
                except Exception as exc:
                    body = str(exc).encode('utf-8', errors='replace')
                    self.send_response(502)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                ctype = (resp.headers.get('content-type') or 'application/octet-stream').split(';')[0].strip()
                final_u = str(resp.url or target_u)
                body = resp.content or b''

                if resp.status_code in (200, 206):
                    is_m3u8 = (
                        'mpegurl' in ctype.lower()
                        or '.m3u8' in urlparse(final_u).path.lower()
                        or body.lstrip().startswith(b'#EXTM3U')
                    )
                    if is_m3u8:
                        rewritten = _rewrite_m3u8(body.decode('utf-8', errors='replace'), final_u)
                        body = rewritten.encode('utf-8')
                        ctype = 'application/vnd.apple.mpegurl'

                self.send_response(resp.status_code)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class _ThreadedServer(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = _ThreadedServer(('127.0.0.1', 0), _RelayHandler)
        relay_port_holder[0] = self._server.server_address[1]
        self.root_url = f"http://127.0.0.1:{relay_port_holder[0]}/hls/master.m3u8?u={_b64e(stream_url)}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name='CurlCffiHlsRelay')
        self._thread.start()

    def close(self):
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
            try:
                self._server.server_close()
            except Exception:
                pass
            self._server = None


def _make_cache_key(
    url: str,
    cookie_opts: Optional[Dict] = None,
    extra_opts: Optional[Dict] = None
) -> Any:
    """Build a deterministic hashable cache key for URL metadata lookups."""
    if not cookie_opts and not extra_opts:
        return url

    def _freeze(obj):
        if isinstance(obj, dict):
            return tuple(sorted((k, _freeze(v)) for k, v in obj.items()))
        if isinstance(obj, (list, tuple)):
            return tuple(_freeze(x) for x in obj)
        return obj

    return (url, _freeze(cookie_opts), _freeze(extra_opts))


class _QuietLogger:
    def debug(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


def get_url_info(
    url: str,
    cookie_opts: Optional[Dict] = None,
    extra_opts: Optional[Dict] = None
) -> Tuple[str, Dict]:
    """
    Get URL information with caching to avoid duplicate yt-dlp calls.
    Returns (content_type, info_dict) for efficient reuse.
    """
    cache_key = _make_cache_key(url, cookie_opts, extra_opts)
    with _META_CACHE_LOCK:
        if cache_key in _url_info_cache:
            return _url_info_cache[cache_key]

    def _heuristic_type() -> str:
        parsed_url = urlparse(url)
        query_params = parse_qs(parsed_url.query)
        if '/@' in url or '/channel/' in url or '/c/' in url or '/user/' in url:
            return 'channel'
        if 'list' in query_params or '/playlist' in url or '/album/' in url or '/sets/' in url:
            return 'playlist'
        return 'video'

    try:
        ydl_opts = {
            'quiet': True,
            'extract_flat': True,
            'no_warnings': True,
            'skip_download': True,
            'playlist_items': '1',
            'socket_timeout': 15,
            'remote_components': ['ejs:github'],
            'logger': _QuietLogger(),
        }
        ydl_opts.update(_get_impersonate_opts())

        if cookie_opts:
            ydl_opts.update(cookie_opts)
        if extra_opts:
            ydl_opts.update(extra_opts)

        with YoutubeDL(ydl_opts) as ydl:
            video_info = ydl.extract_info(url, download=False)

            if video_info is None:
                return _heuristic_type(), {}

            content_type = video_info.get('_type', 'video')

            if content_type in ('playlist', 'multi_video'):
                if video_info.get('uploader_id') and _heuristic_type() == 'channel':
                    result = 'channel', video_info
                else:
                    result = 'playlist', video_info
            else:
                result = content_type, video_info

            with _META_CACHE_LOCK:
                _url_info_cache[cache_key] = result
            return result

    except Exception:
        # Do not cache failed lookups so transient timeouts/blocks can recover on retry
        return _heuristic_type(), {}


def get_content_type(
    url: str,
    cookie_opts: Optional[Dict] = None,
    extra_opts: Optional[Dict] = None
) -> str:
    """
    Get the content type of a video URL.

    Args:
        url (str): Video URL to analyze
        cookie_opts (dict, optional): Cookie options for yt-dlp
        extra_opts (dict, optional): Extra options for yt-dlp (e.g. referer, headers)

    Returns:
        str: 'video', 'playlist', or 'channel'
    """

    content_type, _ = get_url_info(url, cookie_opts, extra_opts)
    return content_type


def identify_url_metadata(
    url: str,
    cookie_opts: Optional[Dict] = None,
    extra_opts: Optional[Dict] = None,
) -> Dict[str, Any]:
    """
    Identify title, poster thumbnail, duration, uploader, and content type for
    ANY URL — both native yt-dlp platforms (YouTube, Vimeo, TikTok) and
    streaming portals / direct stream manifests where extract_flat returns empty.
    """
    if not url or not isinstance(url, str):
        return {"success": False}

    clean_url = url[0] if isinstance(url, tuple) else url.strip()
    parsed = urlparse(clean_url)
    domain = (parsed.netloc or "").split(":")[0].lower()

    # 1. Direct stream manifest / media file identification
    if _is_stream_manifest_url(clean_url) or any(
        parsed.path.lower().endswith(ext) for ext in (".mp4", ".mkv", ".webm", ".m4v", ".mp3", ".m4a")
    ):
        fname = os.path.basename(parsed.path.rstrip("/")) or "Direct Media Stream"
        stem = os.path.splitext(fname)[0].replace("_", " ").replace("-", " ").strip() or "Stream Media"
        return {
            "success": True,
            "title": stem,
            "thumbnail": None,
            "duration": None,
            "uploader": domain or "DIRECT STREAM",
            "content_type": "stream",
            "formats": [],
        }

    # 2. Fast Netout / Vidout TMDB identification
    if any(k in domain for k in ("netout", "vidout", "watchout")):
        try:
            from stream_sniffer import _resolve_netout_stream
            net_info = _resolve_netout_stream(clean_url)
            if net_info and net_info.get("title"):
                return {
                    "success": True,
                    "title": net_info["title"],
                    "thumbnail": None,
                    "duration": None,
                    "uploader": domain.upper(),
                    "content_type": "video",
                    "formats": [],
                    "stream_url": net_info.get("stream_url"),
                }
        except Exception:
            pass

    # 3. Try yt-dlp get_url_info (works for YouTube, Vimeo, playlists, channels, etc.)
    content_type, info = get_url_info(clean_url, cookie_opts, extra_opts)
    if isinstance(info, dict) and info.get("title"):
        thumb = info.get("thumbnail")
        if not thumb and isinstance(info.get("thumbnails"), list) and info["thumbnails"]:
            thumb = info["thumbnails"][-1].get("url")
        return {
            "success": True,
            "title": info.get("title"),
            "thumbnail": thumb,
            "duration": info.get("duration"),
            "uploader": info.get("uploader") or info.get("channel") or info.get("extractor_key") or domain,
            "content_type": content_type,
            "formats": info.get("formats") or [],
        }

    # 4. Generic webpage fallback via curl_cffi HTML metadata (zero browser launch)
    try:
        from curl_cffi import requests as c_requests
        import html as html_lib
        hdrs = dict((extra_opts or {}).get("http_headers") or {})
        if (extra_opts or {}).get("referer") and not any(k.lower() == "referer" for k in hdrs):
            hdrs["Referer"] = extra_opts["referer"]
        r = c_requests.get(clean_url, headers=hdrs, impersonate="chrome", timeout=8.0, allow_redirects=True)
        if r.status_code == 200 and r.text:
            raw_html = r.text
            title = None
            thumb = None
            m_og_t = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:title|twitter:title)["\'][^>]+content=["\']([^"\']+)["\']', raw_html, re.I)
            if m_og_t:
                title = html_lib.unescape(m_og_t.group(1).strip())
            if not title:
                m_t = re.search(r'<title[^>]*>(.*?)</title>', raw_html, re.I | re.S)
                if m_t:
                    title = html_lib.unescape(m_t.group(1).strip())
            if title:
                try:
                    from stream_sniffer import clean_page_title
                    title = clean_page_title(title)
                except Exception:
                    pass
            m_og_img = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']', raw_html, re.I)
            if m_og_img:
                from urllib.parse import urljoin
                thumb = urljoin(clean_url, html_lib.unescape(m_og_img.group(1).strip()))
            if title and title.lower() not in ("just a moment", "just a moment...", "quick check", "attention required"):
                return {
                    "success": True,
                    "title": title,
                    "thumbnail": thumb,
                    "duration": None,
                    "uploader": domain or "WEB",
                    "content_type": content_type or "video",
                    "formats": [],
                }
    except Exception:
        pass

    return {"success": False}


def count_archived_entries(url: str, ydl: YoutubeDL) -> int:
    """
    Count how many entries of a playlist or channel are already in
    the download archive.

    yt-dlp omits archived entries from its results entirely, so a
    fully-downloaded playlist is indistinguishable from an empty one
    by entry count alone. This probe tells them apart.

    Args:
        url (str): Playlist or channel URL to enumerate
        ydl (YoutubeDL): Downloader holding the loaded archive

    Returns:
        int: Number of entries already recorded in the archive
    """

    probe_options = {
        'quiet': True,
        'no_warnings': True,
        'extract_flat': True,
        'skip_download': True,
        'logger': _QuietLogger(),
    }

    try:
        with YoutubeDL(probe_options) as probe:
            info = probe.extract_info(url, download=False)

    except Exception:
        return 0

    entries = (info or {}).get('entries') or []

    return sum(
        1 for entry in entries
        if entry and ydl.in_download_archive(entry)
    )


def truncate_to_bytes(text: str, max_bytes: int) -> str:
    """
    Shorten text to at most max_bytes UTF-8 bytes without splitting a
    multi-byte character.

    Args:
        text (str): Text to shorten
        max_bytes (int): Maximum length in bytes

    Returns:
        str: The shortened text
    """

    if max_bytes <= 0:
        return ''

    encoded = text.encode('utf-8')

    if len(encoded) <= max_bytes:
        return text

    return encoded[:max_bytes].decode('utf-8', errors='ignore').rstrip()


class FilenameLengthLimiter(PostProcessor):
    """
    Shorten over-long titles before download so the resulting filename
    fits within MAX_FILENAME_BYTES.

    Asks yt-dlp what it would name the file rather than re-deriving the
    output template, so the templates in download_single_video remain the
    single source of truth for naming.
    """

    def __init__(self, thread_id: int = 0):
        super().__init__(None)
        self._thread_id = thread_id

    def _base_bytes(self, info: Dict) -> int:
        """Byte length of the planned filename, excluding its extension."""

        planned = self._downloader.prepare_filename(info)
        base = os.path.splitext(os.path.basename(planned))[0]

        return len(base.encode('utf-8'))

    def _effective_budget(self, info: Dict) -> int:
        """Compute filename byte budget respecting both MAX_FILENAME_BYTES and Windows MAX_PATH."""
        budget = MAX_FILENAME_BYTES - FILENAME_SUFFIX_RESERVE
        if os.name == 'nt':
            try:
                planned = self._downloader.prepare_filename(info)
                dir_len = len(os.path.abspath(os.path.dirname(planned)))
                # Reserve space for path separator, extension, and .part-FragXXXX / .sub_muxing.mp4
                win_budget = 250 - dir_len - 25
                if win_budget > 24:
                    budget = min(budget, win_budget)
            except Exception:
                pass
        return max(24, budget)

    def run(self, info: Dict) -> Tuple[List[str], Dict]:

        original = info.get('title')

        if not original:
            return [], info

        budget = self._effective_budget(info)

        # Sanitising a title can change its byte length, so converge
        # instead of trusting a single calculation.
        for _ in range(5):

            over = self._base_bytes(info) - budget

            if over <= 0:
                break

            current = info['title']

            shortened = truncate_to_bytes(
                current,
                len(current.encode('utf-8')) - over
            )

            if not shortened:
                # The prefix and id alone fill the budget
                info['title'] = str(info.get('id', 'video'))
                break

            if shortened == current:
                break

            info['title'] = shortened

        if info['title'] == original:
            return [], info

        print(
            f"✂️  [Thread {self._thread_id}] "
            f"Title too long for a {MAX_FILENAME_BYTES}-byte filename, "
            f"shortened to: {info['title']}"
        )

        return [], info


def extract_video_id(url: str) -> Optional[str]:
    """
    Pull the video or media id out of a URL without a network request.

    Used when a lookup has already failed and the URL is all that is left
    to identify the video by, such as when checking the download archive.

    Args:
        url (str): Media URL

    Returns:
        Optional[str]: The video id, or None if the URL carries none
    """

    parsed = urlparse(url)
    netloc = parsed.netloc.lower()

    if 'youtu.be' in netloc:
        return parsed.path.lstrip('/').split('/')[0] or None

    if 'youtube.com' in netloc:
        query_id = parse_qs(parsed.query).get('v', [None])[0]

        if query_id:
            return query_id

        match = re.match(
            r'/(?:shorts|embed|live|v)/([^/?#]+)',
            parsed.path
        )

        return match.group(1) if match else None

    # Other common video platforms
    if 'vimeo.com' in netloc:
        match = re.search(r'/(\d+)', parsed.path)
        return match.group(1) if match else None

    if 'twitter.com' in netloc or 'x.com' in netloc:
        match = re.search(r'/status/(\d+)', parsed.path)
        return match.group(1) if match else None

    if 'tiktok.com' in netloc:
        match = re.search(r'/video/(\d+)', parsed.path)
        return match.group(1) if match else None

    if 'instagram.com' in netloc:
        match = re.search(r'/(?:reel|p|tv)/([^/?#]+)', parsed.path)
        return match.group(1) if match else None

    # Generic fallback: if path has a filename like file_name.mp4 or ID segment
    path_clean = parsed.path.rstrip('/')
    if path_clean:
        last_segment = path_clean.split('/')[-1]
        if last_segment and not last_segment.startswith(('@', 'channel', 'user')):
            name, _ext = os.path.splitext(last_segment)
            if name:
                return name

    return None


def parse_curl_command(curl_cmd: str) -> Tuple[Optional[str], Dict[str, str]]:
    """
    Parse a cURL command copied from browser DevTools (Network tab -> Copy as cURL).
    Extracts the target URL and any request headers (Referer, Origin, Cookie, etc.).

    Args:
        curl_cmd (str): Raw cURL command string

    Returns:
        Tuple[Optional[str], Dict[str, str]]: (target_url, headers_dict)
    """

    stripped = curl_cmd.strip()
    if not stripped.lower().startswith(('curl ', 'curl.exe ', 'curl\n', 'curl\r\n')):
        return None, {}

    clean_cmd = re.sub(r'[\\^]\r?\n', ' ', stripped)
    # Unescape Windows DevTools "Copy as cURL (cmd)" caret-escaped tokens (^", ^&, ^(, ^), ^\^")
    if '^"' in clean_cmd:
        clean_cmd = clean_cmd.replace('^\\^"', '\\"')
        clean_cmd = clean_cmd.replace('^"', '"')
        clean_cmd = re.sub(r'\^([&()|<>%^])', r'\1', clean_cmd)
    try:
        tokens = shlex.split(clean_cmd, posix=True)
    except Exception:
        tokens = clean_cmd.split()

    url = None
    headers = {}
    i = 0
    while i < len(tokens):
        token = tokens[i].strip('\'"')
        if token in ('-H', '--header') and i + 1 < len(tokens):
            header_val = tokens[i + 1].strip('\'"').replace('\\"', '"')
            if ':' in header_val:
                k, v = header_val.split(':', 1)
                headers[k.strip()] = v.strip()
            i += 2
            continue
        elif token in ('-e', '--referer') and i + 1 < len(tokens):
            headers['Referer'] = tokens[i + 1].strip('\'"')
            i += 2
            continue
        elif token in ('-b', '--cookie') and i + 1 < len(tokens):
            headers['Cookie'] = tokens[i + 1].strip('\'"')
            i += 2
            continue
        elif token == '--url' and i + 1 < len(tokens):
            url = tokens[i + 1].strip('\'"')
            i += 2
            continue
        elif token.startswith(('http://', 'https://')) and not url:
            url = token
        i += 1

    return url, headers


def parse_multiple_urls(input_string: str, quiet: bool = False) -> List[str]:
    """
    Parse multiple URLs from input string separated by commas,
    spaces, newlines, or mixed formats. Supports URLs from any
    video platform (YouTube, Vimeo, TikTok, Twitter/X, Instagram, etc.).

    Args:
        input_string (str): String containing one or more URLs
        quiet (bool): If True, suppress warnings for invalid entries

    Returns:
        List[str]: List of cleaned URLs
    """

    urls = re.split(r'[,\s\n\t]+', input_string.strip())
    urls = [url.strip() for url in urls if url.strip()]

    valid_urls = []
    invalid_count = 0

    for url in urls:
        # Normalize URL if missing scheme
        clean_url = url
        if not re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*://', url):
            if '.' in url and not url.startswith('.'):
                clean_url = f'https://{url}'

        parsed = urlparse(clean_url)
        # Check if URL has a valid scheme and valid domain/host
        if (
            parsed.scheme in ('http', 'https') and
            parsed.netloc and
            ('.' in parsed.netloc or parsed.netloc.split(':')[0] == 'localhost')
        ):
            valid_urls.append(clean_url)

        elif url:
            if not quiet:
                print(f"⚠️  Skipping invalid URL: {url}")
            invalid_count += 1

    if invalid_count > 0 and not quiet:
        print(
            f"💡 Found {len(valid_urls)} valid URL(s), "
            f"skipped {invalid_count} invalid entries"
        )

    return valid_urls


# Cache for fully extracted yt-dlp info dictionaries to eliminate duplicate queries
_full_info_cache: Dict[str, Dict[str, Any]] = {}


def get_resolution_label(height: int, width: Optional[int] = None) -> Tuple[str, str, str, int]:
    """
    Given a video stream height (and optional width), returns:
      (display_label, category_name, short_tag, target_max_res)
    Handles standard (16:9) and widescreen theatrical aspect ratios (e.g. 1920x804, 1280x536).
    Examples:
      4320 -> ("8K (4320p)", "8K", "8k", 4320)
      2160 -> ("4K (2160p)", "4K", "4k", 2160)
      1440 -> ("2K (1440p)", "2K", "2k", 1440)
      1080 -> ("1080p (Full HD)", "Full HD", "1080p", 1080)
      720  -> ("720p (HD)", "HD", "720p", 720)
      480  -> ("480p (SD)", "SD", "480p", 480)
      360  -> ("360p", "360p", "360p", 360)
      240  -> ("240p", "240p", "240p", 240)
      144  -> ("144p", "144p", "144p", 144)
    """
    w = width or 0
    if height >= 4000 or w >= 7000:
        return f"8K ({height}p)", "8K", "8k", 4320
    elif height >= 2000 or w >= 3600:
        return f"4K ({height}p)", "4K", "4k", 2160
    elif height >= 1400 or w >= 2500:
        return f"2K ({height}p)", "2K", "2k", 1440
    elif height >= 1000 or w >= 1900:
        return "1080p (Full HD)", "Full HD", "1080p", 1080
    elif height >= 700 or w >= 1200:
        return "720p (HD)", "HD", "720p", 720
    elif height >= 450 or w >= 800:
        return "480p (SD)", "SD", "480p", 480
    elif height >= 350 or w >= 600:
        return "360p", "360p", "360p", 360
    elif height >= 230 or w >= 400:
        return "240p", "240p", "240p", 240
    else:
        return f"{height}p", f"{height}p", f"{height}p", height


def _parse_hls_manifest_qualities(
    manifest_text: str,
    duration: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Parse master HLS #EXT-X-STREAM-INF lines directly into quality dictionaries."""
    if not manifest_text or "#EXT-X-STREAM-INF" not in manifest_text:
        return []
    height_map: Dict[int, List[Dict[str, Any]]] = {}
    for line in manifest_text.splitlines():
        line = line.strip()
        if not line.upper().startswith("#EXT-X-STREAM-INF:"):
            continue
        m_res = re.search(r'RESOLUTION=(\d+)x(\d+)', line, re.I)
        if not m_res:
            continue
        w = int(m_res.group(1))
        h = int(m_res.group(2))
        if h < 144:
            continue
        m_bw = re.search(r'BANDWIDTH=(\d+)', line, re.I)
        m_fps = re.search(r'FRAME-RATE=([\d.]+)', line, re.I)
        bw = int(m_bw.group(1)) if m_bw else 0
        fps = float(m_fps.group(1)) if m_fps else 0.0
        height_map.setdefault(h, []).append({"width": w, "bw": bw, "fps": fps})

    results: List[Dict[str, Any]] = []
    for h in sorted(height_map.keys(), reverse=True):
        entries = height_map[h]
        max_w = max((e["width"] for e in entries), default=0)
        max_bw = max((e["bw"] for e in entries), default=0)
        max_fps = max((e["fps"] for e in entries), default=0.0)
        tot_size = int((max_bw / 8.0) * duration) if (max_bw and duration) else 0
        label, category, short_tag, target_max_res = get_resolution_label(h, max_w)
        results.append({
            'height': h,
            'width': max_w if max_w > 0 else None,
            'label': label,
            'category': category,
            'short_tag': short_tag,
            'target_max_res': target_max_res,
            'fps': max_fps if max_fps > 0 else None,
            'filesize': tot_size if tot_size > 0 else None,
        })
    return results


def probe_available_video_qualities(
    url: str,
    cookie_file: Optional[str] = None,
    cookies_from_browser: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    timeout: float = 12.0,
    audio_pref: str = "sub",
) -> List[Dict[str, Any]]:
    """
    Probe the video URL with yt-dlp (and universal headless browser sniffer if needed)
    to extract the actual available video qualities/resolutions.
    Returns a sorted list of available qualities (highest to lowest), each with:
      - 'height': int
      - 'width': Optional[int]
      - 'label': str (e.g. '4K (2160p)', '1080p (Full HD)', '720p (HD)')
      - 'category': str
      - 'short_tag': str
      - 'target_max_res': int
      - 'fps': Optional[int]
      - 'filesize': Optional[int] (estimated total file size in bytes)
    """
    if not url:
        return []

    clean_url = url[0] if isinstance(url, tuple) else url
    domain = (urlparse(clean_url).netloc or '').split(':')[0].lower()

    info = _full_info_cache.get(clean_url)

    # Check if this is a known movie/anime/streaming portal requiring stream interception
    is_streaming_portal = (
        domain in _known_sniff_domains or
        any(k in domain for k in ('flixhub', 'flixhq', '2kmovie', 'aniwatch', 'hianime', 'cineb', 'sflix', 'solarmovie', 'fmovies', 'bflix', 'netout', 'vidout', 'watchout'))
    )

    sniffed = None
    sniff_attempted = False
    direct_manifest_qualities: List[Dict[str, Any]] = []

    def _inspect_sniffed_qualities(sniff_res: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        nonlocal direct_manifest_qualities
        stream_u = sniff_res.get('stream_url')
        if not stream_u:
            return None
        if sniff_res.get('manifest_text'):
            direct_manifest_qualities = _parse_hls_manifest_qualities(sniff_res['manifest_text'])
        sniff_cookie_file = None
        if not cookie_file and sniff_res.get('cookies'):
            sniff_cookie_file = _export_sniffer_cookies_to_file(sniff_res['cookies'])
        eff_cookie_file = cookie_file or sniff_cookie_file
        from stream_sniffer import get_token_ip_version
        ip_ver = sniff_res.get('ip_version') or get_token_ip_version(stream_u)
        stream_source_address = '0.0.0.0' if ip_ver == 4 else ('::' if ip_ver == 6 else None)

        base_opts = {
            'quiet': True,
            'skip_download': True,
            'no_warnings': True,
            'extract_flat': False,
            'socket_timeout': timeout,
            'logger': _QuietLogger(),
            'hls_prefer_native': True,
        }
        if stream_source_address:
            base_opts['source_address'] = stream_source_address
        ydl_opts_stream = _build_sniffed_ydl_opts(
            sniff_res,
            base_opts,
            custom_headers=custom_headers,
            cookie_file=eff_cookie_file,
        )
        try:
            with YoutubeDL(ydl_opts_stream) as ydl_s:
                _attach_stream_query_forwarder(ydl_s, stream_u)
                extracted = ydl_s.extract_info(stream_u, download=False)
                if extracted:
                    with _META_CACHE_LOCK:
                        _full_info_cache[clean_url] = extracted
                    return extracted
        except Exception as se:
            # Fallback: fetch master manifest via curl_cffi with referer/origin if yt-dlp hit 403/timeout
            if not direct_manifest_qualities:
                try:
                    from curl_cffi import requests as c_requests
                    ref_u = sniff_res.get('referer')
                    fb_hdrs: Dict[str, str] = {}
                    if ref_u:
                        fb_hdrs['Referer'] = ref_u
                        pr = urlparse(ref_u)
                        if pr.netloc:
                            fb_hdrs['Origin'] = f"{pr.scheme or 'https'}://{pr.netloc}"
                    rm = c_requests.get(stream_u, headers=fb_hdrs, impersonate='chrome', timeout=min(8.0, float(timeout)), allow_redirects=True)
                    if rm.status_code == 200 and '#EXT-X-STREAM-INF' in (rm.text or ''):
                        direct_manifest_qualities = _parse_hls_manifest_qualities(rm.text)
                except Exception:
                    pass
            if not direct_manifest_qualities:
                safe_print(f"⚠️ Stream quality probe failed: {se}")
        finally:
            if sniff_cookie_file and os.path.exists(sniff_cookie_file):
                try:
                    os.remove(sniff_cookie_file)
                except OSError:
                    pass
        return None

    if not info and is_streaming_portal and is_sniffer_available():
        with _STREAM_CACHE_LOCK:
            if clean_url in _STREAM_CACHE:
                sniffed = _STREAM_CACHE[clean_url]

        if not sniffed:
            sniff_attempted = True
            safe_print(
                f"\n🤖 Streaming portal detected ('{domain}').\n"
                f"   Intercepting stream qualities (.m3u8/.mpd)..."
            )
            try:
                from stream_sniffer import sniff_stream
                sniff_kwargs: Dict[str, Any] = {"timeout": 35.0}
                if cookie_file:
                    sniff_kwargs["cookie_file"] = cookie_file
                if referer:
                    sniff_kwargs["referer"] = referer
                if custom_headers:
                    sniff_kwargs["custom_headers"] = custom_headers
                if audio_pref and audio_pref != "sub":
                    sniff_kwargs["audio_pref"] = audio_pref
                sniffed = sniff_stream(clean_url, **sniff_kwargs)
                if sniffed and sniffed.get('stream_url'):
                    sniffed['_cached_at'] = time.monotonic()
                    with _STREAM_CACHE_LOCK:
                        _STREAM_CACHE[clean_url] = sniffed
                    if domain:
                        _known_sniff_domains.add(domain)
            except Exception as se:
                safe_print(f"⚠️ Stream sniffing failed: {se}")

    if not info and sniffed and sniffed.get('stream_url'):
        info = _inspect_sniffed_qualities(sniffed)
        if not info and direct_manifest_qualities:
            return direct_manifest_qualities

    if not info and not direct_manifest_qualities:
        try:
            ydl_opts = {
                'quiet': True,
                'skip_download': True,
                'no_warnings': True,
                'extract_flat': False,
                'playlist_items': '1',
                'socket_timeout': timeout,
                'logger': _QuietLogger(),
            }
            ydl_opts.update(_get_impersonate_opts(cookies_from_browser))
            if cookie_file and os.path.isfile(cookie_file):
                ydl_opts['cookiefile'] = cookie_file
            elif cookies_from_browser:
                ydl_opts['cookiesfrombrowser'] = (cookies_from_browser,)
            if referer:
                ydl_opts['referer'] = referer
            if custom_headers:
                ydl_opts['http_headers'] = custom_headers

            with YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(clean_url, download=False)
                if info:
                    with _META_CACHE_LOCK:
                        _full_info_cache[clean_url] = info
        except Exception as error:
            err_msg = str(error)
            # Sniff fallback for newly encountered streaming sites where extractor failed (avoid duplicate sniff)
            if not sniff_attempted and any(k in err_msg.lower() for k in ("unsupported url", "extractor", "unable to extract", "403", "cloudflare")) and is_sniffer_available():
                safe_print(
                    f"\n🤖 Streaming portal detected ('{domain}').\n"
                    f"   Intercepting video stream (.m3u8/.mpd)..."
                )
                try:
                    from stream_sniffer import sniff_stream
                    with _STREAM_CACHE_LOCK:
                        sniffed = _STREAM_CACHE.get(clean_url)
                    if not sniffed:
                        sniff_kwargs = {"timeout": 35.0}
                        if cookie_file:
                            sniff_kwargs["cookie_file"] = cookie_file
                        if referer:
                            sniff_kwargs["referer"] = referer
                        if custom_headers:
                            sniff_kwargs["custom_headers"] = custom_headers
                        if audio_pref and audio_pref != "sub":
                            sniff_kwargs["audio_pref"] = audio_pref
                        sniffed = sniff_stream(clean_url, **sniff_kwargs)
                        if sniffed and sniffed.get('stream_url'):
                            sniffed['_cached_at'] = time.monotonic()
                            with _STREAM_CACHE_LOCK:
                                _STREAM_CACHE[clean_url] = sniffed
                            if domain:
                                with _META_CACHE_LOCK:
                                    _known_sniff_domains.add(domain)
                    if sniffed and sniffed.get('stream_url'):
                        info = _inspect_sniffed_qualities(sniffed)
                        if not info and direct_manifest_qualities:
                            return direct_manifest_qualities
                except Exception as se:
                    safe_print(f"⚠️ Stream sniffing failed: {se}")

    if not info:
        return direct_manifest_qualities

    if info.get('_type') in ('playlist', 'multi_video'):
        entries = list(info.get('entries') or [])
        if entries and entries[0]:
            info = entries[0]

    formats = info.get('formats') or []
    duration = info.get('duration')

    # Best audio stream size for combining separate streams
    a_fmts = [f for f in formats if f.get('vcodec') == 'none' and f.get('acodec') not in (None, 'none')]
    best_a_size = 0
    if a_fmts:
        best_a = a_fmts[-1]
        best_a_size = best_a.get('filesize') or best_a.get('filesize_approx') or 0
        if not best_a_size and duration and (best_a.get('abr') or best_a.get('tbr')):
            best_a_size = int(((best_a.get('abr') or best_a.get('tbr')) * 1000 / 8) * duration)

    video_fmts = []
    for f in formats:
        # Exclude audio-only streams without video dimensions
        if f.get('vcodec') == 'none' and not f.get('height') and not f.get('resolution'):
            continue
        if f.get('format_note') == 'storyboard' or f.get('protocol') == 'mhtml':
            continue
        h = f.get('height')
        w = f.get('width')
        if not h and f.get('resolution'):
            res_str = str(f.get('resolution'))
            m = re.search(r'(\d+)x(\d+)', res_str)
            if m:
                w = int(m.group(1))
                h = int(m.group(2))
            else:
                m2 = re.search(r'(\d+)p', res_str)
                if m2:
                    h = int(m2.group(1))
        if h and h >= 144:
            video_fmts.append((h, w or 0, f))

    # Fallback for direct single stream files (.mp4/.mkv without formats list)
    if not video_fmts and info.get('height') and info.get('height') >= 144:
        video_fmts.append((info['height'], info.get('width') or 0, info))

    if not video_fmts:
        return []

    height_map = {}
    for h, w, f in video_fmts:
        if h not in height_map:
            height_map[h] = []
        height_map[h].append(f)

    results = []
    for h in sorted(height_map.keys(), reverse=True):
        fmts_at_h = height_map[h]
        max_fps = max([f.get('fps') or 0 for f in fmts_at_h], default=0)
        max_w = max([f.get('width') or 0 for f in fmts_at_h], default=0)

        # Estimate size
        sizes = [f.get('filesize') or f.get('filesize_approx') or 0 for f in fmts_at_h]
        max_v_size = max(sizes, default=0)
        if not max_v_size and duration:
            tbrs = [f.get('tbr') or f.get('vbr') or 0 for f in fmts_at_h]
            max_tbr = max(tbrs, default=0)
            if max_tbr:
                max_v_size = int((max_tbr * 1000 / 8) * duration)

        tot_size = (max_v_size + best_a_size) if max_v_size else 0

        label, category, short_tag, target_max_res = get_resolution_label(h, max_w)
        results.append({
            'height': h,
            'width': max_w if max_w > 0 else None,
            'label': label,
            'category': category,
            'short_tag': short_tag,
            'target_max_res': target_max_res,
            'fps': max_fps if max_fps > 0 else None,
            'filesize': tot_size if tot_size > 0 else None
        })

    return results


def select_quality_from_choice(
    user_input: str,
    available_qualities: List[Dict[str, Any]]
) -> Tuple[Dict[str, Any], str]:
    """
    Resolves user selection against a list of available quality dictionaries.
    Returns (selected_quality_dict, match_reason).
    Supports numbers (1, 2, ...), empty string (default/highest), or keywords (4k, 2k, 1080, HD, 720, 480, etc.).
    """
    if not available_qualities:
        return {'height': None, 'label': 'Best available quality', 'target_max_res': None}, 'fallback'

    c = str(user_input or '').strip().lower()
    if not c or c in ('1', 'default', 'best', 'highest'):
        return available_qualities[0], 'default'

    if c.isdigit():
        idx = int(c)
        if 1 <= idx <= len(available_qualities):
            return available_qualities[idx - 1], 'number'

    alias_targets = {
        '8k': 4320, '4320': 4320, '4320p': 4320,
        '4k': 2160, '2160': 2160, '2160p': 2160, 'uhd': 2160, 'ultra hd': 2160, 'ultrahd': 2160,
        '2k': 1440, '1440': 1440, '1440p': 1440, 'qhd': 1440,
        '1080': 1080, '1080p': 1080, 'fhd': 1080, 'full hd': 1080, 'fullhd': 1080,
        '720': 720, '720p': 720,
        '480': 480, '480p': 480, 'sd': 480,
        '360': 360, '360p': 360,
        '240': 240, '240p': 240,
        '144': 144, '144p': 144,
    }

    if c in ('hd', 'high definition'):
        # For 'hd', prefer 1080p tier if available, else 720p tier
        for q in available_qualities:
            qh = q.get('target_max_res') or q.get('height') or 0
            qw = q.get('width') or 0
            if 1000 <= qh <= 1200 or qw >= 1900:
                return q, 'alias'
        for q in available_qualities:
            qh = q.get('target_max_res') or q.get('height') or 0
            qw = q.get('width') or 0
            if 700 <= qh <= 900 or qw >= 1200:
                return q, 'alias'

    # Match by short_tag, category, or label
    for q in available_qualities:
        tag = (q.get('short_tag') or '').lower()
        cat = (q.get('category') or '').lower()
        lbl = (q.get('label') or '').lower()
        if c in (tag, cat) or c in lbl or (tag in c and len(tag) > 2):
            return q, 'alias'

    if c in alias_targets:
        target_h = alias_targets[c]
        # Match target_max_res or height
        for q in available_qualities:
            if q.get('target_max_res') == target_h or q.get('height') == target_h:
                return q, 'alias'
        # Range bucket match by target_h or width
        for q in available_qualities:
            qh = q.get('target_max_res') or q.get('height') or 0
            qw = q.get('width') or 0
            if target_h >= 2000 and (qh >= 2000 or qw >= 3600):
                return q, 'alias'
            elif 1300 <= target_h < 2000 and (1300 <= qh < 2000 or 2500 <= qw < 3600):
                return q, 'alias'
            elif 1000 <= target_h < 1300 and (1000 <= qh < 1300 or 1900 <= qw < 2500):
                return q, 'alias'
            elif 650 <= target_h < 1000 and (650 <= qh < 1000 or 1200 <= qw < 1900):
                return q, 'alias'
            elif 400 <= target_h < 650 and (400 <= qh < 650 or 800 <= qw < 1200):
                return q, 'alias'
            elif 300 <= target_h < 400 and (300 <= qh < 400 or 600 <= qw < 800):
                return q, 'alias'
        return available_qualities[0], f'unavailable_{c}'

    return available_qualities[0], 'unrecognised'


def _merge_headers_ci(
    captured_headers: Optional[Dict[str, str]],
    custom_headers: Optional[Dict[str, str]] = None,
    drop_cookie_header: bool = False,
) -> Dict[str, str]:
    """
    Merge captured stream headers with user/custom headers case-insensitively.
    Preserves auth/session/origin/referer/user-agent headers while stripping hop-by-hop headers.
    """
    hop_by_hop = {
        'host', 'content-length', 'connection', 'keep-alive',
        'proxy-authenticate', 'proxy-authorization', 'te', 'trailers',
        'transfer-encoding', 'upgrade', 'accept-encoding',
    }
    if drop_cookie_header:
        hop_by_hop.add('cookie')

    merged: Dict[str, str] = {}
    seen_lower: set = set()

    if custom_headers:
        for k, v in custom_headers.items():
            kl = k.lower()
            if kl in hop_by_hop or not v:
                continue
            merged[k] = v
            seen_lower.add(kl)

    if captured_headers:
        for k, v in captured_headers.items():
            kl = k.lower()
            if kl in hop_by_hop or kl in seen_lower or not v:
                continue
            val = v
            if kl == 'user-agent' and 'HeadlessChrome/' in val:
                val = val.replace('HeadlessChrome/', 'Chrome/')
            elif kl == 'sec-ch-ua' and 'HeadlessChrome' in val:
                val = val.replace('HeadlessChrome', 'Google Chrome')
            merged[k] = val
            seen_lower.add(kl)

    return merged


def _export_sniffer_cookies_to_file(cookies: Optional[List[Dict[str, Any]]]) -> Optional[str]:
    """Persist Playwright context cookies to a temporary Netscape-format cookiejar for yt-dlp."""
    if not cookies:
        return None
    try:
        import tempfile
        from http.cookiejar import Cookie, MozillaCookieJar

        fd, path = tempfile.mkstemp(prefix="uvd_sniff_cookies_", suffix=".txt")
        os.close(fd)
        mjar = MozillaCookieJar(path)
        for ck in cookies:
            name = ck.get('name')
            value = ck.get('value')
            domain = ck.get('domain')
            if not name or value is None or not domain:
                continue
            expires = ck.get('expires')
            exp_int = int(expires) if isinstance(expires, (int, float)) and expires > 0 else None
            c = Cookie(
                version=0,
                name=name,
                value=str(value),
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=domain.startswith('.'),
                domain_initial_dot=domain.startswith('.'),
                path=ck.get('path') or '/',
                path_specified=True,
                secure=bool(ck.get('secure', False)),
                expires=exp_int,
                discard=exp_int is None,
                comment=None,
                comment_url=None,
                rest={'HttpOnly': None} if ck.get('httpOnly') else {},
            )
            mjar.set_cookie(c)
        mjar.save(ignore_discard=True, ignore_expires=True)
        return path
    except Exception:
        return None


def _attach_stream_query_forwarder(ydl: Any, master_url: Optional[str]) -> None:
    """
    Forward master stream query parameters (e.g. ?token=...) onto same-host or
    same-CDN-parent variant playlist and segment requests that omit query strings.
    """
    if not master_url or not ydl:
        return
    parsed_master = urlparse(master_url)
    master_host = parsed_master.netloc.split(':')[0].lower()
    master_query = parsed_master.query
    if not master_host or not master_query:
        return
    master_parts = master_host.split('.')
    master_cdn_parent = '.'.join(master_parts[-3:]) if len(master_parts) >= 3 else None

    orig_urlopen = getattr(ydl, 'urlopen', None)
    if not callable(orig_urlopen) or not (isinstance(YoutubeDL, type) and isinstance(ydl, YoutubeDL)):
        return

    def _token_urlopen(req):
        req_url = req.url if hasattr(req, 'url') else str(req)
        p = urlparse(req_url)
        req_host = p.netloc.split(':')[0].lower()
        same_site = (
            req_host == master_host
            or (master_cdn_parent and (req_host == master_cdn_parent or req_host.endswith('.' + master_cdn_parent)))
        )
        if same_site and not p.query:
            new_url = f"{req_url}?{master_query}"
            if hasattr(req, 'url'):
                req.url = new_url
            else:
                req = new_url
        return orig_urlopen(req)

    ydl.urlopen = _token_urlopen


def _build_sniffed_ydl_opts(
    sniffed: Dict[str, Any],
    base_opts: Optional[Dict[str, Any]] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    cookie_file: Optional[str] = None,
) -> Dict[str, Any]:
    """Build yt-dlp options with captured stream headers, cookies, impersonation, and IPv4/IPv6 binding."""
    opts = dict(base_opts or {})
    stream_u = sniffed.get('stream_url') or sniffed.get('url') or ''
    has_cookie_file = bool(cookie_file or opts.get('cookiefile'))
    sniff_headers = _merge_headers_ci(
        sniffed.get('headers'),
        custom_headers,
        drop_cookie_header=has_cookie_file,
    )
    if sniff_headers:
        opts['http_headers'] = sniff_headers
    if sniffed.get('referer') and 'referer' not in opts:
        opts['referer'] = sniffed['referer']
    if cookie_file and 'cookiefile' not in opts:
        opts['cookiefile'] = cookie_file
    opts['hls_prefer_native'] = True
    # Apply curl_cffi TLS impersonation if not already set (prevents Cloudflare TLS fingerprint blocks on segments)
    if 'impersonate' not in opts:
        opts.update(_get_impersonate_opts())
    try:
        from stream_sniffer import get_token_ip_version
        ip_ver = sniffed.get('ip_version') or get_token_ip_version(stream_u)
        if ip_ver == 4:
            opts['source_address'] = '0.0.0.0'
        elif ip_ver == 6:
            opts['source_address'] = '::'
    except Exception:
        pass
    return opts


def _extract_format_entries(info: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract normalized format dictionaries from a yt-dlp info dict."""
    formats_out: List[Dict[str, Any]] = []
    if not info:
        return formats_out
    for f in info.get('formats', []):
        formats_out.append({
            'format_id': str(f.get('format_id')),
            'ext': f.get('ext'),
            'resolution': f.get('resolution') or (f"{f.get('width')}x{f.get('height')}" if f.get('height') else None),
            'height': f.get('height'),
            'fps': f.get('fps'),
            'vcodec': f.get('vcodec'),
            'acodec': f.get('acodec'),
            'note': f.get('format_note'),
            'filesize': f.get('filesize') or f.get('filesize_approx')
        })
    return formats_out


def get_available_formats(
    url: str,
    cookie_file: Optional[str] = None,
    cookies_from_browser: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """
    List available formats for debugging and API inspection purposes.
    """
    clean_url = url[0] if isinstance(url, tuple) else url
    domain = (urlparse(clean_url).netloc or '').split(':')[0].lower()

    ydl_opts: Dict[str, Any] = {
        'quiet': True,
        'no_warnings': True,
        'skip_download': True,
        'logger': _QuietLogger(),
    }
    ydl_opts.update(_get_impersonate_opts(cookies_from_browser))
    if cookie_file and os.path.isfile(cookie_file):
        ydl_opts['cookiefile'] = cookie_file
    elif cookies_from_browser:
        ydl_opts['cookiesfrombrowser'] = (cookies_from_browser,)
    if referer:
        ydl_opts['referer'] = referer
    if custom_headers:
        ydl_opts['http_headers'] = custom_headers

    with _META_CACHE_LOCK:
        info = _full_info_cache.get(clean_url)
    if info and not custom_headers and not cookie_file:
        return _extract_format_entries(info)

    with _META_CACHE_LOCK:
        known_dom = domain in _known_sniff_domains
    is_streaming_portal = (
        known_dom or
        any(k in domain for k in ('flixhub', 'flixhq', '2kmovie', 'aniwatch', 'hianime', 'cineb', 'sflix', 'solarmovie', 'fmovies', 'bflix', 'netout', 'vidout', 'watchout'))
    )

    def _sniff_and_extract() -> Optional[List[Dict[str, Any]]]:
        with _STREAM_CACHE_LOCK:
            sniffed = _STREAM_CACHE.get(clean_url)
        if not sniffed:
            from stream_sniffer import sniff_stream
            sniffed = sniff_stream(clean_url, timeout=35.0)
            if sniffed and (sniffed.get('stream_url') or sniffed.get('url')):
                with _STREAM_CACHE_LOCK:
                    _STREAM_CACHE[clean_url] = sniffed
                if domain:
                    with _META_CACHE_LOCK:
                        _known_sniff_domains.add(domain)
        stream_u = (sniffed.get('stream_url') or sniffed.get('url')) if sniffed else None
        if not stream_u:
            return None
        print(f"✨ Intercepted stream: {stream_u}")
        sniff_cookie_file = None
        if not cookie_file and sniffed.get('cookies'):
            sniff_cookie_file = _export_sniffer_cookies_to_file(sniffed['cookies'])
        try:
            stream_opts = _build_sniffed_ydl_opts(
                sniffed,
                ydl_opts,
                custom_headers=custom_headers,
                cookie_file=cookie_file or sniff_cookie_file,
            )
            with YoutubeDL(stream_opts) as ydl:
                _attach_stream_query_forwarder(ydl, stream_u)
                stream_info = ydl.extract_info(stream_u, download=False)
                if stream_info:
                    with _META_CACHE_LOCK:
                        _full_info_cache[clean_url] = stream_info
                    return _extract_format_entries(stream_info)
        finally:
            if sniff_cookie_file and os.path.exists(sniff_cookie_file):
                try:
                    os.remove(sniff_cookie_file)
                except OSError:
                    pass
        return []

    if is_streaming_portal and is_sniffer_available():
        print("🤖 Streaming portal detected. Launching browser to intercept video stream (.m3u8/.mpd)...")
        try:
            sniffed_formats = _sniff_and_extract()
            if sniffed_formats is not None:
                return sniffed_formats
        except Exception as se:
            print(f"⚠️ Stream sniffing failed: {se}")

    try:
        with YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(clean_url, download=False)
            if info:
                with _META_CACHE_LOCK:
                    _full_info_cache[clean_url] = info
        return _extract_format_entries(info)

    except Exception as error:
        err_msg = str(error)
        if not is_streaming_portal and any(
            k in err_msg.lower() for k in ("unsupported url", "extractor", "403", "cloudflare")
        ) and is_sniffer_available():
            print("🤖 Streaming portal detected. Launching browser to intercept video stream (.m3u8/.mpd)...")
            try:
                sniffed_formats = _sniff_and_extract()
                if sniffed_formats is not None:
                    return sniffed_formats
            except Exception as se:
                print(f"⚠️ Stream sniffing failed: {se}")

        print(f"Error listing formats: {err_msg}")
        return []


def _find_media_tool(tool_name: str) -> Optional[str]:
    """Locate ffmpeg or ffprobe on PATH or in common Windows/local installation directories."""
    import shutil
    import glob

    found = shutil.which(tool_name)
    if found and os.path.isfile(found):
        return found

    exe_name = f"{tool_name}.exe" if os.name == 'nt' else tool_name
    app_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(app_dir, exe_name),
        os.path.join(app_dir, "bin", exe_name),
        os.path.join(app_dir, "ffmpeg", "bin", exe_name),
    ]

    if os.name == 'nt':
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        user_profile = os.environ.get("USERPROFILE", "")
        if local_app:
            winget_pkgs = os.path.join(local_app, "Microsoft", "WinGet", "Packages")
            if os.path.isdir(winget_pkgs):
                candidates.extend(glob.glob(os.path.join(winget_pkgs, "*FFmpeg*", "**", exe_name), recursive=True))
        candidates.extend([
            os.path.join(local_app, "Microsoft", "WinGet", "Links", exe_name),
            r"C:\ffmpeg\bin\\" + exe_name,
            os.path.join(prog_files, "ffmpeg", "bin", exe_name),
            os.path.join(prog_files_x86, "ffmpeg", "bin", exe_name),
            os.path.join(user_profile, "scoop", "shims", exe_name),
            r"C:\ProgramData\chocolatey\bin\\" + exe_name,
        ])

    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand

    if tool_name == "ffmpeg":
        try:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and os.path.isfile(exe):
                return exe
        except Exception:
            pass

    return None


def _find_ffmpeg_binary() -> Optional[str]:
    return _find_media_tool("ffmpeg")


def _find_ffprobe_binary() -> Optional[str]:
    return _find_media_tool("ffprobe")


def _vtt_to_srt(vtt_text: str) -> str:
    """Convert WebVTT subtitle text to standard SubRip (.srt) format."""
    import html as html_lib

    text = vtt_text.lstrip('\ufeff').replace('\r\n', '\n').replace('\r', '\n')
    blocks = re.split(r'\n{2,}', text)
    srt_cues = []
    cue_ts_re = re.compile(
        r'^(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d{3})'
    )

    def _fmt_ts(h, m, s, ms):
        hh = int(h) if h is not None else 0
        return f"{hh:02d}:{int(m):02d}:{int(s):02d},{ms}"

    idx = 1
    prev_payload_key = None
    prev_ts_key = None
    for block in blocks:
        lines = [ln for ln in block.split('\n') if ln.strip() != '']
        if not lines:
            continue
        first_up = lines[0].strip().upper()
        if first_up.startswith(('WEBVTT', 'NOTE', 'STYLE', 'REGION')):
            continue

        ts_line_idx = None
        for i, ln in enumerate(lines):
            if '-->' in ln:
                ts_line_idx = i
                break
        if ts_line_idx is None:
            continue

        m = cue_ts_re.match(lines[ts_line_idx].strip())
        if not m:
            continue
        start_ts = _fmt_ts(m.group(1), m.group(2), m.group(3), m.group(4))
        end_ts = _fmt_ts(m.group(5), m.group(6), m.group(7), m.group(8))
        payload = [html_lib.unescape(re.sub(r'<[^>]+>', '', ln)).strip() for ln in lines[ts_line_idx + 1:]]
        payload = [ln for ln in payload if ln]
        if not payload:
            continue

        payload_key = "\n".join(payload)
        ts_key = (start_ts, end_ts)
        if payload_key == prev_payload_key and ts_key == prev_ts_key:
            continue
        prev_payload_key = payload_key
        prev_ts_key = ts_key

        srt_cues.append(f"{idx}\n{start_ts} --> {end_ts}\n" + payload_key)
        idx += 1

    return "\n\n".join(srt_cues) + ("\n" if srt_cues else "")


def _is_thumbnail_vtt_content(text: str) -> bool:
    """Return True if subtitle text is actually a storyboard/thumbnail sprite VTT."""
    if not text:
        return False
    cue_lines = [
        ln.strip() for ln in text.splitlines()
        if ln.strip() and '-->' not in ln and not ln.strip().upper().startswith(('WEBVTT', 'NOTE', 'STYLE', 'REGION'))
    ]
    if not cue_lines:
        return False
    sample = cue_lines[:8]
    img_hits = sum(
        1 for ln in sample
        if '#xywh=' in ln.lower() or re.search(r'\.(?:jpg|jpeg|png|webp)(?:[?#]|$)', ln, re.I)
    )
    return img_hits >= max(1, len(sample) // 2) and img_hits == len(sample)


def _safe_replace_file(src: str, dst: str, retries: int = 8, delay: float = 0.5) -> None:
    """Replace dst with src, retrying on transient Windows file-lock errors (WinError 5/32)."""
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt >= retries - 1:
                raise
            time.sleep(min(delay * (attempt + 1), 2.5))


def _probe_container_and_audio(video_path: str) -> Tuple[str, str]:
    """Return (container_format_name, first_audio_codec) in lowercase via ffprobe."""
    if not video_path or not os.path.isfile(video_path):
        return "", ""
    ffprobe_bin = _find_ffprobe_binary()
    if not ffprobe_bin:
        return "", ""
    try:
        cmd = [
            ffprobe_bin, '-v', 'error',
            '-show_entries', 'format=format_name:stream=codec_type,codec_name',
            '-of', 'json', video_path
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL, timeout=20)
        if res.returncode != 0 or not res.stdout:
            return "", ""
        info = json.loads(res.stdout)
        fmt_name = str((info.get('format') or {}).get('format_name') or '').lower()
        audio_codec = ""
        for st in (info.get('streams') or []):
            if str(st.get('codec_type') or '').lower() == 'audio':
                audio_codec = str(st.get('codec_name') or '').lower()
                break
        return fmt_name, audio_codec
    except Exception:
        return "", ""


def has_subtitle_stream(video_path: str) -> bool:
    """Check if a video file already has soft subtitle streams using ffprobe."""
    if not video_path or not os.path.isfile(video_path):
        return False
    ffprobe_bin = _find_ffprobe_binary()
    if not ffprobe_bin:
        return False
    try:
        cmd = [ffprobe_bin, '-v', 'error', '-show_entries', 'stream=codec_type', '-of', 'csv=p=0', video_path]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL, timeout=30)
        return 'subtitle' in res.stdout.lower()
    except Exception:
        return False


def _find_sidecar_subtitles(video_file: str) -> List[Dict[str, Any]]:
    """Find any sidecar subtitle files (.vtt, .srt, .ass, .ssa) next to video_file or in Subs/Subtitles subfolders."""
    if not video_file or not os.path.isfile(video_file):
        return []
    parent = os.path.dirname(video_file)
    stem = os.path.splitext(os.path.basename(video_file))[0]
    stem_low = stem.lower()
    sub_exts = ('.vtt', '.srt', '.ass', '.ssa')
    lang_labels = {
        'en': 'English', 'eng': 'English',
        'id': 'Indonesian', 'ind': 'Indonesian',
        'es': 'Spanish', 'spa': 'Spanish',
        'fr': 'French', 'fra': 'French',
        'de': 'German', 'ger': 'German',
        'it': 'Italian', 'ita': 'Italian',
        'pt': 'Portuguese', 'por': 'Portuguese',
        'ar': 'Arabic', 'ara': 'Arabic',
        'ru': 'Russian', 'rus': 'Russian',
        'ja': 'Japanese', 'jpn': 'Japanese',
        'ko': 'Korean', 'kor': 'Korean',
        'zh': 'Chinese', 'chi': 'Chinese', 'zho': 'Chinese',
    }
    search_dirs = [parent]
    seen_dirs = {os.path.normcase(os.path.abspath(parent))}
    for sub_dir_name in ('Subs', 'Subtitles'):
        cand_dir = os.path.join(parent, sub_dir_name)
        norm_dir = os.path.normcase(os.path.abspath(cand_dir))
        if os.path.isdir(cand_dir) and norm_dir not in seen_dirs:
            seen_dirs.add(norm_dir)
            search_dirs.append(cand_dir)

    tracks: List[Dict[str, Any]] = []
    seen_paths: set = set()
    for s_dir in search_dirs:
        try:
            for fname in os.listdir(s_dir):
                lower = fname.lower()
                if not lower.endswith(sub_exts):
                    continue
                if any(tok in lower for tok in ('thumbnail', 'sprite', 'storyboard', 'preview')):
                    continue
                base_no_ext = os.path.splitext(lower)[0]
                is_direct_match = (
                    base_no_ext == stem_low
                    or lower.startswith(stem_low + '.')
                    or lower.startswith(stem_low + '_')
                )
                is_subdir_match = (s_dir != parent) and (stem_low in lower or 'english' in lower or '.en.' in lower)
                if not (is_direct_match or is_subdir_match):
                    continue
                full_path = os.path.join(s_dir, fname)
                norm_path = os.path.normcase(os.path.abspath(full_path))
                if norm_path in seen_paths or not os.path.isfile(full_path):
                    continue
                try:
                    if os.path.getsize(full_path) <= 30:
                        continue
                except OSError:
                    continue
                seen_paths.add(norm_path)
                # Extract language hint from suffix like stem.en.vtt or stem.en-US.srt
                suffix = fname[len(stem):] if lower.startswith(stem_low) else fname
                parts = [p for p in re.split(r'[._\s]+', suffix) if p and p.lower() not in ('vtt', 'srt', 'ass', 'ssa')]
                lang = parts[-1].lower() if parts else 'en'
                base_lang = lang.split('-')[0]
                label = lang_labels.get(lang) or lang_labels.get(base_lang) or lang
                tracks.append({'url': full_path, 'lang': lang, 'label': label})
        except Exception:
            pass
    return tracks


def _fetch_subtitle_bytes(sub_url: str, sub_headers: Dict[str, str]) -> bytes:
    """Fetch raw subtitle bytes from a local file, file:// URI, or HTTP(S) URL."""
    import urllib.request

    if sub_url.startswith("file://"):
        local_f = sub_url[7:]
        if os.name == 'nt' and local_f.startswith('/') and len(local_f) > 2 and local_f[2] == ':':
            local_f = local_f.lstrip('/')
        if os.path.isfile(local_f):
            with open(local_f, 'rb') as lf:
                return lf.read()
        return b""
    if os.path.isfile(sub_url):
        with open(sub_url, 'rb') as lf:
            return lf.read()

    data = b""
    try:
        from curl_cffi import requests as c_requests
        from curl_cffi.curl import CurlOpt
        c_opts = {}
        try:
            from series_detector import resolve_doh_ip
            sub_host = (urlparse(sub_url).netloc or '').split(':')[0].lower()
            sip = resolve_doh_ip(sub_host)
            if sip and sub_host:
                c_opts[CurlOpt.RESOLVE] = [f"{sub_host}:443:{sip}"]
        except Exception:
            pass
        r_sub = c_requests.get(sub_url, headers=sub_headers, impersonate="chrome", timeout=15, curl_options=c_opts)
        if r_sub.status_code == 200:
            data = r_sub.content
    except Exception:
        data = b""
    if not data:
        req = urllib.request.Request(sub_url, headers=sub_headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()
    return data


def _resolve_hls_subtitle_playlist(
    m3u8_text: str,
    m3u8_url: str,
    sub_headers: Dict[str, str],
) -> bytes:
    """Resolve a segmented HLS WebVTT playlist (#EXTM3U) into a single merged WebVTT byte payload."""
    from urllib.parse import urljoin

    seg_urls: List[str] = []
    for raw_ln in m3u8_text.splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith('#'):
            continue
        seg_urls.append(urljoin(m3u8_url, ln))
    if not seg_urls:
        return b""

    merged_blocks: List[str] = ["WEBVTT"]
    for seg_u in seg_urls[:300]:
        try:
            seg_bytes = _fetch_subtitle_bytes(seg_u, sub_headers)
            seg_txt = seg_bytes.decode('utf-8', errors='replace').lstrip('\ufeff').replace('\r\n', '\n').replace('\r', '\n')
            if '-->' not in seg_txt:
                continue
            # Strip segment's WEBVTT header / X-TIMESTAMP-MAP preamble before first cue
            blocks = re.split(r'\n{2,}', seg_txt.strip())
            for blk in blocks:
                blk_s = blk.strip()
                if not blk_s:
                    continue
                if blk_s.upper().startswith(('WEBVTT', 'NOTE', 'STYLE', 'REGION', 'X-TIMESTAMP-MAP')):
                    continue
                if '-->' in blk_s:
                    merged_blocks.append(blk_s)
        except Exception:
            continue

    if len(merged_blocks) <= 1:
        return b""
    return ("\n\n".join(merged_blocks) + "\n").encode('utf-8')


def embed_soft_subtitles(
    video_file: str,
    subtitle_tracks: List[Dict[str, Any]],
    custom_headers: Optional[Dict[str, str]] = None,
    thread_id: int = 0
) -> bool:
    """
    Download external .vtt/.srt subtitle tracks and mux them as soft subtitle streams
    into the video container using FFmpeg (or save a sidecar .en.srt file if FFmpeg is absent).
    """
    if not video_file or not os.path.isfile(video_file) or not subtitle_tracks:
        return False

    if has_subtitle_stream(video_file):
        return True

    ffmpeg_bin = _find_ffmpeg_binary()
    if not ffmpeg_bin:
        base_no_ext = os.path.splitext(video_file)[0]
        for existing_sidecar in (f"{base_no_ext}.en.srt", f"{base_no_ext}.en.vtt"):
            if os.path.isfile(existing_sidecar) and os.path.getsize(existing_sidecar) > 30:
                return True

    lang_map = {
        'en': 'English', 'eng': 'English',
        'id': 'Indonesian', 'ind': 'Indonesian',
        'th': 'Thai', 'tha': 'Thai',
        'es': 'Spanish', 'spa': 'Spanish',
        'fr': 'French', 'fra': 'French',
        'de': 'German', 'ger': 'German',
        'it': 'Italian', 'ita': 'Italian',
        'pt': 'Portuguese', 'por': 'Portuguese',
        'ar': 'Arabic', 'ara': 'Arabic',
        'ru': 'Russian', 'rus': 'Russian',
        'ja': 'Japanese', 'jpn': 'Japanese',
        'vi': 'Vietnamese', 'vie': 'Vietnamese',
        'ko': 'Korean', 'kor': 'Korean',
        'zh': 'Chinese', 'chi': 'Chinese', 'zho': 'Chinese'
    }

    valid_tracks = []
    for t in subtitle_tracks:
        u = t.get('url') or t.get('src')
        if not u:
            continue
        raw_lang = (t.get('lang') or t.get('language') or 'en').lower()
        raw_label = (t.get('label') or '').strip()
        norm_lang = raw_lang
        for k, v in lang_map.items():
            if raw_label.lower().startswith(k) or raw_label.lower() == k or raw_label.lower() == v.lower():
                norm_lang = k
                break
        full_label = raw_label or lang_map.get(norm_lang, norm_lang.capitalize())
        is_default = bool(t.get('default') or norm_lang in ('en', 'eng') or 'english' in full_label.lower())
        valid_tracks.append({
            'url': u,
            'lang': norm_lang[:3] if len(norm_lang) == 3 else ('eng' if norm_lang == 'en' else norm_lang),
            'label': full_label,
            'default': is_default,
            'referer': t.get('referer'),
            'headers': t.get('headers') or {},
            'content': t.get('content'),
        })

    if not valid_tracks:
        return False

    # Filter strictly for English subtitle tracks (drop other languages to maximize speed & save space)
    _foreign_label_tokens = (
        'indonesia', 'spanish', 'espanol', 'portugues', 'thai', 'arabic',
        'vietnam', 'french', 'german', 'italian', 'russian', 'japanese',
        'korean', 'chinese', 'hindi', 'turkish', 'polish', 'dutch', 'malay', 'filipino'
    )
    _foreign_lang_prefixes = (
        'id', 'ind', 'es', 'pt', 'th', 'ar', 'vi', 'fr', 'de', 'it', 'ru',
        'ja', 'ko', 'zh', 'hi', 'tr', 'pl', 'nl', 'ms', 'fil', 'tl'
    )

    english_tracks = []
    for tr in valid_tracks:
        lang = tr['lang'].lower()
        lbl = tr['label'].lower()
        u = tr['url'].lower()
        is_explicit_en = (
            lang in ('en', 'eng')
            or lang.startswith('en-')
            or 'english' in lbl
            or 'sub_en' in u
            or 'eng.vtt' in u
            or bool(re.search(r'(?:^|[/_.\-])(?:en|eng|english)(?:[/_.\-]|$)', u))
        )
        is_foreign = any(f in lbl for f in _foreign_label_tokens) or any(
            lang == f or lang.startswith(f + '-') or (len(f) == 3 and lang.startswith(f))
            for f in _foreign_lang_prefixes
        )
        if is_explicit_en and not is_foreign:
            english_tracks.append(tr)

    # Fallback to non-foreign tracks if language tag was missing/generic
    if not english_tracks:
        english_tracks = [
            tr for tr in valid_tracks
            if not any(f in tr['label'].lower() for f in _foreign_label_tokens)
            and not any(
                tr['lang'].lower() == f or tr['lang'].lower().startswith(f + '-')
                for f in _foreign_lang_prefixes
            )
        ]

    if not english_tracks:
        return False

    def _score_english_track(tr: Dict[str, Any]) -> Tuple[int, int, int, int, int]:
        lbl = tr['label'].lower()
        u = tr['url'].lower()
        lang = tr['lang'].lower()
        is_explicit = 1 if (lang in ('en', 'eng') or 'english' in lbl) else 0
        is_default = 1 if tr.get('default') else 0
        is_not_forced = 0 if ('forced' in lbl or 'forced' in u or tr.get('forced')) else 1
        is_not_auto = 0 if ('auto' in lbl or 'asr' in lbl) else 1
        fmt_prio = 3 if '.srt' in u else (2 if '.ass' in u or '.ssa' in u else (1 if '.vtt' in u else 0))
        return (is_explicit, is_not_forced, is_not_auto, is_default, fmt_prio)

    candidate_tracks = sorted(english_tracks, key=_score_english_track, reverse=True)

    import tempfile
    import shutil

    temp_dir = tempfile.mkdtemp(prefix="uvd_subs_")
    downloaded_sub_files = []

    try:
        def _set_header_ci(hdrs: Dict[str, str], key: str, val: str) -> None:
            for existing_k in [k for k in hdrs if k.lower() == key.lower()]:
                del hdrs[existing_k]
            hdrs[key] = val

        last_sub_err = ""
        for idx, tr in enumerate(candidate_tracks):
            sub_url = tr['url']
            if str(sub_url).lower().startswith(('blob:', 'data:')):
                last_sub_err = f"unsupported URI scheme ({sub_url[:24]})"
                continue
            sub_headers = {
                'User-Agent': (
                    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                    '(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
                )
            }
            if custom_headers:
                for k, v in custom_headers.items():
                    _set_header_ci(sub_headers, k, v)
            if tr.get('headers'):
                for k, v in tr['headers'].items():
                    if k.lower() in ('referer', 'origin', 'user-agent'):
                        _set_header_ci(sub_headers, k, v)
            if tr.get('referer') and not any(k.lower() == 'referer' for k in sub_headers):
                _set_header_ci(sub_headers, 'Referer', tr['referer'])

            lower_sub_u = sub_url.lower()
            ext = '.srt' if '.srt' in lower_sub_u else ('.ass' if '.ass' in lower_sub_u else ('.ssa' if '.ssa' in lower_sub_u else '.vtt'))
            sub_path = os.path.join(temp_dir, f"sub_{idx}{ext}")

            try:
                if tr.get('content'):
                    data = str(tr['content']).encode('utf-8')
                else:
                    try:
                        data = _fetch_subtitle_bytes(sub_url, sub_headers)
                    except Exception as fetch_exc:
                        last_sub_err = str(fetch_exc)[:120]
                        data = b""
                    # Retry with clean headers (no video Referer/Origin) if subtitle CDN rejected mismatched referer
                    if not data and sub_url.startswith(('http://', 'https://')):
                        clean_headers = {'User-Agent': sub_headers.get('User-Agent', 'Mozilla/5.0')}
                        try:
                            data = _fetch_subtitle_bytes(sub_url, clean_headers)
                        except Exception as fetch_exc2:
                            last_sub_err = str(fetch_exc2)[:120]
                            data = b""

                if data and data.lstrip().startswith(b'#EXTM3U'):
                    m3u8_txt = data.decode('utf-8', errors='replace')
                    data = _resolve_hls_subtitle_playlist(m3u8_txt, sub_url, sub_headers)
                    ext = '.vtt'
                    sub_path = os.path.join(temp_dir, f"sub_{idx}{ext}")

                if len(data) > 30 and (b'WEBVTT' in data or b'-->' in data or b'[Script Info]' in data):
                    decoded_preview = data[:4096].decode('utf-8', errors='replace')
                    if _is_thumbnail_vtt_content(decoded_preview):
                        last_sub_err = "thumbnail sprite VTT"
                        continue
                    with open(sub_path, 'wb') as sf:
                        sf.write(data)
                    downloaded_sub_files.append((sub_path, tr))
                    # Stop once we have the single best valid English track
                    break
                elif not last_sub_err:
                    last_sub_err = f"empty/invalid subtitle payload ({len(data)} bytes)"
            except Exception as exc:
                last_sub_err = str(exc)[:120]
                continue

        if not downloaded_sub_files:
            safe_print(
                f"⚠️  [Thread {thread_id}] Could not download English subtitle "
                f"({last_sub_err or 'no valid track'})."
            )
            return False

        def _save_sidecar_subtitle() -> bool:
            base_no_ext = os.path.splitext(video_file)[0]
            first_sub_path, _ = downloaded_sub_files[0]
            try:
                with open(first_sub_path, 'rb') as rf:
                    raw_bytes = rf.read()
                raw_text = raw_bytes.decode('utf-8', errors='replace')
                if first_sub_path.lower().endswith('.vtt') or raw_text.lstrip('\ufeff').startswith('WEBVTT'):
                    srt_text = _vtt_to_srt(raw_text)
                    if srt_text.strip():
                        sidecar_path = f"{base_no_ext}.en.srt"
                        with open(sidecar_path, 'w', encoding='utf-8') as wf:
                            wf.write(srt_text)
                        safe_print(
                            f"💬 [Thread {thread_id}] Saved sidecar English subtitle: "
                            f"{os.path.basename(sidecar_path)} (auto-loaded by VLC/players)."
                        )
                        return True
                orig_ext = os.path.splitext(first_sub_path)[1] or '.vtt'
                sidecar_path = f"{base_no_ext}.en{orig_ext}"
                with open(sidecar_path, 'wb') as wf:
                    wf.write(raw_bytes)
                safe_print(
                    f"💬 [Thread {thread_id}] Saved sidecar English subtitle: "
                    f"{os.path.basename(sidecar_path)} (auto-loaded by VLC/players)."
                )
                return True
            except Exception:
                return False

        if not ffmpeg_bin:
            safe_print(
                f"ℹ️  [Thread {thread_id}] FFmpeg not found for MP4 muxing; saving external .srt subtitle next to video..."
            )
            return _save_sidecar_subtitle()

        ext = os.path.splitext(video_file)[1].lower()
        temp_mux_file = video_file + ".sub_muxing" + ext
        sub_codec = 'mov_text' if ext in ('.mp4', '.m4v', '.mov') else 'subrip'
        out_format = 'mp4' if ext in ('.mp4', '.m4v', '.mov') else ('matroska' if ext == '.mkv' else None)
        fmt_name, audio_codec = _probe_container_and_audio(video_file)
        needs_aac_bsf = bool(
            ext in ('.mp4', '.m4v', '.mov')
            and ('mpegts' in fmt_name)
            and (audio_codec in ('aac', ''))
        )

        def _build_ffmpeg_mux_cmd(sub_inputs: List[Tuple[str, Dict[str, Any]]], use_aac_bsf: bool) -> List[str]:
            cmd = [ffmpeg_bin, '-y', '-nostdin', '-i', video_file]
            for sub_p, _ in sub_inputs:
                cmd.extend(['-i', sub_p])

            cmd.extend(['-map', '0:v', '-map', '0:a?'])
            for i in range(len(sub_inputs)):
                cmd.extend(['-map', f'{i+1}:0'])

            cmd.extend(['-c:v', 'copy', '-c:a', 'copy', '-c:s', sub_codec])
            if use_aac_bsf and ext in ('.mp4', '.m4v', '.mov'):
                cmd.extend(['-bsf:a', 'aac_adtstoasc'])
            if ext in ('.mp4', '.m4v', '.mov'):
                cmd.extend(['-movflags', '+faststart'])
            cmd.extend(['-max_muxing_queue_size', '1024'])

            for i, (_, tr) in enumerate(sub_inputs):
                lang_code = tr['lang']
                label_name = tr['label']
                is_def = tr['default'] and (i == 0)
                cmd.extend([
                    f'-metadata:s:s:{i}', f'language={lang_code}',
                    f'-metadata:s:s:{i}', f'title={label_name}',
                    f'-disposition:s:{i}', 'default' if is_def else '0'
                ])

            if out_format:
                cmd.extend(['-f', out_format])
            cmd.append(temp_mux_file)
            return cmd

        def _convert_inputs_to_srt(sub_inputs: List[Tuple[str, Dict[str, Any]]]) -> Optional[List[Tuple[str, Dict[str, Any]]]]:
            converted: List[Tuple[str, Dict[str, Any]]] = []
            changed = False
            for idx, (sub_p, tr) in enumerate(sub_inputs):
                try:
                    with open(sub_p, 'r', encoding='utf-8', errors='replace') as rf:
                        raw_txt = rf.read()
                    if sub_p.lower().endswith('.vtt') or raw_txt.lstrip('\ufeff').startswith('WEBVTT'):
                        srt_txt = _vtt_to_srt(raw_txt)
                        if srt_txt.strip():
                            srt_p = os.path.join(temp_dir, f"sub_{idx}_converted.srt")
                            with open(srt_p, 'w', encoding='utf-8') as wf:
                                wf.write(srt_txt)
                            converted.append((srt_p, tr))
                            changed = True
                            continue
                except Exception:
                    pass
                converted.append((sub_p, tr))
            return converted if changed else None

        ffmpeg_cmd = _build_ffmpeg_mux_cmd(downloaded_sub_files, needs_aac_bsf)
        res = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL, timeout=300)

        mux_ok = (res.returncode == 0 and os.path.isfile(temp_mux_file) and os.path.getsize(temp_mux_file) > 1024)
        if not mux_ok:
            if os.path.exists(temp_mux_file):
                try:
                    os.remove(temp_mux_file)
                except Exception:
                    pass
            # Retry with VTT->SRT conversion and/or AAC ADTS-to-ASC filter if needed
            stderr_l = (res.stderr or '').lower()
            retry_bsf = needs_aac_bsf or (ext in ('.mp4', '.m4v', '.mov') and ('aac_adtstoasc' in stderr_l or 'malformed aac' in stderr_l))
            srt_inputs = _convert_inputs_to_srt(downloaded_sub_files)
            if srt_inputs is not None or (retry_bsf and not needs_aac_bsf):
                retry_cmd = _build_ffmpeg_mux_cmd(srt_inputs or downloaded_sub_files, retry_bsf)
                res = subprocess.run(retry_cmd, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL, timeout=300)
                mux_ok = (res.returncode == 0 and os.path.isfile(temp_mux_file) and os.path.getsize(temp_mux_file) > 1024)

        if mux_ok:
            try:
                _safe_replace_file(temp_mux_file, video_file)
            except (PermissionError, OSError) as replace_err:
                if os.path.exists(temp_mux_file):
                    try:
                        os.remove(temp_mux_file)
                    except Exception:
                        pass
                safe_print(
                    f"⚠️  [Thread {thread_id}] Cannot update '{os.path.basename(video_file)}' "
                    f"(file locked/in use: {replace_err}); saving external .en.srt instead."
                )
                return _save_sidecar_subtitle()
            base_no_ext = os.path.splitext(video_file)[0]
            for stale_sidecar in (f"{base_no_ext}.en.srt", f"{base_no_ext}.en.vtt"):
                if os.path.isfile(stale_sidecar):
                    try:
                        os.remove(stale_sidecar)
                    except Exception:
                        pass
            sub_names = ", ".join(tr['label'] for _, tr in downloaded_sub_files)
            safe_print(
                f"💬 [Thread {thread_id}] Successfully embedded English soft subtitles "
                f"({sub_names}) into {os.path.basename(video_file)}!"
            )
            return True
        else:
            if os.path.exists(temp_mux_file):
                try:
                    os.remove(temp_mux_file)
                except Exception:
                    pass
            err_lines = [ln.strip() for ln in (res.stderr or '').splitlines() if ln.strip()]
            err_tail = err_lines[-1][:140] if err_lines else f"exit code {res.returncode}"
            safe_print(
                f"⚠️  [Thread {thread_id}] Subtitle MP4 mux failed ({err_tail}); saving external .en.srt..."
            )
            return _save_sidecar_subtitle()

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


_STREAM_CACHE: Dict[str, Dict[str, Any]] = {}
_STREAM_CACHE_LOCK = threading.Lock()
_STREAM_CACHE_COND = threading.Condition(_STREAM_CACHE_LOCK)
_ACTIVE_PREFETCH_URL: Optional[str] = None


def _to_origin_referer(ref_url: Optional[str]) -> Optional[str]:
    """Return origin-only Referer ('https://host/') if ref_url includes a sub-path, query, or fragment."""
    if not ref_url or not isinstance(ref_url, str):
        return None
    try:
        pr = urlparse(ref_url.strip())
        if not pr.netloc:
            return None
        if (pr.path and pr.path != '/') or pr.query or pr.fragment:
            return f"{pr.scheme or 'https'}://{pr.netloc}/"
    except Exception:
        pass
    return None


def _is_sniffed_entry_stale(entry: Optional[Dict[str, Any]], max_age_sec: float = 45.0) -> bool:
    """Return True if a cached sniffed stream entry is too old or its signed token is near/past expiry."""
    if not entry or not isinstance(entry, dict):
        return True
    cached_at = entry.get('_cached_at')
    if isinstance(cached_at, (int, float)) and (time.monotonic() - cached_at) > max_age_sec:
        return True
    stream_u = entry.get('stream_url') or ''
    if not stream_u:
        return True
    now_epoch = time.time()
    try:
        from urllib.parse import parse_qs
        qs = parse_qs(urlparse(stream_u).query)
        for key in ('exp', 'expires'):
            for raw_val in qs.get(key, []):
                if raw_val.isdigit():
                    exp_ts = int(raw_val)
                    if 1_600_000_000 <= exp_ts <= 4_000_000_000 and now_epoch >= (exp_ts - 25):
                        return True
        for tok in qs.get('token', []):
            head = tok.split('.', 1)[0]
            if head:
                pad = '=' * ((4 - len(head) % 4) % 4)
                try:
                    dec = base64.urlsafe_b64decode(head + pad).decode('utf-8', errors='ignore')
                    ts_part = dec.split('|', 1)[0].strip()
                    if ts_part.isdigit():
                        exp_ts = int(ts_part)
                        if 1_600_000_000 <= exp_ts <= 4_000_000_000 and now_epoch >= (exp_ts - 25):
                            return True
                except Exception:
                    pass
            parts = tok.split('.')
            if len(parts) >= 2 and parts[1]:
                pad = '=' * ((4 - len(parts[1]) % 4) % 4)
                try:
                    payload = json.loads(base64.urlsafe_b64decode(parts[1] + pad))
                    exp_val = payload.get('exp')
                    if isinstance(exp_val, (int, float)) and 1_600_000_000 <= exp_val <= 4_000_000_000 and now_epoch >= (exp_val - 25):
                        return True
                except Exception:
                    pass
    except Exception:
        pass
    return False


class StreamPrefetcher:
    """
    Background worker that pre-sniffs upcoming episode media streams (.m3u8)
    and English subtitles ahead of time, eliminating inter-episode sniffer latency (Plan B).
    """
    def __init__(self, items: List[Any], max_workers: int = 1, buffer_size: int = 2, browser_mode: str = "auto", audio_pref: str = "sub", cookie_file: Optional[str] = None):
        self.urls: List[str] = []
        for it in items:
            u = it[0] if isinstance(it, tuple) else it
            if u and isinstance(u, str):
                self.urls.append(u)
        self.max_workers = max_workers
        self.buffer_size = buffer_size
        self.browser_mode = browser_mode
        self.audio_pref = audio_pref
        self.cookie_file = cookie_file
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None

    def start(self):
        if len(self.urls) <= 1 or not is_sniffer_available():
            return
        if (self.browser_mode or "auto").lower().strip() == "visible":
            return
        self.thread = threading.Thread(target=self._run, daemon=True, name="StreamPrefetcher")
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        with _STREAM_CACHE_LOCK:
            _STREAM_CACHE_COND.notify_all()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=2.0)

    def _run(self):
        start_idx = min(self.max_workers, len(self.urls))
        for idx in range(start_idx, len(self.urls)):
            if self.stop_event.is_set():
                break

            target_url = self.urls[idx]
            domain = (urlparse(target_url).netloc or '').split(':')[0].lower()
            is_native = any(d in domain for d in [
                'youtube.com', 'youtu.be', 'vimeo.com', 'twitch.tv',
                'twitter.com', 'x.com', 'tiktok.com', 'instagram.com', 'soundcloud.com'
            ])
            is_direct = _is_stream_manifest_url(target_url) or any(
                ext in target_url.lower() for ext in ('.mp4', '.mkv')
            )
            if is_native or is_direct:
                continue

            with _STREAM_CACHE_LOCK:
                # Enforce sliding-window buffer_size over URLs belonging to this batch
                # so stale entries from earlier probes never stall prefetching.
                while (
                    sum(1 for u in self.urls if u in _STREAM_CACHE) >= self.buffer_size
                    and not self.stop_event.is_set()
                ):
                    _STREAM_CACHE_COND.wait(timeout=1.0)
                if self.stop_event.is_set():
                    break
                if target_url in _STREAM_CACHE:
                    continue
                global _ACTIVE_PREFETCH_URL
                _ACTIVE_PREFETCH_URL = target_url

            # Small 2s pacing so active download workers get bandwidth priority and avoid bursts
            for _ in range(20):
                if self.stop_event.is_set():
                    break
                time.sleep(0.1)

            if self.stop_event.is_set():
                with _STREAM_CACHE_LOCK:
                    if _ACTIVE_PREFETCH_URL == target_url:
                        _ACTIVE_PREFETCH_URL = None
                    _STREAM_CACHE_COND.notify_all()
                break

            try:
                pf_kwargs: Dict[str, Any] = {"timeout": 35, "cancel_event": self.stop_event, "is_prefetch": True}
                if self.browser_mode != "auto":
                    pf_kwargs["browser_mode"] = self.browser_mode
                if self.audio_pref and self.audio_pref != "sub":
                    pf_kwargs["audio_pref"] = self.audio_pref
                if self.cookie_file:
                    pf_kwargs["cookie_file"] = self.cookie_file
                try:
                    sniff_res = sniff_stream(target_url, **pf_kwargs)
                except TypeError:
                    pf_kwargs.pop("is_prefetch", None)
                    pf_kwargs.pop("cancel_event", None)
                    try:
                        sniff_res = sniff_stream(target_url, **pf_kwargs)
                    except TypeError:
                        sniff_res = sniff_stream(target_url)
                if sniff_res and sniff_res.get('stream_url') and not self.stop_event.is_set():
                    sniff_res['_cached_at'] = time.monotonic()
                    with _STREAM_CACHE_LOCK:
                        _STREAM_CACHE[target_url] = sniff_res
                        _STREAM_CACHE_COND.notify_all()
            except Exception:
                pass
            finally:
                with _STREAM_CACHE_LOCK:
                    if _ACTIVE_PREFETCH_URL == target_url:
                        _ACTIVE_PREFETCH_URL = None
                    _STREAM_CACHE_COND.notify_all()


def _execute_stream_sniff(
    url: str,
    output_path: str,
    thread_id: int = 0,
    audio_only: bool = False,
    max_resolution: Optional[int] = None,
    cookie_file: Optional[str] = None,
    cookies_from_browser: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    custom_title: Optional[str] = None,
    source_address: Optional[str] = None,
    max_workers: int = 1,
    concurrent_fragments: Optional[int] = None,
    embed_subtitles: bool = True,
    progress_callback: Optional[Any] = None,
    cancel_event: Optional[threading.Event] = None,
    force_resniff: bool = False,
    browser_mode: str = "auto",
    audio_pref: str = "sub",
    _hls_ffmpeg_fallback: bool = False,
    _subtitle_fallback_attempted: bool = False,
    _mkv_fallback_attempted: bool = False,
    _fallback_depth: int = 0,
) -> Optional[dict]:
    """Helper to sniff streaming webpage and delegate to high-speed stream downloader."""
    if not is_sniffer_available():
        return None
    if cancel_event and cancel_event.is_set():
        return None
    if progress_callback:
        try:
            progress_callback({'status': 'sniffing', 'url': url, 'thread_id': thread_id})
        except Exception:
            pass
    sniff_cookie_file = None
    try:
        sniff_result = None
        if force_resniff:
            with _STREAM_CACHE_LOCK:
                _STREAM_CACHE.pop(url, None)
        else:
            with _STREAM_CACHE_LOCK:
                if url in _STREAM_CACHE:
                    sniff_result = _STREAM_CACHE.pop(url, None)
                    _STREAM_CACHE_COND.notify_all()
                elif _ACTIVE_PREFETCH_URL == url:
                    deadline = time.monotonic() + 30.0
                    while _ACTIVE_PREFETCH_URL == url and url not in _STREAM_CACHE:
                        if cancel_event and cancel_event.is_set():
                            return None
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        _STREAM_CACHE_COND.wait(timeout=min(0.5, remaining))
                    sniff_result = _STREAM_CACHE.pop(url, None)
                    _STREAM_CACHE_COND.notify_all()

        if sniff_result and _is_sniffed_entry_stale(sniff_result):
            sniff_result = None

        if cancel_event and cancel_event.is_set():
            return None

        if sniff_result and sniff_result.get('stream_url'):
            safe_print(f"⚡ [Thread {thread_id}] Instant stream resolved from background prefetcher (0s wait)!\n")
        else:
            sniff_kwargs: Dict[str, Any] = {}
            if cancel_event is not None:
                sniff_kwargs["cancel_event"] = cancel_event
            if browser_mode and browser_mode != "auto":
                sniff_kwargs["browser_mode"] = browser_mode
            if custom_headers:
                sniff_kwargs["custom_headers"] = custom_headers
            if cookie_file:
                sniff_kwargs["cookie_file"] = cookie_file
            if referer:
                sniff_kwargs["referer"] = referer
            if audio_pref and audio_pref != "sub":
                sniff_kwargs["audio_pref"] = audio_pref
            try:
                sniff_result = sniff_stream(url, **sniff_kwargs)
            except TypeError:
                sniff_result = sniff_stream(url)
            if not (sniff_result and sniff_result.get('stream_url')) and not (cancel_event and cancel_event.is_set()):
                if sniff_result and sniff_result.get('cloudflare_challenge'):
                    safe_print(
                        f"🛡️  [Thread {thread_id}] Cloudflare human verification challenge detected on '{url}'.\n"
                        f"   Open the URL in your normal browser, solve the check, then paste cURL or select Cookies from Browser."
                    )
                    return {
                        'url': url,
                        'success': False,
                        'count': 0,
                        'cloudflare_challenge': True,
                        'message': (
                            f"❌ [Thread {thread_id}] Blocked by Cloudflare human verification on '{url}'.\n"
                            f"💡 Open the video in your browser, play it, then use DevTools -> Copy as cURL (or Cookies from Browser)."
                        )
                    }
                if (browser_mode or "auto").lower() != "http_only":
                    time.sleep(1.5)
                    if not (cancel_event and cancel_event.is_set()):
                        try:
                            sniff_result = sniff_stream(url, timeout=45, **sniff_kwargs)
                        except TypeError:
                            sniff_result = sniff_stream(url, timeout=45)

        if sniff_result and sniff_result.get('stream_url'):
            sniffed_stream_url = sniff_result['stream_url']
            sniffed_title = custom_title or sniff_result.get('title')
            if sniffed_title:
                sniffed_title = re.sub(r'\s*[-|•·]\s*(?:FlixHub|FlixHQ|AniWatch|HiAnime|Fmovies|SolarMovie|SFlix|Cineb|Zoro|NetOut|VidOut|WatchOut).*$', '', sniffed_title, flags=re.I).strip()
            if detect_episode_pattern:
                try:
                    ep_pattern = detect_episode_pattern(url)
                    if ep_pattern and ep_pattern.current_episode is not None:
                        ep_num = ep_pattern.current_episode
                        if sniffed_title and not re.search(r'\b(?:ep|episode|e|s\d+e)\s*[-_.]?\s*\d+\b', sniffed_title, re.I):
                            sniffed_title = f"{sniffed_title} - Episode {ep_num}"
                        elif not sniffed_title:
                            sniffed_title = f"{ep_pattern.series_title} - Episode {ep_num}"
                except Exception:
                    pass
            if not sniffed_title:
                p_orig = urlparse(url)
                slug = (p_orig.path or '').strip('/').split('/')[-1] or (p_orig.netloc or 'stream')
                sniffed_title = f"{slug}_{thread_id}" if thread_id else slug
            sniffed_referer = referer or sniff_result.get('referer')
            if not cookie_file and sniff_result.get('cookies'):
                sniff_cookie_file = _export_sniffer_cookies_to_file(sniff_result['cookies'])
            eff_cookie_file = cookie_file or sniff_cookie_file
            merged_headers = _merge_headers_ci(
                sniff_result.get('headers'),
                custom_headers,
                drop_cookie_header=bool(eff_cookie_file),
            )

            ip_ver = sniff_result.get('ip_version')
            target_source_address = '0.0.0.0' if ip_ver == 4 else ('::' if ip_ver == 6 else source_address)

            # Record domain as a known streaming domain requiring sniffer
            domain = (urlparse(url).netloc or '').split(':')[0].lower()
            if domain:
                with _META_CACHE_LOCK:
                    _known_sniff_domains.add(domain)

            safe_print(
                f"🎯 [Thread {thread_id}] Video stream detected!\n"
                f"   📺 Title: {sniffed_title or 'Stream Video'}\n"
                f"   🔗 Stream URL: {sniffed_stream_url[:80]}...\n"
                f"📥 Handing stream over to high-speed downloader...\n"
            )

            if progress_callback:
                try:
                    progress_callback({
                        'status': 'stream_detected',
                        'title': sniffed_title,
                        'stream_url': sniffed_stream_url,
                        'thread_id': thread_id
                    })
                except Exception:
                    pass

            sniffed_subtitles = sniff_result.get('subtitles') or []
            if sniffed_subtitles:
                en_subs = [
                    s for s in sniffed_subtitles
                    if (s.get('lang') or '').lower() in ('en', 'eng') or 'english' in (s.get('label') or '').lower()
                ]
                if en_subs:
                    safe_print(f"💬 [Thread {thread_id}] English subtitle detected: {en_subs[0].get('label', 'English')}\n")

            return download_single_video(
                url=sniffed_stream_url,
                output_path=output_path,
                thread_id=thread_id,
                audio_only=audio_only,
                max_resolution=max_resolution,
                cookie_file=eff_cookie_file,
                cookies_from_browser=cookies_from_browser,
                referer=sniffed_referer,
                custom_headers=merged_headers,
                custom_title=sniffed_title,
                _auto_sniffed=True,
                source_address=target_source_address,
                max_workers=max_workers,
                concurrent_fragments=concurrent_fragments,
                embed_subtitles=embed_subtitles,
                progress_callback=progress_callback,
                external_subtitles=sniffed_subtitles,
                cancel_event=cancel_event,
                _origin_page_url=url,
                _resniff_attempted=force_resniff,
                browser_mode=browser_mode,
                _hls_ffmpeg_fallback=_hls_ffmpeg_fallback,
                _subtitle_fallback_attempted=_subtitle_fallback_attempted,
                _mkv_fallback_attempted=_mkv_fallback_attempted,
                audio_pref=audio_pref,
                _fallback_depth=_fallback_depth,
                _orig_referer=referer,
                _orig_custom_headers=custom_headers,
                _orig_source_address=source_address,
            )
        else:
            safe_print(f"⚠️  [Thread {thread_id}] Universal Sniffer could not find an active stream on this page.")
            return None
    except Exception as sniffer_err:
        safe_print(f"⚠️  [Thread {thread_id}] Sniffer encountered an issue: {sniffer_err}")
        return None
    finally:
        if sniff_cookie_file and os.path.exists(sniff_cookie_file):
            try:
                os.remove(sniff_cookie_file)
            except OSError:
                pass


def _is_stream_manifest_url(url: str) -> bool:
    """Return True if URL looks like a direct HLS/DASH stream manifest (.m3u8, .mpd, master.txt, etc.)."""
    if not url or not isinstance(url, str):
        return False
    lu = url.lower()
    return (
        '.m3u8' in lu
        or '.mpd' in lu
        or 'master.txt' in lu
        or ('/hls3/' in lu and any(x in lu for x in ('.txt', '.m3u8', '.urlset')))
        or any(q in lu for q in ('format=m3u8', 'type=m3u8', 'type=hls', 'format=mpd', 'type=dash'))
    )


_MAX_FALLBACK_DEPTH = 8


def download_single_video(
    url: str,
    output_path: str,
    thread_id: int = 0,
    audio_only: bool = False,
    max_resolution: Optional[int] = None,
    cookie_file: Optional[str] = None,
    cookies_from_browser: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    custom_title: Optional[str] = None,
    _auto_sniffed: bool = False,
    source_address: Optional[str] = None,
    max_workers: int = 1,
    concurrent_fragments: Optional[int] = None,
    embed_subtitles: bool = True,
    progress_callback: Optional[Any] = None,
    external_subtitles: Optional[List[Dict[str, Any]]] = None,
    cancel_event: Optional[threading.Event] = None,
    _origin_page_url: Optional[str] = None,
    _resniff_attempted: bool = False,
    browser_mode: str = "auto",
    _hls_ffmpeg_fallback: bool = False,
    _subtitle_fallback_attempted: bool = False,
    _mkv_fallback_attempted: bool = False,
    _curl_cffi_relay_attempted: bool = False,
    _origin_ref_fallback_attempted: bool = False,
    audio_pref: str = "sub",
    _fallback_depth: int = 0,
    _orig_referer: Optional[str] = None,
    _orig_custom_headers: Optional[Dict[str, str]] = None,
    _orig_source_address: Optional[str] = None,
) -> dict:
    """
    Download a single video, playlist, or channel from YouTube or any supported site.

    Args:
        url (str): URL to download
        output_path (str): Directory to save the download
        thread_id (int): Thread identifier for logging
        audio_only (bool): If True, download audio only in MP3 format
        max_resolution (int, optional):
            Maximum video height
            (e.g. 720, 1080, 1440, 2160)
        cookie_file (str, optional):
            Path to a Netscape-format cookies.txt file
        cookies_from_browser (str, optional):
            Browser name to extract cookies from
            (e.g. 'chrome', 'firefox', 'edge', 'brave')
        referer (str, optional):
            Custom HTTP Referer header URL
        custom_headers (dict, optional):
            Custom HTTP headers to include with requests
        custom_title (str, optional):
            Custom title to use for the downloaded file
        _auto_sniffed (bool):
            Internal flag to prevent recursion loops during auto-sniffing
        source_address (str, optional):
            Client IP binding (e.g. '0.0.0.0' for IPv4)
        max_workers (int):
            Number of concurrent download workers (used for tuning fragment concurrency)

    Returns:
        dict: Result status
    """

    if cancel_event and cancel_event.is_set():
        return {
            'url': url,
            'success': False,
            'count': 0,
            'cancelled': True,
            'message': f"🛑 [Thread {thread_id}] Cancelled by user."
        }

    if _fallback_depth > _MAX_FALLBACK_DEPTH:
        return {
            'url': url,
            'success': False,
            'count': 0,
            'message': f"❌ [Thread {thread_id}] Aborted fallback loop after {_MAX_FALLBACK_DEPTH} retries for '{url}'."
        }

    def _recurse_with(**overrides) -> dict:
        params = {
            'url': url,
            'output_path': output_path,
            'thread_id': thread_id,
            'audio_only': audio_only,
            'max_resolution': max_resolution,
            'cookie_file': cookie_file,
            'cookies_from_browser': cookies_from_browser,
            'referer': referer,
            'custom_headers': custom_headers,
            'custom_title': custom_title,
            '_auto_sniffed': _auto_sniffed,
            'source_address': source_address,
            'max_workers': max_workers,
            'concurrent_fragments': concurrent_fragments,
            'embed_subtitles': embed_subtitles,
            'progress_callback': progress_callback,
            'external_subtitles': external_subtitles,
            'cancel_event': cancel_event,
            '_origin_page_url': _origin_page_url,
            '_resniff_attempted': _resniff_attempted,
            'browser_mode': browser_mode,
            '_hls_ffmpeg_fallback': _hls_ffmpeg_fallback,
            '_subtitle_fallback_attempted': _subtitle_fallback_attempted,
            '_mkv_fallback_attempted': _mkv_fallback_attempted,
            '_curl_cffi_relay_attempted': _curl_cffi_relay_attempted,
            '_origin_ref_fallback_attempted': _origin_ref_fallback_attempted,
            'audio_pref': audio_pref,
            '_fallback_depth': _fallback_depth + 1,
            '_orig_referer': _orig_referer,
            '_orig_custom_headers': _orig_custom_headers,
            '_orig_source_address': _orig_source_address,
        }
        params.update(overrides)
        return download_single_video(**params)

    output_path = sanitize_path(output_path)
    os.makedirs(output_path, exist_ok=True)

    domain = (urlparse(url).netloc or '').split(':')[0].lower()
    _pre_sniff_attempted = False
    with _META_CACHE_LOCK:
        is_known_sniff = domain in _known_sniff_domains
    if not _auto_sniffed and is_known_sniff and is_sniffer_available():
        _pre_sniff_attempted = True
        safe_print(
            f"\n🔍 [Thread {thread_id}] Streaming site detected ('{domain}').\n"
            f"🤖 Universal Sniffer: Launching browser to intercept video stream (.m3u8/.mpd)..."
        )
        sniffed_res = _execute_stream_sniff(
            url=url,
            output_path=output_path,
            thread_id=thread_id,
            audio_only=audio_only,
            max_resolution=max_resolution,
            cookie_file=cookie_file,
            cookies_from_browser=cookies_from_browser,
            referer=referer,
            custom_headers=custom_headers,
            custom_title=custom_title,
            source_address=source_address,
            max_workers=max_workers,
            concurrent_fragments=concurrent_fragments,
            embed_subtitles=embed_subtitles,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
            browser_mode=browser_mode,
            audio_pref=audio_pref,
        )
        if sniffed_res is not None:
            return sniffed_res
        return {
            'url': url,
            'success': False,
            'count': 0,
            'message': f"❌ [Thread {thread_id}] Could not extract an active video stream from '{domain}'.",
        }

    if audio_only:
        format_selector = 'bestaudio/best'
        postprocessors = [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }]

        safe_print(f"🎵 [Thread {thread_id}] Audio-only mode: Downloading MP3...")

        archive_name = '.audio_download_archive'

    else:
        # Use separate video+audio streams for best quality
        # Note: h264 (avc1) maxes at 1080p on YouTube;
        # VP9/AV1 are used for 1440p/4K
        if max_resolution:
            # User specified a max resolution; include /bestvideo+bestaudio/best fallback
            # so streams without height metadata (e.g. HLS variants) do not fail with
            # 'Requested format is not available'.
            format_selector = (
                f'bestvideo[height<={max_resolution}]'
                f'+bestaudio/'
                f'best[height<={max_resolution}]/'
                f'bestvideo+bestaudio/best'
            )
        else:
            # No limit, get best available quality
            format_selector = 'bestvideo+bestaudio/best'

        postprocessors = []

        archive_name = '.video_download_archive'

    cookie_opts = {}
    if cookie_file:
        cookie_opts['cookiefile'] = cookie_file
    if cookies_from_browser:
        cookie_opts['cookiesfrombrowser'] = (cookies_from_browser,)

    info_opts = {}
    if referer:
        info_opts['referer'] = referer
    if custom_headers:
        info_opts['http_headers'] = custom_headers
    if source_address:
        info_opts['source_address'] = source_address

    content_type, content_info = get_url_info(url, cookie_opts, extra_opts=info_opts)

    # get_url_info falls back to an empty dict when extraction fails or
    # returns nothing. The archive is still keyed on the video id, which
    # the URL carries, so derive it rather than losing the skip.
    archive_info = content_info

    if content_type == 'video' and not (content_info or {}).get('id'):

        fallback_id = extract_video_id(url)

        if fallback_id:
            archive_info = {
                'id': fallback_id,
                'url': url,
                'title': custom_title or fallback_id
            }

    is_generic_stream = _auto_sniffed or _is_stream_manifest_url(url)

    if is_generic_stream and custom_title:
        from yt_dlp.utils import sanitize_filename
        safe_title = sanitize_filename(custom_title, restricted=False)
        safe_title = re.sub(r'[\\/*?:"<>|]', '_', safe_title).strip(' .')
        safe_title = re.sub(r'\s+', ' ', safe_title)
        if len(safe_title.encode('utf-8')) > 180:
            safe_title = truncate_to_bytes(safe_title, 180)
        ext = 'mp3' if audio_only else 'mp4'
        dest_file = os.path.join(output_path, f"{safe_title}.{ext}")
        temp_fix_file = os.path.join(output_path, f"{safe_title}.temp.{ext}")
        part_file = os.path.join(output_path, f"{safe_title}.{ext}.part")
        ytdl_file = os.path.join(output_path, f"{safe_title}.{ext}.ytdl")
        if (
            os.path.isfile(dest_file)
            and os.path.getsize(dest_file) > 1024 * 1024
            and not os.path.exists(part_file)
            and not os.path.exists(ytdl_file)
        ):
            if os.path.isfile(temp_fix_file) and os.path.getsize(temp_fix_file) > 1024 * 1024:
                try:
                    _safe_replace_file(temp_fix_file, dest_file)
                except Exception:
                    pass
            if embed_subtitles and not audio_only and not has_subtitle_stream(dest_file):
                sub_sources = external_subtitles or _find_sidecar_subtitles(dest_file)
                if sub_sources:
                    try:
                        if embed_soft_subtitles(dest_file, sub_sources, custom_headers, thread_id) and not external_subtitles and has_subtitle_stream(dest_file):
                            for s_track in sub_sources:
                                try:
                                    if os.path.isfile(s_track['url']):
                                        os.remove(s_track['url'])
                                except Exception:
                                    pass
                    except Exception:
                        pass
            safe_print(
                f"⏭️  [Thread {thread_id}] "
                f"Episode '{safe_title}.{ext}' already downloaded. Skipping."
            )
            with _STREAM_CACHE_LOCK:
                _STREAM_CACHE.pop(url, None)
                if _origin_page_url:
                    _STREAM_CACHE.pop(_origin_page_url, None)
                _STREAM_CACHE_COND.notify_all()
            return {
                'url': url,
                'success': True,
                'count': 1,
                'skipped': True,
                'message': (
                    f"⏭️  [Thread {thread_id}] "
                    f"Episode '{safe_title}.{ext}' was already downloaded."
                )
            }

    downloader_options = {
        'format': format_selector,

        # For playlists/channels, skip unavailable entries (e.g. removed
        # videos) instead of aborting the whole batch. Single videos still
        # fail loudly since there's nothing else to continue past.
        'ignoreerrors': 'only_download' if content_type in ('playlist', 'channel') else False,

        'no_warnings': False,
        'noplaylist': False,
        'extract_flat': False,

        'postprocessors': postprocessors,

        'keepvideo': False,
        'clean_infojson': True,

        'socket_timeout': 30,
        'retries': 15 if is_generic_stream else MAX_RETRIES,
        'fragment_retries': 15 if is_generic_stream else 10,
        'skip_unavailable_fragments': False,
        'retry_sleep_functions': {
            'http': lambda n: min(1.5 * (1.5 ** n), 20.0),
            'fragment': lambda n: min(1.5 * (1.5 ** n), 20.0),
            'file_access': lambda n: min(1.0 + n, 5.0)
        },

        # Resume interrupted downloads
        'continuedl': True,

        # Download multiple HLS/DASH fragments concurrently; allow explicit high-speed override from workflow_engine
        'concurrent_fragment_downloads': (
            max(1, min(32, int(concurrent_fragments)))
            if concurrent_fragments is not None
            else (
                (3 if max_workers <= 2 else 2)
                if is_generic_stream
                else (max(4, min(DEFAULT_CONCURRENT_FRAGMENTS, 24 // max_workers)) if max_workers > 1 else DEFAULT_CONCURRENT_FRAGMENTS)
            )
        ),
        'buffersize': 4 * 1024 * 1024,

        # Keep .part files for resumable downloads
        'part': True,

        # Skip ONLY fully completed downloads (exclude generic streams to prevent 'generic master' collision across episodes)
        'download_archive': (
            None if is_generic_stream else os.path.join(output_path, archive_name)
        ),

        # Allow yt-dlp to fetch JS challenge solver scripts
        # from GitHub. Without this, YouTube may only serve
        # low-quality streams.
        'remote_components': ['ejs:github'],
    }
    if not is_generic_stream:
        downloader_options['http_chunk_size'] = 10485760

    if cookie_file:
        downloader_options['cookiefile'] = cookie_file

    if cookies_from_browser and not is_generic_stream:
        downloader_options['cookiesfrombrowser'] = (
            cookies_from_browser,
        )

    if referer:
        downloader_options['referer'] = referer

    if custom_headers:
        downloader_options['http_headers'] = custom_headers

    if source_address:
        downloader_options['source_address'] = source_address

    downloader_options['hls_prefer_native'] = not _hls_ffmpeg_fallback

    # Apply curl_cffi TLS impersonation for ALL streams (including sniffed HLS/DASH) to prevent Cloudflare TLS blocks
    downloader_options.update(_get_impersonate_opts(cookies_from_browser))

    ffmpeg_bin = _find_ffmpeg_binary()
    if ffmpeg_bin:
        downloader_options['ffmpeg_location'] = os.path.dirname(ffmpeg_bin)

    if not audio_only:
        downloader_options['merge_output_format'] = 'mkv' if _mkv_fallback_attempted else 'mp4'
        if embed_subtitles and not (is_generic_stream and external_subtitles):
            downloader_options['writesubtitles'] = True
            if not is_generic_stream:
                downloader_options['writeautomaticsub'] = True
            downloader_options['subtitlesformat'] = 'srt/vtt/best'
            downloader_options['subtitleslangs'] = ['en', 'en-US', 'en-GB', 'en-orig', 'eng', 'en.*']
            if ffmpeg_bin:
                postprocessors.append({
                    'key': 'FFmpegEmbedSubtitle',
                    'already_have_subtitle': False
                })

    if content_type == 'playlist':
        downloader_options['outtmpl'] = os.path.join(
            output_path,
            '%(playlist_title,playlist|Unknown Playlist)s',
            '%(playlist_index&{:03d}-|)s%(title)s [%(id)s].%(ext)s'
        )

        safe_print(
            f"📋 [Thread {thread_id}] "
            f"Detected playlist URL. "
            f"Downloading entire playlist..."
        )

        safe_print(
            f"📁 [Thread {thread_id}] "
            f"Files will be saved to: "
            f"{output_path}/[playlist_name]/"
        )

    elif content_type == 'channel':
        downloader_options['outtmpl'] = os.path.join(
            output_path,
            '%(uploader,channel,creator,uploader_id|Unknown Channel)s',
            '%(upload_date>%Y%m%d|)s%(upload_date&-|)s%(title)s [%(id)s].%(ext)s'
        )

        safe_print(
            f"📺 [Thread {thread_id}] "
            f"Detected channel URL. "
            f"Downloading entire channel..."
        )

        safe_print(
            f"📁 [Thread {thread_id}] "
            f"Files will be saved to: "
            f"{output_path}/[channel_name]/"
        )

    else:
        if custom_title:
            from yt_dlp.utils import sanitize_filename
            safe_title = sanitize_filename(custom_title, restricted=False)
            safe_title = re.sub(r'[\\/*?:"<>|]', '_', safe_title).strip(' .')
            safe_title = re.sub(r'\s+', ' ', safe_title)
            if len(safe_title.encode('utf-8')) > 180:
                safe_title = truncate_to_bytes(safe_title, 180)
            safe_tmpl = safe_title.replace('%', '%%')
            downloader_options['outtmpl'] = os.path.join(
                output_path,
                f"{safe_tmpl}.%(ext)s"
            )
        else:
            downloader_options['outtmpl'] = os.path.join(
                output_path,
                '%(title)s [%(id)s].%(ext)s'
            )

        safe_print(
            f"🎥 [Thread {thread_id}] "
            f"Detected single video URL. "
            f"Downloading {'audio' if audio_only else 'video'}..."
        )

        safe_print(
            f"📁 [Thread {thread_id}] "
            f"File will be saved to: {output_path}/"
        )

    if progress_callback or cancel_event:
        def _ydl_hook(d):
            if cancel_event and cancel_event.is_set():
                raise DownloadCancelled("Download cancelled by user")
            if not progress_callback:
                return
            try:
                st = d.get('status')
                if st == 'downloading':
                    progress_callback({
                        'status': 'downloading',
                        'downloaded_bytes': d.get('downloaded_bytes', 0),
                        'total_bytes': d.get('total_bytes') or d.get('total_bytes_estimate') or 0,
                        'speed': d.get('speed'),
                        'eta': d.get('eta'),
                        'fragment_index': d.get('fragment_index'),
                        'fragment_count': d.get('fragment_count'),
                        'filename': d.get('filename'),
                        'title': custom_title or (d.get('info_dict') or {}).get('title'),
                        'thread_id': thread_id
                    })
                elif st == 'finished':
                    progress_callback({
                        'status': 'finished',
                        'filename': d.get('filename'),
                        'title': custom_title or (d.get('info_dict') or {}).get('title'),
                        'thread_id': thread_id
                    })
            except Exception:
                pass

        downloader_options['progress_hooks'] = [_ydl_hook]
        if progress_callback:
            downloader_options['noprogress'] = True

    last_exception = None

    for attempt in range(1, MAX_RETRIES + 1):

        hls_relay = None
        download_target_url = url
        try:
            if _curl_cffi_relay_attempted and _is_curl_cffi_available():
                try:
                    hls_relay = _CurlCffiHlsRelay(
                        stream_url=url,
                        headers=custom_headers,
                        referer=referer,
                        cookie_file=cookie_file,
                        source_address=source_address,
                    )
                    download_target_url = hls_relay.root_url
                except Exception:
                    hls_relay = None
                    download_target_url = url

            with YoutubeDL(downloader_options) as ydl:
                if is_generic_stream and not hls_relay:
                    _attach_stream_query_forwarder(ydl, url)

                ydl.add_post_processor(
                    FilenameLengthLimiter(thread_id=thread_id),
                    when='pre_process'
                )

                # yt-dlp returns None when it recognizes a single video in
                # the download archive. Treat that as an intentional skip,
                # rather than retrying it as an extraction failure.
                if (
                    not is_generic_stream and
                    content_type == 'video' and
                    archive_info and
                    archive_info.get('id') not in ('master', 'index', 'playlist', 'video', 'manifest') and
                    ydl.in_download_archive(archive_info)
                ):
                    title = archive_info.get(
                        'title',
                        archive_info.get('id')
                    )

                    return {
                        'url': url,
                        'success': True,
                        'count': 0,
                        'skipped': True,
                        'message': (
                            f"⏭️  [Thread {thread_id}] "
                            f"Video '{title}' was already downloaded. "
                            f"Skipping it because it is in the archive."
                        )
                    }

                download_result = ydl.extract_info(
                    download_target_url,
                    download=True
                )

                if download_result is None:
                    raise Exception(
                        "Failed to extract downloadable content"
                    )

                if download_result.get('_type') == 'playlist':

                    title = download_result.get(
                        'title',
                        'Unknown Playlist'
                    )

                    entries = download_result.get('entries', [])

                    video_count = sum(
                        1 for entry in entries
                        if entry is not None
                    )

                    skipped_count = len(entries) - video_count

                    if video_count == 0:

                        # Nothing was downloaded. That is only a failure
                        # if the archive isn't the reason the entries are
                        # missing, since yt-dlp drops archived entries
                        # from the result entirely.
                        archived_count = count_archived_entries(url, ydl)

                        if archived_count:

                            # Every remaining entry, if any, was
                            # unavailable rather than downloadable.
                            unavailable_note = (
                                f" ({skipped_count} unavailable)"
                                if skipped_count
                                else ""
                            )

                            return {
                                'url': url,
                                'success': True,
                                'count': 0,
                                'skipped': True,
                                'message': (
                                    f"⏭️  [Thread {thread_id}] "
                                    f"{content_type.title()} '{title}' "
                                    f"was already downloaded. Skipping "
                                    f"{archived_count} archived "
                                    f"{'entries' if archived_count != 1 else 'entry'}"
                                    f"{unavailable_note}."
                                )
                            }

                        raise Exception(
                            "Playlist appears empty or unavailable"
                        )

                    print(
                        f"📋 [Thread {thread_id}] "
                        f"{content_type.title()}: "
                        f"'{title}' ({video_count} videos"
                        f"{f', {skipped_count} skipped' if skipped_count else ''})"
                    )

                    return {
                        'url': url,
                        'success': True,
                        'count': video_count,
                        'message': (
                            f"✅ [Thread {thread_id}] "
                            f"{content_type.title()} "
                            f"'{title}' download completed! "
                            f"({video_count} "
                            f"{'MP3s' if audio_only else 'videos'}"
                            f"{f', {skipped_count} unavailable/skipped' if skipped_count else ''}) "
                            f"📂 Location: {output_path}"
                        )
                    }

                else:

                    title = custom_title or download_result.get(
                        'title',
                        'Unknown'
                    )

                    target_file = None
                    if isinstance(download_result, dict):
                        req_dl = download_result.get('requested_downloads')
                        if req_dl and isinstance(req_dl, list) and req_dl[0].get('filepath'):
                            target_file = req_dl[0]['filepath']
                        elif download_result.get('_filename'):
                            target_file = download_result['_filename']
                    if not target_file and custom_title:
                        from yt_dlp.utils import sanitize_filename
                        s_title = sanitize_filename(custom_title, restricted=False)
                        s_title = re.sub(r'[\\/*?:"<>|]', '_', s_title).strip(' .')
                        s_title = re.sub(r'\s+', ' ', s_title)
                        if len(s_title.encode('utf-8')) > 180:
                            s_title = truncate_to_bytes(s_title, 180)
                        for cand_ext in ('mp4', 'mkv', 'webm'):
                            cand = os.path.join(output_path, f"{s_title}.{cand_ext}")
                            if os.path.isfile(cand):
                                target_file = cand
                                break

                    # Soft Subtitles Embedding for streams where yt-dlp did not embed subtitles
                    if embed_subtitles and not audio_only:
                        try:
                            if target_file and os.path.isfile(target_file):
                                if external_subtitles and not has_subtitle_stream(target_file):
                                    embed_soft_subtitles(
                                        video_file=target_file,
                                        subtitle_tracks=external_subtitles,
                                        custom_headers=custom_headers,
                                        thread_id=thread_id
                                    )
                                elif not external_subtitles and not has_subtitle_stream(target_file):
                                    sidecar_subs = _find_sidecar_subtitles(target_file)
                                    if sidecar_subs:
                                        if (
                                            embed_soft_subtitles(
                                                video_file=target_file,
                                                subtitle_tracks=sidecar_subs,
                                                custom_headers=custom_headers,
                                                thread_id=thread_id
                                            )
                                            and has_subtitle_stream(target_file)
                                        ):
                                            for s_track in sidecar_subs:
                                                try:
                                                    if os.path.isfile(s_track['url']):
                                                        os.remove(s_track['url'])
                                                except Exception:
                                                    pass
                        except Exception as sub_err:
                            safe_print(f"⚠️  [Thread {thread_id}] Subtitle embedding note: {sub_err}")

                    # Check stream fragment integrity
                    frag_stats = None
                    if isinstance(download_result, dict):
                        frag_stats = download_result.get('fragment_stats')
                    if not frag_stats and target_file:
                        frag_stats = _STREAM_FRAGMENT_TRACKER.get_stats(target_file)
                    if not frag_stats and isinstance(title, str):
                        frag_stats = _STREAM_FRAGMENT_TRACKER.get_stats(title)

                    if target_file:
                        _STREAM_FRAGMENT_TRACKER.clear_stream(target_file)

                    has_skipped_frags = False
                    if isinstance(frag_stats, dict):
                        tot = frag_stats.get('total')
                        rec = frag_stats.get('received')
                        skp = frag_stats.get('skipped') or []
                        if isinstance(tot, int) and tot > 0:
                            if skp:
                                has_skipped_frags = True
                                safe_print(
                                    f"  {C_AMBER}⚠️  [Thread {thread_id}] Fragment verification: {rec}/{tot} received "
                                    f"({len(skp)} missing/skipped: {sorted(list(skp))[:10]}{'...' if len(skp) > 10 else ''}){C_RESET}"
                                )
                            else:
                                safe_print(
                                    f"  {C_MINT}✨ [Thread {thread_id}] All fragments verified: {tot}/{tot} received "
                                    f"(100% complete, 0 missing).{C_RESET}"
                                )

                    # Compute final file size if available
                    final_filesize = None
                    if target_file and os.path.isfile(target_file):
                        try:
                            final_filesize = os.path.getsize(target_file)
                        except OSError:
                            pass

                    if has_skipped_frags:
                        if is_generic_stream and not _hls_ffmpeg_fallback:
                            safe_print(
                                f"  {C_AMBER}🔄 [Thread {thread_id}] Native HLS missed fragments; retrying with FFmpeg HLS demuxer...{C_RESET}"
                            )
                            return _recurse_with(_hls_ffmpeg_fallback=True)
                        return {
                            'url': url,
                            'success': False,
                            'partial': True,
                            'count': 0,
                            'title': title,
                            'filesize': final_filesize,
                            'fragments': frag_stats,
                            'message': (
                                f"⚠️  [Thread {thread_id}] Incomplete stream for '{title}': "
                                f"{frag_stats.get('received', 0)}/{frag_stats.get('total', 0)} fragments received "
                                f"({len(frag_stats.get('skipped', []))} missing)."
                            )
                        }

                    return {
                        'url': url,
                        'success': True,
                        'count': 1,
                        'title': title,
                        'filesize': final_filesize,
                        'fragments': frag_stats,
                        'message': (
                            f"✅ [Thread {thread_id}] "
                            f"{'Audio' if audio_only else 'Video'} "
                            f"'{title}' download completed! "
                            f"📂 Location: {output_path}"
                        )
                    }

        except Exception as error:

            last_exception = error
            err_str = str(error)

            if (cancel_event and cancel_event.is_set()) or "Download cancelled by user" in err_str:
                return {
                    'url': url,
                    'success': False,
                    'count': 0,
                    'cancelled': True,
                    'message': f"🛑 [Thread {thread_id}] Cancelled by user."
                }

            # Recover from Windows transient file-lock PermissionError (WinError 5 / 32) during FixupM3u8 rename
            if isinstance(error, PermissionError) or any(
                k in err_str for k in ("WinError 5", "WinError 32", "Access is denied")
            ):
                m_swap = re.search(r"['\"]([^'\"]+\.temp\.[^'\"]+)['\"]\s*->\s*['\"]([^'\"]+)['\"]", err_str)
                if m_swap:
                    temp_src, final_dst = m_swap.group(1), m_swap.group(2)
                    if os.path.isfile(temp_src) and os.path.getsize(temp_src) > 1024 * 1024:
                        try:
                            _safe_replace_file(temp_src, final_dst)
                            if embed_subtitles and not audio_only and external_subtitles and not has_subtitle_stream(final_dst):
                                embed_soft_subtitles(
                                    video_file=final_dst,
                                    subtitle_tracks=external_subtitles,
                                    custom_headers=custom_headers,
                                    thread_id=thread_id
                                )
                            recovered_title = custom_title or os.path.splitext(os.path.basename(final_dst))[0]
                            recovered_size = os.path.getsize(final_dst) if os.path.isfile(final_dst) else None
                            return {
                                'url': url,
                                'success': True,
                                'count': 1,
                                'title': recovered_title,
                                'filesize': recovered_size,
                                'message': (
                                    f"✅ [Thread {thread_id}] "
                                    f"{'Audio' if audio_only else 'Video'} "
                                    f"'{recovered_title}' download completed! "
                                    f"📂 Location: {output_path}"
                                )
                            }
                        except Exception:
                            pass

            # Subtitle download / embedding errors (e.g. YouTube 429 on subtitles or VTT mux error)
            # must never lose the video download itself.
            if embed_subtitles and not _subtitle_fallback_attempted and any(
                needle in err_str.lower()
                for needle in ("subtitles", "ffmpegembedsubtitle", "unable to download video subtitles")
            ):
                safe_print(
                    f"\n⚠️  [Thread {thread_id}] Subtitle fetch/mux failed ({err_str[:120]}).\n"
                    f"🔄 Retrying download without subtitle embedding so the video succeeds..."
                )
                return _recurse_with(embed_subtitles=False, _subtitle_fallback_attempted=True)

            # Container mux fallback: if mp4 merge fails due to codec incompatibility, retry as mkv
            if not audio_only and not _mkv_fallback_attempted and any(
                needle in err_str.lower()
                for needle in ("ffmpegmerger", "postprocessing", "could not write header", "codec not currently supported in container")
            ):
                safe_print(f"\n⚠️  [Thread {thread_id}] MP4 mux failed ({err_str[:120]}). Retrying merge as MKV...")
                return _recurse_with(_mkv_fallback_attempted=True)

            # Browser cookie lock or DPAPI decryption errors (e.g. Brave/Chrome/Edge app-bound encryption or open lock on Windows)
            if cookies_from_browser and any(needle in err_str.lower() for needle in [
                "cookie database", "could not copy", "cookie file", "database is locked",
                "dpapi", "decrypt", "failed to decrypt"
            ]):
                print(
                    f"\n⚠️  [Thread {thread_id}] Could not extract cookies from {cookies_from_browser.capitalize()} browser (Windows DPAPI / App-Bound encryption or locked file).\n"
                    f"🔄 Retrying download automatically without browser cookies..."
                )
                return _recurse_with(cookies_from_browser=None)

            domain = (urlparse(url).netloc or '').lower()
            is_native_platform = any(d in domain for d in [
                'youtube.com', 'youtu.be', 'vimeo.com', 'twitch.tv',
                'twitter.com', 'x.com', 'tiktok.com', 'instagram.com', 'soundcloud.com'
            ])

            # Sites without native yt-dlp extractors, generic extractors, or dynamic JS pages
            is_unsupported = (not is_native_platform) and (not _auto_sniffed) and (
                "[generic]" in err_str or
                any(needle in err_str for needle in [
                    "Unsupported URL",
                    "No video formats found",
                    "Direct video links were not found",
                    "Unable to download webpage",
                    "Unable to extract",
                    "Requested format is not available",
                    "Failed to parse",
                    "HTTP Error 403",
                    "HTTP Error 401",
                    "HTTP Error 503",
                    "403: Forbidden",
                    "Cloudflare",
                    "Connection timed out",
                    "TransportError",
                ])
            )

            if is_unsupported:
                if not _pre_sniff_attempted and is_sniffer_available():
                    print(
                        f"\n🔍 [Thread {thread_id}] Direct yt-dlp extractor unavailable or webpage blocked for this site.\n"
                        f"🤖 Universal Sniffer: Launching browser to intercept video stream (.m3u8/.mpd)..."
                    )
                    sniffed_res = _execute_stream_sniff(
                        url=url,
                        output_path=output_path,
                        thread_id=thread_id,
                        audio_only=audio_only,
                        max_resolution=max_resolution,
                        cookie_file=cookie_file,
                        cookies_from_browser=cookies_from_browser,
                        referer=referer,
                        custom_headers=custom_headers,
                        custom_title=custom_title,
                        source_address=source_address,
                        max_workers=max_workers,
                        embed_subtitles=embed_subtitles,
                        progress_callback=progress_callback,
                        cancel_event=cancel_event,
                        browser_mode=browser_mode,
                        audio_pref=audio_pref,
                    )
                    if sniffed_res is not None:
                        return sniffed_res

                hint_message = (
                    f"❌ [Thread {thread_id}] Unable to extract stream from '{url}'\n"
                    f"   Detail: {err_str[:220]}\n"
                    f"💡 Tips: Try 'Visible Browser' mode or paste the '.m3u8' via DevTools -> Copy as cURL."
                )
                return {
                    'url': url,
                    'success': False,
                    'count': 0,
                    'message': hint_message
                }

            if _auto_sniffed and not _hls_ffmpeg_fallback and any(
                needle in err_str.lower()
                for needle in ("did not get any data blocks", "fragment", "failed to parse", "invalid data", "empty")
            ):
                safe_print(f"\n🔄 [Thread {thread_id}] Native HLS error ({err_str[:100]}). Retrying with FFmpeg HLS demuxer...")
                return _recurse_with(_auto_sniffed=True, _hls_ffmpeg_fallback=True)

            is_cf_or_403 = (
                "Cloudflare" in err_str
                or "HTTP Error 403" in err_str
                or "HTTP Error 410" in err_str
                or ("403" in err_str and "Forbidden" in err_str)
            )
            if is_cf_or_403 and (_auto_sniffed or _is_stream_manifest_url(url)):
                if not _origin_ref_fallback_attempted:
                    hdr_ref = next(
                        (v for k, v in (custom_headers or {}).items() if k.lower() == 'referer' and v),
                        None,
                    )
                    origin_ref = _to_origin_referer(referer) or _to_origin_referer(hdr_ref)
                    if origin_ref:
                        clean_hdrs = dict(custom_headers or {})
                        for k in list(clean_hdrs.keys()):
                            if k.lower() in ('referer', 'origin'):
                                del clean_hdrs[k]
                        clean_hdrs['referer'] = origin_ref
                        clean_hdrs['origin'] = origin_ref.rstrip('/')
                        print(f"\n🔄 [Thread {thread_id}] HTTP 403/Cloudflare detected. Retrying with origin-only Referer ({origin_ref})...")
                        return _recurse_with(
                            referer=origin_ref,
                            custom_headers=clean_hdrs,
                            _origin_ref_fallback_attempted=True,
                        )
                if _auto_sniffed and not source_address:
                    print(f"\n🔄 [Thread {thread_id}] HTTP 403/Cloudflare detected on streaming CDN. Retrying with IPv4 socket binding...")
                    return _recurse_with(_auto_sniffed=True, source_address='0.0.0.0')
                if not _curl_cffi_relay_attempted and _is_stream_manifest_url(url) and _is_curl_cffi_available():
                    print(f"\n🔄 [Thread {thread_id}] HTTP 403/Cloudflare on HLS manifest. Routing stream through curl_cffi Chrome TLS relay...")
                    return _recurse_with(_curl_cffi_relay_attempted=True)
                if _auto_sniffed and _origin_page_url and not _resniff_attempted and is_sniffer_available():
                    print(f"\n🔄 [Thread {thread_id}] Stream token/session expired or blocked. Re-sniffing fresh stream URL...")
                    resniffed = _execute_stream_sniff(
                        url=_origin_page_url,
                        output_path=output_path,
                        thread_id=thread_id,
                        audio_only=audio_only,
                        max_resolution=max_resolution,
                        cookie_file=cookie_file,
                        cookies_from_browser=cookies_from_browser,
                        referer=_orig_referer,
                        custom_headers=_orig_custom_headers,
                        custom_title=custom_title,
                        source_address=_orig_source_address,
                        max_workers=max_workers,
                        embed_subtitles=embed_subtitles,
                        progress_callback=progress_callback,
                        cancel_event=cancel_event,
                        force_resniff=True,
                        browser_mode=browser_mode,
                        audio_pref=audio_pref,
                        _hls_ffmpeg_fallback=_hls_ffmpeg_fallback,
                        _subtitle_fallback_attempted=_subtitle_fallback_attempted,
                        _mkv_fallback_attempted=_mkv_fallback_attempted,
                        _fallback_depth=_fallback_depth + 1,
                    )
                    if resniffed is not None:
                        return resniffed

                hint_message = (
                    f"❌ [Thread {thread_id}] Protected stream: Cloudflare/CDN returned HTTP 403 Forbidden ({err_str[:160]}).\n"
                    f"💡 How to recover:\n"
                    f"   1. In your browser DevTools (F12 -> Network tab), right-click the '.m3u8' request.\n"
                    f"   2. Select 'Copy' -> 'Copy as cURL' and paste it here."
                )
                return {
                    'url': url,
                    'success': False,
                    'count': 0,
                    'message': hint_message
                }

            if attempt < MAX_RETRIES:

                retry_delay = (
                    RETRY_DELAY * (2 ** (attempt - 1))
                )

                print(
                    f"⚠️  [Thread {thread_id}] "
                    f"Attempt {attempt}/{MAX_RETRIES} failed: "
                    f"{str(error)[:200]}"
                )

                print(
                    f"🔄 Retrying in {retry_delay}s..."
                )

                if cancel_event:
                    if cancel_event.wait(retry_delay):
                        return {
                            'url': url,
                            'success': False,
                            'count': 0,
                            'cancelled': True,
                            'message': f"🛑 [Thread {thread_id}] Cancelled by user."
                        }
                else:
                    time.sleep(retry_delay)

            else:

                return {
                    'url': url,
                    'success': False,
                    'count': 0,
                    'message': (
                        f"❌ [Thread {thread_id}] "
                        f"Failed after {MAX_RETRIES} attempts. "
                        f"Last error: {str(last_exception)}"
                    )
                }
        finally:
            if hls_relay is not None:
                hls_relay.close()

    return {
        'url': url,
        'success': False,
        'count': 0,
        'message': (
            f"❌ [Thread {thread_id}] "
            f"Unexpected error: {str(last_exception)}"
        )
    }


def download_content(
    urls: List[str],
    output_path: Optional[str] = None,
    list_formats: bool = False,
    max_workers: int = DEFAULT_CONCURRENT_WORKERS,
    audio_only: bool = False,
    max_resolution: Optional[int] = None,
    cookie_file: Optional[str] = None,
    cookies_from_browser: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    embed_subtitles: bool = True,
    progress_callback: Optional[Any] = None,
    browser_mode: str = "auto",
    audio_pref: str = "sub",
) -> None:
    """
    Download video or audio content (single videos, playlists, or channels)
    from YouTube, Vimeo, TikTok, Twitter/X, Instagram, or any supported site
    in MP4 format or MP3 audio only.

    Supports multiple URLs for simultaneous downloading.
    """

    if output_path is None:
        output_path = os.path.join(os.getcwd(), 'downloads')
    else:
        output_path = sanitize_path(output_path)

    if list_formats:
        print("Available formats for the first provided URL:")
        first_u = urls[0][0] if isinstance(urls[0], tuple) else urls[0]
        get_available_formats(first_u)
        return

    os.makedirs(output_path, exist_ok=True)

    print(
        f"\n🚀 Starting download of {len(urls)} URL(s) "
        f"with {max_workers} concurrent "
        f"{'worker' if max_workers == 1 else 'workers'}..."
    )

    print(f"📁 Output directory: {output_path}")

    if audio_only:
        print("🎧 Format: MP3 Audio Only")

    elif max_resolution:
        lbl, *_ = get_resolution_label(max_resolution)
        print(f"🎧 Format: MP4 Video ({lbl})")

    else:
        print("🎧 Format: MP4 Video (best quality)")

    if cookie_file:
        print(f"🍪 Cookies: from file ({cookie_file})")

    elif cookies_from_browser:
        print(f"🍪 Cookies: from {cookies_from_browser} browser")

    if referer:
        print(f"🔗 Referer: {referer}")

    if custom_headers:
        print(f"🌐 Custom Headers: {len(custom_headers)} header(s) attached")

    if not audio_only and embed_subtitles:
        print("💬 Subtitles: Embedding English subtitles into MP4 (1 file)")

    cookie_opts = {}
    if cookie_file:
        cookie_opts['cookiefile'] = cookie_file
    if cookies_from_browser:
        cookie_opts['cookiesfrombrowser'] = (cookies_from_browser,)

    extra_opts = {}
    if referer:
        extra_opts['referer'] = referer
    if custom_headers:
        extra_opts['http_headers'] = custom_headers

    def _resolve_type(u: str) -> str:
        ck = _make_cache_key(u, cookie_opts, extra_opts)
        if ck in _url_info_cache:
            return _url_info_cache[ck][0]
        fast_t = fast_detect_content_type(u)
        if fast_t:
            return fast_t
        if len(urls) == 1:
            return get_content_type(u, cookie_opts, extra_opts=extra_opts if extra_opts else None)
        return 'video'

    def _extract_url_str(item):
        return item[0] if isinstance(item, tuple) else item

    raw_urls = [_extract_url_str(u) for u in urls]
    content_types = [_resolve_type(u) for u in raw_urls]

    playlist_count = sum(
        1 for ct in content_types
        if ct == 'playlist'
    )

    channel_count = sum(
        1 for ct in content_types
        if ct == 'channel'
    )

    video_count = len(urls) - playlist_count - channel_count

    content_summary = []

    if playlist_count > 0:
        content_summary.append(f"{playlist_count} playlist(s)")

    if channel_count > 0:
        content_summary.append(f"{channel_count} channel(s)")

    if video_count > 0:
        content_summary.append(f"{video_count} video(s)")

    if content_summary:
        print(f"📋 Content: {' + '.join(content_summary)}")

    else:
        print("🎥 Content: Unknown content type")

    print("-" * 60)

    results = []

    temp_cookie_file = None
    effective_cookie_file = cookie_file
    effective_cookies_from_browser = cookies_from_browser
    if cookies_from_browser and not cookie_file:
        safe_print(f"🍪 [Cookie Auth] Caching session cookies from {cookies_from_browser.title()} for parallel workers...")
        temp_cookie_file = extract_and_export_browser_cookies(cookies_from_browser)
        if temp_cookie_file:
            effective_cookie_file = temp_cookie_file
        # Whether extraction succeeded (using temp_cookie_file) or failed (e.g. Windows DPAPI lock),
        # avoid repeating browser cookie extraction in every worker thread.
        effective_cookies_from_browser = None

    cli_tracker = None
    if progress_callback is None and _IS_TTY:
        cli_tracker = ClaudeLiveProgressTracker(len(urls))
        active_progress_cb = cli_tracker.update
    else:
        active_progress_cb = progress_callback

    _native_domains = (
        'youtube.com', 'youtu.be', 'vimeo.com', 'twitch.tv',
        'twitter.com', 'x.com', 'tiktok.com', 'instagram.com', 'soundcloud.com'
    )
    is_native_batch = all(
        any(d in ((urlparse(u).netloc or '').split(':')[0].lower()) for d in _native_domains)
        for u in raw_urls
    )
    effective_workers = max_workers
    if len(urls) > 3 and not is_native_batch and max_workers > 2:
        effective_workers = 2
        safe_print(f"🛡️ Long series ({len(urls)} items) on streaming host: pacing to {effective_workers} workers to avoid Cloudflare rate-limits.")

    prefetcher = None
    if len(urls) > 1 and is_sniffer_available() and not is_native_batch:
        prefetcher = StreamPrefetcher(urls, max_workers=effective_workers, buffer_size=1, browser_mode=browser_mode, audio_pref=audio_pref, cookie_file=effective_cookie_file)
        prefetcher.start()

    try:
        with ThreadPoolExecutor(max_workers=effective_workers) as executor:

            future_to_meta = {}
            for i, item in enumerate(urls):
                if i > 0 and len(urls) > 1:
                    time.sleep(1.5 if (len(urls) > 3 and not is_native_batch) else 0.5)
                if isinstance(item, tuple):
                    u, subfolder = item[0], item[1]
                    out_dir = os.path.join(output_path, subfolder) if subfolder else output_path
                else:
                    u = item
                    out_dir = output_path
                out_dir = sanitize_path(out_dir)
                os.makedirs(out_dir, exist_ok=True)
                tid = i + 1
                future = executor.submit(
                    download_single_video,
                    u,
                    out_dir,
                    tid,
                    audio_only,
                    max_resolution,
                    effective_cookie_file,
                    effective_cookies_from_browser,
                    referer,
                    custom_headers,
                    None,  # custom_title
                    False, # _auto_sniffed
                    None,  # source_address
                    effective_workers,
                    embed_subtitles,
                    active_progress_cb,
                    None,  # external_subtitles
                    None,  # cancel_event
                    None,  # _origin_page_url
                    False, # _resniff_attempted
                    browser_mode,
                    audio_pref=audio_pref,
                )
                future_to_meta[future] = (u, tid)

            for future in as_completed(future_to_meta):

                url, tid = future_to_meta[future]

                try:
                    result = future.result()

                except Exception as error:
                    # One URL failing unexpectedly must not discard the
                    # results of every other URL in the batch.
                    result = {
                        'url': url,
                        'success': False,
                        'count': 0,
                        'message': (
                            f"❌ Unexpected error: {error}"
                        )
                    }

                results.append(result)

                if cli_tracker:
                    cli_tracker.item_completed(
                        thread_id=tid,
                        title=result.get('title') or url,
                        size_bytes=result.get('filesize'),
                        fragments=result.get('fragments'),
                        success=bool(result.get('success')),
                    )
                else:
                    safe_print(result['message'])
    finally:
        if prefetcher:
            prefetcher.stop()
        if temp_cookie_file and os.path.exists(temp_cookie_file):
            try:
                os.remove(temp_cookie_file)
            except Exception:
                pass
        if cli_tracker:
            success_count = sum(1 for r in results if r.get('success'))
            stream_results = [
                r for r in results
                if isinstance(r.get('fragments'), dict) and isinstance(r['fragments'].get('total'), int) and r['fragments']['total'] > 0
            ]
            cli_tracker.finish(success_count, output_path, stream_results=stream_results)

    print("\n" + "=" * 60)
    print("📊 DOWNLOAD SUMMARY")
    print("=" * 60)

    successful_downloads = [
        r for r in results
        if r['success']
    ]

    failed_downloads = [
        r for r in results
        if not r['success']
    ]

    skipped_downloads = [
        r for r in successful_downloads
        if r.get('skipped')
    ]

    total_successful_count = sum(
        r.get('count', 1)
        for r in successful_downloads
    )

    # A failed result carries no file count, so this is a URL count
    total_failed_count = len(failed_downloads)

    total_skipped_count = len(skipped_downloads)

    print(
        f"✅ Successful downloads: "
        f"{total_successful_count} "
        f"{'files' if total_successful_count != 1 else 'file'}"
    )

    print(
        f"❌ Failed downloads: "
        f"{total_failed_count} "
        f"{'URLs' if total_failed_count != 1 else 'URL'}"
    )

    if total_skipped_count:
        print(
            f"⏭️  Already downloaded: "
            f"{total_skipped_count} "
            f"{'items' if total_skipped_count != 1 else 'item'} skipped"
        )

    # Stream Fragment Verification Breakdown
    stream_results = [
        r for r in results
        if isinstance(r.get('fragments'), dict) and isinstance(r['fragments'].get('total'), int) and r['fragments']['total'] > 0
    ]
    if stream_results:
        print("\n" + "─" * 40)
        print("🧩 Stream Fragment Verification:")
        any_missing = False
        for r in stream_results:
            st = r['fragments']
            t = r.get('title') or r.get('url')
            tot = st['total']
            rec = st['received']
            skp = st.get('skipped', [])
            if skp:
                any_missing = True
                print(f"   ⚠️  {t}: {rec}/{tot} fragments ({len(skp)} missing/skipped: {skp[:10]}{'...' if len(skp) > 10 else ''})")
            else:
                print(f"   ✅ {t}: All {tot}/{tot} fragments received (100% complete, 0 missing)")
        if not any_missing:
            print("   ✨ All streamed media verified complete with zero dropped fragments.")

    if failed_downloads:

        print("\n❌ Failed URLs:")

        for result in failed_downloads:
            print(f"   • {result['url']}")
            print(f"     Reason: {result['message']}")

    if total_successful_count and failed_downloads:
        print(f"\n📂 Downloaded files saved to: {output_path}")

    elif total_successful_count:
        print(f"\n🎉 All files saved to: {output_path}")

    elif skipped_downloads and not failed_downloads:
        print("\n✅ No new downloads needed; all items were already downloaded.")


def estimate_media_size(
    url: str,
    max_resolution: Optional[int] = None,
    audio_only: bool = False,
    cookie_file: Optional[str] = None,
    cookies_from_browser: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    timeout: float = 6.0
) -> Optional[int]:
    """
    Estimate the size in bytes of a video/audio stream or episode before downloading.
    Uses fast metadata inspection without downloading media content.
    Returns estimated size in bytes, or a realistic heuristic fallback.
    """
    if not url:
        return None

    clean_url = url[0] if isinstance(url, tuple) else url

    # 1. Direct file check (.mp4, .mkv, .ts, etc.) via HEAD / byte range request
    try:
        probe_headers = {'User-Agent': 'Mozilla/5.0', 'Range': 'bytes=0-0'}
        if referer:
            probe_headers['Referer'] = referer
        if custom_headers:
            probe_headers.update(custom_headers)
        try:
            from curl_cffi import requests as c_requests
            resp_c = c_requests.get(clean_url, headers=probe_headers, impersonate="chrome", timeout=3.0)
            cr = resp_c.headers.get('Content-Range')
            if cr and '/' in cr:
                tot = cr.split('/')[-1]
                if tot.isdigit() and int(tot) > 1024:
                    return int(tot)
            cl = resp_c.headers.get('Content-Length')
            if cl and cl.isdigit() and int(cl) > 1024:
                return int(cl)
        except Exception:
            req = urllib.request.Request(clean_url, headers=probe_headers)
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                cr = resp.headers.get('Content-Range')
                if cr and '/' in cr:
                    tot = cr.split('/')[-1]
                    if tot.isdigit() and int(tot) > 1024:
                        return int(tot)
                cl = resp.headers.get('Content-Length')
                if cl and cl.isdigit() and int(cl) > 1024:
                    return int(cl)
    except Exception:
        pass

    # 2. Fast metadata extraction with yt-dlp
    try:
        ydl_opts = {
            'quiet': True,
            'skip_download': True,
            'no_warnings': True,
            'extract_flat': False,
            'socket_timeout': timeout,
            'logger': _QuietLogger(),
        }
        if cookie_file and os.path.isfile(cookie_file):
            ydl_opts['cookiefile'] = cookie_file
        elif cookies_from_browser:
            ydl_opts['cookiesfrombrowser'] = (cookies_from_browser,)
        if referer:
            ydl_opts['referer'] = referer
        if custom_headers:
            ydl_opts['http_headers'] = custom_headers

        info = _full_info_cache.get(clean_url)
        if not info:
            with YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(clean_url, download=False)
                if info:
                    _full_info_cache[clean_url] = info
        if info:
            duration = info.get('duration')

            if audio_only:
                if info.get('filesize'):
                    return int(info['filesize'])
                if info.get('filesize_approx'):
                    return int(info['filesize_approx'])
                formats = info.get('formats') or []
                audio_fmts = [f for f in formats if f.get('vcodec') == 'none' and f.get('acodec') != 'none']
                if audio_fmts:
                    best_a = audio_fmts[-1]
                    if best_a.get('filesize'):
                        return int(best_a['filesize'])
                    if best_a.get('filesize_approx'):
                        return int(best_a['filesize_approx'])
                    abr = best_a.get('abr') or best_a.get('tbr') or 192
                    if duration:
                        return int((abr * 1000 / 8) * duration)
                if duration:
                    return int((192 * 1000 / 8) * duration)
                return int(40 * 1024 * 1024)

            # Video size extraction
            if info.get('filesize'):
                return int(info['filesize'])
            if info.get('filesize_approx'):
                return int(info['filesize_approx'])

            formats = info.get('formats') or []
            if formats:
                target_h = max_resolution or 1080
                video_fmts = [f for f in formats if f.get('vcodec') != 'none' and (f.get('height') or 0) <= target_h]
                if not video_fmts:
                    video_fmts = [f for f in formats if f.get('vcodec') != 'none']
                if video_fmts:
                    best_v = video_fmts[-1]
                    v_size = best_v.get('filesize') or best_v.get('filesize_approx')
                    if not v_size and duration and (best_v.get('tbr') or best_v.get('vbr')):
                        v_size = int(((best_v.get('tbr') or best_v.get('vbr')) * 1000 / 8) * duration)

                    # Check separate audio stream
                    if best_v.get('acodec') == 'none':
                        a_fmts = [f for f in formats if f.get('vcodec') == 'none' and f.get('acodec') != 'none']
                        a_size = 0
                        if a_fmts:
                            best_a = a_fmts[-1]
                            a_size = best_a.get('filesize') or best_a.get('filesize_approx') or 0
                            if not a_size and duration and (best_a.get('abr') or best_a.get('tbr')):
                                a_size = int(((best_a.get('abr') or best_a.get('tbr')) * 1000 / 8) * duration)
                        if v_size:
                            return int(v_size + (a_size or (duration * 24000 if duration else 25 * 1024 * 1024)))
                    elif v_size:
                        return int(v_size)

            tbr = info.get('tbr') or info.get('vbr')
            if tbr and duration:
                return int((tbr * 1000 / 8) * duration)
            if duration:
                bitrate_map = {2160: 12_000_000, 1440: 6_000_000, 1080: 2_500_000, 720: 1_300_000, 480: 750_000}
                bps = bitrate_map.get(max_resolution, 2_500_000)
                return int((bps / 8) * duration)
    except Exception:
        pass

    # 3. Fallback heuristic for standard 24-minute episode if live metadata query is blocked
    default_dur = 24 * 60
    if audio_only:
        return int((192_000 / 8) * default_dur)
    bitrate_map = {2160: 12_000_000, 1440: 6_000_000, 1080: 2_500_000, 720: 1_300_000, 480: 750_000}
    bps = bitrate_map.get(max_resolution, 2_500_000)
    return int((bps / 8) * default_dur)


# Backward compatibility alias
download_youtube_content = download_content

DEFAULT_REPO_URL = "https://github.com/Abhishek-Gali/UVDownloader"


def ensure_ffmpeg_installed() -> bool:
    """
    Check if FFmpeg & FFprobe are available (on PATH or in WinGet/local dirs).
    On Windows, automatically installs FFmpeg via winget if missing.
    """
    import shutil
    import subprocess

    ffmpeg_bin = _find_ffmpeg_binary()
    ffprobe_bin = _find_ffprobe_binary()
    if ffmpeg_bin and ffprobe_bin:
        print(f"🎬 FFmpeg ready: {ffmpeg_bin}")
        return True

    if os.name != 'nt':
        print("⚠️  FFmpeg not found. Install FFmpeg with your package manager to enable soft subtitle embedding.")
        return False

    winget_bin = shutil.which("winget")
    if not winget_bin or "winget" not in os.path.basename(winget_bin).lower():
        print("⚠️  FFmpeg not found and 'winget' is unavailable. Install FFmpeg manually to enable MP4 subtitle muxing.")
        return False

    print("🎬 FFmpeg not found. Installing FFmpeg via winget...")
    for pkg_id in ("yt-dlp.FFmpeg", "Gyan.FFmpeg"):
        try:
            res = subprocess.run(
                [
                    winget_bin, "install", "--id", pkg_id, "-e",
                    "--accept-package-agreements", "--accept-source-agreements",
                ],
                stdin=subprocess.DEVNULL,
                timeout=300,
                check=False,
            )
            if res.returncode == 0 or (_find_ffmpeg_binary() and _find_ffprobe_binary()):
                installed_bin = _find_ffmpeg_binary()
                if installed_bin:
                    print(f"✅ FFmpeg installed successfully: {installed_bin}")
                else:
                    print("✅ FFmpeg installed via winget! (Restart terminal if PATH hasn't refreshed.)")
                return True
        except Exception as exc:
            print(f"⚠️  winget install {pkg_id} failed: {exc}")

    print("⚠️  Could not install FFmpeg automatically via winget. Subtitles will be saved as external .srt files.")
    return False


def self_update(repo_url: str = DEFAULT_REPO_URL) -> bool:
    """
    Update Universal Video Downloader in-place from GitHub without deleting/re-cloning.
    Uses `git pull` when inside a Git repository, or downloads the latest ZIP archive
    from GitHub as a fallback while preserving downloads/, venv/, and cookie files.
    """
    import shutil
    import subprocess
    import tempfile
    import zipfile
    import urllib.request

    app_dir = os.path.dirname(os.path.abspath(__file__))
    print("🔄 Checking for updates from GitHub...")
    print(f"   Repository: {repo_url}")

    git_dir = os.path.join(app_dir, ".git")
    git_bin = shutil.which("git")

    if os.path.isdir(git_dir) and git_bin:
        try:
            fetch_res = subprocess.run(
                [git_bin, "fetch", "origin", "main"],
                cwd=app_dir,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if fetch_res.returncode != 0:
                print(f"⚠️  Could not fetch from origin: {fetch_res.stderr.strip()}")
                return False

            count_res = subprocess.run(
                [git_bin, "rev-list", "HEAD..origin/main", "--count"],
                cwd=app_dir,
                capture_output=True,
                text=True,
                timeout=10,
            )
            behind_count = int((count_res.stdout or "0").strip() or "0")
            if behind_count == 0:
                print("✅ Already on the latest version!")
                ensure_ffmpeg_installed()
                return True

            print(f"📥 Found {behind_count} new commit(s). Pulling latest changes...")
            pull_res = subprocess.run(
                [git_bin, "pull", "--ff-only", "origin", "main"],
                cwd=app_dir,
                capture_output=True,
                text=True,
                timeout=60,
            )
            if pull_res.returncode != 0:
                print("ℹ️  Local changes detected; stashing and rebasing onto origin/main...")
                pull_res = subprocess.run(
                    [git_bin, "pull", "--rebase", "--autostash", "origin", "main"],
                    cwd=app_dir,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
            if pull_res.returncode != 0:
                print(f"❌ Update failed: {pull_res.stderr.strip() or pull_res.stdout.strip()}")
                return False

            req_path = os.path.join(app_dir, "requirements.txt")
            if os.path.isfile(req_path):
                print("📦 Updating Python dependencies...")
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-r", req_path, "--upgrade", "--quiet"],
                    cwd=app_dir,
                    timeout=120,
                )
            ensure_ffmpeg_installed()
            print("✅ Successfully updated to the latest version!")
            return True
        except Exception as exc:
            print(f"❌ Git update failed: {exc}")
            return False

    # Fallback: download latest main branch ZIP archive from GitHub
    zip_url = f"{repo_url.rstrip('/')}/archive/refs/heads/main.zip"
    preserve_dirs = {"downloads", "test_downloads", "venv", ".venv", "__pycache__", ".git"}
    tmp_dir = tempfile.mkdtemp(prefix="uvd_update_")
    zip_path = os.path.join(tmp_dir, "main.zip")
    try:
        print(f"📥 Downloading latest archive from {zip_url}...")
        req = urllib.request.Request(zip_url, headers={"User-Agent": "UVDownloader-Updater"})
        with urllib.request.urlopen(req, timeout=45) as resp, open(zip_path, "wb") as out_f:
            shutil.copyfileobj(resp, out_f)

        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(tmp_dir)

        extracted_roots = [
            os.path.join(tmp_dir, d)
            for d in os.listdir(tmp_dir)
            if os.path.isdir(os.path.join(tmp_dir, d))
        ]
        if not extracted_roots:
            print("❌ Downloaded archive was empty.")
            return False

        src_root = extracted_roots[0]
        for root, dirs, files in os.walk(src_root):
            rel = os.path.relpath(root, src_root)
            top_part = rel.split(os.sep)[0] if rel != "." else ""
            if top_part in preserve_dirs:
                dirs[:] = []
                continue
            dest_dir = app_dir if rel == "." else os.path.join(app_dir, rel)
            os.makedirs(dest_dir, exist_ok=True)
            for fname in files:
                if "cookies" in fname.lower() and fname.lower().endswith(".txt"):
                    continue
                shutil.copy2(os.path.join(root, fname), os.path.join(dest_dir, fname))

        req_path = os.path.join(app_dir, "requirements.txt")
        if os.path.isfile(req_path):
            print("📦 Updating Python dependencies...")
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", req_path, "--upgrade", "--quiet"],
                cwd=app_dir,
                timeout=120,
            )
        ensure_ffmpeg_installed()
        print("✅ Successfully updated to the latest version!")
        return True
    except Exception as exc:
        print(f"❌ Archive update failed: {exc}")
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":

    disable_windows_quick_edit()

    if len(sys.argv) > 1 and sys.argv[1].lower() in ('--update', '-u', 'update'):
        ok = self_update()
        sys.exit(0 if ok else 1)

    elif (
        len(sys.argv) > 1 and
        sys.argv[1] == '--list-formats'
    ):

        url = input(
            "Enter the video URL to list formats: "
        )

        download_content(
            [url],
            list_formats=True
        )

    else:

        print_claude_banner()

        print_claude_card('💡 Supported Content & Inputs', [
            f"{C_PURPLE}• 1000+ Platforms:{C_RESET} YouTube, TikTok, Instagram, Twitter/X, Vimeo, AniWatch, Twitch, etc.",
            f"{C_CYAN}• Streaming Portals:{C_RESET} Auto-sniffs .m3u8/.mpd streams & bypasses Cloudflare",
            f"{C_MINT}• Multi-Episode:{C_RESET}     Auto-probes TV/Anime seasons & queues full series",
            f"{C_DIM}• Accepted Inputs:{C_RESET}   Single URL, comma/space separated, or paste DevTools cURL"
        ])
        print()

        user_input = input(f"{C_BOLD}{C_CYAN}❯{C_RESET} Enter video URL(s): ")

        # Auto-read multi-line DevTools cURL continuations (\ or ^ at end of line)
        if user_input.strip().lower().startswith(('curl ', 'curl.exe ')) and user_input.rstrip().endswith(('\\', '^')):
            curl_lines = [user_input]
            while curl_lines[-1].rstrip().endswith(('\\', '^')):
                try:
                    cont = input()
                except EOFError:
                    break
                curl_lines.append(cont)
                if not cont.strip():
                    break
            user_input = '\n'.join(curl_lines)

        # Multi-line mode
        if not user_input.strip():

            print("📝 Multi-line mode activated!")

            print(
                "💡 Enter one URL per line, "
                "press Enter twice when finished:"
            )

            urls_list = []
            line_count = 1

            while True:

                line = input(f"   URL {line_count}: ")

                if line.strip() == "":
                    break

                urls_list.append(line)
                line_count += 1

            user_input = '\n'.join(urls_list)

        if not user_input.strip():
            print("❌ No URLs entered. Exiting...")
            sys.exit(1)

        def _get_header_ci(hdrs: Optional[Dict[str, str]], name: str) -> Optional[str]:
            if not hdrs:
                return None
            nl = name.lower()
            for k, v in hdrs.items():
                if k.lower() == nl:
                    return v
            return None

        curl_url, curl_headers = parse_curl_command(user_input)
        if curl_url:
            urls = [curl_url]
            custom_headers = curl_headers
            try:
                from series_detector import seed_session_from_headers
                seed_session_from_headers(curl_url, curl_headers)
            except Exception:
                pass
            print(f"\n🌐 Detected cURL command from browser DevTools!")
            print(f"   Target URL: {curl_url}")
            ref_hdr = _get_header_ci(curl_headers, 'Referer')
            if ref_hdr:
                print(f"   Referer: {ref_hdr}")
            if _get_header_ci(curl_headers, 'Cookie'):
                print(f"   Session Cookies: Included")
        else:
            urls = parse_multiple_urls(user_input)
            custom_headers = None

        if not urls:
            print(
                "❌ No valid URLs found. "
                "Please try again."
            )

            sys.exit(1)

        print_claude_card('🎯 Target Analysis', [
            f"{C_MINT}✔ Valid Target:{C_RESET} {len(urls)} URL(s) detected",
            *([f"  {C_DIM}{i}.{C_RESET} {u}" for i, u in enumerate(urls[:5], 1)]),
            *( [f"  {C_DIM}...and {len(urls) - 5} more{C_RESET}"] if len(urls) > 5 else [] )
        ])

        series_folder = None
        _series_detector = detect_series_from_page or detect_episode_pattern
        if len(urls) == 1 and _series_detector:
            pattern = _series_detector(urls[0])
            if pattern:
                # If URL was a series landing page, point single-episode fallback to the detected episode URL
                if pattern.original_url and pattern.original_url != urls[0]:
                    urls = [pattern.original_url]
                print(f"\n🔍 Detected sequential episode pattern: Episode {pattern.current_episode}")
                print(f"   📺 Series: {pattern.series_title}")
                print("📡 Probing series episodes & seasons on website...")
                try:
                    from series_detector import probe_all_seasons
                    multi = probe_all_seasons(pattern)
                except Exception:
                    multi = None

                if multi and len(multi.seasons) > 1:
                    print_claude_card(f"✨ Series Probed: '{multi.main_title}'", [
                        f"{C_PURPLE}◆ Total Catalog:{C_RESET} {len(multi.seasons)} Seasons • {multi.total_episodes} Episodes total",
                        *([f"  {C_CYAN}📁 {s.season_title}:{C_RESET} Episode {s.min_episode} to {s.max_episode} ({s.episode_count} eps)" for s in multi.seasons])
                    ])

                    curr_s = multi.get_current_season()
                    sample_u = urls[0][0] if isinstance(urls[0], tuple) else urls[0]
                    try:
                        est_sample_bytes = estimate_media_size(sample_u, max_resolution=1080)
                    except Exception:
                        est_sample_bytes = None
                    sz_single = f" (~{format_bytes_size(est_sample_bytes)})" if est_sample_bytes else ""
                    sz_curr = f" (~{format_bytes_size(est_sample_bytes * curr_s.episode_count)})" if est_sample_bytes else ""
                    sz_all = f" (~{format_bytes_size(est_sample_bytes * multi.total_episodes)})" if est_sample_bytes else ""

                    print("\nChoose download mode:")
                    print(f"  [1] Single Episode only ({curr_s.season_title} Episode {pattern.current_episode}) [default]{sz_single}")
                    print(f"  [2] Current Season only ({curr_s.season_title}: Episodes {curr_s.min_episode} to {curr_s.max_episode}){sz_curr}")
                    print(f"  [3] All Seasons & Episodes ({multi.total_episodes} episodes across {len(multi.seasons)} seasons){sz_all}")
                    print(f"  [4] Custom Range for {curr_s.season_title} (e.g. {curr_s.min_episode}-{curr_s.max_episode})")

                    mode_choice = input(f"\n{C_BOLD}{C_CYAN}❯{C_RESET} Enter mode (1-4, default=1): ").strip()
                    if mode_choice == '2':
                        urls = curr_s.get_episode_urls()
                        series_folder = multi.main_title
                        print(f"\n📋 Current Season mode activated: Queued {len(urls)} episodes from '{curr_s.season_title}'!")
                    elif mode_choice == '3':
                        urls = multi.get_all_episodes()
                        series_folder = multi.main_title
                        print(f"\n📋 All Seasons mode activated: Queued {len(urls)} episodes across {len(multi.seasons)} seasons!")
                    elif mode_choice == '4':
                        r_str = input(f"Enter range for {curr_s.season_title} (e.g. {curr_s.min_episode}-{curr_s.max_episode}): ").strip()
                        rng = parse_range_string(r_str, curr_s.min_episode, curr_s.max_episode)
                        if rng:
                            urls = [(curr_s.pattern.format_url(ep), curr_s.season_title) for ep in rng]
                            series_folder = multi.main_title
                            print(f"\n📋 Custom Season Range activated: Queued {len(urls)} episode(s)!")
                        else:
                            print(f"⚠️  Invalid range entered. Defaulting to single Episode {pattern.current_episode}.")
                            series_folder = multi.main_title
                            urls = [(urls[0], curr_s.season_title)]
                    else:
                        series_folder = multi.main_title
                        urls = [(urls[0], curr_s.season_title)]
                else:
                    curr_s = multi.get_current_season() if multi else None
                    if curr_s:
                        min_ep, max_ep = curr_s.min_episode, curr_s.max_episode
                    else:
                        try:
                            min_ep, max_ep = probe_series_range(pattern)
                        except Exception:
                            min_ep, max_ep = 1, pattern.current_episode

                    has_range = (max_ep > min_ep) or (min_ep < pattern.current_episode)

                    if has_range:
                        print(f"✨ Found available episodes: {min_ep} to {max_ep} ({max_ep - min_ep + 1} episodes total)")
                    else:
                        print(f"ℹ️  Episode {pattern.current_episode} identified")
                        if not custom_headers:
                            print("💡 Tip: If this site has a browser check, open it in your browser, Copy as cURL from DevTools, and paste the cURL command here.")

                    sample_u = urls[0][0] if isinstance(urls[0], tuple) else urls[0]
                    try:
                        est_sample_bytes = estimate_media_size(sample_u, max_resolution=1080)
                    except Exception:
                        est_sample_bytes = None
                    total_eps = max_ep - min_ep + 1
                    sz_single = f" (~{format_bytes_size(est_sample_bytes)})" if est_sample_bytes else ""
                    sz_all = f" (~{format_bytes_size(est_sample_bytes * total_eps)})" if est_sample_bytes and has_range else ""

                    print("\nChoose download mode:")
                    print(f"  1. Single Episode only (Episode {pattern.current_episode}) [default]{sz_single}")
                    if has_range:
                        print(f"  2. All Episodes in series ({min_ep} to {max_ep}){sz_all}")
                        print(f"  3. Custom Range (e.g. {min_ep}-{max_ep}, 1-5)")
                    else:
                        print(f"  2. Custom Range (e.g. 1-12, 1-24)")

                    ep_choice = input(f"Enter choice (1-{3 if has_range else 2}, or range like 1-8, default=1): ").strip()

                    selected_episodes = None
                    if '-' in ep_choice or ',' in ep_choice:
                        selected_episodes = parse_range_string(ep_choice, min_ep, max_ep)
                    elif ep_choice == '2' and has_range:
                        selected_episodes = list(range(min_ep, max_ep + 1))
                    elif ep_choice == '3' or (ep_choice == '2' and not has_range):
                        range_str = input(f"Enter episode range (e.g. {min_ep}-{max_ep}): ").strip()
                        selected_episodes = parse_range_string(range_str, min_ep, max_ep)
                        if not selected_episodes:
                            print(f"⚠️  Invalid range entered. Defaulting to single Episode {pattern.current_episode}.")
                    elif ep_choice in ('', '1'):
                        print(f"🎬 Selected: Single Episode {pattern.current_episode}")
                    else:
                        print(f"ℹ️  Unrecognized option '{ep_choice}'. Defaulting to single Episode {pattern.current_episode}.")

                    if selected_episodes:
                        curr_s_name = f"Season {pattern.season_number}" if pattern.season_number else ""
                        urls = [(pattern.format_url(ep), curr_s_name) for ep in selected_episodes]
                        series_folder = pattern.main_series_title or pattern.series_title
                        if len(selected_episodes) > 1:
                            print(f"\n📋 Playlist mode activated: Queued {len(urls)} episodes from '{pattern.series_title}'!")
                            print(f"   Range: Episode {min(selected_episodes)} to Episode {max(selected_episodes)}")
                        else:
                            print(f"\n🎬 Selected: Episode {selected_episodes[0]} from '{pattern.series_title}'")
        elif len(urls) > 1 and expand_multilink_series:
            print("\n🔍 Multilink mode: Checking each link for series/episodes...")
            expanded_items, series_summaries = expand_multilink_series(
                urls,
                scope="all_seasons",
                include_subfolders=True,
            )
            if series_summaries:
                summary_lines = [
                    f"{C_PURPLE}◆ Expanded {len(series_summaries)} series into {len(expanded_items)} total queued target(s):{C_RESET}"
                ]
                for s_info in series_summaries:
                    summary_lines.append(
                        f"  {C_CYAN}📺 {s_info['series_title']}:{C_RESET} "
                        f"{s_info['episodes_count']} ep(s) across {s_info['seasons_count']} season(s)"
                    )
                print_claude_card("✨ Multilink Series Detected", summary_lines)
                urls = expanded_items
            else:
                print("ℹ️  No series patterns detected in multilink batch; downloading as individual targets.")

        referer_input = _get_header_ci(custom_headers, 'Referer')
        if referer_input:
            pass
        elif any(_is_stream_manifest_url(u[0] if isinstance(u, tuple) else u) for u in urls):
            referer_input = input(
                "\n🌐 Stream manifest (.m3u8) detected.\n"
                "Enter Referer / embed website URL (optional, e.g. https://aniwatchtv.ro/ - press Enter to skip): "
            ).strip() or None

        output_dir = input(
            "\nEnter output directory "
            "(press Enter for default): "
        ).strip()

        target_base = output_dir or None
        if series_folder:
            clean_series_folder = sanitize_folder_name(series_folder)
            if target_base:
                target_output = os.path.join(target_base, clean_series_folder)
            else:
                target_output = os.path.join("downloads", clean_series_folder)
            target_output = sanitize_path(target_output)
            print(f"📁 Series Playlist folder: {target_output}")
        else:
            target_output = sanitize_path(target_base) if target_base else None

        audio_pref = "sub"
        _anime_hosts = ("aniwatch", "hianime", "zoro", "kaido", "9anime", "gogoanime", "anix", "animesuge", "animepahe")
        if any(
            any(k in (urlparse(u[0] if isinstance(u, tuple) else u).netloc or '').lower() for k in _anime_hosts)
            for u in urls
        ):
            pref_choice = input(
                "\n🎙️ Audio preference (Sub vs Dub):\n"
                "  1. SUB (Japanese audio + English subtitles) [default]\n"
                "  2. DUB (English dubbed audio)\n"
                "Enter choice (1-2, default=1): "
            ).strip().lower()
            if pref_choice in ("2", "dub", "eng", "english"):
                audio_pref = "dub"
                print("🎙️ Selected: DUB (English dubbed audio)")
            else:
                print("🎙️ Selected: SUB (Japanese audio + English subtitles)")

        format_choice = input(
            "\nChoose format:\n"
            "  1. MP4 Video (default)\n"
            "  2. MP3 Audio only\n"
            "Enter choice (1-2, default=1): "
        ).strip()

        audio_only = False
        max_resolution = None
        selected_quality_label = None

        if format_choice == '2':

            audio_only = True

            print("🎵 Selected: MP3 Audio only")

        else:

            print("🎥 Selected: MP4 Video")
            sample_target = urls[0][0] if isinstance(urls[0], tuple) else urls[0]

            print(f"\n{C_CYAN}🔍 Probing actual available video qualities...{C_RESET}")
            available_qualities = probe_available_video_qualities(
                sample_target,
                referer=referer_input,
                custom_headers=custom_headers,
                audio_pref=audio_pref,
            )

            if available_qualities:
                print(f"\n📺 {C_BOLD}Actual available video qualities:{C_RESET}")
                for idx, q in enumerate(available_qualities, 1):
                    badge_info = []
                    if idx == 1:
                        badge_info.append("Highest")
                    if q.get('fps') and q['fps'] >= 50:
                        badge_info.append(f"{int(q['fps'])}fps")
                    if q.get('filesize'):
                        badge_info.append(f"~{format_bytes_size(q['filesize'])}")

                    info_suffix = f" [{', '.join(badge_info)}]" if badge_info else ""
                    default_tag = " (default)" if idx == 1 else ""
                    print(f"  {idx}. {q['label']}{info_suffix}{default_tag}")

                resolution_choice = input(
                    f"\nEnter choice (1-{len(available_qualities)}, or e.g. 4k, 2k, 1080, 720, default=1): "
                ).strip()

                selected_quality, reason = select_quality_from_choice(
                    resolution_choice,
                    available_qualities
                )
                max_resolution = selected_quality.get('target_max_res') or selected_quality.get('height')
                selected_quality_label = selected_quality.get('label')

                if reason.startswith('unavailable_'):
                    missing_res = reason.replace('unavailable_', '').upper()
                    print(
                        f"\033[93m⚠️  {missing_res} is not available for this video (highest available is {available_qualities[0]['label']}).\n"
                        f"   Using: {selected_quality_label}\033[0m"
                    )
                elif reason == 'unrecognised':
                    print(
                        f"\033[93m⚠️  Unrecognised choice '{resolution_choice}'. "
                        f"Defaulting to: {selected_quality_label}\033[0m"
                    )
                else:
                    print(f"📺 Selected: {selected_quality_label}")

            else:
                print(f"\033[93m⚠️  Could not probe video qualities in advance. Showing standard options.\033[0m")
                fallback_qualities = [
                    {'height': 2160, 'label': '4K (2160p)'},
                    {'height': 1440, 'label': '2K (1440p)'},
                    {'height': 1080, 'label': '1080p (Full HD)'},
                    {'height': 720,  'label': '720p (HD)'},
                    {'height': 480,  'label': '480p (SD)'},
                    {'height': None, 'label': 'Best available quality'},
                ]
                print("\nChoose max resolution:")
                for idx, fq in enumerate(fallback_qualities, 1):
                    def_mark = " (default)" if idx == 1 else ""
                    print(f"  {idx}. {fq['label']}{def_mark}")

                resolution_choice = input(
                    f"\nEnter choice (1-6, or e.g. 4k, 2k, 1080, 720, default=1): "
                ).strip()

                selected_quality, reason = select_quality_from_choice(
                    resolution_choice,
                    fallback_qualities
                )
                max_resolution = selected_quality.get('target_max_res') or selected_quality.get('height')
                selected_quality_label = selected_quality.get('label')

                if max_resolution:
                    print(f"📺 Selected: {selected_quality_label}")
                else:
                    print("📺 Selected: Best available quality")

        cookie_file = None
        cookies_from_browser = None

        cookie_choice = input(
            "\n🍪 Cookie authentication:\n"
            "   💡 Tip: Press Enter (1) for streaming sites, movie/anime portals, and public videos.\n"
            "           Choose 2 only if downloading private, member-only, or age-restricted content.\n"
            "  1. No cookies (default)\n"
            "  2. From browser (Chrome, Firefox, Edge, etc.)\n"
            "  3. From cookie file (Netscape format cookies.txt)\n"
            "Enter choice (1-3, default=1): "
        ).strip()

        if cookie_choice in ('', '1'):
            print("🍪 Selected: No cookies (fastest & recommended for public/streaming content)")

        elif cookie_choice == '2':
            from browser_launcher import detect_installed_browsers, launch_browser

            installed_browsers = detect_installed_browsers()
            if not installed_browsers:
                print("⚠️  No supported browsers were detected on this system. Continuing without cookies.")
            else:
                if len(installed_browsers) == 1:
                    cookies_from_browser = installed_browsers[0]["id"]
                    print(f"🍪 Auto-detected browser: {installed_browsers[0]['name']}")
                else:
                    prompt_lines = ["\nDetected installed browsers:"]
                    browser_map = {}
                    for idx, b_info in enumerate(installed_browsers, start=1):
                        suffix = " (default)" if idx == 1 else ""
                        prompt_lines.append(f"  {idx}. {b_info['name']}{suffix}")
                        browser_map[str(idx)] = b_info["id"]
                    prompt_lines.append(f"Enter choice (1-{len(installed_browsers)}, default=1): ")
                    browser_choice = input("\n".join(prompt_lines)).strip()
                    cookies_from_browser = browser_map.get(browser_choice, installed_browsers[0]["id"])
                    print(f"🍪 Selected: Cookies from {cookies_from_browser}")

                try:
                    target_url_for_browser = (urls[0][0] if isinstance(urls[0], tuple) else urls[0]) if urls else None
                    print(f"🌐 Opening {cookies_from_browser.title()} to let you log in / verify cookies...")
                    if launch_browser(cookies_from_browser, target_url_for_browser):
                        input("⏳ Press Enter once you've logged in (the browser will close automatically)...")
                        try:
                            from browser_launcher import close_browser
                            close_browser(cookies_from_browser, force_kill_all=False)
                        except Exception:
                            pass
                except Exception:
                    pass

        elif cookie_choice == '3':

            cookie_path = input(
                "\nEnter path to cookies.txt file: "
            ).strip()

            if cookie_path and os.path.isfile(cookie_path):
                cookie_file = cookie_path

                print(
                    f"🍪 Selected: Cookie file "
                    f"({cookie_file})"
                )

            elif cookie_path:
                print(
                    f"\033[93m⚠️  File not found: "
                    f"'{cookie_path}'. "
                    f"Continuing without cookies."
                    f"\033[0m"
                )

            else:
                print("🍪 No file provided. "
                      "Continuing without cookies.")

        max_workers = 1

        if len(urls) > 1:

            workers_input = input(
                f"Number of concurrent downloads "
                f"(1-{MAX_CONCURRENT_WORKERS}, "
                f"default={DEFAULT_CONCURRENT_WORKERS}): "
            ).strip()

            try:
                max_workers = (
                    int(workers_input)
                    if workers_input
                    else DEFAULT_CONCURRENT_WORKERS
                )

                max_workers = max(
                    1,
                    min(
                        MAX_CONCURRENT_WORKERS,
                        max_workers
                    )
                )

            except ValueError:
                max_workers = DEFAULT_CONCURRENT_WORKERS

        format_desc = 'MP3 Audio' if audio_only else (f'MP4 Video ({selected_quality_label})' if selected_quality_label else (f'MP4 Video ({max_resolution}p)' if max_resolution else 'MP4 Video (best quality)'))

        sample_target = urls[0][0] if isinstance(urls[0], tuple) else urls[0]
        est_item_bytes = estimate_media_size(
            sample_target,
            max_resolution=max_resolution,
            audio_only=audio_only,
            cookie_file=cookie_file,
            cookies_from_browser=cookies_from_browser,
            referer=referer_input,
            custom_headers=custom_headers
        )

        if est_item_bytes:
            total_est_bytes = est_item_bytes * len(urls)
            if len(urls) > 1:
                size_desc = f"~{format_bytes_size(est_item_bytes)} / item • ~{format_bytes_size(total_est_bytes)} total"
            else:
                size_desc = f"~{format_bytes_size(est_item_bytes)}"
        else:
            size_desc = "Determined dynamically during download"

        card_lines = [
            f"{C_MINT}● Queue:{C_RESET}       {len(urls)} item(s) queued for download",
            f"{C_PURPLE}🎧 Format:{C_RESET}      {format_desc}",
            f"{C_MINT}📦 Est. Size:{C_RESET}   {size_desc}",
            f"{C_CYAN}⚡ Workers:{C_RESET}     {max_workers} concurrent worker(s)",
            f"{C_DIM}📁 Save Path:{C_RESET}   {target_output if target_output else './downloads'}"
        ]

        try:
            check_path = target_output if target_output and os.path.exists(target_output) else '.'
            free_disk_bytes = shutil.disk_usage(check_path).free
            card_lines.append(f"{C_DIM}💾 Free Disk:{C_RESET}   {format_bytes_size(free_disk_bytes)} available")
        except Exception:
            pass

        print()
        print_claude_card('🚀 Ready to Download', card_lines)
        print()

        proceed = input(f"{C_BOLD}{C_CYAN}❯{C_RESET} Proceed with download? (Y/n, default=Y): ").strip().lower()
        if proceed in ('n', 'no'):
            print("\n🛑 Download cancelled by user.")
            sys.exit(0)

        download_content(
            urls,
            target_output or None,
            max_workers=max_workers,
            audio_only=audio_only,
            max_resolution=max_resolution,
            cookie_file=cookie_file,
            cookies_from_browser=cookies_from_browser,
            referer=referer_input,
            custom_headers=custom_headers,
            audio_pref=audio_pref,
        )
