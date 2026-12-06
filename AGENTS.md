# AGENTS.md — Contributor & Coding Agent Guide

> **Purpose:** Engineering conventions, strict architectural invariants, onboarding workflow for new websites, security rules, and verification commands for coding agents working in **Universal Video Downloader**.

---

## 1. Repository Layout

```text
Universal Video Downloader/
├── download.py                  # Core yt-dlp + _CurlCffiHlsRelay + StreamPrefetcher engine & CLI
├── series_detector.py           # Core generic URL/HTML episode & multi-season detector
├── stream_sniffer.py            # Core curl_cffi + Playwright stream/subtitle sniffer
├── server.py                    # Classic Web Studio FastAPI server (default 127.0.0.1:8000)
├── gui.py                       # Native PyQt6 Desktop Studio (MainWindow)
├── browser_launcher.py          # Cross-platform browser detection, launch/close, _BROWSER_SEMAPHORE
├── cleanup_downloads.py         # Orphaned .part / .ytdl / .temp / .f<id>.* cleanup helper
├── web/                         # Classic Web Studio frontend (index.html, app.js, styles.css, base.css, tokens.css)
├── Launch_Downloader.bat        # Launches gui.py
├── Launch_Web_Studio.bat        # Launches server.py (127.0.0.1:8000)
├── Launch_Workflow_Studio.bat   # Launches workflow_engine.server (127.0.0.1:8001)
├── Update_Downloader.bat        # Runs download.py --update
├── docker-compose.yml           # Appsmith CE stack (port 8080)
├── appsmith_downloader_app.json # Exported Appsmith dashboard
├── requirements.txt             # Python 3.10+ dependencies
├── ARCHITECTURE.md              # Full system architecture, Mermaid flows & REST API reference
├── AGENTS.md                    # This guide
│
├── sites/                       # Pluggable site-specific adapters (isolated from root core)
│   ├── __init__.py              # Re-exports base contract & auto-registers built-in adapters
│   ├── base.py                  # SiteAdapter ABC, SiteRegistry, dataclasses, HTTP/DoH, soup & subtitle helpers
│   ├── watcher.py               # Cross-site SQLite SubscriptionWatcher store & update checker
│   └── aniwatchtv_ro/           # Isolated aniwatchtv.ro adapter
│       ├── __init__.py
│       ├── config.py            # AniwatchConfig, env overrides, AD_BLOCKLIST, EMBED_HOST_PRIORITY
│       ├── catalog.py           # Search, SSR IDs, episode/list, qtip, arcs, schedule, RSS/WP REST
│       ├── extractor.py         # Tier 1 HTTP (zokoanime window.__P + edges) & Tier 2 Playwright
│       ├── watcher.py           # Backwards-compatible re-export shim from sites.watcher
│       └── adapter.py           # AniwatchTvRoAdapter(SiteAdapter)
│
├── workflow_engine/             # Runtime redirection, orchestration, CLI & Workflow Studio
│   ├── __init__.py
│   ├── redirect.py              # sys.modules & download attribute redirection, SiteRegistry & domain helpers
│   ├── series_detector.py       # SiteRegistry-first copy of series_detector.py + -episode-1-2/ fix
│   ├── stream_sniffer.py        # SiteRegistry-first copy of stream_sniffer.py
│   ├── workflows.py             # Shared orchestration, batch runner & subscription bridge over SiteRegistry
│   ├── server.py                # Redirected FastAPI app + /api/workflow/* + background watcher (:8001)
│   ├── cli.py                   # Interactive & scripted CLI (python -m workflow_engine.cli)
│   └── web/                     # Workflow Studio UI (index.html, workflow.css, workflow.js)
│
├── tests_workflow/              # Isolated mocked unit tests for sites/ & workflow_engine/
│   ├── __init__.py
│   ├── test_aniwatch_sites.py   # SiteRegistry, aniwatchtv_ro catalog/extractor & watcher tests
│   ├── test_workflow_redirection.py # sys.modules redirection & adapter dispatch tests
│   └── test_workflow_server_and_cli.py # FastAPI TestClient & CLI workflow tests
│
├── aniwatchtv_research/         # Deep technical research dossier for aniwatchtv.ro (read-only reference)
└── test_*.py                    # Baseline root tests & diagnostic scripts
```

---

## 2. Strict Architectural Invariant

> **NEVER break, delete, or unexpectedly alter the main root entrypoints when adding or updating site workflows.**

