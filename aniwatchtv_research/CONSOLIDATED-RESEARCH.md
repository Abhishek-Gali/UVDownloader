# Consolidated Technical Research Dossier — `https://aniwatchtv.ro/`

> **Purpose:** Single-source technical reference consolidating all live site verification (HTTP, REST API, JS bundle dissection, browser telemetry, embed probing), codebase integration auditing (`Universal Video Downloader`), and reconciled OSINT intelligence (`aniwatchtv-research.zip`).
> **Research Date:** December 6, 2026
> **Scope:** Research & workflow architecture specification only — zero project source code modified.
> **Detailed Sub-Docs:** [01 Infrastructure](01-infrastructure-and-tech-stack.md) · [02 Routing & Sitemaps](02-url-routing-and-sitemaps.md) · [03 Frontend & DOM](03-frontend-architecture-and-dom.md) · [04 REST API](04-backend-rest-api-reference.md) · [05 Embed Ecosystem](05-video-player-and-embed-ecosystem.md) · [06 Codebase Audit & Blueprints](06-codebase-analysis-and-workflow-blueprints.md) · [07 OSINT Reconciliation](07-osint-reconciliation-and-verification.md)

---

## 1. Executive Architecture & Key Takeaways

`https://aniwatchtv.ro/` is **not** a Node.js/Express/MongoDB HiAnime mirror (`hianime.to`, `aniwatchtv.to`) nor a Laravel clone (`aniwatchtv.ws`). Live verification confirms it is a **WordPress `7.1.5`** site running the **HiAnime `v2.0.0`** theme (by `aniwatch` / OtakuThemes, PHP `8.2+`) with **LiteSpeed Cache**, fronted by **Cloudflare** and **Jetpack Photon (`i0.wp.com`)**.

### Core Facts Every Automated Workflow Must Know
1. **Episodes & Series Are Separate Post Types**:
   - **Episodes** = standard WordPress `post` entries (`30,909` total) at `/<slug>-episode-<n>/`, exposed via `/wp-json/wp/v2/posts`.
   - **Series/Anime** = `anime` custom post type (`2,066` total) at `/anime/<slug>/`, **hidden** from `/wp-json/wp/v2/types`, discoverable via `anime-sitemap*.xml` and `/wp-json/v1/otakuthemes/search/suggestions`.
2. **Episode Lists & Servers Hydrate via Unauthenticated REST APIs**:
   - Watch pages render `#episodes-content` and `#servers-content` empty in initial HTML, then hydrate via `GET /wp-json/v1/otakuthemes/episode/list/{anime_id}` and `GET /wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}`.
   - `episode/list/{anime_id}` returns **all** episodes in a single LiteSpeed-cached JSON payload (verified up to `1,180` episodes / `1.29 MB` for One Piece).
3. **Server Switching Is Pure Client-Side Base64 (`atob`)**:
   - Clicking `.server-item` makes **zero** network requests to `aniwatchtv.ro`. Client JS Base64-decodes `data-hash` directly into `<iframe src="...">`.
4. **Media Playback Is Decoupled to Cross-Origin Embed Hosts**:
   - **`zokoanime.video` (`Fast Player`)**: SSR `window.__P` (Base64 + XOR key `otaku-embed-v1`) exposes the `.m3u8` URL, multi-CDN `edges` failover hosts, `.vtt` subtitles, and `skip` intro/outro timestamps — **no browser needed**.
   - **`megaplay.buzz` (`HD-1` / `HD-2` / `Vidstream-1/2`)**: JS-driven `e1-player` / JWPlayer / Vidstack player (`getSources` + `check_domain.json`).
   - **`gogoanime.me.uk` (`Vid Play`)**: Wrapper iframe loading `megaplay.buzz` + ad tag.
   - **`megaplay.su` & `vidmoly.org`** *(older posts)*: Inline JWPlayer `.m3u8` configs in HTML.
   - **`vidtube.site`**: Observed returning `Error - MegaPlay`.
5. **HLS CDNs Strictly Enforce Embed-Origin `Referer` Headers**:
   - Verified live on `hls.dramahot.top`: empty `Referer` or `Referer: https://aniwatchtv.ro/` returns **`403 Forbidden`**, while `Referer: https://zokoanime.video/` + `Origin: https://zokoanime.video` returns **`200 OK`**.

