# Universal Video Downloader — Native Studio (Rust + C# WPF)

A standalone, hardware-accelerated Windows desktop GUI built with **Rust** (`uvd_native_core.dll`) and **C# WPF** (`UniversalVideoDownloaderStudio.exe`).

- **Zero browser opened** — runs the local `workflow_engine.server` headless with `--no-browser`.
- **Zero Electron / Zero WebView2 / Zero HTML** — pure DirectX-rendered WPF desktop controls in the Hallmark Obsidian & Amber design system.
- **Automatic Python Virtual Environment Activation** — Rust discovers `.venv`/`venv`/`env` in the repository root *and* across **git worktrees** (`.git` pointer -> main repo root), validates core packages (`fastapi`, `uvicorn`, `yt_dlp`, `curl_cffi`, `playwright`, `bs4`), constructs the activated environment block (`VIRTUAL_ENV`, `PATH`, `PYTHONUTF8=1`, `PYTHONUNBUFFERED=1`, `PYTHONIOENCODING=utf-8`), and strips any conflicting `PYTHONHOME`.
- **One-click Venv Bootstrap** — if no virtual environment exists on a fresh machine, the startup overlay can create `.venv` and install `requirements.txt` with live streaming progress.
- **Clean Lifecycle** — attaches a Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) and runs process-tree cleanup on exit so zero orphaned Python workers remain.
- **Zero root core changes** — leaves `download.py`, `series_detector.py`, `stream_sniffer.py`, `server.py`, `gui.py`, and `web/` completely untouched.

## Architecture

```text
native_gui/
├── rust_core/
│   ├── Cargo.toml           # Pure std cdylib (zero external crate downloads)
│   └── src/lib.rs           # C ABI: repo/worktree venv discovery, env builder,
│                            #        ephemeral port allocator, loopback HTTP/1.1
│                            #        client, URL/cURL parser, byte/speed/ETA formatters
├── csharp_ui/
│   ├── Program.cs           # DPI-aware STA entry point & crash logging
│   ├── NativeBridge.cs      # Safe UTF-8 P/Invoke bindings for uvd_native_core.dll
│   ├── Models.cs            # DTOs + JSON helper matching workflow_engine.server
│   ├── ApiClient.cs         # Async REST client routed through Rust loopback HTTP
│   ├── BackendSupervisor.cs # Auto-venv activation, Job Object, headless Python server
│   ├── Theme.cs             # Hallmark Obsidian & Amber WPF design tokens & templates
│   ├── Views.cs             # 7 modular studio views + live WPF speed sparkline chart
│   └── MainWindow.cs        # Custom dark WindowChrome shell, modals, toasts, shortcuts
├── build.ps1                # Compiles release Rust DLL + C# WPF exe (assets/app.ico)
└── bin/                     # Build output (git-ignored)
```

## Views & Features

1. **Quick Download** (`Ctrl+1`): Multi-URL, playlist, or DevTools cURL input with live Rust URL/domain parsing chips, Metadata / Inspect Qualities / Probe Series tools, full format/quality/audio/worker/cookie/referer/scope controls, and live telemetry cards.
2. **Series Studio** (`Ctrl+2`): Registered site adapter selector, keyword search, URL/series analysis, status & SUB/DUB badges, related season/arc jump buttons, episode list with quick single-episode Queue, and custom dark **Ongoing Series Auto-Watch Confirmation Modal**.
3. **Queue & Tasks** (`Ctrl+3`): Live aggregate speed sparkline chart (drawn natively with WPF `Polyline`/`Polygon`), active worker count, per-task progress bars, fragment progress, ETA, and Cancel button.
4. **Library** (`Ctrl+4`): Search & Video/Audio filter, one-click Cleanup Fragments, Open Folder, Play (prefers `ffplay`, falls back to OS default media player — never a browser), Reveal in Explorer, and dark-modal Delete confirmation.
5. **Subscriptions** (`Ctrl+5`): Manage ongoing-series auto-watch subscriptions (Pause/Resume, Check for New Episodes Now, Remove).
6. **Schedule & Health** (`Ctrl+6`): Rust Core & Python Virtual Environment diagnostics card (repo root, git worktree main repo, venv path, package readiness chips, Re-check Venv, Restart Engine), registered site adapter health cards, and airing schedule calendar.
7. **Console** (`Ctrl+7`): Live unified log stream from Rust core, venv bootstrap, and Python `workflow_engine.server` with filter, auto-scroll, copy, and clear.

## Build & Run

Requires Windows with Rust (`cargo` / MSVC Build Tools) and built-in .NET Framework 4.x `csc.exe` (no .NET SDK or NuGet downloads required).

```powershell
# Build (and optionally run Rust unit tests)
powershell -NoProfile -ExecutionPolicy Bypass -File native_gui\build.ps1 -RunTests

# Launch (auto-builds if missing, opens no console & no browser)
.\Launch_Native_Studio.bat
```

## Environment Overrides

- `UVD_PYTHON`: Explicitly force a Python executable path before repo/worktree venv discovery.
- `VIRTUAL_ENV`: Standard activated virtual environment override respected before repo scanning.

## Troubleshooting

### `error: linker 'link.exe' not found`

`build.ps1` automatically searches for Visual Studio Build Tools (`vcvars64.bat`) via `vswhere.exe`, skips Git's unrelated `link.exe`, and falls back to `x86_64-pc-windows-gnu` if MinGW-w64 `gcc` and that Rust target are installed.

If a fresh Windows machine has neither linker, install the C++ Build Tools workload once and re-run `Launch_Native_Studio.bat`:

```powershell
winget install --id Microsoft.VisualStudio.2022.BuildTools --override "--wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
```

Or install **MinGW-w64** and run `rustup target add x86_64-pc-windows-gnu`.
