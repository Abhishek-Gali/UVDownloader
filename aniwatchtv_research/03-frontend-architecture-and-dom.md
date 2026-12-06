# 03 — Frontend Architecture, DOM Selectors & Client JS Engine

This document maps the HTML DOM structure across all key page types and dissects the client-side JavaScript engine extracted from `https://aniwatchtv.ro/wp-content/litespeed/js/da4bfd8ea2af3f49728077b93b45aa4d.js`.

---

## 1. Inline Global JS Configuration Objects

Every HTML page injects configuration globals (wrapped in `type="litespeed/javascript"`):

| Global Variable | Present On | Sample Structure |
|---|---|---|
| `window.user` | All pages | `{"is_logged_in":false,"id":0,"user_id":0,"nonce":"","ajax_url":"https://aniwatchtv.ro/wp-admin/admin-ajax.php","rest_url":"https://aniwatchtv.ro/wp-json/v1/otakuthemes/","settings":{}}` |
| `window.hiAnimeNameDefault` | Home / Listings | `'en'` (controls default `settings.anime_name` in `localStorage`) |
| `var hianime_ajax` | All pages | `{"ajax_url":".../admin-ajax.php","rest_url":"https://aniwatchtv.ro/wp-json/v1/otakuthemes/","nonce":""}` |
| `var hianime_ep_ajax` | Anime Detail & Watch | `{"rest_url":"https://aniwatchtv.ro/wp-json/v1/otakuthemes/"}` |
| `var hianime_comments` | Episode Watch | `{"ajax_url":"...","rest_url":"...","nonce":"","post_id":"15415","anime_id":"15401","episode_number":"13","is_logged_in":"","user_avatar":"...","comments_disabled":""}` |
| `var hianime_notif` | All pages | `{"rest_url":"...","enabled":"1","polling":"1","poll_min":"180000","poll_max":"240000"}` |
| `var hiCaptcha` | All pages | `{"provider":"none","siteKey":"","loginEnabled":false,"registerEnabled":false}` |

> **Note:** Although `ajax_url` (`wp-admin/admin-ajax.php`) is exposed in `window.user` and `hianime_ajax`, **no active theme flows call `admin-ajax.php`** — all theme operations call the WordPress REST API under `rest_url` (`/wp-json/v1/otakuthemes/`).

---

## 2. SSR Identifier Extraction Matrix

To call backend REST endpoints without a browser, an automation script needs `anime_id` and (on episode pages) `post_id` (`episodeId`). Here is where they appear in raw SSR HTML:

| Page Type | `anime_id` Locations in SSR HTML | `post_id` / `episodeId` Locations in SSR HTML |
|---|---|---|
| **Episode Watch** (`/<slug>-episode-<n>/`) | 1. `<meta name="hi-anime-id" content="15401">`<br>2. `<div id="ani_detail" data-anime-id="15401" data-id="15415">`<br>3. `<div class="anis-content" data-anime-id="15401">`<br>4. `<a class="wl-item" data-animeid="15401">`<br>5. `hianime_comments.anime_id` (`"15401"`)<br>6. `views/track` inline script (`{"post_id":15415,"anime_id":15401}`) | 1. `<div id="ani_detail" ... data-id="15415">`<br>2. `<link rel='shortlink' href='https://aniwatchtv.ro/?p=15415' />`<br>3. `<link rel="alternate" type="application/json" href=".../wp-json/wp/v2/posts/15415" />`<br>4. `hianime_comments.post_id` (`"15415"`) |
| **Anime Overview** (`/anime/<slug>/`) | 1. `<link rel='shortlink' href='https://aniwatchtv.ro/?p=15401' />`<br>2. `<a class="wl-item" data-animeid="15401">`<br>3. `<button class="btn-vote" data-id="15401">` (watch page)<br>4. `views/track` inline script (`{"post_id":15401,"anime_id":15401}`) | *N/A* — `/anime/<slug>/` renders `<a class="btn-play" href=".../<slug>-episode-1/">Watch now</a>`; episode `post_id`s are returned by `GET /episode/list/{anime_id}`. |