---

## 2. End-to-End Request & Playback Architecture

```mermaid
flowchart TD
    User["Client / Automation Workflow"] -->|"HTTPS (301 from HTTP)"| CF["Cloudflare Anycast Edge (DYNAMIC)"]
    CF --> WP["Origin: WordPress 7.1.5 + HiAnime v2.0.0 + LiteSpeed Cache"]
    WP -->|"SSR HTML"| Page["Watch Page: #ani_detail[data-anime-id][data-id] + empty player containers"]
    WP -->|"REST GET (No Auth)"| EpAPI["/wp-json/v1/otakuthemes/episode/list/{anime_id}"]
    WP -->|"REST GET (No Auth)"| SrvAPI["/wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}"]
    WP -->|"REST GET (No Auth)"| SearchAPI["/wp-json/v1/otakuthemes/search/suggestions?keyword=..."]
    SrvAPI -->|"atob(data-hash)"| Embeds{"External Embed Iframes"}

    Embeds -->|"Fast Player (Tier 1 HTTP)"| Zoko["zokoanime.video (window.__P XOR 'otaku-embed-v1')"]
    Embeds -->|"HD-1/2, Vidstream (Tier 2 JS)"| Mega["megaplay.buzz (e1-player / Vidstack + getSources)"]
    Embeds -->|"Vid Play (2-hop wrapper)"| Gogo["gogoanime.me.uk -> megaplay.buzz"]
    Embeds -->|"Legacy HD-1/2 (Tier 1)"| Leg["megaplay.su / vidmoly.org (Inline JWPlayer .m3u8)"]

    Zoko -->|"Referer: https://zokoanime.video/"| CDN1["HLS CDN (hls.dramahot.top / hls1.drama1.cfd)"]
    Mega -->|"Referer: https://megaplay.buzz/"| CDN2["MegaPlay Edge CDNs"]
```

---

## 3. Infrastructure, Edge, Caching & Ecosystem Context

| Layer | Verified Specification |
|---|---|
| **Edge Proxy & DNS** | Cloudflare (`Server: cloudflare`, `cf-cache-status: DYNAMIC`, HTTP/3 `alt-svc: h3=":443"`, `Server-Timing: cfEdge;dur=0`). Anycast IPs: `104.21.29.233`, `172.67.149.247` (`2606:4700:3030::6815:1de9`, `2606:4700:3032::ac43:95f7`). `http://` -> `https://` `301` at edge. |
| **TLS Certificate** | Let's Encrypt (`YE1`), CN `aniwatchtv.ro`, SANs `*.aniwatchtv.ro`, `aniwatchtv.ro` (`Nov 21, 2026` – `Feb 19, 2027`). |
| **Origin CMS & Theme** | WordPress `7.1.5`, PHP `8.2+`, theme `HiAnime` `v2.0.0` (`/wp-content/themes/hianime/`), Yoast SEO `v29.0`. |
| **Origin Cache & JS Delay** | LiteSpeed Cache (`x-litespeed-cache: hit/miss`), combined bundles `/wp-content/litespeed/{css,js}/<hash>?ver=21a02`, `guest.vary.php` (`_lscache_vary`), `type="litespeed/javascript"` waiting for `DOMContentLiteSpeedLoaded` / user interaction. |
| **Image & Library CDNs** | Jetpack Photon (`i0.wp.com/aniwatchtv.ro/wp-content/uploads/...`), jQuery `3.3.1` (`ajax.googleapis.com`), Bootstrap `4.4.1`, Popper `1.16.0`, Font Awesome `5.3.1`, Google Fonts (`Poppins`), `emoji-picker-element@^1/`, ShareThis. |
| **Anti-Bot & CAPTCHA** | No Cloudflare Turnstile / CAPTCHA gate observed on normal HTTP (`curl_cffi`/Chrome) or Playwright loads. Inline `hiCaptcha` currently `{"provider":"none","loginEnabled":false,"registerEnabled":false}` (configurable for reCAPTCHA or Turnstile). |
| **Ad & Telemetry Hazard** | Popunder script `//ma.inputcarping.com/rFn7BldsYhpQXx/140183` triggers popups (`glasslynx.top`, `google.com`) on clicks (`#mobile_menu`, `.server-item`). Embed hosts add `llvpn.com`, `butchestusker.com`, `statlytic.net`, `adblockDetector.js`. GA4 `G-EXJTWN3SKM` + Cloudflare Insights active. |
| **Macro Traffic & Churn Context** | Similarweb Oct 2026 telemetry shows `aniwatchtv.ro` surged `+808.2%` MoM (`#23,469` -> `#2,682` global, `#11,615` -> `#2,563` US) concurrently with `aniwatchtv.com.ro` / `aniwatchtv.to` rank drops after 2026 HiAnime enforcement actions. **Keep `BASE_URL` configurable**. |

