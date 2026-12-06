# 06 — Existing Codebase Audit & Automation Workflow Blueprints

This document traces how **Universal Video Downloader** currently handles `aniwatchtv.ro` across its modules, catalogs the exact gaps and bugs exposed by this research, and defines 4 concrete automation workflow blueprints for implementation.

---

## 1. Current Codebase Pipeline Trace

When a user feeds an `aniwatchtv.ro` URL into Universal Video Downloader ([`server.py`](../server.py), [`gui.py`](../gui.py), [`web/app.js`](../web/app.js), or [`download.py`](../download.py)):

1. **URL Pattern Detection ([`series_detector.py`](../series_detector.py#L234-L384))**:
   - `detect_episode_pattern(url)` matches `.../<slug>-episode-<n>/` via `_EPISODE_KEYWORD_RE` (`has_opaque_episode_id = False`).
   - If the user passes an anime overview URL (`/anime/<slug>/`), `detect_episode_pattern` returns `None`, so [`detect_series_from_page`](../series_detector.py#L1809-L1887) fetches the HTML and picks the Watch Now link (`/<slug>-episode-1/`).
2. **Episode Range & Season Probing ([`series_detector.py`](../series_detector.py#L1380-L1807))**:
   - Because `has_opaque_episode_id` is `False`, `probe_series_range` skips `_fetch_hianime_episodes` and tries `extract_episodes_and_titles(html)` on SSR HTML.
   - Because `aniwatchtv.ro` loads `#episodes-content` asynchronously via REST JS, SSR HTML lacks `.ep-item` links — forcing `probe_series_range` into either **slow sequential HTTP probing** (`check_episode_exists` for ep 1, 2, 3...) or Playwright rendering!
   - `probe_all_seasons` then tries slug manipulation (`-season-2-` <-> `-season-1-` / no season slug) via HTTP probing.
3. **Stream Extraction ([`download.py`](../download.py#L3120-L3335) & [`stream_sniffer.py`](../stream_sniffer.py#L788-L1981))**:
   - `aniwatchtv.ro` is **not** in `_known_sniff_domains` ([`download.py`](../download.py#L657-L662)), so on the first episode `download_single_video` attempts `yt-dlp` `get_url_info` and `extract_info` first before catching `Unsupported URL` and entering `_execute_stream_sniff`.
   - Inside `sniff_stream` -> `_http_sniff_stream` ([`stream_sniffer.py`](../stream_sniffer.py#L851-L1142)):
     - `_resolve_otakuthemes_servers` ([`stream_sniffer.py`](../stream_sniffer.py#L788-L849)) regex-matches `"rest_url"` and `"post_id"` from `hianime_comments` inline JSON, fetches `/wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}`, decodes Base64 `data-hash`, ranks `sub`/`dub` and `zoko` (`+0`) ahead of `mega` (`+2`), and scans up to 4 embeds (`depth=1`).
     - If `zokoanime.video` is present, `_scan_html` decodes `window.__P` (Base64 + XOR `"otaku-embed-v1"`), verifies the `.m3u8` with `Referer: https://zokoanime.video/...`, extracts `.vtt` subtitles, and returns without launching Playwright!
     - If `zokoanime.video` is absent/broken (e.g., `megaplay.buzz`-only episodes like `popolocrois-episode-22`), `_http_sniff_stream` fails and escalates to Playwright headless Chromium (`sniff_stream` L1203+), which triggers LiteSpeed JS, handles `.server-item[data-type="dub"]`, closes popups, sweeps frames, and captures network `.m3u8`/`.vtt` responses.
4. **HLS Download & Subtitle Embedding ([`download.py`](../download.py#L731-L913))**:
   - Uses `yt-dlp` with `referer`/`headers` + optional `_CurlCffiHlsRelay` (Chrome TLS impersonation proxy on `127.0.0.1` for 403 recovery) and embeds soft subtitles (`embed_soft_subtitles`).
   - Multi-episode batches use [`StreamPrefetcher`](../download.py#L3009-L3118) with worker pacing (`effective_workers = 2` for >3 items) and [`_is_sniffed_entry_stale`](../download.py#L2961-L3006).

---

## 2. Bugs & Architectural Gaps Discovered

| # | Severity | Component | Concrete Issue Verified in Research |
|---:|---|---|---|
| **1** | **High** | [`series_detector.py`](../series_detector.py#L234-L384) | **Duplicate-slug `-2` collision (`-episode-1-2/`)**: Verified live on `https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/` and `witch-hat-atelier-episode-8-2/` (102/1000 posts in `post-sitemap.xml`). `detect_episode_pattern` misses `_EPISODE_KEYWORD_RE` and falls back to `_EPISODE_TRAILING_RE`, misidentifying the episode as **Episode 2** of `"Lets Go Kaikigumi Episode 1"` and generating broken probe URLs! |
| **2** | **High** | [`series_detector.py`](../series_detector.py#L1380-L1553) | **No OtakuThemes `episode/list/{anime_id}` resolver on watch or `/anime/` pages**: Because `aniwatchtv.ro` uses slug URLs (`has_opaque_episode_id=False`) and hydrates `#episodes-content` via JS, `probe_series_range` falls back to dozens/hundreds of HTTP probes (e.g., for 1,180-ep One Piece) instead of 1 cached GET to `/wp-json/v1/otakuthemes/episode/list/{anime_id}`. That endpoint also solves `-episode-1-2/` slugs immediately because it returns exact canonical `<a class="ep-item" data-number="..." data-id="..." href="...">` maps! |
| **3** | **High** | [`series_detector.py`](../series_detector.py#L1331-L1378), [`#L1584-L1807`](../series_detector.py#L1584-L1807) | **Multi-season discovery mismatch**: `aniwatchtv.ro` does **not** render `.os-item` (`More Seasons`). Sequels/arcs are independent `anime` CPT posts (e.g., `bleach-thousand-year-blood-war-arc` vs `bleach-thousand-year-blood-war-the-calamity`, `solo-leveling` vs `solo-leveling-season-2-arise-from-the-shadow`). Current slug-substitution only works when slugs happen to differ solely by `-season-N-`, missing subtitled arcs/cours completely. |
| **4** | **Medium** | [`stream_sniffer.py`](../stream_sniffer.py#L788-L849) | **Fragile `post_id` extraction & incomplete embed ranking**: `_resolve_otakuthemes_servers` depends on `"post_id"` inside `hianime_comments` inline JSON; if comments are disabled, `#ani_detail[data-id]` and `<link rel='shortlink' href='.../?p=...'>` are ignored. Also, `megaplay.su` (inline JWPlayer) and `vidmoly.org` should rank above JS-only `megaplay.buzz`, while known dead/wrapper hops (`vidtube.site` errors, `gogoanime.me.uk` 2-hop wrapper) need explicit handling. |
| **5** | **Medium** | [`stream_sniffer.py`](../stream_sniffer.py#L1002-L1057) | **`zokoanime.video` `edges` failover & `skip` metadata unused**: Decoded `window.__P` exposes `edges.hosts` (`hls1.drama1.cfd`, `hls.dramahot.top`) and `backup_src` — currently ignored if primary `src` edge returns 403/5xx. Intro/outro `skip` timestamps are also discarded. |
| **6** | **Medium** | [`download.py`](../download.py#L657-L662) | **`aniwatchtv.ro` missing from `_known_sniff_domains`**: Only `aniwatchtv.to` is pre-registered, causing unnecessary initial `yt-dlp` extraction attempts on `aniwatchtv.ro` before auto-sniffing kicks in. |
| **7** | **Low** | [`stream_sniffer.py`](../stream_sniffer.py#L102-L106) | **`_AD_BLOCKLIST` missing `aniwatchtv.ro` ad/tracker domains**: Current blocklist lacks `ma.inputcarping.com`, `glasslynx.top`, `llvpn.com`, `statlytic.net`, `butchestusker.com`, `vinnyvower.cfd`, `erdpeo.com`, etc., allowing ad requests during headless browser fallback. |

---

## 3. Automated Workflow Blueprints (For Next Phase)

### Blueprint A — Instant Series, Season & Episode Graph Builder
*Goal: Resolve ANY `aniwatchtv.ro` URL (`/anime/<slug>/`, `/<slug>-episode-<n>/`, `/<slug>-episode-<n>-2/`, or search keyword) to a complete structured manifest in 1–3 HTTP calls without headless browsers.*

```mermaid
flowchart LR
    Input["Input URL or Keyword"] --> Check{Input Type}
    Check -->|Keyword| Search["GET search/suggestions?keyword="]
    Check -->|/anime/slug/| DetailHTML["Fetch SSR HTML -> shortlink ?p= or .wl-item[data-animeid]"]
    Check -->|Episode URL| EpHTML["Fetch SSR HTML -> meta[name=hi-anime-id] or #ani_detail[data-anime-id]"]
    Search --> AnimeID["Resolved anime_id"]
    DetailHTML --> AnimeID
    EpHTML --> AnimeID
    AnimeID --> EpList["GET episode/list/{anime_id} -> exact episode map (num, post_id, href)"]
    AnimeID --> QTip["GET anime/qtip?animeId={anime_id} -> title, sub/dub counts, status, genres"]
```

- **Key Advantages**:
  - Eliminates sequential episode existence probing (1 request instead of up to 1,180+ probes on One Piece).
  - Immune to WordPress `-episode-1-2/` duplicate-slug numbering bugs because `data-number` and exact `href` come directly from the database-backed REST endpoint.
  - Naturally supports `/anime/<slug>/` overview URLs directly as first-class inputs.

### Blueprint B — Tiered Zero-Browser-First Stream & Subtitle Resolver
*Goal: Minimize Playwright launches by exploiting SSR embed paths first and isolating headers cleanly per embed origin.*

1. Extract `episodeId` (`post_id`) from `#ani_detail[data-id]`, `shortlink`, `wp/v2/posts/{id}` alternate link, or `episode/list/{anime_id}` `data-id` (zero extra page fetch during batch downloads!).
2. Fetch `GET /wp-json/v1/otakuthemes/episode/servers?episodeId={episodeId}`.
3. Decode all `.server-item[data-hash]` values via Base64; filter by `audio_pref` (`sub` vs `dub`).
4. **Tier 1 (HTTP-only via `curl_cffi` Chrome impersonation)**:
   - Rank `zokoanime.video` (`window.__P` XOR `otaku-embed-v1` + `edges` failover + `.vtt` subtitles + `skip` chapters) and `megaplay.su` (`jwplayer().setup({file: ...})`) first.
   - Normalize `Referer` and `Origin` strictly to the **embed host origin** (e.g., `https://zokoanime.video/`), never `aniwatchtv.ro`.
   - If primary `src` edge fails, automatically rewrite host using `edges.hosts` (`https://hls1.drama1.cfd`, etc.) or `backup_src`.
5. **Tier 2 (Playwright Headless Fallback)**:
   - Only invoked if all Tier 1 servers are absent or dead (e.g., `megaplay.buzz`-only episodes).
   - Navigate directly to the decoded `megaplay.buzz` embed URL (with `Referer: https://aniwatchtv.ro/`) rather than loading the full `aniwatchtv.ro` page + LiteSpeed delayed JS + popunders!
   - Block ad/popunder domains (`ma.inputcarping.com`, `llvpn.com`, `butchestusker.com`, `glasslynx.top`, `statlytic.net`) via `page.route` and capture `getSources` JSON / `.m3u8` / `.vtt` responses.

### Blueprint C — Catalog Discovery, Release Monitoring & Watch Automation
*Goal: Enable automated library discovery, airing schedule tracking, and incremental new-episode watchers.*

- **Incremental New-Episode Watcher**:
  - Poll `GET /feed/` (RSS) or `GET /wp-json/wp/v2/posts?per_page=20&orderby=date&order=desc` (JSON with `id`, `slug`, `link`, `date_gmt`) on a lightweight cron.
  - Because `wp/v2/posts` returns exact `id` (`post_id`), a watcher can go straight from the REST post feed -> `episode/servers?episodeId={id}` without fetching any HTML pages!
- **Full Catalog Sync**:
  - Fetch `/sitemap_index.xml` -> parse `anime-sitemap*.xml` (`2,066` series) and `post-sitemap*.xml` (`30,909` episodes) with `lastmod` diffing.
- **Schedule-Aware Airing Monitor**:
  - Poll `GET /wp-json/v1/otakuthemes/schedule/day?tzOffset=-330&date=YYYY-MM-DD` to know which currently airing anime drop today and at what time.
- **Interactive Search & Filter API Client**:
  - Use `GET /wp-json/v1/otakuthemes/search/suggestions?keyword={q}` for autocomplete/series lookup and `GET /wp-json/v1/otakuthemes/anime/qtip?animeId={id}` for rich metadata enrichment (synopsis, status, sub/dub episode counts, genres).

### Blueprint D — Resilient Batch & Multi-Audio Download Pipeline
*Goal: Handle long-running multi-episode/multi-season batches reliably without 403s, filename collisions, or rate-limit cascades.*

- **Batch `episodeId` Pre-Resolution**: When `episode/list/{anime_id}` runs once at batch start, cache `(ep_num -> {url, post_id, title})` in memory so individual episode workers skip loading the watch HTML completely.
- **Per-Embed Header Isolation**: Never leak `aniwatchtv.ro` headers to HLS CDNs (`dramahot.top`, etc.) or vice-versa; always bind `Referer`/`Origin` per-hop (`aniwatchtv.ro -> embed_host -> hls_cdn`).
- **SUB + DUB Dual-Track Support**: Because `episode/servers` returns both `.servers-sub` and `.servers-dub` for the same `episodeId` in a single JSON payload, an automated workflow can inspect availability of both audio tracks upfront and download either or both cleanly (naming files distinctly, e.g., `[SUB]` / `[DUB]`).
- **Pre-Download Archive Keying**: Use `post_id` (from `data-id`) + `audio_pref` as stable identity alongside `safe_title`, avoiding re-downloads even if a site slug carries `-2` or changes phrasing.
