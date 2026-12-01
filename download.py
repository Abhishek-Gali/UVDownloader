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
import os
import subprocess
import re
import shlex
import time
import threading
from typing import Optional, List, Dict, Tuple, Any
from urllib.parse import urlparse, parse_qs
from concurrent.futures import ThreadPoolExecutor, as_completed

# ---------------------------------------------------------------------------
# Resilient Fragment Downloader & Stream Integrity Tracker
# ---------------------------------------------------------------------------
class FragmentStatsTracker:
    """Thread-safe stream fragment integrity and missing fragment tracker."""
    def __init__(self):
        self._lock = threading.Lock()
        self._streams = {}  # norm_key -> {'total': int, 'received': int, 'skipped': set(), 'title': str}

    def _norm(self, key: Optional[str]) -> str:
        if not key:
            return ""
        return os.path.normpath(str(key)).lower()

    def start_stream(self, filename: Optional[str], total_frags: int, title: str = ""):
        if not filename or total_frags <= 0:
            return
        with self._lock:
            k = self._norm(filename)
            self._streams[k] = {
                'total': total_frags,
                'received': 0,
                'skipped': set(),
                'title': title or os.path.basename(filename)
            }

    def record_received(self, filename: Optional[str], frag_index: Optional[int]):
        if not filename:
            return
        with self._lock:
            k = self._norm(filename)
            if k in self._streams:
                self._streams[k]['received'] += 1
                if frag_index in self._streams[k]['skipped']:
                    self._streams[k]['skipped'].discard(frag_index)

    def record_skipped(self, filename: Optional[str], frag_index: int):
        with self._lock:
            if filename:
                k = self._norm(filename)
                if k in self._streams:
                    self._streams[k]['skipped'].add(frag_index)
                    return
            # Fallback to the most recent active stream
            if self._streams:
                latest_k = list(self._streams.keys())[-1]
                self._streams[latest_k]['skipped'].add(frag_index)

    def get_stats(self, filename: Optional[str]) -> Optional[dict]:
        with self._lock:
            k = self._norm(filename)
            if k in self._streams:
                st = self._streams[k]
                return {
                    'total': st['total'],
                    'received': st['received'],
                    'skipped': sorted(list(st['skipped'])),
                    'title': st['title']
                }
            if filename:
                b_target = os.path.basename(filename).lower()
                for key_name, st in self._streams.items():
                    if os.path.basename(key_name) == b_target or b_target in key_name or key_name in b_target:
                        return {
                            'total': st['total'],
                            'received': st['received'],
                            'skipped': sorted(list(st['skipped'])),
                            'title': st['title']
                        }
            if len(self._streams) == 1:
                st = next(iter(self._streams.values()))
                return {
                    'total': st['total'],
                    'received': st['received'],
                    'skipped': sorted(list(st['skipped'])),
                    'title': st['title']
                }
            return None

_STREAM_FRAGMENT_TRACKER = FragmentStatsTracker()