---

## 4. Catalog Scale, URL Taxonomy & Routing Quirks

### Catalog Scale (`sitemap_index.xml` & `X-WP-Total`)
- **`30,909`** Episodes (`post`, across `31` `post-sitemap*.xml` files)
- **`2,066`** Anime series (`anime` CPT, across `3` `anime-sitemap*.xml` files; `207` pages on `/anime/page/<n>/`)
- **`20`** Pages (`page-sitemap.xml`) · **`62`** Genres · **`9`** Types · **`415`** Studios · **`188`** Seasons · **`1`** News post

### Route Map
| Type | Live Route Pattern | Notes |
|---|---|---|
| **Home / Feed** | `/`, `/page/<n>/`, `/home/`, `/feed/`, `/anime/feed/` | Note: `/wp-sitemap.xml` and `/sitemap.xml` serve homepage HTML; Yoast index is `/sitemap_index.xml`. |
| **Anime Detail** | `/anime/<slug>/` | Metadata + `Watch now` CTA (`/…-episode-1/`). **No** episode grid or `.os-list` in SSR HTML. |
| **Episode Watch** | `/<slug>-episode-<n>/` | Root-level permalink; empty `#episodes-content` & `#servers-content` hydrated via REST. |
| **Search & Filter** | `/?s=<query>`, `/filter/?<params>` | `/?s=` links to episode pages; `/filter/` accepts `type`, `status`, `rated`, `score`, `season`, `language`, `sy/sm/sd`, `ey/em/ed`, `sort`, `genres` (no `keyword` support). |
| **Listings & Index** | `/top-airing/`, `/most-popular/`, `/most-favorite/`, `/latest-completed/`, `/recently-updated/`, `/new-on-site/`, `/top-upcoming/`, `/subbed-anime/`, `/dubbed-anime/`, `/az-list/<char>`, `/random` | Footer A–Z links contain a double-slash typo (`/az-list//A`), though both `/az-list/A` and `/az-list//A` return `200`. |
| **Taxonomies** | `/genre/<slug>/`, `/type/<slug>/`, `/studio/<slug>/`, `/season/<slug>/`, `/producer/<slug>/`, `/category/<slug>/` | Valid `type` slugs: `movie`, `music`, `ona`, `ova`, `scripted-anime-inspired`, `special`, `tv`, `tv-special`, `tv_short`. |

### Five Critical Routing Quirks for Automation
1. **Duplicate-Slug `-2` Suffix (`-episode-1-2/`)**: `102` of `1,000` posts in `post-sitemap.xml` have WordPress collision suffixes like `/lets-go-kaikigumi-episode-1-2/` or `/witch-hat-atelier-episode-8-2/`. String-based trailing-number regexes misidentify `-2` as Episode 2.
2. **Independent Season/Arc Posts (No `.os-list`)**: Each season/arc is a separate `anime` post with its own `anime_id` (e.g., Bleach TYBW Arc `15401` vs The Calamity `9873`). Multi-season discovery requires `/wp-json/v1/otakuthemes/search/suggestions?keyword=...` or sitemap matching, not `.os-item` scraping.
3. **Unknown/Legacy Routes Soft-Redirect to Homepage**: Legacy HiAnime/Laravel routes (`/ajax/v2/...`, `/api/theme/...`, `/search?keyword=`, `/watch/...`, `/movie`, `/tv`, `/user/mal?tab=export`) redirect to `/` (`200 OK` homepage HTML). Always validate canonical/title (`is_soft_404_or_home`).
4. **Filter Quirks**: `/filter/?keyword=...` ignores `keyword`; `/filter/?sort=most_watched` alone or combined with `language=3` returns `"No results found for your search."`.
5. **Mixed Card Link Targets**: Homepage `Latest Episodes` and `/?s=` link to episode pages, while `Spotlight`, `Most Popular`, and `search/suggestions` link to `/anime/<slug>/`.

