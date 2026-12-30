# Universal Video Downloader — System Architecture

> **Scope:** Authoritative technical architecture for **Universal Video Downloader**, covering the untouched root downloader core, the pluggable `sites/` adapter framework (starting with `aniwatchtv.ro`), and the non-invasive `workflow_engine/` runtime redirection, orchestration, CLI, and Workflow Studio layers.

---

## 1. System Overview & Architectural Separation

The repository is organized into **three strictly decoupled layers** so new site-specific extraction, catalog discovery, and series-watching workflows can be added without modifying or destabilizing the original downloader core:

| Layer | Directory / Files | Responsibility | Coupling Rule |
|---|---|---|---|
| **1. Main Core** | Root modules: [`download.py`](download.py), [`series_detector.py`](series_detector.py), [`stream_sniffer.py`](stream_sniffer.py), [`server.py`](server.py), [`gui.py`](gui.py), [`browser_launcher.py`](browser_launcher.py), [`cleanup_downloads.py`](cleanup_downloads.py), [`web/`](web/index.html) | Generic `yt-dlp` downloading, `_CurlCffiHlsRelay` TLS proxying, generic URL episode probing, headless Playwright fallback sniffing, Classic Web Studio (`:8000`), PyQt6 Desktop Studio, and CLI (`python download.py`). | **Never altered** by site workflows. Runs standalone with zero dependency on `sites/` or `workflow_engine/`. |
| **2. Pluggable Site Adapters** | [`sites/`](sites/__init__.py) (`base.py`, `watcher.py`, `aniwatchtv_ro/*`, future `sites/<site_id>/*`) | Site-specific catalog search, SSR ID parsing, REST episode mapping, completed/ongoing classification, tiered stream/subtitle extraction, schedule polling, health probes, and SQLite subscription storage. | Implements [`SiteAdapter`](sites/base.py#L732-L818) and registers in [`SiteRegistry`](sites/base.py#L821-L874). Zero imports from `workflow_engine/` or root `server.py`/`gui.py`. |
| **3. Workflow Redirection & Studio** | [`workflow_engine/`](workflow_engine/__init__.py) (`redirect.py`, `series_detector.py`, `stream_sniffer.py`, `workflows.py`, `server.py`, `cli.py`, `web/*`) & [`Launch_Workflow_Studio.bat`](Launch_Workflow_Studio.bat) | Binds `sys.modules["series_detector"]` and `sys.modules["stream_sniffer"]` to adapter-aware copies, injects adapter domains into `download._known_sniff_domains`, exposes `/api/workflow/*`, background subscription polling, Workflow Studio UI (`:8001`), and `workflow_engine.cli`. | Delegates to `sites.SiteRegistry` first and falls back to original root heuristics for non-adapter URLs (YouTube, Vimeo, generic sites). |

### High-Level Component Topology

```mermaid
flowchart TD
    subgraph Entrypoints["User Entrypoints"]
        CLI["Root CLI (download.py)"]
        GUI["PyQt6 Desktop GUI (gui.py)"]
        ClassicWeb["Classic Web Studio (web/ on :8000)"]
        WFWeb["Workflow Studio UI (workflow_engine/web/ on :8001)"]
        WFCLI["Workflow CLI (python -m workflow_engine.cli)"]
        Appsmith["Appsmith Dashboard (appsmith_downloader_app.json)"]
    end

    subgraph MainCore["Main Core (Root — Untouched)"]
        RootSrv["server.py (FastAPI :8000)"]
        DL["download.py (yt-dlp + _CurlCffiHlsRelay + StreamPrefetcher)"]
        RootSD["series_detector.py (Regex + HTML + HiAnime AJAX)"]
        RootSS["stream_sniffer.py (curl_cffi + Playwright Fallback)"]
        BL["browser_launcher.py (_BROWSER_SEMAPHORE)"]
        CD["cleanup_downloads.py"]
    end

    subgraph WorkflowLayer["workflow_engine/ (Redirection & Orchestration)"]
        Redir["redirect.py (sys.modules + download attr rebinding)"]
        WFSrv["workflow_engine/server.py (FastAPI :8001 + Lifespan Watcher)"]
        WFFlow["workflows.py (SiteRegistry Orchestration)"]
        WFSD["workflow_engine/series_detector.py"]
        WFSS["workflow_engine/stream_sniffer.py"]
    end

    subgraph SitePlugins["sites/ (Pluggable Site Adapters)"]
        Reg["SiteRegistry (sites/__init__.py + sites/base.py)"]
        Ani["AniwatchTvRoAdapter (sites/aniwatchtv_ro/)"]
        Future["Future Adapters (sites/<site_id>/)"]
        WatchDB[("SQLite SubscriptionWatcher (sites/watcher.py -> downloads/.subscriptions.sqlite3)")]
    end

    CLI --> DL
    GUI --> DL
    GUI --> RootSD
    ClassicWeb --> RootSrv
    Appsmith --> RootSrv
    RootSrv --> DL
    RootSrv --> RootSD
    DL --> RootSD
    DL --> RootSS

    WFWeb --> WFSrv
    WFCLI --> Redir
    WFCLI --> WFFlow
    WFCLI --> DL
    WFSrv --> Redir
    WFSrv --> WFFlow
    WFSrv --> DL

    Redir -. "binds sys.modules & download.*" .-> WFSD
    Redir -. "binds sys.modules & download.*" .-> WFSS
    WFFlow --> Reg
    WFFlow --> WatchDB
    WatchDB --> Reg
    WFSD --> Reg
    WFSS --> Reg
    Reg --> Ani
    Reg --> Future
    WFSD -. "non-adapter fallback" .-> RootSD
    WFSS -. "non-adapter fallback" .-> RootSS
    RootSS --> BL
    Ani --> BL
```

---

## 2. Runtime Redirection Mechanism (`workflow_engine/redirect.py`)

When running classic entrypoints (`python download.py`, `python server.py`, `python gui.py`), Python resolves `series_detector` and `stream_sniffer` from the root directory with zero runtime patching.

When running Workflow Studio (`python -m workflow_engine.server` or `Launch_Workflow_Studio.bat`) or the Workflow CLI (`python -m workflow_engine.cli`), [`activate_workflow_redirection()`](workflow_engine/redirect.py#L118-L156) intercepts module resolution cleanly without editing [`download.py`](download.py):

```mermaid
sequenceDiagram
    participant Boot as workflow_engine.server / cli
    participant Redir as workflow_engine/redirect.py
    participant Sys as sys.modules
    participant DL as download.py
    participant WFSD as workflow_engine/series_detector.py
    participant WFSS as workflow_engine/stream_sniffer.py
    participant Reg as sites.SiteRegistry

    Boot->>Redir: activate_workflow_redirection(bind_download=False)
    Redir->>WFSD: importlib.import_module("workflow_engine.series_detector")
    Redir->>WFSS: importlib.import_module("workflow_engine.stream_sniffer")
    Redir->>Sys: sys.modules["series_detector"] = WFSD
    Redir->>Sys: sys.modules["stream_sniffer"] = WFSS
    Boot->>DL: import download (binds WFSD & WFSS at import time)
    Boot->>Redir: activate_workflow_redirection() in lifespan/main
    Redir->>DL: _bind_download_module(download, WFSD, WFSS)
    Redir->>Reg: get_registered_adapter_domains()
    Reg-->>Redir: {"aniwatchtv.ro", "www.aniwatchtv.ro", ...}
    Redir->>DL: download._known_sniff_domains.update(adapter_domains)

    Note over DL,Reg: Subsequent download_single_video(ep_url) skips yt-dlp probe for known domains
    DL->>WFSS: sniff_stream(ep_url, audio_pref=...)
    WFSS->>Reg: SiteRegistry.get_adapter_for_url(ep_url)
    alt Adapter matched
        Reg-->>WFSS: AniwatchTvRoAdapter
        WFSS->>Reg: adapter.resolve_stream(...) -> ResolvedStream.to_sniffer_dict()
    else Unmatched domain
        WFSS->>WFSS: Fall back to generic curl_cffi / Playwright sniffer
    end
```

### Why Both `sys.modules` and Attribute Rebinding Are Used
1. **Early Binding (`bind_download=False`)**: [`workflow_engine/server.py`](workflow_engine/server.py#L34) calls `activate_workflow_redirection(bind_download=False)` *before* importing `download`, so top-level `from stream_sniffer import ...` and `from series_detector import ...` statements inside [`download.py`](download.py#L620-L639) resolve directly to `workflow_engine`'s copies; right after importing `download`, [`L69`](workflow_engine/server.py#L69) calls `activate_workflow_redirection(bind_download=True)` so `download` attributes and adapter domains are bound immediately at import time.
2. **Late Binding (`_bind_download_module`)**: If a caller (e.g., a test runner or script) imported `download` *before* activating redirection, [`_bind_download_module`](workflow_engine/redirect.py#L99-L115) updates `download.sniff_stream`, `download.is_sniffer_available`, `download.detect_episode_pattern`, `download.detect_series_from_page`, `download.probe_series_range`, `download.parse_range_string`, and `download.expand_multilink_series` in-place.
3. **Domain Registration & Shared Registry Lookups**: [`register_adapter_domains()`](workflow_engine/redirect.py#L75-L96) merges every registered adapter's `domains` (and `base_url`) into `download._known_sniff_domains` under `download._META_CACHE_LOCK` so `download_single_video` routes directly to `_execute_stream_sniff` instead of wasting a `yt-dlp` probe on the first episode. [`get_site_adapter_for_url()`](workflow_engine/redirect.py#L32-L40) and [`get_adapter_base_url()`](workflow_engine/redirect.py#L43-L51) consolidate adapter resolution across `workflow_engine`.
4. **Clean Teardown**: [`deactivate_workflow_redirection()`](workflow_engine/redirect.py#L159-L174) restores original `sys.modules` entries and `download` attributes for isolated unit tests.

---

## 3. Detailed Module-by-Module Guide

### 3.1 Main Core (Root Modules)

#### [`download.py`](download.py)
Core multi-threaded download engine (`yt-dlp` + FFmpeg + `curl_cffi`):
- **Entrypoints & Batching**:
  - [`download_content`](download.py#L4392-L4736): Resolves content types (`fast_detect_content_type` / `get_content_type`), caches browser cookies once before worker fan-out (`extract_and_export_browser_cookies`), paces streaming portals to `effective_workers = 2` when `len(urls) > 3` and not a native platform (`youtube.com`, `vimeo.com`, etc.), starts [`StreamPrefetcher`](download.py#L3009-L3117), and prints fragment verification summaries.
  - [`download_single_video`](download.py#L3354-L4389): Executes a single download with `MAX_RETRIES = 3` and up to `_MAX_FALLBACK_DEPTH = 8` recursive fallbacks:
    1. **Known Sniff Host Pre-Check**: If `domain in _known_sniff_domains` and `not _auto_sniffed`, jumps straight to [`_execute_stream_sniff`](download.py#L3120-L3334).
    2. **Native `yt-dlp` + TLS Impersonation**: Uses `_get_impersonate_opts()` (`curl_cffi`), [`FilenameLengthLimiter`](download.py#L1209-L1290) (`MAX_FILENAME_BYTES = 255`, `FILENAME_SUFFIX_RESERVE = 32`), and `FragmentStatsTracker` (`_STREAM_FRAGMENT_TRACKER`).
    3. **Multi-Stage Recovery**: Handles Windows file-lock `PermissionError` (`WinError 5` / `32`) on `.temp.*` swaps, subtitle failure fallback (`embed_subtitles=False`), container merge fallback (`mp4` -> `mkv`), DPAPI browser cookie lock fallback (`cookies_from_browser=None`), auto-sniff fallback for `[generic]` / `Unsupported URL` / `403` / `503` / `Cloudflare`, origin-only `Referer` retry (`_to_origin_referer`), IPv4 socket binding (`source_address='0.0.0.0'`), local [`_CurlCffiHlsRelay`](download.py#L731-L912) (`127.0.0.1` HTTP server rewriting `.m3u8` playlists and proxying segments with Chrome TLS impersonation), FFmpeg HLS demuxer fallback (`_hls_ffmpeg_fallback=True`), and forced re-sniffing (`force_resniff=True`) when signed tokens expire (`_is_sniffed_entry_stale`).
- **Supporting Utilities**:
  - [`StreamPrefetcher`](download.py#L3009-L3117): Background daemon pre-sniffing upcoming episode manifests (`buffer_size=1` in CLI, `2` in server/GUI) and storing results in `_STREAM_CACHE` guarded by `_STREAM_CACHE_LOCK` / `_STREAM_CACHE_COND`.
  - [`identify_url_metadata`](download.py#L1032-L1142): Fast preview resolver for direct manifests, `netout`/`vidout`/`watchout`, `yt-dlp` extractors, and `curl_cffi` OpenGraph fallback.
  - [`probe_available_video_qualities`](download.py#L1550-L1841) & [`select_quality_from_choice`](download.py#L1844-L1922): Extracts actual available resolutions from `yt-dlp` or HLS master manifests (`_parse_hls_manifest_qualities`).
  - [`embed_soft_subtitles`](download.py#L2568-L2937): Fetches remote `.vtt`/`.srt` tracks or HLS subtitle playlists (`_resolve_hls_subtitle_playlist`), filters storyboard/thumbnail VTTs (`_is_thumbnail_vtt_content`), converts VTT to SRT (`_vtt_to_srt`), and muxes `mov_text` (MP4) or `srt` (MKV) via FFmpeg.
  - **CLI**: `python download.py` (interactive multi-URL, cURL, series probe, audio/quality/cookie selection), `python download.py --list-formats`, and `python download.py --update`.

#### [`series_detector.py`](series_detector.py) & [`workflow_engine/series_detector.py`](workflow_engine/series_detector.py)
- **Root [`series_detector.py`](series_detector.py)**:
  - Models: [`EpisodePattern`](series_detector.py#L24-L91), [`SeasonInfo`](series_detector.py#L95-L117), [`MultiSeasonSeries`](series_detector.py#L121-L151).
  - Detection & Probing: [`detect_episode_pattern`](series_detector.py#L234-L383) (query params `?ep=`/`?s=&e=`, path keywords `episode-N`/`s01e02`/`1x02`, trailing numbers), [`detect_series_from_page`](series_detector.py#L1809-L1886) (landing page anchor scan), [`probe_series_range`](series_detector.py#L1380-L1551), [`probe_all_seasons`](series_detector.py#L1584-L1806), [`expand_multilink_series`](series_detector.py#L1955-L2032), and HiAnime opaque-ID helpers (`_extract_hianime_anime_id`, `_fetch_hianime_episodes`, `_extract_hianime_seasons`).
  - Network & Validation: [`resolve_doh_ip`](series_detector.py#L461-L491) (Cloudflare `1.1.1.1/dns-query` DoH bypassing ISP DNS resets), [`fetch_page_html`](series_detector.py#L670-L729) (`curl_cffi` -> headless Playwright fallback via `_fetch_with_playwright`), [`is_soft_404_or_home`](series_detector.py#L732-L785).
- **Redirected [`workflow_engine/series_detector.py`](workflow_engine/series_detector.py)**:
  - Reuses [`get_site_adapter_for_url`](workflow_engine/redirect.py#L32-L40) as `_get_site_adapter`, adds [`_series_analysis_to_pattern_and_multi`](workflow_engine/series_detector.py#L247-L373) (translating `SeriesAnalysis` into `EpisodePattern`/`MultiSeasonSeries` with exact `episode_urls_map` and `_episode_ids_map`), and defines `_EPISODE_KEYWORD_COLLISION_RE` ([`L176-L179`](workflow_engine/series_detector.py#L176-L179)) so WordPress collision slugs like `-episode-1-2/` map to Episode `1` rather than Episode `2`.
  - [`detect_episode_pattern`](workflow_engine/series_detector.py#L529-L548), [`detect_series_from_page`](workflow_engine/series_detector.py#L2020-L2108), [`probe_series_range`](workflow_engine/series_detector.py#L1576-L1757), and [`probe_all_seasons`](workflow_engine/series_detector.py#L1790-L2017) check `SiteRegistry.get_adapter_for_url(url)` first and seamlessly fall back to root probing for all non-adapter domains.

#### [`stream_sniffer.py`](stream_sniffer.py) & [`workflow_engine/stream_sniffer.py`](workflow_engine/stream_sniffer.py)
- **Root [`stream_sniffer.py`](stream_sniffer.py)**:
  - [`sniff_stream`](stream_sniffer.py#L1144-L1981): Supports `browser_mode` in `{"auto", "http_only", "headless", "visible"}`. Runs specialized fast resolvers (`_resolve_netout_stream`, `_resolve_vidsrc_player_url`), then [`_http_sniff_stream`](stream_sniffer.py#L851-L1141) (`curl_cffi` + `_resolve_otakuthemes_servers` + `window.__P` XOR `otaku-embed-v1`), then headless/visible Playwright serialized by `_SNIFFER_SEMAPHORE` (`browser_launcher._BROWSER_SEMAPHORE`) with interstitial clicking, shadow-DOM sweeping, network JSON/M3U8/VTT interception, and `_origin_referer_for_cross_origin`.
- **Redirected [`workflow_engine/stream_sniffer.py`](workflow_engine/stream_sniffer.py)**:
  - Keeps its generic `_AD_BLOCKLIST` clean while site-specific malvertising/popunder domains live inside each adapter's config (e.g. `sites/aniwatchtv_ro/config.py` via `SiteAdapter.ad_blocklist`).
  - Reuses [`get_site_adapter_for_url`](workflow_engine/redirect.py#L32-L40) (`_get_site_adapter` at [`L1144`](workflow_engine/stream_sniffer.py#L1144)). In [`sniff_stream`](workflow_engine/stream_sniffer.py#L1194-L2063), checks `adapter.resolve_stream(...)` first, enforces cooperative `cancel_event` checks, converts [`ResolvedStream`](sites/base.py#L160-L203) directly via [`_resolved_stream_to_sniffer_dict`](workflow_engine/stream_sniffer.py#L1147-L1191) (delegating to `ResolvedStream.to_sniffer_dict()` and preserving `skip_segments` and `backup_urls`), and returns `None` immediately when `browser_mode == "http_only"` instead of running redundant generic HTTP probing.

#### [`server.py`](server.py) & [`web/`](web/index.html)
- FastAPI backend on `127.0.0.1:8000` (launched via `python server.py` or [`Launch_Web_Studio.bat`](Launch_Web_Studio.bat)).
- Features `LogTeeRedirector` (tees `stdout`/`stderr` into bounded 600-line `logs_store`), thread-safe `tasks_store` + `task_cancel_events` with `_prune_old_tasks_locked(max_keep=50)`, subprocess Tkinter pickers (`ask_directory_dialog`, `ask_file_dialog`), directory-traversal guard `_resolve_safe_download_path`, CORS `*`, and static mount `/` -> `web/` (`index.html`, `app.js`, `styles.css`, `base.css`, `tokens.css`). Also compatible with [`docker-compose.yml`](docker-compose.yml) + [`appsmith_downloader_app.json`](appsmith_downloader_app.json).

#### [`gui.py`](gui.py)
- Native PyQt6 Desktop Studio (`MainWindow`, Obsidian & Amber `PALETTE` aligned with `web/tokens.css`), launched via `python gui.py`, [`Launch_Downloader.bat`](Launch_Downloader.bat), or PyInstaller bundle ([`UniversalVideoDownloader.spec`](UniversalVideoDownloader.spec)).
- Runs background `QThread` workers: `EnvCheckThread`, `UrlMetadataThread`, `SeriesProbeThread`, `DownloadWorkerThread`, `FormatInspectorThread`, `ThumbnailLoaderThread`, plus `ConsoleRedirector`, `MediaPreviewCard` (with `ffplay` live preview), and `DownloadProgressCard`. Operates directly on root `series_detector.py` and `download.py`.

#### [`browser_launcher.py`](browser_launcher.py) & [`cleanup_downloads.py`](cleanup_downloads.py)
- [`browser_launcher.py`](browser_launcher.py): Defines `_BROWSER_SEMAPHORE = threading.Semaphore(1)` (shared across Playwright sniffers), `BROWSER_CATALOG` (`chrome`, `firefox`, `edge`, `brave`, `opera`, `safari`, `chromium`, `vivaldi`), cross-platform binary discovery (`find_browser_executable`, `detect_installed_browsers`), and safe process tracking (`launch_browser`, `close_browser` which only terminates app-spawned processes unless `force_kill_all=True`).
- [`cleanup_downloads.py`](cleanup_downloads.py): Defines `MEDIA_EXTENSIONS`, `CLEANUP_PATTERNS` (`*.part`, `*.ytdl`, `*.temp`, `*.part-Frag*`), `INTERMEDIATE_STREAM` (`r"\.f\d{2,}\.[A-Za-z0-9]+$"`), and `cleanup_incomplete_downloads(downloads_dir, min_age_seconds)`.

---

### 3.2 Pluggable `sites/` Adapter Package

#### [`sites/base.py`](sites/base.py) & [`sites/__init__.py`](sites/__init__.py)
Defines the site-agnostic plugin contract and shared networking/parsing utilities:
- **Dataclasses** (all providing `.to_dict()`):
  - [`EpisodeInfo`](sites/base.py#L38-L49): `number`, `url`, `episode_id=None`, `title=""`, `season_number=1`.
  - [`SeasonData`](sites/base.py#L53-L101): `season_number`, `season_title`, `episodes`, `anime_id=None`, `url=""`, with properties `episode_count`, `min_episode`, `max_episode`, `episode_urls_map`, `episode_titles_map`, `episode_ids_map`.
  - [`SeriesAnalysis`](sites/base.py#L105-L142): `site_id`, `url`, `anime_id`, `title`, `status` (`completed`/`ongoing`/`upcoming`/`unknown`), `is_completed`, `is_ongoing`, `total_episodes`, `seasons`, `poster_url=None`, `genres=[]`, `sub_count=None`, `dub_count=None`, `related_arcs=[]`, `raw_meta={}`.
  - [`ServerOption`](sites/base.py#L146-L156): `name`, `audio_type` (`sub`/`dub`), `embed_url`, `priority=10`.
  - [`ResolvedStream`](sites/base.py#L160-L203): `stream_url`, `title`, `referer`, `headers`, `subtitles=[]`, `backup_urls=[]`, `skip_segments={}`, `cookies=[]`, `ip_version=None`, `manifest_text=None`, `cloudflare_challenge=False`, plus `.to_sniffer_dict()`.
  - [`SiteHealth`](sites/base.py#L207-L220): `site_id`, `base_url`, `reachable`, `status_code`, `captcha_provider="none"`, `cache_header=None`, `details=""`.
  - [`HttpResponse`](sites/base.py#L224-L235): `status_code`, `text`, `headers`, `url`, `cookies={}` with `.json()`.
- **Abstract Interface [`SiteAdapter`](sites/base.py#L732-L818)**:
  - Attributes & Properties: `site_id`, `display_name`, `domains`, `base_url`, `ad_blocklist`.
  - Methods: `can_handle(url)`, `search(query)`, `analyze_series(url_or_query, cancel_event=None)`, `get_episode_servers(episode_url, episode_id=None)`, `resolve_stream(episode_url, audio_pref="sub", episode_id=None, browser_mode="auto", timeout=35, custom_headers=None, cookie_file=None, cancel_event=None)`, `check_new_episodes(anime_id, known_episode_numbers, series_url="")`, `get_schedule(date_str=None, tz_offset=-330)`, `check_health()`.
- **Registry [`SiteRegistry`](sites/base.py#L821-L874)**:
  - Thread-safe (`_lock = threading.RLock()`): `register(adapter, replace=True)`, `unregister(site_id)`, `get_adapter(site_id)`, `get_adapter_for_url(url)`, `list_adapters()`.
  - [`sites/__init__.py`](sites/__init__.py#L37) auto-registers `AniwatchTvRoAdapter()` on package import (`replace=False`) and re-exports `SubscriptionWatcher` alongside all shared `sites.base` helpers.
- **Shared Helpers** (in `sites/base.py`, re-exported by `sites/__init__.py`):
  - Networking & Header Isolation: [`sanitize_user_agent`](sites/base.py#L238-L248), [`sanitize_headers`](sites/base.py#L251-L292), [`origin_from_url`](sites/base.py#L295-L302), [`origin_referer_from_url`](sites/base.py#L305-L308), [`resolve_doh_ip`](sites/base.py#L323-L372) (reusing `series_detector.resolve_doh_ip` if loaded), [`http_get`](sites/base.py#L423-L529) (`curl_cffi` Chrome TLS + DoH with automatic retry without DoH pin on reset and `urllib.request` fallback), and [`http_get_json`](sites/base.py#L532-L548).
  - HTML, Token, Subtitle & Browser Helpers: [`make_soup`](sites/base.py#L551-L556), [`get_token_ip_version`](sites/base.py#L595-L612), [`is_non_subtitle`](sites/base.py#L615-L620), [`normalize_subtitle_lang_label`](sites/base.py#L623-L651), [`merge_subtitle_entry`](sites/base.py#L654-L669), [`extract_subtitles_from_m3u8`](sites/base.py#L672-L715), and [`detect_non_brave_channel`](sites/base.py#L718-L729).

#### [`sites/watcher.py`](sites/watcher.py)
Site-agnostic ongoing-series SQLite persistence and update polling shared across all `SiteAdapter` implementations:
- **[`SubscriptionWatcher`](sites/watcher.py#L88-L507)**: Default DB `downloads/.subscriptions.sqlite3`, overridable via `UVD_WATCHER_DB` (or legacy `ANIWATCHTV_WATCHER_DB`) or `db_path=":memory:"`. Schema enforces `UNIQUE(site_id, anime_id)` with `sub_id = "{site_id}-{anime_id}"` and dynamically looks up adapters through `SiteRegistry.get_adapter(sub["site_id"])`.
- **Concurrency & Safety**: Serializes per-subscription checks via `_get_sub_lock(sub_id)` (`RLock`), skips paused/disabled queues with `if dedup_eps and sub["enabled"] and sub["auto_download"]`, invokes `enqueue_callback(sub, dedup_eps)` *before* updating SQLite, and re-reads/merges `known_episodes` inside `self._lock` so concurrent updates cannot clobber each other.
- **Module Singleton Wrappers ([`L514-L555`](sites/watcher.py#L514-L555))**: `get_default_watcher`, `add_subscription`, `list_subscriptions`, `get_subscription`, `toggle_subscription`, `remove_subscription`, `check_subscription_updates`, `check_all_due`.

#### [`sites/aniwatchtv_ro/`](sites/aniwatchtv_ro/__init__.py)
Complete isolated adapter for `https://aniwatchtv.ro/` (WordPress `7.1.5` + HiAnime `v2.0.0` theme + LiteSpeed Cache + Cloudflare):
- **[`config.py`](sites/aniwatchtv_ro/config.py)**:
  - `AniwatchConfig` resolves `effective_base_url` with precedence: explicit `base_url` > `set_base_url()` > `ANIWATCHTV_BASE_URL` env var > `DEFAULT_BASE_URL` (`https://aniwatchtv.ro`). Supports additional mirrored/rotated domains via `ANIWATCHTV_DOMAINS`.
  - Defines `ZOKO_XOR_KEY = b"otaku-embed-v1"`, `DEAD_EMBED_HOSTS = ("vidtube.site",)`, `EMBED_HOST_PRIORITY` (`zokoanime.video: 1`, `megaplay.su: 2`, `vidmoly.org: 3`, `megaplay.buzz: 5`, `gogoanime.me.uk: 8`), full site `AD_BLOCKLIST` (including `ma.inputcarping.com`, `glasslynx.top`, `llvpn.com`, `butchestusker.com`, `statlytic.net`, `vinnyvower.cfd`, `erdpeo.com`, `flottenhagdenmaiming.cfd`, `whorishcropped.rest`, `excuditcycle.cfd`, `adblockdetector`, `disable-devtool`), and `is_ad_url()`.
- **[`catalog.py`](sites/aniwatchtv_ro/catalog.py)**:
  - `parse_aniwatch_url()`: Classifies `/anime/<slug>/` (`anime_detail`), `/<slug>-episode-<n>/` & WordPress collision `/<slug>-episode-<n>-2/` (`episode_watch`, correctly preserving `episode_number` without misreading `-2`), and listing/home paths.
  - `is_soft_404_or_home()`: Rejects legacy/unknown HiAnime paths that silently `200 OK` redirect to `/`.
  - `extract_ids_from_html()`: Extracts `(anime_id, post_id)` from SSR markers (`meta[name="hi-anime-id"]`, `#ani_detail[data-anime-id]`, `.anis-content[data-anime-id]`, `.wl-item[data-animeid]`, `hianime_comments`, `views/track`, `.btn-vote`, `rel="alternate"` `/wp/v2/posts/{id}`, and `shortlink ?p=`, disambiguating `/anime/<slug>/` vs episode pages).
  - `search_suggestions()`: Queries `/wp-json/v1/otakuthemes/search/suggestions?keyword=...` for `/anime/<slug>/` results.
  - `fetch_episode_list()` + `parse_episode_list_html()`: Single HTTP GET to `/wp-json/v1/otakuthemes/episode/list/{anime_id}` returning all `EpisodeInfo(number, url, episode_id, title)` items (fixing both sequential probing and `-episode-1-2/` collisions).
  - `fetch_anime_qtip()` + `parse_qtip_html()` + `normalize_status()`: Queries `/wp-json/v1/otakuthemes/anime/qtip?animeId={anime_id}` and maps `Status` (`Finished Airing` -> `completed`, `Currently Airing` -> `ongoing`, `Not yet aired` -> `upcoming`), sub/dub counts, and genres.
  - `discover_related_arcs()`: Discovers separate sibling arc/season `/anime/<slug>/` posts via `search/suggestions` (since `aniwatchtv.ro` omits `.os-list`/`.os-item`).
  - `fetch_schedule()`: Queries `/wp-json/v1/otakuthemes/schedule/day?tzOffset=...&date=...` with fallback to `schedule/widget`.
  - `fetch_recent_posts()`, `fetch_rss_feed()` (with `<!DOCTYPE>` stripping), and `check_new_episodes()`.
- **[`extractor.py`](sites/aniwatchtv_ro/extractor.py)**:
  - `get_episode_servers()` + `parse_episode_servers_html()`: Queries `/wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}`, Base64-decodes `data-hash`, drops `vidtube.site`, and skips `gogoanime.me.uk` when `megaplay.buzz` already exists for the same audio type (`sub`/`dub`).
  - **Tier 1 (Zero-Browser HTTP)**: `_extract_zoko_embed()` decodes `window.__P` (Base64 + cyclic XOR `otaku-embed-v1`), builds candidate URLs via `build_zoko_candidate_urls()` (primary `src` -> `edges.hosts` / `edges.known` rewritten hosts -> `backup_src`), verifies a `200 OK` `#EXTM3U`/`<MPD` manifest with strict embed-origin `Referer` + `Origin`, extracts `.vtt` subtitles (via `sites.base` helpers) and `skip` intro/outro timestamps. Falls back to `_extract_inline_player_embed()` for `megaplay.su` / `vidmoly.org`.
  - **Tier 2 (Direct-Embed Playwright Fallback)**: `_extract_tier2_playwright()` unwraps `gogoanime.me.uk` if needed and navigates directly to the embed URL (e.g. `megaplay.buzz`) with `Referer: https://aniwatchtv.ro/` using `sites.base.detect_non_brave_channel()` (Chrome/Edge only), `accept_downloads=False`, `permissions=[]`, safe popup closing (`_close_popup_safely()`), ad route blocking via `is_ad_url()`, and network interception for `.m3u8`, `getSources` JSON, and `.vtt` tracks.
- **[`watcher.py`](sites/aniwatchtv_ro/watcher.py)**: Backwards-compatible re-export shim forwarding `SubscriptionWatcher` and its module wrappers from [`sites/watcher.py`](sites/watcher.py).
- **[`adapter.py`](sites/aniwatchtv_ro/adapter.py)**:
  - `AniwatchTvRoAdapter(SiteAdapter)` exposing [`base_url`](sites/aniwatchtv_ro/adapter.py#L55-L58), `domains`, and [`ad_blocklist`](sites/aniwatchtv_ro/adapter.py#L65-L68) properties, orchestrating `catalog` + `extractor`, and implementing `check_health()` (probing `/` + LiteSpeed/Cloudflare cache headers + `hiCaptcha` / Turnstile detection + `/wp-json/v1/otakuthemes/auth/state`).

#### `aniwatchtv.ro` Extraction Pipeline

```mermaid
flowchart TD
    In["Input: /anime/slug/, /slug-episode-N(-2)/, or keyword"] --> IsURL{"HTTP(S) URL?"}
    IsURL -- No --> SearchAPI["GET /wp-json/v1/otakuthemes/search/suggestions?keyword=..."]
    SearchAPI --> PageFetch
    IsURL -- Yes --> PageFetch["Fetch SSR HTML (curl_cffi Chrome + DoH 1.1.1.1)"]
    PageFetch --> Soft404{"is_soft_404_or_home?"}
    Soft404 -- Yes --> Err["Abort: Soft-404 / Homepage Redirect"]
    Soft404 -- No --> IDs["extract_ids_from_html() -> anime_id & post_id"]
    IDs --> EpList["GET episode/list/{anime_id} -> exact EpisodeInfo map"]
    IDs --> QTip["GET anime/qtip?animeId={anime_id} -> status, sub/dub counts, genres"]
    EpList --> EpSel["Select episode(s) -> post_id (episodeId)"]
    EpSel --> SrvAPI["GET episode/servers?episodeId={post_id}"]
    SrvAPI --> Decode["Base64-decode data-hash & filter vidtube.site / redundant gogoanime.me.uk"]
    Decode --> Tier1{"Tier 1 HTTP (zokoanime.video / megaplay.su / vidmoly.org)"}
    Tier1 -- "window.__P XOR 'otaku-embed-v1' + edges failover" --> Verify["Verify 200 OK .m3u8 with Referer=embed_origin/"]
    Verify -- OK --> Out["ResolvedStream (stream_url, embed headers, .vtt subs, skip_segments)"]
    Tier1 -- "Missing / JS-only (megaplay.buzz)" --> Tier2["Tier 2 Playwright Direct Embed (non-Brave, ad-blocked, popup-closed)"]
    Tier2 --> Out
    Out --> DL["download.py (yt-dlp / _CurlCffiHlsRelay + embed_soft_subtitles)"]
```

---

### 3.3 `workflow_engine/` Orchestration, Server & CLI

- **[`workflow_engine/workflows.py`](workflow_engine/workflows.py)**: Adapter-agnostic orchestration shared by `workflow_engine/server.py` and `workflow_engine/cli.py`:
  - `resolve_adapter(target, site_id)` (strict URL matching via `SiteRegistry.get_adapter_for_url` for HTTP(S) inputs; defaults to `aniwatchtv_ro` / first adapter for keywords).
  - `list_registered_sites()`, `build_ongoing_prompt()`, `DEFAULT_CHECK_INTERVAL_MINUTES = 30`, `serialize_episode()`, `serialize_series_analysis()`, `serialize_site_health()`.
  - `select_episodes_from_analysis()` (`scope` in `{"all", "season", "range", "single", "none"}`), `collect_known_episode_numbers()`.
  - [`run_batch_download_items()`](workflow_engine/workflows.py#L260-L384): Shared multi-worker batch executor used by both `workflow_engine.server` and `workflow_engine.cli` with adaptive streaming-host worker pacing (`effective_workers = min(..., 2)` when `len(items) > 3` and not native platform) and `StreamPrefetcher` buffer support.
  - Subscription bridge (`add_subscription_record`, `list_subscription_records`, `toggle_subscription_record`, `remove_subscription_record`, `check_subscriptions_and_queue`) delegating directly to [`sites/watcher.py`](sites/watcher.py) (`_get_watcher()`), collecting per-subscription failures into `"errors"`.
- **[`workflow_engine/server.py`](workflow_engine/server.py)**:
  - FastAPI (`version="2.1.0"`, `/api/health` reports `version="2.0.0"`), default `127.0.0.1:8001` via `python -m workflow_engine.server` or [`Launch_Workflow_Studio.bat`](Launch_Workflow_Studio.bat).
  - `lifespan` ensures `activate_workflow_redirection()` and starts `_watcher_loop` (`WorkflowSubscriptionWatcher` daemon thread polling every `WORKFLOW_WATCHER_INTERVAL`, default `60`s; disabled for tests via `WORKFLOW_DISABLE_WATCHER=1`).
  - [`run_download_job()`](workflow_engine/server.py#L458-L597) delegates batch downloads to `run_batch_download_items()`; [`WorkflowDownloadSeriesRequest`](workflow_engine/server.py#L321-L346) defaults `check_interval_minutes` to `DEFAULT_CHECK_INTERVAL_MINUTES` (`30`); [`workflow_download_series()`](workflow_engine/server.py#L1104-L1207) preserves `payload.subfolder` via `_resolve_target_directory(payload.output_dir, payload.subfolder)` for subscriptions; [`_resolve_and_analyze_target()`](workflow_engine/server.py#L1068-L1088) maps unexpected upstream failures to HTTP `502` (`400` on missing/unmatched target, `404` on `ValueError` or `None`); [`workflow_get_health()`](workflow_engine/server.py#L1276-L1304) resolves base URLs via `get_adapter_base_url()`.
  - Mounts Workflow Studio at `/` and `/workflow`, Classic Studio fallback at `/studio`, and serves shared CSS tokens via `/tokens.css` and `/base.css` from root `web/`.
- **[`workflow_engine/web/`](workflow_engine/web/index.html)**:
  - Hallmark Console dark-mode single-page dashboard (`index.html`, `workflow.css`, `workflow.js`) covering site selector, keyword search, URL/series analysis (`scope="none"` "Subscribe only (watch future episodes)" option, plus 250-row episode preview truncation notice), Completed vs. Ongoing auto-watch confirmation modal, batch & single-episode queueing, live task queue & console log stream, subscriptions management (Pause/Resume/Check-now/Remove), airing schedule, and site adapter health cards.
- **[`workflow_engine/cli.py`](workflow_engine/cli.py)**:
  - Invoked via `python -m workflow_engine.cli`. Delegates batch downloads to `run_batch_download_items()`, handles non-TTY/EOF input safely via `_safe_prompt()`, reports `adapter.search()` errors cleanly, defaults unspecified `--json` ongoing runs non-interactively to `auto_watch = False`, and supports interactive prompting (`Download new episodes automatically? [y/N]`) as well as scripted flags (`--site`, `--search`, `--analyze`, `--pick`, `--scope`, `--season`, `--range`, `--audio`, `--format`, `--resolution`, `--output`, `--workers`, `--browser-mode`, `--auto-watch`, `--no-auto-watch`, `--check-subscriptions`, `--watch`, `--interval`, `--json`).

#### Ongoing vs. Completed Series State Machine

```mermaid
stateDiagram-v2
    [*] --> AnalyzeTarget: "POST /api/workflow/analyze or CLI target"
    AnalyzeTarget --> CompletedFlow: "status == completed (or !is_ongoing)"
    AnalyzeTarget --> OngoingBranch: "is_ongoing == true"

    CompletedFlow --> EnqueueDownload: "Select all / season / range / single"
    EnqueueDownload --> [*]: "mode = completed_batch"

    OngoingBranch --> NeedsConfirmation: "auto_watch_new_episodes == None (API) or interactive prompt"
    NeedsConfirmation --> OngoingOnce: "User declines auto-watch (false / N)"
    NeedsConfirmation --> OngoingAutoWatch: "User confirms auto-watch (true / y)"
    OngoingBranch --> OngoingOnce: "auto_watch_new_episodes == false (--no-auto-watch)"
    OngoingBranch --> OngoingAutoWatch: "auto_watch_new_episodes == true (--auto-watch)"

    OngoingOnce --> EnqueueCurrentOnly: "Queue current episodes only"
    EnqueueCurrentOnly --> [*]: "mode = ongoing_once"

    OngoingAutoWatch --> QueueAndSubscribe: "Queue current episodes + add_subscription_record()"
    QueueAndSubscribe --> WatchingLoop: "mode = ongoing_auto_watch"

    state WatchingLoop {
        [*] --> IdleInterval
        IdleInterval --> CheckEpisodes: "Watcher timer / check-now / --watch"
        CheckEpisodes --> IdleInterval: "0 new episodes"
        CheckEpisodes --> QueueNewEpisodes: "new_episodes found (!= known_episodes)"
        QueueNewEpisodes --> PersistKnown: "Update SQLite known_episodes after queue"
        PersistKnown --> IdleInterval
    }
```

#### [`sites/cinejoy_pk/`](sites/cinejoy_pk/__init__.py)
Isolated adapter for `https://cinejoy.pk/` (SvelteKit + Vite SPA movie & TV portal backed by `api2.wing.st`, `subs2.wing.st`, and unencrypted fMP4 HLS streams; see [`cinejoy_research/CONSOLIDATED-RESEARCH.md`](cinejoy_research/CONSOLIDATED-RESEARCH.md)):
- **[`config.py`](sites/cinejoy_pk/config.py)**: `CinejoyConfig` with `CINEJOY_BASE_URL` / `CINEJOY_DOMAINS` env overrides, `DEFAULT_DOMAINS` (`cinejoy.pk`, `www.cinejoy.pk`, `cinejoy.to`, `www.cinejoy.to`), `SERVERS_API_URL`, `SUBS_API_BASE_URL`, `TMDB_API_HOST`, and `AD_BLOCKLIST`.
- **[`catalog.py`](sites/cinejoy_pk/catalog.py)**: `parse_cinejoy_url()` (`/watch/movie/<id>`, `/movie/<id>`, `/watch/tv/<id>/<season>/<episode>`, `/tv/<id>`, `/search/<query>`), `fetch_servers_list()`, `fetch_subtitles_payload()`, `derive_title_from_subtitles()`, and `extract_subtitles_from_payload()` (English-first, thumbnail filtering via `sites.base.is_non_subtitle`).
- **[`extractor.py`](sites/cinejoy_pk/extractor.py)**: Playwright stream extractor (`browser_mode != "http_only"`) with non-Brave channel selection, `accept_downloads=False`, `permissions=[]`, popup auto-close, ad-route aborting, DoH `--host-resolver-rules` for `api.themoviedb.org`, `page.wait_for_timeout()` event pumping, disguised `image/jpeg` `#EXTM3U` manifest detection, strict `Referer: https://cinejoy.pk/` + `Origin: https://cinejoy.pk` headers (CDN origin returns `404`), subtitle merging, and clean `cloudflare_challenge=True` reporting on anti-bot gates.
- **[`adapter.py`](sites/cinejoy_pk/adapter.py)**: `CinejoyPkAdapter(SiteAdapter)` auto-registered in [`sites/__init__.py`](sites/__init__.py) (`replace=False`).

---

## 4. Onboarding Any Future Researched Website (Zero Core Edits)

Because `workflow_engine/series_detector.py`, `workflow_engine/stream_sniffer.py`, `workflow_engine/workflows.py`, `workflow_engine/server.py`, and `workflow_engine/cli.py` dispatch purely through [`SiteRegistry`](sites/base.py#L821-L874), onboarding a new site `<site_id>` requires **zero modifications** to root files or `workflow_engine/` modules:

1. **Create Isolated Research Folder (`<site_id>_research/`)**:
   - Document edge/CDN/WAF posture, URL routing quirks, SSR identifier selectors, unauthenticated backend APIs/sitemaps, cross-origin embed `Referer`/`Origin` transport rules, ad/malvertising domains, and CAPTCHA/DRM boundaries (following [`aniwatchtv_research/`](aniwatchtv_research/CONSOLIDATED-RESEARCH.md)).
2. **Create Adapter Package (`sites/<site_id>/`)**:
   - `config.py`: Externalize `base_url` (supporting env override / TLD rotation), timeouts, non-Brave UA headers, and ad blocklist.
   - `catalog.py`: Implement search, SSR ID extraction, episode/season mapping, status classification (`completed` / `ongoing` / `upcoming`), soft-404 validation, and new-episode diffing using [`sites.base.http_get`](sites/base.py#L423-L529) / `http_get_json` and `make_soup`.
   - `extractor.py`: Implement Tier 1 HTTP extraction first, optional Tier 2 Playwright fallback (sharing `browser_launcher._BROWSER_SEMAPHORE` and reusing [`sites.base`](sites/base.py) helpers such as `detect_non_brave_channel`, `extract_subtitles_from_m3u8`, `normalize_subtitle_lang_label`, `merge_subtitle_entry`, and `get_token_ip_version`), and return [`ResolvedStream`](sites/base.py#L160-L203) with strict per-embed-origin `Referer` and `Origin` headers.
   - `adapter.py` & `__init__.py`: Subclass [`SiteAdapter`](sites/base.py#L732-L818) (`site_id`, `display_name`, `domains`, `base_url`, `ad_blocklist`, `search`, `analyze_series`, `get_episode_servers`, `resolve_stream`, `check_new_episodes`, `get_schedule`, `check_health`). Ongoing-series subscriptions work automatically via [`sites/watcher.py`](sites/watcher.py).
3. **Register in [`sites/__init__.py`](sites/__init__.py)**:
   - Import your `<SiteId>Adapter` and call `SiteRegistry.register(<SiteId>Adapter(), replace=False)`.
   - Both `workflow_engine.redirect.register_adapter_domains()` and all `/api/workflow/*` + CLI workflows automatically pick up the new site's domains, health checks, search, analysis, and downloads.
4. **Add Isolated Mocked Unit Tests**:
   - Mock HTTP/JSON/HTML fixtures via `unittest.mock.patch` (never hit live sites in `unittest` suites) and verify `SiteRegistry.get_adapter_for_url`, `SeriesAnalysis` output, `ResolvedStream.to_sniffer_dict()` header isolation, and `workflow_engine` redirection (modeled after `tests_workflow/`).

---

## 5. REST API Reference

### 5.1 Classic Endpoints (Available on Both `server.py` `:8000` and `workflow_engine/server.py` `:8001`)

| Method & Path | Query / JSON Body | Purpose & Key Response Fields |
|---|---|---|
| `GET /api/health` | — | Health snapshot: `{status, service, version, downloads_dir, timestamp}`. |
| `GET /api/browsers` | — | Installed browsers from `browser_launcher.detect_installed_browsers()`: `{browsers: [{id, name}]}`. |
| `GET /api/stats` | `?output_dir=` | Storage & queue telemetry: `{total_files, total_size_bytes, total_size_formatted, incomplete_files, active_tasks, disk}`. |
| `GET /api/downloads` | `?search=&filter_type=&output_dir=` | Lists completed media files (`all`/`video`/`audio`) with `stream_url` pointing to `/api/stream/...`. |
| `DELETE /api/downloads/{file_path:path}` | `?output_dir=` | Safely deletes a downloaded file inside active downloads root (`403` on traversal). |
| `GET /api/stream/{file_path:path}` | `?output_dir=` | Streams local `.mp4`/`.mp3`/`.webm`/`.mkv` media (`403` for non-media/intermediate files). |
| `POST /api/download` | JSON `DownloadRequest`: `urls`, `format` (`mp4`/`mp3`), `max_resolution`, `workers`, `output_dir`, `subfolder`, `embed_subtitles`, `cookies_browser`, `cookie_file`, `referer`, `browser_mode`, `series_scope` (`single`/`season`/`all_seasons`/`range`), `range_start`, `range_end` *(plus `audio_pref` in `workflow_engine/server.py`)* | Parses URLs or cURL command, optionally expands single/multilink series via `series_detector`, queues background download task: `{success, task_id, status, urls_count, target_dir, message}`. |
| `GET /api/tasks` | — | Returns up to 20 most recent tasks (`tasks`). |
| `GET /api/tasks/{task_id}` | Path `task_id` | Returns task state, progress, summary, and per-URL `results` (`404` if missing). |
| `POST /api/tasks/{task_id}/cancel` | Path `task_id` | Sets `cancel_event`, marks status `"cancelling"`, wakes `_STREAM_CACHE_COND`. |
| `POST /api/cleanup` | `?output_dir=` | Runs `cleanup_incomplete_downloads(..., min_age_seconds=120.0)` (`409` if tasks are active). |
| `POST /api/inspect-formats` | JSON `FormatCheckRequest`: `url`, `cookies_browser`, `cookie_file`, `referer` | Calls `get_available_formats()` and returns `{success, formats}`. |
| `POST /api/probe-series` | JSON `SeriesProbeRequest`: `url` | Probes series/seasons via `series_detector` (redirected to `SiteRegistry` on `:8001`): `{detected, series_title, season_num, current_episode, start_ep, end_ep, has_multi_seasons, seasons, total_detected}`. |
| `POST /api/metadata` | JSON `MetadataRequest`: `url`, `cookies_browser`, `cookie_file`, `referer` | Calls `identify_url_metadata()`: `{success, title, thumbnail, duration, uploader, content_type}`. |
| `POST /api/open-browser` | JSON `OpenBrowserRequest`: `browser`, `url` | Launches installed browser via `browser_launcher.launch_browser()`. |
| `POST /api/select-folder` | JSON `SelectFolderRequest`: `initial_dir` | Opens native OS Tkinter folder dialog in isolated subprocess. |
| `POST /api/select-file` | JSON `SelectFileRequest`: `initial_dir` | Opens native OS Tkinter file dialog for `cookies.txt`. |
| `POST /api/open-folder` | JSON `OpenFolderRequest`: `path` | Opens downloads or specified directory in host OS file manager. |
| `GET /api/logs` | `?limit=150` | Returns recent lines from in-memory `logs_store`. |

### 5.2 Automated Workflow Endpoints (`workflow_engine/server.py` `:8001` Only)

| Method & Path | Query / JSON Body | Purpose & Key Response Fields |
|---|---|---|
| `GET /api/workflow/sites` | — | Lists all registered `SiteRegistry` adapters: `{sites: [{site_id, display_name, domains, base_url}], count}`. |
| `POST /api/workflow/search` | JSON `WorkflowSearchRequest`: `query` / `keyword`, `site_id`, `limit` (`1..100`) | Searches adapter catalog: `{success, site_id, query, count, results}`. |
| `POST /api/workflow/analyze` | JSON `WorkflowAnalyzeRequest`: `target` / `url` / `query`, `site_id` | Resolves series, status (`completed`/`ongoing`/`upcoming`), episodes, sub/dub counts, related arcs, and `requires_auto_watch_prompt` + `prompt_message` when ongoing. |
| `POST /api/workflow/download-series` | JSON `WorkflowDownloadSeriesRequest`: `target` / `url` / `query`, `site_id`, `scope` (`all`/`season`/`range`/`single`/`none`), `season_number`, `range_start`, `range_end`, `episode_numbers`, `auto_watch_new_episodes` (`bool \| null`), `audio_pref`, `format`, `max_resolution`, `workers`, `output_dir`, `subfolder`, `embed_subtitles`, `cookies_browser`, `cookie_file`, `referer`, `browser_mode`, `check_interval_minutes` | Completed series queues immediately (`mode="completed_batch"`). Ongoing series with `auto_watch_new_episodes=null` returns `{needs_confirmation: true, prompt_message, task_id: null}`; `true` queues + registers SQLite subscription (`mode="ongoing_auto_watch"`); `false` queues current only (`mode="ongoing_once"`). |
| `GET /api/workflow/subscriptions` | — | Lists all SQLite subscriptions: `{subscriptions, count}`. |
| `POST /api/workflow/subscriptions/{sub_id}/toggle` | Path `sub_id`, optional JSON `{enabled}` | Pauses, resumes, or toggles `enabled` flag on a subscription. |
| `POST /api/workflow/subscriptions/check-now` | Optional JSON `{sub_id}` | Forces immediate `check_new_episodes()` poll and queues any newly found episodes (`{success, checked, new_episodes_found, queued_tasks, subscriptions}`). |
| `DELETE /api/workflow/subscriptions/{sub_id}` | Path `sub_id` | Deletes subscription row from SQLite store. |
| `GET /api/workflow/schedule` | `?site_id=&date=&tz_offset=-330` | Queries `adapter.get_schedule()`: `{success, site_id, date, tz_offset, count, items}`. |
| `GET /api/workflow/health` | `?site_id=` | Probes `adapter.check_health()` across adapters and reports `{status, redirection_active, watcher_running, sites, timestamp}`. |
| `GET /tokens.css`, `GET /base.css`, `/workflow`, `/studio`, `/` | — | Serves shared Hallmark design CSS from root `web/`, Workflow Studio at `/` and `/workflow`, and Classic Studio at `/studio`. |

---

## 6. Security, Transport & Compliance Boundaries

- **Per-Hop `Referer` & `Origin` Isolation**: Host-page referers (`https://aniwatchtv.ro/`) are sent *only* to the initial embed page (e.g., `megaplay.buzz`). Downstream HLS manifests, `.ts`/`.jpg`-masked segments, and `.vtt` subtitles strictly receive the **embed origin** (`https://zokoanime.video/` / `https://megaplay.buzz/`) via [`sanitize_headers`](sites/base.py#L251-L292) and [`_origin_referer_for_cross_origin`](stream_sniffer.py#L162-L179).
- **Non-Brave User-Agent Hygiene**: [`sanitize_user_agent`](sites/base.py#L238-L248) strips `HeadlessChrome/` and replaces Brave UAs with `DEFAULT_CHROME_USER_AGENT`, preventing `megaplay.buzz` player rejections; [`detect_non_brave_channel()`](sites/base.py#L718-L729) selects Chrome or Edge only.
- **Playwright Malvertising & Popup Isolation**: Tier 2 browser sniffing sets `accept_downloads=False`, `permissions=[]`, closes spawned `popup` tabs cleanly inside `_close_popup_safely()`, and aborts requests matching `AD_BLOCKLIST` (`ma.inputcarping.com`, `glasslynx.top`, `llvpn.com`, `butchestusker.com`, `statlytic.net`, `vinnyvower.cfd`, `erdpeo.com`, `flottenhagdenmaiming.cfd`, `whorishcropped.rest`, `excuditcycle.cfd`, etc.).
- **No CAPTCHA / Turnstile / DRM Bypass**: Neither `sites/` nor `workflow_engine/` solves or bypasses CAPTCHAs, Cloudflare Turnstile challenges, or DRM. When a challenge is detected, `SiteHealth.captcha_provider` / `ResolvedStream.cloudflare_challenge=True` surfaces the block cleanly so the user can handle it in their normal browser.
- **Input, Path & XML Safety**: File deletion and streaming endpoints enforce `_resolve_safe_download_path` ([`server.py#L658-L667`](server.py#L658-L667) and [`workflow_engine/server.py#L736-L745`](workflow_engine/server.py#L736-L745)) (`os.path.commonpath` check); SQLite queries use parameterized placeholders; RSS XML parsing strips `<!DOCTYPE ...>` declarations before `ElementTree.fromstring`.

---

## 7. Troubleshooting

| Symptom / Failure Mode | Root Cause | Resolution |
|---|---|---|
| `403 Forbidden` on `.m3u8` / `.vtt` CDN requests (`hls.dramahot.top`, etc.) | Missing or wrong `Referer`/`Origin` (e.g., `aniwatchtv.ro` leaked instead of `zokoanime.video`), or IPv6 token mismatch / non-Chrome TLS fingerprint. | Ensure Workflow Redirection is active (`workflow_engine.server` or `activate_workflow_redirection()`). `download.py` automatically falls back through origin-only `Referer`, IPv4 `0.0.0.0`, and `_CurlCffiHlsRelay`. |
| `Brave browser does not support our player` on `megaplay.buzz` | Brave browser binary or Brave `User-Agent` / `Sec-CH-UA` header sent to embed. | `sites.base.sanitize_user_agent()` and `sanitize_headers()` strip Brave tokens automatically; avoid passing raw Brave headers via custom cURL. |
| `-episode-1-2/` detected as Episode 2 in root scripts | WordPress duplicate-slug collision suffix `-2` confuses trailing-number regexes when running without `workflow_engine`. | Use `workflow_engine.server`, `workflow_engine.cli`, or `activate_workflow_redirection()` (`_EPISODE_KEYWORD_COLLISION_RE` + `episode/list/{anime_id}` canonical mapping). |
| `aniwatchtv.ro` domain changes / TLD mirror blocked by ISP | HiAnime/AniWatch domain churn or ISP DNS reset on `172.67.*` Cloudflare IPs. | Override domain without code changes via `ANIWATCHTV_BASE_URL=https://<new-domain>` and `ANIWATCHTV_DOMAINS=<comma-separated-hosts>`, or `set_base_url()`. Cloudflare DoH (`1.1.1.1`) handles DNS resolution automatically. |
| Legacy HiAnime URL (`/watch/...`, `/ajax/v2/...`) returns homepage HTML | `aniwatchtv.ro` soft-redirects unknown paths to `/` with HTTP `200`. | `catalog.is_soft_404_or_home()` rejects soft redirects; supply `/anime/<slug>/`, `/<slug>-episode-<n>/`, or search by keyword instead. |
| Windows `PermissionError` / DPAPI error extracting browser cookies | Browser SQLite cookie DB locked or App-Bound encrypted on Windows. | Leave cookies set to **None** for public/streaming anime portals, or supply an exported `cookies.txt` file. `download.py` safely falls back without cookies if DPAPI fails. |
| Background subscription watcher thread interferes with fast unit tests | `workflow_engine.server` `lifespan` starts `WorkflowSubscriptionWatcher` automatically. | Set `WORKFLOW_DISABLE_WATCHER=1` in the test environment before starting FastAPI `TestClient`, and set `UVD_WATCHER_DB` (or legacy `ANIWATCHTV_WATCHER_DB`) to a temp path. |