try:
    from yt_dlp.downloader.fragment import FragmentFD, HttpQuietDownloader
    from yt_dlp.utils import DownloadError, DownloadCancelled

    def _is_cancel_exc(exc: BaseException) -> bool:
        return isinstance(exc, DownloadCancelled) or "Download cancelled by user" in str(exc)

    # 1. Resilient HTTP quiet downloader for fragments (catches 'Did not get any data blocks' and retries)
    _orig_quiet_real_download = HttpQuietDownloader.real_download

    def _resilient_quiet_real_download(self, filename, info_dict):
        max_retries = 3
        orig_report_error = getattr(self, 'report_error', None)
        for attempt in range(1, max_retries + 1):
            try:
                tmp = self.temp_name(filename)
                if os.path.exists(tmp) and os.path.getsize(tmp) == 0:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass

                # Temporarily silence 'Did not get any data blocks' on early attempts
                if attempt < max_retries and orig_report_error:
                    def silent_report_error(msg, *args, **kwargs):
                        if 'Did not get any data blocks' in str(msg):
                            raise DownloadError(msg)
                        return orig_report_error(msg, *args, **kwargs)
                    self.report_error = silent_report_error
                elif orig_report_error:
                    self.report_error = orig_report_error

                res = _orig_quiet_real_download(self, filename, info_dict)
                if res:
                    return True
            except Exception as exc:
                if _is_cancel_exc(exc) or attempt == max_retries:
                    raise
            finally:
                if orig_report_error:
                    self.report_error = orig_report_error

            if attempt < max_retries:
                time.sleep(0.4 * attempt)
        return False

    HttpQuietDownloader.real_download = _resilient_quiet_real_download

    # 2. Resilient fragment downloader with backoff and temp file cleanup
    _orig_download_fragment = FragmentFD._download_fragment

    def _resilient_download_fragment(self, ctx, frag_url, info_dict, headers=None, request_data=None):
        self._current_filename = ctx.get('filename')
        max_attempts = 6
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
                # Catch DownloadError ('Did not get any data blocks', dropped connection, timeout, etc.)
                pass

            if attempt < max_attempts:
                if fragment_filename:
                    tmp_fn = self.temp_name(fragment_filename)
                    if os.path.exists(tmp_fn):
                        try:
                            os.remove(tmp_fn)
                        except OSError:
                            pass
                backoff = min(0.8 * (1.5 ** (attempt - 1)), 6.0)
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

    # 3. Track fragment lifecycle
    _orig_prepare_frag_download = FragmentFD._prepare_frag_download
    def _tracked_prepare_frag_download(self, ctx):
        self._current_filename = ctx.get('filename')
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
        fn = getattr(self, '_current_filename', None)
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
    is valid on Windows/Linux/macOS filesystems while preserving drive letters (e.g. E:).
    """
    if not path:
        return path
    norm = os.path.normpath(str(path))
    drive, rest = os.path.splitdrive(norm)
    is_posix_abs = not drive and norm.startswith(os.sep)
    parts = [p for p in re.split(r'[\\/]+', rest) if p]
    clean_parts = [sanitize_folder_name(p) for p in parts]
    if drive:
        return os.path.join(drive + os.sep, *clean_parts)
    if is_posix_abs:
        return os.path.join(os.sep, *clean_parts)
    return os.path.join(*clean_parts) if clean_parts else path

def extract_and_export_browser_cookies(browser_name: str) -> Optional[str]:
    """
    Safely close the browser (to release SQLite/DPAPI file locks), extract cookies once
    before multi-threaded execution, and save to a temporary Netscape-format cookie file.
    Returns the path to the temporary cookie file, or None if unavailable.
    """
    if not browser_name:
        return None
    try:
        from browser_launcher import close_browser
        safe_print(f"🔒 [Cookie Auth] Closing {browser_name.title()} automatically to unlock session cookies...")
        close_browser(browser_name)
    except Exception:
        pass
    try:
        from yt_dlp.cookies import extract_cookies_from_browser
        import tempfile
        from http.cookiejar import MozillaCookieJar

        jar = extract_cookies_from_browser(browser_name)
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
if os.name == 'nt' and _IS_TTY:
    try:
        os.system('')  # Enable VT100 virtual terminal processing on Windows console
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
                sys.stdout.write('\r' + ' ' * 115 + '\r')
                sys.stdout.flush()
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
            sys.stdout.write(msg.ljust(95))
            sys.stdout.flush()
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
        sys.stdout.write(line.ljust(115))
        sys.stdout.flush()

    def finish(self, success_count: int, output_dir: str, stream_results: Optional[List[dict]] = None):
        if self.is_tty:
            sys.stdout.write('\r' + ' ' * 115 + '\r')
            sys.stdout.flush()
        print()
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
    from series_detector import detect_episode_pattern, detect_series_from_page, probe_series_range, parse_range_string
except ImportError:
    detect_episode_pattern = None
    detect_series_from_page = None
    probe_series_range = None
    parse_range_string = None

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
    'flixhub.cyou', 'flixhq.to', 'aniwatchtv.to', 'hianime.to',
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


_url_info_cache: Dict[Any, Tuple[str, Dict]] = {}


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

    Args:
        url (str): Video URL to analyze
        cookie_opts (dict, optional):
            Cookie options to pass to yt-dlp
            (e.g. {'cookiefile': '...'} or
            {'cookiesfrombrowser': ('chrome',)})
        extra_opts (dict, optional):
            Extra yt-dlp options (e.g. referer, http_headers, source_address)

    Returns:
        Tuple[str, Dict]: (content_type, info_dict)
        where content_type is 'video', 'playlist', or 'channel'
    """

    cache_key = _make_cache_key(url, cookie_opts, extra_opts)
    if cache_key in _url_info_cache:
        return _url_info_cache[cache_key]

    try:
        ydl_opts = {
            'quiet': True,
            'extract_flat': True,
            'no_warnings': True,
            'skip_download': True,
            'playlist_items': '1',
            'logger': _QuietLogger(),
        }

        if cookie_opts:
            ydl_opts.update(cookie_opts)
        if extra_opts:
            ydl_opts.update(extra_opts)

        with YoutubeDL(ydl_opts) as ydl:
            video_info = ydl.extract_info(url, download=False)

            if video_info is None:
                parsed_url = urlparse(url)
                query_params = parse_qs(parsed_url.query)

                if (
                    '/@' in url or
                    '/channel/' in url or
                    '/c/' in url or
                    '/user/' in url
                ):
                    result = 'channel', {}

                elif (
                    'list' in query_params or
                    '/playlist' in url or
                    '/album/' in url or
                    '/sets/' in url
                ):
                    result = 'playlist', {}

                else:
                    result = 'video', {}

                _url_info_cache[cache_key] = result
                return result

            content_type = video_info.get('_type', 'video')

            if content_type in ('playlist', 'multi_video'):
                if (
                    video_info.get('uploader_id') and (
                        '/@' in url or
                        '/channel/' in url or
                        '/c/' in url or
                        '/user/' in url
                    )
                ):
                    result = 'channel', video_info

                else:
                    result = 'playlist', video_info

            else:
                result = content_type, video_info

            _url_info_cache[cache_key] = result
            return result

    except Exception:
        parsed_url = urlparse(url)
        query_params = parse_qs(parsed_url.query)

        if (
            '/@' in url or
            '/channel/' in url or
            '/c/' in url or
            '/user/' in url
        ):
            result = 'channel', {}

        elif (
            'list' in query_params or
            '/playlist' in url or
            '/album/' in url or
            '/sets/' in url
        ):
            result = 'playlist', {}

        else:
            result = 'video', {}

        _url_info_cache[cache_key] = result
        return result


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

    def run(self, info: Dict) -> Tuple[List[str], Dict]:

        original = info.get('title')

        if not original:
            return [], info

        budget = MAX_FILENAME_BYTES - FILENAME_SUFFIX_RESERVE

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

    clean_cmd = re.sub(r'\\\r?\n', ' ', stripped)
    try:
        tokens = shlex.split(clean_cmd, posix=False)
    except Exception:
        tokens = clean_cmd.split()

    url = None
    headers = {}
    i = 0
    while i < len(tokens):
        token = tokens[i].strip('\'"')
        if token in ('-H', '--header') and i + 1 < len(tokens):
            header_val = tokens[i + 1].strip('\'"')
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
        elif token.startswith(('http://', 'https://')):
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


