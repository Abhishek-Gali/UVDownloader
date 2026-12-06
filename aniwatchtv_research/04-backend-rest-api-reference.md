# 04 — Backend WordPress REST API & Endpoint Reference

Querying `GET https://aniwatchtv.ro/wp-json/` returns **285 registered routes** across **11 namespaces**:
`oembed/1.0`, `litespeed/v1`, `litespeed/v3`, `yoast/v1`, `v1/otakuthemes`, `hianime/v1`, `v1`, `wp/v2`, `wp-site-health/v1`, `wp-block-editor/v1`, `wp-abilities/v1`.

All custom theme endpoints are registered under `/wp-json/v1/otakuthemes/`, with mirror aliases under `/wp-json/hianime/v1/` and `/wp-json/v1/`.

---

## 1. Core Automation & Media Endpoints (Unauthenticated GET)

### 1.1 Episode List for an Anime (`episode/list/{anime_id}`)
- **Routes**:
  - `GET /wp-json/v1/otakuthemes/episode/list/{anime_id}` *(primary, used by frontend JS)*
  - `GET /wp-json/v1/episode/list/{anime_id}` *(alias)*
- **Path Arg**: `anime_id` (`\d+`) — WordPress post ID of the `anime` CPT entry.
- **Caching**: LiteSpeed cached (`x-litespeed-cache: hit`).
- **Response Schema (`200 OK`)**:
  ```json
  {
    "status": true,
    "html": "\r\n<div class=\"seasons-block ...\">...</div>",
    "totalItems": 1180,
    "continueWatch": null
  }
  ```
- **Observed Scale**:
  - Bleach TYBW (`animeId=15401`): `14,267` bytes, `13` `.ep-item` anchors.
  - One Piece (`animeId=10842`): `1,294,470` bytes (`1,208,839` chars HTML), all **`1,180`** `.ep-item` anchors returned in a single JSON payload (no server-side pagination; client JS toggles 100-episode `.ss-list-min` buckets).
- **Parsed Item Anatomy inside `html`**:
  ```html
  <a title="Episode 13"
     class="ssl-item ep-item"
     data-number="13"
     data-id="15415"
     href="https://aniwatchtv.ro/bleach-thousand-year-blood-war-arc-episode-13/">
    <div class="ssli-order">13</div>
    <div class="ssli-detail">
      <div class="ep-name dynamic-name" data-jname="Episode 13">Episode 13</div>
    </div>
  </a>
  ```

---

### 1.2 Server Embed List for an Episode (`episode/servers`)
- **Routes**:
  - `GET /wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}` *(primary)*
  - `GET /wp-json/v1/episode/servers?episodeId={post_id}` *(alias)*
- **Query Arg**: `episodeId` — WordPress `post_id` of the episode (`data-id` from `.ep-item` or `#ani_detail`).
- **Caching**: LiteSpeed cached (`hit` / `miss` depending on recent access).
- **Response Schema (`200 OK`)**:
  ```json
  {
    "status": true,
    "html": "<div class=\"ps_-status\">...</div><div class=\"ps_-block ps_-block-sub servers-sub\">...</div>..."
  }
  ```
- **Parsed Server Item Anatomy inside `html`**:
  ```html
  <div class="item server-item"
       data-type="sub"
       data-server-name="Fast Player"
       data-hash="aHR0cHM6Ly96b2tvYW5pbWUudmlkZW8vc3RyZWFtL21hbC80MTQ2Ny8xMy9zdWI=">
    <a href="javascript:;" class="btn">Fast Player</a>
  </div>
  ```
  - `data-type`: `"sub"` or `"dub"` (grouped inside `.servers-sub` and `.servers-dub`).
  - `data-server-name`: Human label (`Fast Player`, `HD-1`, `HD-2`, `Vid Play`, `Vidstream-1`, `Vidstream-2`, `VidPlay-1`, etc.).
  - `data-hash`: Plain **Base64** of the target embed `<iframe>` URL.

---

### 1.3 Live Search Suggestions (`search/suggestions`)
- **Routes**:
  - `GET /wp-json/v1/otakuthemes/search/suggestions?keyword={query}`
  - `GET /wp-json/hianime/v1/search/suggestions?keyword={query}`
- **Required Query Param**: `keyword` (passing `?q=...` returns `400`: `{"code":"no_keyword","message":"No keyword provided","data":{"status":400}}`).
- **Response Schema (`200 OK`)**:
  ```json
  {
    "success": true,
    "html": "<a href=\"https://aniwatchtv.ro/anime/bleach-memories-in-the-rain/\" class=\"nav-item\">...</a>"
  }
  ```
- **Automation Value**: Unlike `/?s=<query>` (which links to episodes), `search/suggestions` returns **series `/anime/<slug>/` URLs**, `i0.wp.com` poster URLs, English titles, and Romaji `data-jname` titles in a lightweight LiteSpeed-cached JSON response (`~2–5 KB`).

---

### 1.4 Anime Tooltip Metadata (`anime/qtip`)
- **Routes**:
  - `GET /wp-json/v1/otakuthemes/anime/qtip?animeId={anime_id}`
  - `GET /wp-json/v1/anime/qtip?animeId={anime_id}`
- **Query Arg**: `animeId` (`15401`, etc.).
- **Response Schema (`200 OK`)**:
  ```json
  {
    "html": "<div class=\"pre-qtip-content\">...</div>"
  }
  ```
