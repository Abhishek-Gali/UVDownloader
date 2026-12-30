# Cinejoy (`cinejoy.pk`) — Consolidated Research Dossier

> **Research date:** 2026-12-30  
> **Target sample:** `https://cinejoy.pk/watch/movie/1260649`  
> **Scope:** Read-only live verification of edge posture, routing, metadata/subtitle APIs, stream extraction path, and required headers for implementing the isolated `sites/cinejoy_pk/` adapter.

---

## 1. Edge Proxy, Rendering & Anti-Bot Posture

| Property | Observed Value |
|---|---|
| Edge server | `ddos-guard` |
| Initial HTTP status | `200 OK` (no CAPTCHA, no Turnstile, no PoW gate, `robots: index, follow`) |
| App framework | SvelteKit + Vite SPA (`/_app/immutable/entry/app.*.js`) |
| Route manifest | `/watch/movie/[id]`, `/watch/tv/[id]/[season]/[episode]`, `/series/[slug]`, `/search/[query]` |
| DRM posture | **Unencrypted fMP4 HLS** (`#EXT-X-VERSION:7`, `#EXT-X-MAP:URI="init.mp4"`, no `#EXT-X-KEY`) |
| Local ISP DNS note | `api.themoviedb.org` failed local DNS resolution (`net::ERR_NAME_NOT_RESOLVED`). Resolving it via DoH (`sites.base.resolve_doh_ip("api.themoviedb.org")`) and passing `--host-resolver-rules=MAP api.themoviedb.org <ip>` to Chromium restored normal page rendering immediately. |

---

## 2. Unauthenticated Supporting Endpoints

| Purpose | Endpoint | Live Status & Schema |
|---|---|---|
| Server status list | `GET https://api2.wing.st/servers` | `200 OK` — `{"servers": [{"name": "Light", "status": "ok", "4k": true}, {"name": "Nebula", ...}, {"name": "Solara", ...}, {"name": "Polaris", ...}]}` |
| Subtitles API | `GET https://subs2.wing.st/subtitles?type=movie&tmdb=<id>` | `200 OK` — `{"total": 92, "subtitles": [{"language": "en", "url": "https://subs2.wing.st/sub/...", "type": "srt", "display": "Jumanji.Open.World.2026-en-...srt", "source": "shegu", ...}]}` (30 languages observed). |
| Stream resolver | `POST https://api2.wing.st/g` (driven by client `crush.wasm`) | `200 OK` (`application/octet-stream`) — invoked automatically by the SvelteKit player. |
| Metadata API | `GET https://api.themoviedb.org/3/movie/<tmdb_id>?...` | `200 OK` once `api.themoviedb.org` resolves over DoH. |

---

## 3. Stream Manifest Quirks & Strict Header Behavior

1. **Disguised HLS Content-Type & Extensions:**
   - Master manifest URL example: `https://nebula.bright67.online/hls/<uuid>/master.m3u8`
   - Returns `Content-Type: image/jpeg` even though the body is standard `#EXTM3U` text (`720p` and `1080p` variants).
   - Media playlists (`1080p/playlist.jpg`) also return `Content-Type: image/jpeg` containing `#EXTM3U` with `#EXT-X-MAP:URI="init.mp4"` and segments ending in `.jpg`, `.png`, `.jpeg`.
   - Verified directly:
     - `yt-dlp` parses the master manifest natively (`[('720p', 720, 'mp4', 'm3u8_native'), ('1080p', 1080, 'mp4', 'm3u8_native')]`).
     - `download.py._CurlCffiHlsRelay` already detects `body.lstrip().startswith(b'#EXTM3U')` and rewrites `Content-Type` to `application/vnd.apple.mpegurl`.
2. **Required `Referer` / `Origin` (Verified Live):**
   - `Referer: https://cinejoy.pk/` + `Origin: https://cinejoy.pk` → **`200 OK`**
   - No `Referer` → **`200 OK`**
   - `Referer: https://nebula.bright67.online/` (CDN origin) → **`404`**
   - Therefore, the adapter **must** preserve `Referer: https://cinejoy.pk/` and `Origin: https://cinejoy.pk` rather than rewriting them to the CDN host.
3. **Subtitles & Storyboard Filtering:**
   - Filter out `thumbnails.vtt` / storyboard tracks via `sites.base.is_non_subtitle`.
   - Embedded HLS WebVTT tracks (e.g., `sub_eng_2.vtt`, `sub_por_3.vtt`, `sub_spa_4.vtt`) return `200 OK` (`text/vtt; charset=utf-8`).
   - External tracks from `subs2.wing.st/sub/...` provide 30+ languages and `.srt` fallback.

---

## 4. Adapter Design Summary (`sites/cinejoy_pk/`)

- **Catalog (`catalog.py`)**: Parses `/watch/movie/<id>`, `/movie/<id>`, `/watch/tv/<id>/<season>/<episode>`, `/tv/<id>`, and `/search/<query>`. Derives clean title & external subtitle list from `subs2.wing.st` with zero browser launches.
- **Extractor (`extractor.py`)**: Uses Playwright (`browser_mode != "http_only"`) with non-Brave channel selection, `accept_downloads=False`, `permissions=[]`, popup auto-closing, ad-route filtering, DoH host-resolver rule for `api.themoviedb.org`, disguised `#EXTM3U` response interception, thumbnail VTT filtering, and `subs2.wing.st` subtitle merging. Surfaces challenge/CAPTCHA pages cleanly via `cloudflare_challenge=True` with zero bypass attempts.
- **No root core edits required**: Auto-registers in `sites/__init__.py` so `download.py` (via `workflow_engine`), Workflow Studio (`:8001`), Workflow CLI, and Native Studio (Rust + C# WPF) all support `cinejoy.pk` automatically.