def probe_available_video_qualities(
    url: str,
    cookie_file: Optional[str] = None,
    cookies_from_browser: Optional[str] = None,
    referer: Optional[str] = None,
    custom_headers: Optional[Dict[str, str]] = None,
    timeout: float = 12.0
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
    if not info and is_streaming_portal and is_sniffer_available():
        with _STREAM_CACHE_LOCK:
            if clean_url in _STREAM_CACHE:
                sniffed = _STREAM_CACHE[clean_url]

        if not sniffed:
            safe_print(
                f"\n🤖 Streaming portal detected ('{domain}').\n"
                f"   Launching browser to intercept stream qualities (.m3u8/.mpd)..."
            )
            try:
                from stream_sniffer import sniff_stream
                sniffed = sniff_stream(clean_url, timeout=35.0)
                if sniffed and sniffed.get('stream_url'):
                    with _STREAM_CACHE_LOCK:
                        _STREAM_CACHE[clean_url] = sniffed
                    if domain:
                        _known_sniff_domains.add(domain)
            except Exception as se:
                safe_print(f"⚠️ Stream sniffing failed: {se}")

    if not info and sniffed and sniffed.get('stream_url'):
        stream_u = sniffed['stream_url']
        sniff_headers = dict(custom_headers or {})
        for k, v in (sniffed.get('headers') or {}).items():
            if k.lower() in ('user-agent', 'origin', 'referer', 'accept') and k not in sniff_headers:
                sniff_headers[k] = v
        from stream_sniffer import get_token_ip_version
        ip_ver = get_token_ip_version(stream_u)
        stream_source_address = '0.0.0.0' if ip_ver == 4 else ('::' if ip_ver == 6 else None)

        ydl_opts_stream = {
            'quiet': True,
            'skip_download': True,
            'no_warnings': True,
            'extract_flat': False,
            'socket_timeout': timeout,
            'logger': _QuietLogger(),
            'hls_prefer_native': True,
        }
        if sniff_headers:
            ydl_opts_stream['http_headers'] = sniff_headers
        if sniffed.get('referer'):
            ydl_opts_stream['referer'] = sniffed['referer']
        if stream_source_address:
            ydl_opts_stream['source_address'] = stream_source_address

        try:
            with YoutubeDL(ydl_opts_stream) as ydl_s:
                _attach_stream_query_forwarder(ydl_s, stream_u)
                info = ydl_s.extract_info(stream_u, download=False)
                if info:
                    _full_info_cache[clean_url] = info
        except Exception:
            info = None

    if not info:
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
                    _full_info_cache[clean_url] = info
        except Exception as error:
            err_msg = str(error)
            # Sniff fallback for newly encountered streaming sites where extractor failed
            if ("unsupported url" in err_msg.lower() or "extractor" in err_msg.lower() or "unable to extract" in err_msg.lower()) and is_sniffer_available():
                safe_print(
                    f"\n🤖 Streaming portal detected ('{domain}').\n"
                    f"   Launching browser to intercept video stream (.m3u8/.mpd)..."
                )
                try:
                    from stream_sniffer import sniff_stream, get_token_ip_version
                    sniffed = sniff_stream(clean_url, timeout=35.0)
                    if sniffed and sniffed.get('stream_url'):
                        with _STREAM_CACHE_LOCK:
                            _STREAM_CACHE[clean_url] = sniffed
                        if domain:
                            _known_sniff_domains.add(domain)
                        stream_u = sniffed['stream_url']
                        sniff_headers = dict(custom_headers or {})
                        for k, v in (sniffed.get('headers') or {}).items():
                            if k.lower() in ('user-agent', 'origin', 'referer', 'accept') and k not in sniff_headers:
                                sniff_headers[k] = v
                        ip_ver = get_token_ip_version(stream_u)
                        stream_source_address = '0.0.0.0' if ip_ver == 4 else ('::' if ip_ver == 6 else None)
                        ydl_opts_stream = {
                            'quiet': True,
                            'skip_download': True,
                            'no_warnings': True,
                            'socket_timeout': timeout,
                            'logger': _QuietLogger(),
                            'hls_prefer_native': True,
                        }
                        if sniff_headers:
                            ydl_opts_stream['http_headers'] = sniff_headers
                        if sniffed.get('referer'):
                            ydl_opts_stream['referer'] = sniffed['referer']
                        if stream_source_address:
                            ydl_opts_stream['source_address'] = stream_source_address

                        with YoutubeDL(ydl_opts_stream) as ydl_s:
                            _attach_stream_query_forwarder(ydl_s, stream_u)
                            info = ydl_s.extract_info(stream_u, download=False)
                            if info:
                                _full_info_cache[clean_url] = info
                except Exception as se:
                    safe_print(f"⚠️ Stream sniffing failed: {se}")

    if not info:
        return []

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


def _attach_stream_query_forwarder(ydl: Any, master_url: Optional[str]) -> None:
    """
    Forward master stream query parameters (e.g. ?token=...) onto same-host
    variant playlist and segment requests that omit query strings.
    """
    if not master_url or not ydl:
        return
    parsed_master = urlparse(master_url)
    master_host = parsed_master.netloc
    master_query = parsed_master.query
    if not master_host or not master_query:
        return
    orig_urlopen = getattr(ydl, 'urlopen', None)
    if not callable(orig_urlopen) or not (isinstance(YoutubeDL, type) and isinstance(ydl, YoutubeDL)):
        return

    def _token_urlopen(req):
        req_url = req.url if hasattr(req, 'url') else str(req)
        p = urlparse(req_url)
        if p.netloc == master_host and not p.query:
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
    custom_headers: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """Build yt-dlp options with captured stream headers, referer, and IPv4/IPv6 binding."""
    opts = dict(base_opts or {})
    stream_u = sniffed.get('stream_url') or sniffed.get('url') or ''
    sniff_headers = dict(custom_headers or {})
    for k, v in (sniffed.get('headers') or {}).items():
        if k.lower() in ('user-agent', 'origin', 'referer', 'accept') and k not in sniff_headers:
            sniff_headers[k] = v
    if sniff_headers:
        opts['http_headers'] = sniff_headers
    if sniffed.get('referer'):
        opts['referer'] = sniffed['referer']
    opts['hls_prefer_native'] = True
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
            'note': f.get('format_note'),
            'filesize': f.get('filesize') or f.get('filesize_approx')
        })
    return formats_out