---

## 5. SSR Identifiers, DOM Selectors & Client JS Hooks

### Where to Extract `anime_id` & `post_id` Without Launching a Browser
| Page Type | `anime_id` Extraction Priority | `post_id` (`episodeId`) Extraction Priority |
|---|---|---|
| **Episode Watch** | 1. `<meta name="hi-anime-id" content="15401">`<br>2. `#ani_detail[data-anime-id="15401"]`<br>3. `.anis-content[data-anime-id="15401"]`<br>4. `hianime_comments.anime_id` | 1. `#ani_detail[data-id="15415"]`<br>2. `<link rel='shortlink' href='.../?p=15415'>`<br>3. `<link rel="alternate" type="application/json" href=".../wp-json/wp/v2/posts/15415">`<br>4. `hianime_comments.post_id` |
| **Anime Detail** | 1. `<link rel='shortlink' href='.../?p=15401'>`<br>2. `.wl-item[data-animeid="15401"]`<br>3. `views/track` payload `{"post_id":15401,"anime_id":15401}` | *(Resolved via `GET /episode/list/{anime_id}` -> `<a class="ep-item" data-id="...">`)* |

### Core DOM & JS Mechanics
- **Episode Drawer (`#episodes-content`)**: `.seasons-block` (`.seasons-block-max` for >100 eps), `.ep-page-item[data-page]`, `#search-ep`, and `a.ssl-item.ep-item[data-number][data-id][href]`.
- **Server Bar (`#servers-content`)**: `.servers-sub` / `.servers-dub` containing `.server-item[data-type][data-server-name][data-hash]`.
- **Player Container**: `.player-frame iframe[src]` + `.player-controls` (`auto_play`, `auto_next`, `auto_skip_intro`, `prevEpisode()`, `nextEpisode()`).
- **Cross-Frame Sync**: Parent window listens for `message` events `{type: 'watching-log', currentTime, duration}` to update `continue-watching` (every 60s when logged in) and trigger `nextEpisode()` when `auto_next=1`.
- **Search Autocomplete**: `.search-input` `keyup` debounced `500ms` (ignoring Enter `13` / Space `32`, length `> 1`) calls `search/suggestions?keyword=` into `#search-suggest .result`.

---

## 6. Authoritative REST API Cheat Sheet (`285` Routes Across `11` Namespaces)

Custom namespace `/wp-json/v1/otakuthemes/` (also aliased at `/wp-json/hianime/v1/` and `/wp-json/v1/`):