- The root modules ([`download.py`](download.py), [`series_detector.py`](series_detector.py), [`stream_sniffer.py`](stream_sniffer.py), [`server.py`](server.py), [`gui.py`](gui.py), [`browser_launcher.py`](browser_launcher.py), [`cleanup_downloads.py`](cleanup_downloads.py), [`web/`](web/index.html), [`Launch_Downloader.bat`](Launch_Downloader.bat), [`Launch_Web_Studio.bat`](Launch_Web_Studio.bat)) must remain intact and independently runnable (`python download.py`, `python server.py`, `python gui.py`).
- All site-specific logic belongs inside an isolated package under `sites/<site_id>/` implementing [`sites.base.SiteAdapter`](sites/base.py#L732-L818) and registered in [`sites/__init__.py`](sites/__init__.py).
- Do **not** add site-specific `if site_id == ...` or hardcoded domain branches inside root files or inside [`workflow_engine/series_detector.py`](workflow_engine/series_detector.py), [`workflow_engine/stream_sniffer.py`](workflow_engine/stream_sniffer.py), [`workflow_engine/workflows.py`](workflow_engine/workflows.py), [`workflow_engine/server.py`](workflow_engine/server.py), or [`workflow_engine/cli.py`](workflow_engine/cli.py).
- Runtime integration into `download.py` happens solely through [`workflow_engine.redirect.activate_workflow_redirection()`](workflow_engine/redirect.py#L118-L156), which binds `sys.modules["series_detector"]`, `sys.modules["stream_sniffer"]`, `download` module attributes, and `download._known_sniff_domains` dynamically.
- Do **not** disturb existing research files under [`aniwatchtv_research/`](aniwatchtv_research/CONSOLIDATED-RESEARCH.md).

---

## 3. Step-by-Step Guide: Adding a New Researched Website

Follow this 5-stage workflow whenever onboarding a new target site `<site_id>` (e.g., `example_site`):

### Stage 1 — Research & Dossier (`<site_id>_research/`)
1. Create a standalone `<site_id>_research/` directory (modeled after [`aniwatchtv_research/`](aniwatchtv_research/README.md)) without editing Python source files yet.
2. Document and verify live:
   - Edge proxy / CDN / TLS / caching behavior (Cloudflare, LiteSpeed, Next.js SSR vs CSR).
   - URL taxonomy, sitemaps/RSS feeds, and routing quirks (duplicate slug suffixes, soft-404 redirects, separate season entries).
   - SSR HTML IDs and unauthenticated REST/JSON endpoints for catalog, episodes, and servers.
   - Cross-origin embed hosts, stream manifest extraction paths, required `Referer`/`Origin` headers, and ad/malvertising domains.
   - CAPTCHA/Turnstile/DRM posture (confirm public non-DRM accessibility; never plan bypasses).
3. Produce a `CONSOLIDATED-RESEARCH.md` summary mapping the exact endpoints, selectors, and edge cases.

### Stage 2 — Scaffold `sites/<site_id>/`
Create an isolated subpackage under `sites/<site_id>/`:
1. `__init__.py`: Export `<SiteId>Adapter`, config helpers, and watcher (if any).
2. `config.py`:
   - Externalize `base_url` with environment-variable override and TLD/mirror domain list so domain churn requires zero code edits.
   - Define timeouts, `AD_BLOCKLIST`, dead/low-reliability embed host filters, and non-Brave `User-Agent` headers via [`sites.base.sanitize_user_agent`](sites/base.py#L238-L248).
3. `catalog.py`:
   - Reuse [`sites.base.http_get`](sites/base.py#L423-L529), `http_get_json`, `make_soup`, and `resolve_doh_ip` — do **not** reimplement DoH, BeautifulSoup fallback, or `curl_cffi` boilerplate.
   - Implement search, SSR ID extraction, episode list fetching, status normalization (`completed` / `ongoing` / `upcoming`), soft-404 rejection, schedule lookup (if supported), and `check_new_episodes()`.
4. `extractor.py`:
   - Prioritize Tier 1 zero-browser HTTP extraction before escalating to Tier 2 Playwright (reusing `browser_launcher._BROWSER_SEMAPHORE` and [`sites.base`](sites/base.py) helpers `detect_non_brave_channel`, `extract_subtitles_from_m3u8`, `normalize_subtitle_lang_label`, `merge_subtitle_entry`, `is_non_subtitle`, `get_token_ip_version`).
   - Return [`ResolvedStream`](sites/base.py#L160-L203) populated with verified stream URLs, subtitles, backup URLs, skip segments (if available), and strict per-embed-origin `Referer` and `Origin` headers.
5. `adapter.py`:
   - Subclass [`SiteAdapter`](sites/base.py#L732-L818) defining `site_id`, `display_name`, `domains`, `base_url`, `ad_blocklist`, `search`, `analyze_series`, `get_episode_servers`, `resolve_stream`, `check_new_episodes`, `get_schedule`, and `check_health`.
   - For ongoing-series subscriptions, `workflow_engine.workflows` delegates directly to [`sites/watcher.py`](sites/watcher.py), whose SQLite schema keys rows by `UNIQUE(site_id, anime_id)` (`sub_id = "{site_id}-{anime_id}"`) and looks up adapters dynamically via `SiteRegistry.get_adapter(sub["site_id"])`.

### Stage 3 — Register in `SiteRegistry`
Register the adapter in [`sites/__init__.py`](sites/__init__.py):
```python
from sites.<site_id>.adapter import <SiteId>Adapter
SiteRegistry.register(<SiteId>Adapter(), replace=False)
```
No changes to `workflow_engine/series_detector.py`, `workflow_engine/stream_sniffer.py`, `workflow_engine/server.py`, `workflow_engine/cli.py`, or root modules are needed.

### Stage 4 — Write Isolated Mocked Unit Tests
Add mocked tests (e.g., in [`tests_workflow/`](tests_workflow/__init__.py) or `tests_<site_id>/test_<site_id>.py`) covering:
- `SiteRegistry.get_adapter_for_url()` and `can_handle()` domain boundaries.
- URL edge cases (e.g., overview pages, collision suffixes, soft-404 home redirects).
- `analyze_series()` mapping (`completed` vs `ongoing`, episode IDs/URLs, related arcs).
- `resolve_stream()` Tier 1 + Tier 2 fallback, strict per-embed-origin `Referer`/`Origin` isolation, and `.to_sniffer_dict()`.
- Redirection integration (`activate_workflow_redirection()` / `deactivate_workflow_redirection()` in `try/finally`) and `fastapi.testclient.TestClient` workflow routes with `WORKFLOW_DISABLE_WATCHER=1` and a temporary SQLite path via `UVD_WATCHER_DB` (or legacy `ANIWATCHTV_WATCHER_DB`).

### Stage 5 — Update Documentation
1. Update [`ARCHITECTURE.md`](ARCHITECTURE.md) with the new adapter module summary, any site-specific extraction notes, and onboarding entries.
2. Update `AGENTS.md` if repository layout, environment variables, or test commands change.
3. Verify that every file path, class/function name, endpoint URL, CLI option, and test command documented exists verbatim in the workspace.

---

## 4. Code Quality Standards

- **Zero Duplicated Logic**: Reuse [`sites.base`](sites/base.py) helpers (`http_get`, `http_get_json`, `make_soup`, `resolve_doh_ip`, `sanitize_headers`, `sanitize_user_agent`, `origin_from_url`, `origin_referer_from_url`, `get_token_ip_version`, `is_non_subtitle`, `normalize_subtitle_lang_label`, `merge_subtitle_entry`, `extract_subtitles_from_m3u8`, `detect_non_brave_channel`), [`sites.watcher`](sites/watcher.py) (`SubscriptionWatcher`), [`workflow_engine.redirect`](workflow_engine/redirect.py) (`get_site_adapter_for_url`, `get_adapter_base_url`), and [`workflow_engine/workflows.py`](workflow_engine/workflows.py) (`run_batch_download_items`, `build_ongoing_prompt`, serializers, and subscription helpers).
- **Focused Functions & Shallow Nesting**: Keep functions single-purpose with early returns (`if cancel_event and cancel_event.is_set(): return None`) and table/priority-map dispatch rather than repetitive `if/elif` chains.
- **Cooperative Cancellation & Thread Safety**: Accept `cancel_event: Optional[threading.Event] = None` in network/analysis/extraction paths, guard shared state with `threading.RLock`, and ensure background threads (`WorkflowSubscriptionWatcher`, `StreamPrefetcher`) shut down cleanly.
- **Clean Lifecycles & Test Isolation**: Never hit live external domains inside automated `unittest` suites; mock HTTP/Playwright boundaries and set `WORKFLOW_DISABLE_WATCHER=1` when instantiating `workflow_engine.server.app` in tests.
- **Documentation Integrity**: Preserve existing comments/docstrings on untouched code and write concise docstrings on all new public classes, methods, and functions.

---

## 5. Security & Compliance Rules

- **Strict Per-Hop `Referer` & `Origin` Isolation**:
  - Pass the host page URL as `Referer` *only* when loading the initial embed frame.
  - Pass only the **embed host origin** (`https://<embed-host>/`) as `Referer` and `Origin` to downstream `.m3u8`, segment, and `.vtt` CDN requests using `sanitize_headers` / `origin_referer_from_url`.
- **Non-Brave User-Agent Hygiene**:
  - Always sanitize User-Agents via `sanitize_user_agent` so `HeadlessChrome` or `Brave` tokens never reach player scripts (e.g., `megaplay.buzz` blocks Brave). Never launch Brave as the Playwright sniffer channel.
- **Playwright Sandbox & Ad/Malvertising Defense**:
  - Always configure Playwright contexts with `accept_downloads=False`, `permissions=[]`, auto-close `popup` pages inside a `try/except` handler, and abort ad/popunder/tracker origins via `page.route("**/*", ...)`.
- **No CAPTCHA / Turnstile / Paywall / DRM Bypass**:
  - Never implement, integrate, or attempt CAPTCHA solvers, Cloudflare Turnstile bypasses, auth/paywall circumvention, or DRM decryption. Surface gates cleanly via `ResolvedStream(stream_url=None, cloudflare_challenge=True, ...)` or `SiteHealth.captcha_provider`.
- **Path, SQL & XML Hygiene**:
  - Preserve `_resolve_safe_download_path` path-traversal checks, use parameterized SQLite queries (`?` placeholders), and strip `<!DOCTYPE ...>` declarations before parsing external XML/RSS feeds.

---

## 6. Test Commands & Local Entrypoints

### Run Offline Root Unit Tests (Fast Mocked Baseline)
Verify the untouched root modules without hitting live YouTube or external portals:
```bash
python -m unittest test_actual_qualities test_archive_handling test_cleanup_downloads test_filename_limit test_gui test_hianime_seasons test_loop_prevention test_multilink_series.TestExpandMultilinkSeries test_multilink_series.TestGuiMultilinkWorker test_server test_stream_fragment_resilience test_subtitles test_universal test_web_endpoints
```
*(Notes: `test_download.py`, `test_netout.py`, and `test_all_seasons_curl.py` hit live external URLs; `test_multilink_series.TestServerMultilinkSeries` patches `server.threading.Thread` around `TestClient(...)` initialization and blocks on `anyio` portal creation.)*

### Run Workflow & Adapter Test Suites
When running FastAPI tests against `workflow_engine.server` or SQLite subscription tests in `tests_workflow/`, disable the background polling thread and isolate the DB path (`UVD_WATCHER_DB`; legacy `ANIWATCHTV_WATCHER_DB` is also supported):
- PowerShell:
  ```powershell
  $env:WORKFLOW_DISABLE_WATCHER = "1"
  $env:UVD_WATCHER_DB = "$env:TEMP\test_watcher.sqlite3"
  python -m unittest discover -s tests_workflow -p "test_*.py" -v
  ```
- Bash:
  ```bash
  WORKFLOW_DISABLE_WATCHER=1 UVD_WATCHER_DB=/tmp/test_watcher.sqlite3 python -m unittest discover -s tests_workflow -p "test_*.py" -v
  ```

### Verify Root Integrity
Confirm no unintended edits were made to root core files:
```bash
git diff -- download.py series_detector.py stream_sniffer.py server.py gui.py browser_launcher.py cleanup_downloads.py web/
```

### Local Studio & CLI Launch Commands
- **Workflow Studio Web Server (`127.0.0.1:8001`)**:
  ```bash
  python -m workflow_engine.server --host 127.0.0.1 --port 8001
  ```
  *(Or double-click `Launch_Workflow_Studio.bat` on Windows.)*
- **Workflow CLI**:
  ```bash
  python -m workflow_engine.cli "https://aniwatchtv.ro/anime/<slug>/" --analyze
  python -m workflow_engine.cli "bleach" --search
  python -m workflow_engine.cli "https://aniwatchtv.ro/anime/<slug>/" --scope all --audio sub --auto-watch
  python -m workflow_engine.cli --check-subscriptions --watch --interval 300
  ```
- **Classic Web Studio (`127.0.0.1:8000`) & Desktop GUI**:
  ```bash
  python server.py --host 127.0.0.1 --port 8000
  python gui.py
  python download.py
  python cleanup_downloads.py
  ```