- **Extracted Fields inside `html`**:
  - `.pre-qtip-title` (Title)
  - `.tick-quality`, `.tick-sub`, `.tick-dub`, `.tick-eps`
  - `.badge-quality` (`TV`, `Movie`, etc.)
  - `.pre-qtip-description` (Synopsis)
  - `Japanese:`, `Synonyms:`, `Status:` (`Finished Airing`, `Currently Airing`), `Genres:` (`/genre/<slug>/` links)
  - `.pre-qtip-button a` (Watch/detail link)

---

### 1.5 Estimated Schedule (`schedule/widget` & `schedule/day`)
- **Routes**:
  - `GET /wp-json/v1/otakuthemes/schedule/widget?tzOffset={minutes}`
  - `GET /wp-json/v1/otakuthemes/schedule/day?tzOffset={minutes}&date=YYYY-MM-DD`
  - *(Also mirrored under `/wp-json/hianime/v1/schedule/...`)*
- **`tzOffset` Convention**: Matches JS `new Date().getTimezoneOffset()` (e.g., `-330` for UTC+05:30).
- **Response Schema (`200 OK`)**:
  ```json
  {
    "success": true,
    "html": "<section class=\"block_area ... schedule-full\">...</section>"
  }
  ```

---

## 2. Standard WordPress REST Endpoints (`/wp-json/wp/v2/`)

| Endpoint | Status | Sample Fields & Automation Use |
|---|---:|---|
| `GET /wp-json/wp/v2/posts?per_page=N&page=P` | `200` | Paginate all **30,909** episodes (`X-WP-Total`, `X-WP-TotalPages` headers). Returns `id`, `date`, `modified`, `slug`, `link`, `title.rendered`, `yoast_head`, `yoast_head_json`. (`content.rendered` is `""`.) |
| `GET /wp-json/wp/v2/posts?search={q}` | `200` | Full-text episode search returning structured JSON items. |
| `GET /wp-json/wp/v2/posts/{post_id}` | `200` | Direct metadata lookup for a single episode post ID. |
| `GET /wp-json/wp/v2/search?search={q}&per_page=N` | `200` | Unified search returning `id`, `title`, `url`, `type`, `subtype` (`post`). |
| `GET /wp-json/wp/v2/pages?per_page=50` | `200` | Lists all 20 static WordPress pages (`request`, `filter`, `top-airing`, etc.). |
| `GET /wp-json/wp/v2/categories` | `200` | Standard WP categories (`X-WP-Total: 2`). |
| `GET /wp-json/oembed/1.0/embed?url={encoded_url}` | `200` | oEmbed JSON/XML title & thumbnail metadata for any `/anime/` or episode page. |

---

## 3. Interactive, Auth, Community & Telemetry Endpoints

All routes below exist under both `/wp-json/v1/otakuthemes/` and `/wp-json/hianime/v1/`:

| Group | Route | Methods | Purpose / Observed Response |
|---|---|---|---|
| **Telemetry** | `views/track` | `POST` | JSON `{post_id, anime_id}` -> updates view counter; returns `{success, total_views}`. |
| **Auth** | `auth/state` | `GET`, `POST` | Optional `?anime_id=`. Returns `{"logged_in":false,"settings":{},"user_id":0,"v":"2.0.0"}` (plus `watchlist_status` when authed). |
| | `auth/login`, `auth/register` | `POST` | Account login & registration (guarded by `hiCaptcha` if enabled). |
| **User State** | `user/settings` | `POST`, `PATCH` | Persists `anime_name`, `auto_play`, `auto_next`, `auto_skip_intro`, etc. |
| | `user/profile` | `POST` | User profile updates. |
| | `watchlist` | `POST` | `{anime_id, status}` (`1`=Watching, `2`=On-Hold, `3`=Plan to Watch, `4`=Dropped, `5`=Completed, `0`=Remove). |
| | `continue-watching` | `POST` | `{anime_id, ep_id, ep, time, duration}` synced every 60s from `watching-log` iframe events. |
| | `continue-watching/{anime_id}` | `DELETE` | Remove anime from Continue Watching list. |
| | `home/continue-watching` | `GET`, `POST` | Lazy HTML block for logged-in homepage section. |
| **Comments** | `home-comments` | `GET` | Homepage Top/Newest comments slider (`73,767` bytes observed). |
| | `comments` | `GET`, `POST` | Query `post_id`, `anime_id`, `episode_id`, `filter_by` (`episode`/`all`), `sort_by`, `page`, `target_comment`. Returns `{success, comments_html, total_comments, has_more, next_page}`. |
| | `comments/{id}/replies`, `parent`, `vote`, `report`, `{id}` | `GET`/`POST`/`DELETE` | Threaded replies, upvotes/downvotes, reporting, deletion. |
| **Community** | `community/posts`, `my-votes`, `{id}/vote`, `{id}/moderate`, `community/comments` | `GET`/`POST` | Community board threads, voting, moderation. |
| **Notifications** | `notifications`, `notifications/counts`, `notifications/read` | `GET`/`POST` | Polled every `180,000–240,000ms` when logged in (`hianime_notif`). |
| **ListPort / Social** | `listport/import`, `listport/status`, `social/connections`, `social/unlink` | `GET`/`POST` | MAL/AniList watchlist import & social account linking. |