def get_available_formats(url: str) -> List[Dict[str, Any]]:
    """
    List available formats for debugging and API inspection purposes.

    Args:
        url (str): Video URL to check formats for

    Returns:
        List[Dict[str, Any]]: Formats list with id, ext, resolution, note, etc.
    """
    clean_url = url[0] if isinstance(url, tuple) else url
    domain = (urlparse(clean_url).netloc or '').split(':')[0].lower()

    ydl_opts = {
        'listformats': True,
        'quiet': False
    }

    info = _full_info_cache.get(clean_url)
    if info:
        return _extract_format_entries(info)

    is_streaming_portal = (
        domain in _known_sniff_domains or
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
                    _known_sniff_domains.add(domain)
        stream_u = (sniffed.get('stream_url') or sniffed.get('url')) if sniffed else None
        if not stream_u:
            return None
        print(f"✨ Intercepted stream: {stream_u}")
        stream_opts = _build_sniffed_ydl_opts(sniffed, ydl_opts)
        with YoutubeDL(stream_opts) as ydl:
            _attach_stream_query_forwarder(ydl, stream_u)
            stream_info = ydl.extract_info(stream_u, download=False)
            if stream_info:
                _full_info_cache[clean_url] = stream_info
                return _extract_format_entries(stream_info)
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
                _full_info_cache[clean_url] = info
        return _extract_format_entries(info)

    except Exception as error:
        err_msg = str(error)
        if not is_streaming_portal and ("unsupported url" in err_msg.lower() or "extractor" in err_msg.lower()) and is_sniffer_available():
            print("🤖 Streaming portal detected. Launching browser to intercept video stream (.m3u8/.mpd)...")
            try:
                sniffed_formats = _sniff_and_extract()
                if sniffed_formats is not None:
                    return sniffed_formats
            except Exception as se:
                print(f"⚠️ Stream sniffing failed: {se}")

        print(f"Error listing formats: {err_msg}")
        return []


def has_subtitle_stream(video_path: str) -> bool:
    """Check if a video file already has soft subtitle streams using ffprobe."""
    if not video_path or not os.path.isfile(video_path):
        return False
    try:
        cmd = ['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type', '-of', 'csv=p=0', video_path]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return 'subtitle' in res.stdout.lower()
    except Exception:
        return False


def embed_soft_subtitles(
    video_file: str,
    subtitle_tracks: List[Dict[str, Any]],
    custom_headers: Optional[Dict[str, str]] = None,
    thread_id: int = 0
) -> bool:
    """
    Download external .vtt/.srt subtitle tracks and mux them as soft subtitle streams
    directly into the video file container (.mp4 or .mkv) using FFmpeg with 0 video re-encoding.
    """
    if not video_file or not os.path.isfile(video_file) or not subtitle_tracks:
        return False

    import shutil
    if not shutil.which("ffmpeg"):
        safe_print(f"⚠️  [Thread {thread_id}] FFmpeg not found on PATH; skipping subtitle embedding (install FFmpeg to enable soft subtitles).")
        return False

    if has_subtitle_stream(video_file):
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
            'headers': t.get('headers') or {}
        })

    if not valid_tracks:
        return False

    # Filter strictly for English subtitle tracks (drop other languages to maximize speed & save space)
    english_tracks = []
    for tr in valid_tracks:
        lang = tr['lang'].lower()
        lbl = tr['label'].lower()
        u = tr['url'].lower()
        is_explicit_en = lang in ('en', 'eng') or 'english' in lbl or 'sub_en' in u or 'eng.vtt' in u
        is_foreign = any(
            f in lbl for f in ['indonesia', 'spanish', 'espanol', 'portugues', 'thai', 'arabic', 'vietnam', 'french', 'german', 'italian', 'russian', 'japanese', 'korean', 'chinese']
        ) or any(
            lang.startswith(f) for f in ['id', 'ind', 'es', 'pt', 'th', 'ar', 'vi', 'fr', 'de', 'it', 'ru', 'ja', 'ko', 'zh']
        )
        if is_explicit_en and not is_foreign:
            english_tracks.append(tr)

    # Fallback to first non-foreign track if language tag was missing/generic
    if not english_tracks:
        fallback = [tr for tr in valid_tracks if not any(
            f in tr['label'].lower() for f in ['indonesia', 'spanish', 'portugues', 'thai', 'arabic', 'vietnam', 'french', 'german', 'italian', 'russian', 'japanese', 'korean', 'chinese']
        )]
        if fallback:
            english_tracks = [fallback[0]]

    # Retain strictly the single best English track
    selected_tracks = english_tracks[:1]
    if not selected_tracks:
        return False

    import tempfile
    import urllib.request
    import shutil

    temp_dir = tempfile.mkdtemp(prefix="uvd_subs_")
    downloaded_sub_files = []

    try:
        for idx, tr in enumerate(selected_tracks):
            sub_url = tr['url']
            sub_headers = {
                'User-Agent': (
                    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                    '(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
                )
            }
            if custom_headers:
                sub_headers.update(custom_headers)
            if tr.get('headers'):
                for k, v in tr['headers'].items():
                    if k.lower() in ('referer', 'origin', 'user-agent'):
                        sub_headers[k] = v

            ext = '.srt' if '.srt' in sub_url.lower() else '.vtt'
            sub_path = os.path.join(temp_dir, f"sub_{idx}{ext}")

            try:
                data = b""
                if sub_url.startswith("file://"):
                    local_f = sub_url[7:]
                    if os.name == 'nt' and local_f.startswith('/') and len(local_f) > 2 and local_f[2] == ':':
                        local_f = local_f.lstrip('/')
                    if os.path.isfile(local_f):
                        with open(local_f, 'rb') as lf:
                            data = lf.read()
                elif os.path.isfile(sub_url):
                    with open(sub_url, 'rb') as lf:
                        data = lf.read()
                else:
                    req = urllib.request.Request(sub_url, headers=sub_headers)
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        data = resp.read()

                if len(data) > 30 and (b'WEBVTT' in data or b'-->' in data or b'[Script Info]' in data):
                    with open(sub_path, 'wb') as sf:
                        sf.write(data)
                    downloaded_sub_files.append((sub_path, tr))
            except Exception:
                pass

        if not downloaded_sub_files:
            return False

        ext = os.path.splitext(video_file)[1].lower()
        temp_mux_file = video_file + ".sub_muxing" + ext
        sub_codec = 'mov_text' if ext in ('.mp4', '.m4v', '.mov') else 'subrip'

        ffmpeg_cmd = ['ffmpeg', '-y', '-i', video_file]
        for sub_p, _ in downloaded_sub_files:
            ffmpeg_cmd.extend(['-i', sub_p])

        ffmpeg_cmd.extend(['-map', '0:v', '-map', '0:a?'])
        for i in range(len(downloaded_sub_files)):
            ffmpeg_cmd.extend(['-map', f'{i+1}:0'])

        ffmpeg_cmd.extend(['-c:v', 'copy', '-c:a', 'copy', '-c:s', sub_codec])

        for i, (_, tr) in enumerate(downloaded_sub_files):
            lang_code = tr['lang']
            label_name = tr['label']
            is_def = tr['default'] and (i == 0)
            ffmpeg_cmd.extend([
                f'-metadata:s:s:{i}', f'language={lang_code}',
                f'-metadata:s:s:{i}', f'title={label_name}',
                f'-disposition:s:{i}', 'default' if is_def else '0'
            ])

        ffmpeg_cmd.append(temp_mux_file)

        res = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0 and os.path.isfile(temp_mux_file) and os.path.getsize(temp_mux_file) > 1024:
            os.replace(temp_mux_file, video_file)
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
            return False

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