| Endpoint | Method | Key Params | Response / Automation Use |
|---|---|---|---|
| `/wp-json/v1/otakuthemes/episode/list/{anime_id}` | `GET` | Path `anime_id` | `{status, html, totalItems, continueWatch}` — complete episode URL/ID/title map in 1 request. |
| `/wp-json/v1/otakuthemes/episode/servers` | `GET` | `?episodeId={post_id}` | `{status, html}` — `.server-item` list with `data-type`, `data-server-name`, Base64 `data-hash`. |
| `/wp-json/v1/otakuthemes/search/suggestions` | `GET` | `?keyword={q}` | `{success, html}` — matching `/anime/<slug>/` series links, posters, EN & `data-jname` titles (`400` if `?q=`). |
| `/wp-json/v1/otakuthemes/anime/qtip` | `GET` | `?animeId={anime_id}` | `{html}` — synopsis, Japanese title, synonyms, status, sub/dub/ep badges, genres. |
| `/wp-json/v1/otakuthemes/schedule/widget` & `/day` | `GET` | `?tzOffset=-330` (& `&date=YYYY-MM-DD`) | `{success, html}` — estimated airing schedule HTML. |
| `/wp-json/v1/otakuthemes/views/track` | `POST` | JSON `{post_id, anime_id}` | `{success, total_views}` (3s delayed view counter). |
| `/wp-json/v1/otakuthemes/auth/state` | `GET/POST` | Optional `?anime_id=` | `{logged_in, settings, user_id, v}` (plus user menu/watchlist status when authed). |
| `/wp-json/v1/otakuthemes/{watchlist,continue-watching,user/settings,comments,notifications,listport}` | `GET/POST/PATCH/DELETE` | Session cookies + JSON | Authenticated user library, progress tracking, comments, MAL/AniList ListPort. |
| `/wp-json/wp/v2/posts` & `/wp/v2/search` | `GET` | `per_page`, `page`, `search`, `orderby` | Paginated JSON feed of all `30,909` episode posts (`id`, `slug`, `link`, `date`, `title`, `yoast_head_json`). |

---

## 7. Embed Server Matrix & CDN Transport Rules

| Server Name(s) | Embed Origin | Protocol & Extraction Path | Referer / Transport Notes |
|---|---|---|---|
| **Fast Player** | `zokoanime.video` | **Tier 1 (SSR)**: `window.__P` Base64 + XOR `"otaku-embed-v1"` -> `src` (`.m3u8`), `edges.hosts` (`hls1.drama1.cfd`, `hls.dramahot.top`), `subtitles` (`.vtt`), `skip.intro/outro`, `download_url`. | Requires `Referer: https://zokoanime.video/` + `Origin: https://zokoanime.video` (`403` otherwise). Note `edges.ext: "jpg"` segment masking. |
| **HD-1 / HD-2 / Vidstream-1/2** | `megaplay.buzz` | **Tier 2 (JS)**: `#megaplay-player[data-id][data-realid]`, `check_domain.json`, `GetSourcesRewrite` (`?s=tcdn\|bcdn` or `bypass=yes`), `e1-player.min.js` + JWPlayer (`hls.js`) or Vidstack (`/videojs/stream/...`). | Must NOT leak Brave UA (`Brave browser does not support our player`); CDN requires `Referer: https://megaplay.buzz/`. |
| **Vid Play** | `gogoanime.me.uk` | **Tier 2 (Wrapper)**: `newplayer.php?mal_id=...&ep=...&category=...` wraps `<iframe src="https://megaplay.buzz/stream/mal/...">` + `llvpn.com` ad tag. | Redundant 2-hop wrapper when `megaplay.buzz` is already listed. |
| **HD-1** *(legacy)* | `megaplay.su` | **Tier 1 (SSR)**: Inline `jwplayer("player-container").setup({ file: "https://megaplay.su/uploads/hls/.../index.m3u8?v=..." })`. | Direct `.m3u8` regex match in HTML. |
| **HD-2** *(legacy)* | `vidmoly.org` | **Tier 1/2**: JWPlayer `8.36.4` + inline `sources`/`file:` + `adblockDetector.js`. | Inline `file:`/`.m3u8` regex hints in 71 KB HTML. |
| **VidPlay-1** | `vidtube.site` | Base64 token path; observed returning `Error - MegaPlay`. | Low reliability / dead mirror candidate. |

---

## 8. Universal Video Downloader Codebase Audit & Workflow Blueprints