> **Pitfall:** On `/anime/<slug>/`, `<div id="ani_detail">` has **no** `data-anime-id` attribute and `meta[name="hi-anime-id"]` is **not** emitted! Always extract `anime_id` from `shortlink` (`?p=<id>`), `.wl-item[data-animeid]`, or the `views/track` payload on overview pages.

---

## 3. Page DOM Anatomy & Reliable CSS Selectors

### A. Anime Overview Page (`/anime/<slug>/`)
- Root stage: `#ani_detail` -> `.ani_detail-stage` -> `.anis-content`
- Poster image: `.anisc-poster .film-poster img.film-poster-img` (`data-src` for lazy-loaded `i0.wp.com` URL; `src` starts as base64 GIF placeholder until LazyLoad runs)
- Title (EN & Romaji/JP): `.anisc-detail h2.film-name.dynamic-name[data-jname]`
- Badges (`.film-stats .tick`):
  - `.tick-pg` (rating, e.g., `PG-13`)
  - `.tick-quality` (`HD`)
  - `.tick-sub` (subbed episode count)
  - `.tick-dub` (dubbed episode count)
  - `.tick-eps` (total episode count)
- Primary CTA: `.film-buttons a.btn.btn-primary.btn-play` -> links to Episode 1 (`/<slug>-episode-1/`)
- Synopsis: `.film-description .text`
- Metadata sidebar (`.anisc-info-wrap .anisc-info .item`): Japanese title, Synonyms, Aired dates, Duration, Status, MAL Score, Genres (`a[href*="/genre/"]`), Studios (`a[href*="/studio/"]`), Producers (`a[href*="/producer/"]`)
- **Missing by design**: No episode grid and no `.os-list` / `.os-item` seasons widget.

### B. Episode Watch Page (`/<slug>-episode-<n>/`)
- Root wrapper: `#ani_detail[data-anime-id][data-id]` -> `.anis-watch-wrap` -> `.anis-watch.anis-watch-tv`
- **Player Stage (`.watch-player`)**:
  - `.player-frame` -> contains `#embed-loading` initially, replaced client-side with `<iframe src="..." title="..." frameborder="0" allowfullscreen></iframe>`.
  - `.player-controls` -> `#media-resize`, `#turn-off-light`, `.quick-settings[data-option="auto_play|auto_next|auto_skip_intro"]`, `.btn-prev[onclick="prevEpisode()"]`, `.btn-next[onclick="nextEpisode()"]`, `#watch-list-content`, `.btn-watch2gether`
- **Server Selector (`.player-servers`)**:
  - `#servers-content` (hydrated asynchronously via `GET /episode/servers?episodeId=<epId>`)
  - Audio groups: `.ps_-block-sub.servers-sub` (`SUB:`) and `.ps_-block-dub.servers-dub` (`DUB:`)
  - Server buttons: `.server-item[data-type="sub|dub"][data-server-name="<name>"][data-hash="<base64>"]`
- **Episode List Drawer (`#episodes-content`)**:
  - Hydrated asynchronously via `GET /episode/list/<animeId>`
  - Outer container: `.seasons-block` (adds `.seasons-block-max` grid mode for large series such as One Piece with `1,180` episodes) -> `#detail-ss-list.detail-seasons`
  - Range dropdown (for >100 eps): `#ssc-list.ssc-button` -> `.ep-page-item[data-page="1"]` (`EPS: 001-100`, `101-200`, etc.) and `#episodes-page-<n>.ss-list-min`
  - Quick episode jump input: `input#search-ep[placeholder="Number of Ep"]`
  - Episode items: `a.ssl-item.ep-item[data-number="<n>"][data-id="<wp_post_id>"][href="..."]` containing `.ssli-order` and `.ep-name.dynamic-name[data-jname]`
- **MAL-Sync Hook**: Empty `<div id="mal-sync"></div>` present for browser extension integration.

### C. Listing, Search (`/?s=`) & Filter (`/filter/`) Cards
- Grid wrapper: `.film_list-wrap` -> `.flw-item`
- Poster link: `.film-poster a.film-poster-ahref[href]` (often links to episode URLs on `/` and `/?s=`, or `/anime/<slug>/` in `/top-airing/` / `Most Popular`)
- Title link: `h3.film-name a.dynamic-name[href][data-jname]`
- QTip hover trigger: `.item-qtip[data-id="<anime_id>"]`

---

