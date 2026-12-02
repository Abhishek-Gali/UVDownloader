"""
Universal Browser Launcher
Locates installed browser executables (Chrome, Firefox, Edge, Brave, Opera, Safari, Vivaldi, Chromium)
across Windows, macOS, and Linux, and opens them to a specified target URL for cookie/login setup.
"""

import os
import sys
import time
import shutil
import threading
import subprocess
from typing import Dict, List, Optional, Tuple

# Shared process-wide semaphore serializing headless/visible Playwright browser launches
_BROWSER_SEMAPHORE = threading.Semaphore(1)

BROWSER_CATALOG: List[Tuple[str, str]] = [
    ("chrome", "Google Chrome"),
    ("firefox", "Mozilla Firefox"),
    ("edge", "Microsoft Edge"),
    ("brave", "Brave Browser"),
    ("opera", "Opera"),
    ("safari", "Apple Safari"),
    ("chromium", "Chromium"),
    ("vivaldi", "Vivaldi"),
]

_WIN_PROCESS_NAMES: Dict[str, List[str]] = {
    "chrome": ["chrome.exe"],
    "firefox": ["firefox.exe"],
    "edge": ["msedge.exe"],
    "brave": ["brave.exe"],
    "opera": ["opera.exe", "launcher.exe"],
    "safari": ["Safari.exe"],
    "chromium": ["chrome.exe", "chromium.exe"],
    "vivaldi": ["vivaldi.exe"],
}

_MAC_APP_NAMES: Dict[str, str] = {
    "chrome": "Google Chrome",
    "firefox": "Firefox",
    "edge": "Microsoft Edge",
    "brave": "Brave Browser",
    "safari": "Safari",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "chromium": "Chromium",
}

_LINUX_BIN_NAMES: Dict[str, str] = {
    "chrome": "google-chrome",
    "firefox": "firefox",
    "edge": "microsoft-edge",
    "brave": "brave-browser",
    "opera": "opera",
    "vivaldi": "vivaldi",
    "chromium": "chromium-browser",
}

_launched_processes: Dict[str, List[subprocess.Popen]] = {}