### Identified Bugs & Gaps in Current Codebase
1. **`-episode-1-2/` Duplicate-Slug Bug** ([`series_detector.py`](../series_detector.py#L234-L384)): `detect_episode_pattern` falls back to `_EPISODE_TRAILING_RE` on `-episode-1-2/` URLs and treats `-2` as Episode 2.
2. **Missing `episode/list/{anime_id}` Fast Path** ([`series_detector.py`](../series_detector.py#L1380-L1553)): Watch and `/anime/<slug>/` pages fall back to sequential episode HTTP probing instead of 1 `GET /episode/list/{anime_id}` call.
3. **Multi-Season Gap** ([`series_detector.py`](../series_detector.py#L1331-L1378), [`#L1584-L1807`](../series_detector.py#L1584-L1807)): Looks for `.os-item` (`More Seasons`) or uniform `-season-N-` slugs, missing `aniwatchtv.ro`'s separate subtitled `anime` posts.
4. **Fragile `post_id` & Incomplete Embed Ranking** ([`stream_sniffer.py`](../stream_sniffer.py#L788-L849)): `_resolve_otakuthemes_servers` only checks `hianime_comments` `"post_id"` (ignoring `#ani_detail[data-id]` / `shortlink`), doesn't prioritize `megaplay.su`/`vidmoly.org` over JS-only `megaplay.buzz`, and lacks `zokoanime.video` `edges` CDN failover ([`stream_sniffer.py`](../stream_sniffer.py#L1002-L1057)).
5. **`aniwatchtv.ro` Missing from `_known_sniff_domains`** ([`download.py`](../download.py#L657-L662)): Wastes initial `yt-dlp` probe before auto-sniffing starts.
6. **Outdated Ad Blocklist** ([`stream_sniffer.py`](../stream_sniffer.py#L102-L106)): Lacks `ma.inputcarping.com`, `glasslynx.top`, `llvpn.com`, `butchestusker.com`, `statlytic.net`, `vinnyvower.cfd`, `erdpeo.com`.

### Four Consolidated Automation Workflow Blueprints
1. **Workflow A — Instant Series, Season & Episode Graph Builder**:
   - Accept `/anime/<slug>/`, `/<slug>-episode-<n>/`, `/<slug>-episode-<n>-2/`, or keyword -> resolve `anime_id` (`meta[name="hi-anime-id"]`, `#ani_detail`, `shortlink`, or `search/suggestions`) -> single `GET /episode/list/{anime_id}` + `anime/qtip?animeId=` + optional `search/suggestions` sibling arc discovery.
2. **Workflow B — Tiered Zero-Browser-First Stream & Subtitle Extractor**:
   - Use pre-resolved `episodeId` (`data-id`) -> `GET /episode/servers?episodeId=` -> Base64 decode -> **Tier 1 HTTP** (`zokoanime.video` `window.__P` + `edges` failover + `.vtt` + `skip`, then `megaplay.su` / `vidmoly.org`) -> **Tier 2 Playwright** (navigate directly to `megaplay.buzz` embed URL with `Referer: https://aniwatchtv.ro/`, blocking ad origins and disabling downloads/notifications, rather than loading full host page + LiteSpeed delayed JS).
3. **Workflow C — Catalog, Schedule & New-Episode Monitor**:
   - Incremental updates via `/feed/` RSS or `GET /wp-json/wp/v2/posts?per_page=20` (returns `id` directly for server queries); airing alerts via `schedule/day?tzOffset=-330&date=...`; full inventory diffing via `/sitemap_index.xml`.
4. **Workflow D — Resilient Batch & Dual-Audio Runner**:
   - Batch-cache `(ep_num -> {url, post_id, title})` from `episode/list/{anime_id}`, enforce strict per-hop `Referer`/`Origin` isolation, support dual SUB/DUB discovery from `.servers-sub` / `.servers-dub`, and key local download archives by `(post_id, audio_pref)` with `BASE_URL` stored in config for TLD resilience.

---

## 9. OSINT Reconciliation Summary (`aniwatchtv-research.zip` vs. Live)

- **Corrected OSINT Hypotheses**: Replaced inferred Node/Express (`/ajax/v2/...`, `connect.sid`, `<script id="syncData">`, `img.flawlessfiles.com`, `/watch/<slug>-<id>`) and Laravel (`/api/theme/...`, `/storage/media/`) models with live-verified **WordPress + HiAnime v2.0.0 (`v1/otakuthemes`) + LiteSpeed + Jetpack Photon**.
- **Retained Validated OSINT Intelligence**: Similarweb Oct 2026 traffic surge & domain rollover timeline (`.com.ro` / `.to` -> `.ro`), ad-ops/malvertising threat posture driving strict isolated browser hygiene (`accept_downloads=False`, popup closing, ad-domain blocking), polite request pacing, and domain-agnostic configuration.