## 4. Client-Side Execution Lifecycle (from Bundle Dissection)

Extracted directly from `js_da4bfd8ea2af3f49728077b93b45aa4d.js`:

```mermaid
sequenceDiagram
    participant Page as SSR HTML Page
    participant LS as LiteSpeed Delay Loader
    participant Auth as HiAuth Module
    participant EpJS as Watch Player JS
    participant API as /wp-json/v1/otakuthemes/

    Page->>LS: Scripts marked type="litespeed/javascript"
    Note over Page,LS: Waits for user interaction or DOMContentLiteSpeedLoaded
    LS->>Auth: fetchState() -> POST auth/state?anime_id=...
    Auth-->>Page: Syncs window.user, localStorage('settings'), user menu, watchlist badge
    LS->>EpJS: $(document).ready -> initializeAnimeId()
    EpJS->>EpJS: Read animeId & epId from #ani_detail
    EpJS->>API: GET episode/list/{animeId}
    API-->>EpJS: {status: true, html: "...ep-item...", totalItems}
    EpJS->>EpJS: Inject #episodes-content, find .ep-item[data-id=epId].click()
    EpJS->>API: GET episode/servers?episodeId={epId}
    API-->>EpJS: {status: true, html: "...server-item[data-hash]..."}
    EpJS->>EpJS: Inject #servers-content, auto-click first .server-item
    EpJS->>EpJS: $('.player-frame').html('<iframe src="' + atob(serverHash) + '">')
```

### Key Client JS Behaviors Discovered
1. **SPA-Style Episode Switching (`.ep-item` click)**:
   - Calls `e.preventDefault()`, does **not** reload the page!
   - Calls `loadSources(episodeId)`, updates `epId` / `epNumber`, and rewrites the browser URL bar via `history.pushState(null, '', episodeUrl)`.
   - Also updates `#wp-admin-bar-edit a` (`href`).
2. **Client-Side Server Switching (`.server-item` click)**:
   - Calls `e.preventDefault()`. Fires **zero network requests** to `aniwatchtv.ro`.
   - Reads `$(this).data('server-name')` and `$(this).data('hash')`, decodes via `atob(serverHash)`, and replaces `.player-frame` HTML with `<iframe src="${atob(serverHash)}" title="${serverName}" frameborder="0" allowfullscreen></iframe>`.
3. **Iframe-to-Parent `postMessage` Bridge (`watching-log`)**:
   - Listens on `window.addEventListener('message', ...)`.
   - Expects `event.data` with `type: 'watching-log'`, `currentTime`, and `duration`.
   - Updates `currentVideoData` (flushed every 60s via `POST continue-watching` when logged in), and if `currentTime >= duration` and `getUserSetting('auto_next', '0') === '1'`, triggers `nextEpisode()`.
4. **Live Search Autocomplete (`performSearchSuggestions`)**:
   - Triggered on `$(".search-input").keyup(...)` with a `500ms` debounce, **ignoring Enter (`13`) and Space (`32`)**, only when trimmed length `> 1`.
   - Sends `GET /wp-json/v1/otakuthemes/search/suggestions?keyword=<val>` and injects `response.html` into `#search-suggest .result`.
   - Note: Programmatic `.fill()` in automated browsers without `keyup` events does not fire autocomplete; submitting the `<form>` navigates to `/?s=<val>`.
5. **QTip2 Hover Cards**:
   - `.item-qtip[data-id]` binds QTip2 `3.0.3` and lazily calls `GET anime/qtip?animeId=<id>`.
6. **View Counter (`hv_<anime_id>` cookie)**:
   - Inline script waits `3000ms`, then sends `POST /wp-json/v1/otakuthemes/views/track` with `{"post_id": <id>, "anime_id": <anime_id>}` and sets a 24h cookie `hv_<anime_id>=1`.
7. **User Settings & Ratings (`localStorage`)**:
   - `settings` JSON stores `anime_name` (`en`/`jp`), `auto_play`, `auto_next`, `auto_skip_intro`, `show_comments_at_home` (synced to server via `POST user/settings` only when `window.user.is_logged_in` is true).
   - `emo-ratings` JSON stores per-anime emotion votes (`1` = Boring, `5` = Great, `10` = Amazing) locally in `localStorage`.