def _find_windows_app_path(exe_names: List[str]) -> Optional[str]:
    """Look up browser executable path in Windows Registry App Paths."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None

    for exe_name in exe_names:
        subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "")
                    if val:
                        cleaned = os.path.expandvars(str(val).strip().strip('"'))
                        if os.path.exists(cleaned):
                            return os.path.normpath(cleaned)
            except OSError:
                continue
    return None


def find_browser_executable(browser_name: str) -> Optional[str]:
    """Find the path to the executable for the given browser name."""
    if not browser_name:
        return None
    b = browser_name.lower().strip()

    if sys.platform == 'win32':
        candidates = {
            'chrome': [
                os.path.expandvars(r'%PROGRAMFILES%\Google\Chrome\Application\chrome.exe'),
                os.path.expandvars(r'%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe'),
                os.path.expandvars(r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe'),
                shutil.which('chrome'),
            ],
            'firefox': [
                os.path.expandvars(r'%PROGRAMFILES%\Mozilla Firefox\firefox.exe'),
                os.path.expandvars(r'%PROGRAMFILES(X86)%\Mozilla Firefox\firefox.exe'),
                os.path.expandvars(r'%LOCALAPPDATA%\Mozilla Firefox\firefox.exe'),
                shutil.which('firefox'),
            ],
            'edge': [
                os.path.expandvars(r'%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe'),
                os.path.expandvars(r'%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe'),
                shutil.which('msedge'),
                shutil.which('edge'),
            ],
            'brave': [
                os.path.expandvars(r'%PROGRAMFILES%\BraveSoftware\Brave-Browser\Application\brave.exe'),
                os.path.expandvars(r'%PROGRAMFILES(X86)%\BraveSoftware\Brave-Browser\Application\brave.exe'),
                os.path.expandvars(r'%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe'),
                shutil.which('brave'),
            ],
            'opera': [
                os.path.expandvars(r'%LOCALAPPDATA%\Programs\Opera\launcher.exe'),
                os.path.expandvars(r'%LOCALAPPDATA%\Programs\Opera GX\launcher.exe'),
                os.path.expandvars(r'%PROGRAMFILES%\Opera\launcher.exe'),
                shutil.which('opera'),
            ],
            'vivaldi': [
                os.path.expandvars(r'%LOCALAPPDATA%\Vivaldi\Application\vivaldi.exe'),
                os.path.expandvars(r'%PROGRAMFILES%\Vivaldi\Application\vivaldi.exe'),
                shutil.which('vivaldi'),
            ],
            'chromium': [
                os.path.expandvars(r'%LOCALAPPDATA%\Chromium\Application\chrome.exe'),
                shutil.which('chromium'),
            ],
            'safari': [
                os.path.expandvars(r'%PROGRAMFILES%\Safari\Safari.exe'),
                os.path.expandvars(r'%PROGRAMFILES(X86)%\Safari\Safari.exe'),
            ]
        }
        for path in candidates.get(b, []):
            if path and os.path.exists(path):
                return os.path.normpath(path)
        return _find_windows_app_path(_WIN_PROCESS_NAMES.get(b, []))

    elif sys.platform == 'darwin':
        mac_apps = {
            'chrome': '/Applications/Google Chrome.app',
            'firefox': '/Applications/Firefox.app',
            'edge': '/Applications/Microsoft Edge.app',
            'brave': '/Applications/Brave Browser.app',
            'safari': '/Applications/Safari.app',
            'opera': '/Applications/Opera.app',
            'vivaldi': '/Applications/Vivaldi.app',
            'chromium': '/Applications/Chromium.app',
        }
        app_path = mac_apps.get(b)
        if app_path and os.path.exists(app_path):
            return app_path
        return None

    else:
        bin_name = _LINUX_BIN_NAMES.get(b, b)
        return shutil.which(bin_name)


def detect_installed_browsers() -> List[Dict[str, str]]:
    """Detect and return only the browsers installed on the current system."""
    detected: List[Dict[str, str]] = []
    for browser_id, display_name in BROWSER_CATALOG:
        exe = find_browser_executable(browser_id)
        if exe:
            detected.append({
                "id": browser_id,
                "name": display_name,
                "executable": exe,
            })
    return detected


def _is_windows_process_running(exe_name: str) -> bool:
    """Return True if a Windows process matching exe_name is currently running."""
    try:
        res = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/NH"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        return exe_name.lower() in (res.stdout or "").lower()
    except Exception:
        return False


def close_browser(browser_name: str, timeout: float = 3.0, force_kill_all: bool = False) -> bool:
    """
    Close browser processes launched by Universal Video Downloader.
    By default, avoids killing the user's personal browser windows unless
    force_kill_all=True is explicitly requested.
    """
    if not browser_name:
        return False
    b = browser_name.lower().strip()

    # Terminate any subprocesses we directly spawned first
    closed_any = False
    for proc in _launched_processes.pop(b, []):
        try:
            if proc.poll() is None:
                proc.terminate()
                closed_any = True
        except Exception:
            pass

    if not force_kill_all:
        return True

    try:
        if sys.platform == 'win32':
            proc_names = list(_WIN_PROCESS_NAMES.get(b, []))
            exe = find_browser_executable(b)
            if exe:
                exe_base = os.path.basename(exe)
                if exe_base not in proc_names:
                    proc_names.append(exe_base)

            any_running = any(_is_windows_process_running(p) for p in proc_names)
            if not any_running:
                return True

            # Try graceful close first so browser flushes cookies cleanly to disk
            for p_name in proc_names:
                subprocess.run(
                    ["taskkill", "/IM", p_name, "/T"],
                    capture_output=True,
                    timeout=3,
                )

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if not any(_is_windows_process_running(p) for p in proc_names):
                    return True
                time.sleep(0.25)

            # Force close if graceful close timed out (releases SQLite cookie lock)
            for p_name in proc_names:
                subprocess.run(
                    ["taskkill", "/F", "/IM", p_name, "/T"],
                    capture_output=True,
                    timeout=3,
                )
            time.sleep(0.3)
            return True

        elif sys.platform == 'darwin':
            app_name = _MAC_APP_NAMES.get(b, b.title())
            subprocess.run(
                ["osascript", "-e", f'tell application "{app_name}" to quit'],
                capture_output=True,
                timeout=3,
            )
            time.sleep(0.5)
            return True

        else:
            bin_name = _LINUX_BIN_NAMES.get(b, b)
            subprocess.run(["pkill", "-TERM", "-f", bin_name], capture_output=True, timeout=3)
            time.sleep(0.5)
            return True

    except Exception as exc:
        print(f"⚠️ Failed to close browser '{browser_name}': {exc}")
        return False


def launch_browser(browser_name: str, url: Optional[str] = None) -> bool:
    """
    Launch the selected browser and navigate to the given URL so the user can log in or establish cookies.
    Returns True if successfully launched, False otherwise.
    """
    if not browser_name:
        return False
    b = browser_name.lower().strip()
    target = url.strip() if url and isinstance(url, str) else None

    try:
        exe = find_browser_executable(b)

        if sys.platform == 'darwin':
            args = ['open']
            if exe:
                args.extend(['-a', exe])
            if target:
                args.extend(['--', target])
            proc = subprocess.Popen(args)
            _launched_processes.setdefault(b, []).append(proc)
            return True

        if exe:
            args = [exe]
            if target:
                args.append(target)
            proc = subprocess.Popen(args)
            _launched_processes.setdefault(b, []).append(proc)
            return True

        # Fallback on Windows if direct path was not found (avoid shell=True injection)
        if sys.platform == 'win32':
            cmd_browser = 'msedge' if b == 'edge' else b
            args = ['cmd', '/c', 'start', '', cmd_browser]
            if target:
                args.append(target)
            proc = subprocess.Popen(args, shell=False)
            _launched_processes.setdefault(b, []).append(proc)
            return True

    except Exception as exc:
        print(f"⚠️ Failed to launch browser '{browser_name}': {exc}")
        return False

    return False