_STREAM_CACHE: Dict[str, Dict[str, Any]] = {}
_STREAM_CACHE_LOCK = threading.Lock()
_STREAM_CACHE_COND = threading.Condition(_STREAM_CACHE_LOCK)
_ACTIVE_PREFETCH_URL: Optional[str] = None


class StreamPrefetcher:
    """
    Background worker that pre-sniffs upcoming episode media streams (.m3u8)
    and English subtitles ahead of time, eliminating inter-episode sniffer latency (Plan B).
    """
    def __init__(self, items: List[Any], max_workers: int = 1, buffer_size: int = 2):
        self.urls: List[str] = []
        for it in items:
            u = it[0] if isinstance(it, tuple) else it
            if u and isinstance(u, str):
                self.urls.append(u)
        self.max_workers = max_workers
        self.buffer_size = buffer_size
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None

    def start(self):
        if len(self.urls) <= 1 or not is_sniffer_available():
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
                # Enforce sliding-window buffer_size so we only stay 1-2 episodes ahead
                # (prevents Cloudflare rate-limits and signed .m3u8 token expiration)
                while len(_STREAM_CACHE) >= self.buffer_size and not self.stop_event.is_set():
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
                break

            try:
                sniff_res = sniff_stream(target_url, timeout=35)
                if sniff_res and sniff_res.get('stream_url'):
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
    embed_subtitles: bool = True,
    progress_callback: Optional[Any] = None,
    cancel_event: Optional[threading.Event] = None
) -> Optional[dict]:
    """Helper to sniff streaming webpage and delegate to high-speed stream downloader."""
    if not is_sniffer_available():
        return None
    if progress_callback:
        try:
            progress_callback({'status': 'sniffing', 'url': url, 'thread_id': thread_id})
        except Exception:
            pass
    try:
        sniff_result = None
        with _STREAM_CACHE_LOCK:
            if url in _STREAM_CACHE:
                sniff_result = _STREAM_CACHE.pop(url, None)
                _STREAM_CACHE_COND.notify_all()
            elif _ACTIVE_PREFETCH_URL == url:
                _STREAM_CACHE_COND.wait(timeout=30.0)
                sniff_result = _STREAM_CACHE.pop(url, None)
                _STREAM_CACHE_COND.notify_all()

        if sniff_result and sniff_result.get('stream_url'):
            safe_print(f"⚡ [Thread {thread_id}] Instant stream resolved from background prefetcher (0s wait)!\n")
        else:
            sniff_result = sniff_stream(url)
            if not (sniff_result and sniff_result.get('stream_url')):
                time.sleep(1.5)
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
                        if sniffed_title and not re.search(r'\b(?:ep|episode|e)\s*[-_.]?\s*\d+\b', sniffed_title, re.I):
                            sniffed_title = f"{sniffed_title} - Episode {ep_num}"
                        elif not sniffed_title:
                            sniffed_title = f"{ep_pattern.series_title} - Episode {ep_num}"
                except Exception:
                    pass
            sniffed_referer = referer or sniff_result.get('referer')
            merged_headers = dict(custom_headers or {})
            for k, v in (sniff_result.get('headers') or {}).items():
                if k.lower() in ('user-agent', 'origin', 'referer') and k not in merged_headers:
                    merged_headers[k] = v

            ip_ver = sniff_result.get('ip_version')
            target_source_address = '0.0.0.0' if ip_ver == 4 else ('::' if ip_ver == 6 else source_address)

            # Record domain as a known streaming domain requiring sniffer
            domain = (urlparse(url).netloc or '').split(':')[0].lower()
            if domain:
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
                cookie_file=cookie_file,
                cookies_from_browser=cookies_from_browser,
                referer=sniffed_referer,
                custom_headers=merged_headers,
                custom_title=sniffed_title,
                _auto_sniffed=True,
                source_address=target_source_address,
                max_workers=max_workers,
                embed_subtitles=embed_subtitles,
                progress_callback=progress_callback,
                external_subtitles=sniffed_subtitles,
                cancel_event=cancel_event
            )
        else:
            safe_print(f"⚠️  [Thread {thread_id}] Universal Sniffer could not find an active stream on this page.")
            return None
    except Exception as sniffer_err:
        safe_print(f"⚠️  [Thread {thread_id}] Sniffer encountered an issue: {sniffer_err}")
        return None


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
    embed_subtitles: bool = True,
    progress_callback: Optional[Any] = None,
    external_subtitles: Optional[List[Dict[str, Any]]] = None,
    cancel_event: Optional[threading.Event] = None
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

    output_path = sanitize_path(output_path)
    os.makedirs(output_path, exist_ok=True)

    domain = (urlparse(url).netloc or '').split(':')[0].lower()
    _pre_sniff_attempted = False
    if not _auto_sniffed and domain in _known_sniff_domains and is_sniffer_available():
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
            embed_subtitles=embed_subtitles,
            progress_callback=progress_callback,
            cancel_event=cancel_event
        )
        if sniffed_res is not None:
            return sniffed_res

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
            # User specified a max resolution
            format_selector = (
                f'bestvideo[height<={max_resolution}]'
                f'+bestaudio/'
                f'best[height<={max_resolution}]'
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
        part_file = os.path.join(output_path, f"{safe_title}.{ext}.part")
        if os.path.isfile(dest_file) and os.path.getsize(dest_file) > 1024 * 200 and not os.path.exists(part_file):
            if embed_subtitles and not audio_only and external_subtitles:
                try:
                    embed_soft_subtitles(dest_file, external_subtitles, custom_headers, thread_id)
                except Exception:
                    pass
            safe_print(
                f"⏭️  [Thread {thread_id}] "
                f"Episode '{safe_title}.{ext}' already downloaded. Skipping."
            )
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
        'retries': 30 if is_generic_stream else MAX_RETRIES,
        'fragment_retries': 50 if is_generic_stream else 10,
        'skip_unavailable_fragments': True,
        'retry_sleep': {
            'http': 'exp=1.5:20',
            'fragment': 'exp=1.5:20',
            'file_access': 'linear=1:5'
        },
        'retry_sleep_functions': {
            'http': lambda n: min(2.0 * (1.5 ** n), 30.0),
            'fragment': lambda n: min(2.0 * (1.5 ** n), 30.0),
            'file_access': lambda n: min(1.0 + n, 5.0)
        },

        # Resume interrupted downloads
        'continuedl': True,

        # Download multiple HLS/DASH fragments concurrently (Plan A: 3x parallel streams for generic CDNs while preventing rate-limits)
        'concurrent_fragment_downloads': (
            (3 if max_workers <= 2 else 2)
            if is_generic_stream
            else (max(4, min(DEFAULT_CONCURRENT_FRAGMENTS, 24 // max_workers)) if max_workers > 1 else DEFAULT_CONCURRENT_FRAGMENTS)
        ),
        'buffersize': 1024 * 1024,
        'http_chunk_size': 10485760,
        'hls_use_mpegts': True,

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

    downloader_options['hls_prefer_native'] = True

    if not is_generic_stream:
        try:
            from yt_dlp.networking.impersonate import ImpersonateTarget, ImpersonateRequestHandler
            if ImpersonateRequestHandler.__subclasses__():
                target_name = cookies_from_browser or 'chrome'
                downloader_options['impersonate'] = ImpersonateTarget.from_str(target_name)
                downloader_options['extractor_args'] = {
                    'generic': {
                        'impersonate': [target_name]
                    }
                }
        except Exception:
            pass

    if not audio_only:
        downloader_options['merge_output_format'] = 'mp4'
        if embed_subtitles:
            downloader_options['writesubtitles'] = True
            downloader_options['writeautomaticsub'] = True
            downloader_options['subtitleslangs'] = ['en', 'en-US', 'en-GB', 'en-orig', 'eng']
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

        try:
            with YoutubeDL(downloader_options) as ydl:
                if is_generic_stream:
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
                    url,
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
                    if embed_subtitles and not audio_only and external_subtitles:
                        try:
                            if target_file and os.path.isfile(target_file):
                                embed_soft_subtitles(
                                    video_file=target_file,
                                    subtitle_tracks=external_subtitles,
                                    custom_headers=custom_headers,
                                    thread_id=thread_id
                                )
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

                    if isinstance(frag_stats, dict):
                        tot = frag_stats.get('total')
                        rec = frag_stats.get('received')
                        skp = frag_stats.get('skipped') or []
                        if isinstance(tot, int) and tot > 0:
                            if skp:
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

            # Browser cookie lock or DPAPI decryption errors (e.g. Brave/Chrome/Edge app-bound encryption or open lock on Windows)
            if cookies_from_browser and any(needle in err_str.lower() for needle in [
                "cookie database", "could not copy", "cookie file", "database is locked",
                "dpapi", "decrypt", "failed to decrypt"
            ]):
                print(
                    f"\n⚠️  [Thread {thread_id}] Could not extract cookies from {cookies_from_browser.capitalize()} browser (Windows DPAPI / App-Bound encryption or locked file).\n"
                    f"🔄 Retrying download automatically without browser cookies..."
                )
                return download_single_video(
                    url=url,
                    output_path=output_path,
                    thread_id=thread_id,
                    audio_only=audio_only,
                    max_resolution=max_resolution,
                    cookie_file=cookie_file,
                    cookies_from_browser=None,
                    referer=referer,
                    custom_headers=custom_headers,
                    custom_title=custom_title,
                    _auto_sniffed=_auto_sniffed,
                    source_address=source_address,
                    max_workers=max_workers,
                    embed_subtitles=embed_subtitles,
                    progress_callback=progress_callback,
                    external_subtitles=external_subtitles,
                    cancel_event=cancel_event
                )

            domain = (urlparse(url).netloc or '').lower()
            is_native_platform = any(d in domain for d in [
                'youtube.com', 'youtu.be', 'vimeo.com', 'twitch.tv',
                'twitter.com', 'x.com', 'tiktok.com', 'instagram.com', 'soundcloud.com'
            ])

            # Sites without native yt-dlp extractors, generic extractors, or blocked/dynamic JS pages
            is_unsupported = not is_native_platform and (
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
                if not _auto_sniffed and not _pre_sniff_attempted and is_sniffer_available():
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
                        cancel_event=cancel_event
                    )
                    if sniffed_res is not None:
                        return sniffed_res

                hint_message = (
                    f"❌ [Thread {thread_id}] Unable to find an active video stream on '{url}'\n"
                    f"💡 Possible reasons:\n"
                    f"   1. The video/episode may not be aired or uploaded yet on the streaming host (e.g. unreleased/upcoming titles).\n"
                    f"   2. The player host is protected by interactive human CAPTCHA verification.\n"
                    f"   (If the video is currently playing in your browser, you can copy its '.m3u8' as cURL from DevTools and paste it directly)."
                )
                return {
                    'url': url,
                    'success': False,
                    'count': 0,
                    'message': hint_message
                }

            if "Cloudflare" in err_str or ("403" in err_str and "Forbidden" in err_str):
                if _auto_sniffed and not source_address:
                    print(f"\n🔄 [Thread {thread_id}] HTTP 403 detected on streaming CDN. Retrying with IPv4 socket binding...")
                    return download_single_video(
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
                        _auto_sniffed=True,
                        source_address='0.0.0.0',
                        max_workers=max_workers,
                        embed_subtitles=embed_subtitles,
                        progress_callback=progress_callback,
                        external_subtitles=external_subtitles,
                        cancel_event=cancel_event
                    )

                hint_message = (
                    f"❌ [Thread {thread_id}] Protected stream: Cloudflare/CDN returned HTTP 403 Forbidden.\n"
                    f"💡 How to bypass this:\n"
                    f"   1. In your browser DevTools (F12 -> Network tab), right-click the '.m3u8' request.\n"
                    f"   2. Select 'Copy' -> 'Copy as cURL'.\n"
                    f"   3. Paste that full cURL command directly into this downloader!\n"
                    f"      (The downloader will automatically capture your browser's session headers and bypass the block)"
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
    progress_callback: Optional[Any] = None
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

    first_u = urls[0][0] if isinstance(urls[0], tuple) else urls[0]
    first_domain = (urlparse(first_u).netloc or '').split(':')[0].lower()
    is_native_batch = any(d in first_domain for d in [
        'youtube.com', 'youtu.be', 'vimeo.com', 'twitch.tv',
        'twitter.com', 'x.com', 'tiktok.com', 'instagram.com', 'soundcloud.com'
    ])
    effective_workers = max_workers
    if len(urls) > 3 and not is_native_batch and max_workers > 2:
        effective_workers = 2
        safe_print(f"🛡️ Long series ({len(urls)} items) on streaming host: pacing to {effective_workers} workers to avoid Cloudflare rate-limits.")

    prefetcher = None
    if len(urls) > 1 and is_sniffer_available() and not is_native_batch:
        prefetcher = StreamPrefetcher(urls, max_workers=effective_workers, buffer_size=2)
        prefetcher.start()

    try:
        with ThreadPoolExecutor(max_workers=effective_workers) as executor:

            future_to_url = {}
            for i, item in enumerate(urls):
                if i > 0 and len(urls) > 1:
                    time.sleep(1.5 if (len(urls) > 3 and not is_native_batch) else 0.5)
                if isinstance(item, tuple):
                    u, subfolder = item[0], item[1]
                    clean_sub = sanitize_folder_name(subfolder) if subfolder else None
                    out_dir = os.path.join(output_path, clean_sub) if clean_sub else output_path
                else:
                    u = item
                    out_dir = output_path
                out_dir = sanitize_path(out_dir)
                os.makedirs(out_dir, exist_ok=True)
                future = executor.submit(
                    download_single_video,
                    u,
                    out_dir,
                    i + 1,
                    audio_only,
                    max_resolution,
                    effective_cookie_file,
                    effective_cookies_from_browser,
                    referer,
                    custom_headers,
                    None,  # custom_title
                    False, # _auto_sniffed
                    None,  # source_address
                    max_workers,
                    embed_subtitles,
                    active_progress_cb
                )
                future_to_url[future] = u

            for future in as_completed(future_to_url):

                url = future_to_url[future]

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
                        thread_id=i + 1,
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
        req = urllib.request.Request(
            clean_url,
            headers={'User-Agent': 'Mozilla/5.0', 'Range': 'bytes=0-0'}
        )
        if referer:
            req.add_header('Referer', referer)
        if custom_headers:
            for k, v in custom_headers.items():
                req.add_header(k, v)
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
        print("✅ Successfully updated to the latest version!")
        return True
    except Exception as exc:
        print(f"❌ Archive update failed: {exc}")
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":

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

        curl_url, curl_headers = parse_curl_command(user_input)
        if curl_url:
            urls = [curl_url]
            custom_headers = curl_headers
            print(f"\n🌐 Detected cURL command from browser DevTools!")
            print(f"   Target URL: {curl_url}")
            if 'Referer' in curl_headers:
                print(f"   Referer: {curl_headers['Referer']}")
            if 'Cookie' in curl_headers:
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

        referer_input = None
        if custom_headers and 'Referer' in custom_headers:
            referer_input = custom_headers.get('Referer')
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
                custom_headers=custom_headers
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
            custom_headers=custom_headers
        )
