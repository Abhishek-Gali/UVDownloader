# 02 — URL Taxonomy, Routing Patterns, Sitemaps & Data Model

This document catalogs every route pattern, WordPress post type, taxonomy, search/filter URL behavior, sitemap, RSS feed, and URL edge case discovered on `https://aniwatchtv.ro/`.

---

## 1. Complete URL Route Map

| Category | URL Pattern | Example | HTTP Status | Purpose |
|---|---|---|---:|---|
| **Home** | `/` & `/page/<n>/` | `https://aniwatchtv.ro/` | `200` | Spotlight carousel, Trending, Schedule widget, Latest Episodes, Top Airing/Popular/Favorite/Completed columns |
| **Home Alias** | `/home/` | `https://aniwatchtv.ro/home/` | `200` | Dedicated landing mirror page |
| **Anime Detail (Series)** | `/anime/<slug>/` | `https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/` | `200` | Series metadata, synopsis, poster, stats (SUB/DUB/EPS), "Watch now" button (links to Ep 1), Watchlist controls |
| **Anime Archive** | `/anime/` & `/anime/page/<n>/` | `https://aniwatchtv.ro/anime/page/2/` | `200` | Paginated directory of all `anime` CPT entries (`207` pages observed) |
| **Episode Watch** | `/<slug>-episode-<n>/` | `https://aniwatchtv.ro/bleach-thousand-year-blood-war-arc-episode-13/` | `200` | Video player iframe container, server selector, episode list drawer, comments |
| **Duplicate-Slug Episode** | `/<slug>-episode-<n>-2/` | `https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/` | `200` | WordPress duplicate slug collision suffix `-2` (critical edge case!) |
| **Keyword Search** | `/?s=<query>` | `https://aniwatchtv.ro/?s=bleach` | `200` | WordPress native search + filter sidebar; results link to episode pages |
| **Advanced Filter** | `/filter/?<params>` | `https://aniwatchtv.ro/filter/?type=tv` | `200` | Faceted anime/episode filtering (`type`, `status`, `rated`, `score`, `season`, `language`, dates, `sort`, `genres`) |
| **Curated Listings** | `/subbed-anime/`, `/dubbed-anime/`, `/top-airing/`, `/most-popular/`, `/most-favorite/`, `/latest-completed/`, `/recently-updated/`, `/new-on-site/`, `/top-upcoming/` | `https://aniwatchtv.ro/top-airing/` | `200` | Catalog listing pages (cards link to `/anime/<slug>/` or latest episode) |
| **A–Z Index** | `/az-list/`, `/az-list/<char>`, `/az-list//<char>` | `https://aniwatchtv.ro/az-list/A` | `200` | Alphabetical directory (`other`, `0-9`, `A`–`Z`). Footer links contain a literal `//` typo (`/az-list//A`), both return `200`. |
| **Taxonomies** | `/genre/<slug>/`, `/type/<slug>/`, `/studio/<slug>/`, `/season/<slug>/`, `/producer/<slug>/`, `/category/<slug>/` | `https://aniwatchtv.ro/genre/action/` | `200` | Taxonomy archive pages |
| **Randomizer** | `/random` | `https://aniwatchtv.ro/random` | `200` | Random anime view |
| **Community & News** | `/news/`, `/news/<slug>/`, `/community/`, `/events`, `/upcoming-features/` | `https://aniwatchtv.ro/upcoming-features/` | `200` | News posts, community forum, Watch2gether placeholder |
| **Utility / Legal** | `/request/`, `/guides/`, `/contact/`, `/terms-of-service/`, `/dmca/` | `https://aniwatchtv.ro/request/` | `200` | Static WordPress `page` entries |
| **RSS Feeds** | `/feed/`, `/anime/feed/`, `/<slug>/feed/` | `https://aniwatchtv.ro/anime/feed/` | `200` | RSS 2.0 XML feeds for latest episodes, latest anime, and per-item comments |

---

## 2. WordPress Content Architecture (CPTs & Taxonomies)

Querying `/wp-json/wp/v2/types` and `/wp-json/wp/v2/taxonomies` reveals an asymmetric data model:

### Post Types
1. **`post` (Episodes — `30,909` items)**
   - **Exposed in WP REST (`wp/v2/posts`)**: Yes (`rest_base: posts`).
   - **Permalink format**: `/<anime-slug>-episode-<n>/` (root-level permalink).
   - **Parent relationship**: Each episode post stores a reference to its parent `anime_id` (exposed in HTML as `<meta name="hi-anime-id" content="...">`, `#ani_detail[data-anime-id]`, and `hianime_comments.anime_id`), while its own WordPress `post_id` is `data-id` / `?p=<post_id>`.
   - **Important**: Standard `/wp-json/wp/v2/posts` returns empty `content.rendered` (`""`) and `featured_media: 0` — the actual video server `data-hash` values live in custom post meta served only by `/wp-json/v1/otakuthemes/episode/servers?episodeId=<post_id>`.

2. **`anime` (Series/Movies — `2,066` items)**
   - **Exposed in WP REST (`wp/v2/types`)**: **No** (`show_in_rest` is disabled for the `anime` CPT and its custom taxonomies `genre`, `type`, `studio`, `season`).
   - **Permalink format**: `/anime/<slug>/`.
   - **Discovery channels**:
     - XML Sitemaps: `anime-sitemap.xml`, `anime-sitemap2.xml`, `anime-sitemap3.xml`
     - RSS: `/anime/feed/`
     - Custom REST: `/wp-json/v1/otakuthemes/search/suggestions?keyword=...` and `/wp-json/v1/otakuthemes/anime/qtip?animeId=...`
     - HTML archive: `/anime/page/<n>/` (207 pages)

3. **`news` (Announcements — `1` item)**
   - **Permalink format**: `/news/<slug>/`.

### Taxonomies
- **Custom Theme Taxonomies** (visible in Yoast sitemaps, hidden from `wp/v2/taxonomies`):
  - `genre` (62 terms, `/genre/<slug>/`)
  - `type` (9 terms, `/type/<slug>/`: `movie`, `music`, `ona`, `ova`, `scripted-anime-inspired`, `special`, `tv`, `tv-special`, `tv_short`)
  - `studio` (415 terms, `/studio/<slug>/`)
  - `season` (188 terms, `/season/<slug>/` — note legacy artifacts like `/season/nbsp-1996/`)
  - `producer` (`/producer/<slug>/`, linked from anime info sidebar)
- **Standard WP Taxonomies** (exposed in `wp/v2/taxonomies`):
  - `category` (`2` terms observed on `/wp-json/wp/v2/categories`, e.g., `/category/golden-curse/`)
  - `post_tag` (`0` terms)

---

## 3. Critical Routing & Data-Model Quirks for Automation

### Quirk A: Duplicate-Slug `-2` Suffix on Episodes (`-episode-1-2/`)
Sampling `post-sitemap.xml` (1,001 URLs) revealed **102 episode URLs** ending in `-2/` (10.2% of recent sitemap entries!), such as:
- `https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/` (`anime_id="9641"`, `post_id="9650"`, title `"Let's Go Kaikigumi Episode 1"`)
- `https://aniwatchtv.ro/witch-hat-atelier-episode-8-2/`

WordPress automatically appends `-2` when a post slug collides with an earlier deleted/drafted/duplicate post.
**Impact**: Regexes that expect `-episode-(\d+)/?$` fail on `-episode-1-2/`, and fallback trailing-number regexes misread `-2` as **Episode 2**! Automation MUST extract `anime_id` and fetch `/wp-json/v1/otakuthemes/episode/list/{anime_id}` instead of synthesizing episode URLs by string math alone.

### Quirk B: Seasons & Sequels Are Independent `anime` Posts (No `.os-list`)
Unlike `hianime.to` / `hianime.dk` (which link seasons together on watch/detail pages inside `<div class="os-list"><a class="os-item">...</a></div>`), `aniwatchtv.ro` **does not render `.os-list` or `.os-item` anywhere** on `/anime/<slug>/` or `/<slug>-episode-<n>/` (verified on Bleach TYBW, Bleach TYBW: The Calamity, Solo Leveling, Solo Leveling Season 2, and One Piece).
- Each cour/season/arc has its own separate `/anime/<slug>/` post and independent `anime_id` (e.g., Bleach TYBW Arc = `anime_id=15401`, Bleach TYBW - The Calamity = `anime_id=9873`).
- Moreover, sequel titles frequently include subtitles (`solo-leveling-season-2-arise-from-the-shadow`, `bleach-thousand-year-blood-war-the-calamity`) rather than uniform `-season-2-` slugs.
- **Automation implication**: Multi-season discovery on `aniwatchtv.ro` cannot rely on `.os-item` scraping or blind `-season-N-episode-1/` URL guessing; it should use `/wp-json/v1/otakuthemes/search/suggestions?keyword=<base_title>` (which returns matching `/anime/<slug>/` entries!) or `anime-sitemap*.xml` matching.

### Quirk C: Search (`/?s=`) vs. Filter (`/filter/`) Behavior
- **Site Search (`/?s=<query>`)**: Returns WordPress post search results where links point to **episode watch pages** (e.g., `/bleach-memories-in-the-rain-episode-1/`), while `/wp-json/v1/otakuthemes/search/suggestions?keyword=<query>` returns **series detail pages** (`/anime/bleach-memories-in-the-rain/`).
- **Filter Page (`/filter/`)**: Renders `<form method="get" action="https://aniwatchtv.ro/filter/" id="filter-form">` with NO text keyword input!
  - Observed query parameters:
    - `type`: `""`, `movie`, `music`, `ona`, `ova`, `scripted-anime-inspired`, `special`, `tv`, `tv-special`, `tv_short`
    - `status`: `""`, `1` (Finished Airing), `2` (Currently Airing), `3` (Not yet aired)
    - `rated`: `""`, `1` (G), `2` (PG), `3` (PG-13), `4` (R), `5` (R+), `6` (Rx)
    - `score`: `""`, `1`..`10`
    - `season`: `""`, `1` (Spring), `2` (Summer), `3` (Fall), `4` (Winter)
    - `language`: `""`, `1` (SUB), `2` (DUB), `3` (SUB & DUB)
    - Start date: `sy` (`1917`–`2026`), `sm` (`1`–`12`), `sd` (`1`–`31`)
    - End date: `ey` (`1917`–`2026`), `em` (`1`–`12`), `ed` (`1`–`31`)
    - `sort`: `default`, `recently_added`, `recently_updated`, `score`, `name_az`, `released_date`, `most_watched`
    - `genres`: comma-separated term IDs via `<input type="hidden" id="f-genre-ids" name="genres" value="">` (62 genre chips)
  - **Observed Quirks on `/filter/`**:
    - `/filter/?type=tv` -> `200` with 24 episode cards.
    - `/filter/?status=2` -> `200` with 24 episode cards.
    - `/filter/?keyword=bleach` -> ignores `keyword` and returns unfiltered default items (`PopoloCrois Episode 22`, etc.).
    - `/filter/?sort=most_watched` (alone) and `/filter/?type=tv&language=3&sort=most_watched` -> returned `No results found for your search.` (`0` cards), indicating strict/broken meta-query logic when `sort=most_watched` or combined `language=3` filters are passed.

### Quirk D: Homepage & Listing Link Targets Vary by Section
On `/` and `/top-airing/`:
- `Latest Episodes` / card poster `.film-poster-ahref` links often point directly to the **episode URL** (`/popolocrois-episode-22/`, `/black-clover-episode-170/`).
- `Spotlight`, `Most Popular`, `Top Airing` sidebar/widgets and `/wp-json/v1/otakuthemes/search/suggestions` point to **`/anime/<slug>/`**.
Any crawler or link handler must therefore normalize both `/anime/<slug>/` and `/<slug>-episode-<n>/` cleanly.

### Quirk E: Unknown/Legacy Paths Redirect to Homepage (`200 OK` Soft-Fallback)
Testing legacy HiAnime/Node/Laravel paths (`/ajax/v2/episode/list/15401`, `/api/theme/episode/list/15401`, `/search?keyword=bleach`, `/watch/...`, `/user/mal?tab=export`, `/movie`, `/tv`, `/recently-added/`) shows that `aniwatchtv.ro` redirects unrecognized routes back to `https://aniwatchtv.ro/` (serving `200 OK` homepage HTML). Automated URL probing must always verify canonical URL / title (`is_soft_404_or_home`) rather than trusting `200` status codes.

---

## 4. Complete XML Sitemap & RSS Index

`/robots.txt` advertises `Sitemap: https://aniwatchtv.ro/wp-sitemap.xml` (note: `/wp-sitemap.xml` and `/sitemap.xml` currently serve the HTML homepage, while Yoast's actual XML index is at **`https://aniwatchtv.ro/sitemap_index.xml`**).

| Sitemap File(s) | Count | Entries | Contents |
|---|---:|---:|---|
| `/post-sitemap.xml` .. `/post-sitemap31.xml` | 31 | ~1,000 each (`909` in #31) | All `30,909` episode watch URLs + `lastmod` timestamps |
| `/anime-sitemap.xml` .. `/anime-sitemap3.xml` | 3 | `1,001` + `1,000` + `67` | `/anime/` archive + all `2,066` `/anime/<slug>/` series URLs |
| `/page-sitemap.xml` | 1 | `21` | Homepage + static/listing pages (`/home/`, `/top-airing/`, etc.) |
| `/news-sitemap.xml` | 1 | `2` | `/news/` archive + 1 news post |
| `/genre-sitemap.xml` | 1 | `62` | All `/genre/<slug>/` archives |
| `/type-sitemap.xml` | 1 | `9` | All `/type/<slug>/` archives |
| `/studio-sitemap.xml` | 1 | `415` | All `/studio/<slug>/` archives |
| `/season-sitemap.xml` | 1 | `188` | All `/season/<slug>/` archives |
| `/author-sitemap.xml` | 1 | `1` | `/author/aniwatch/` |
| **Total Sitemaps** | **41** | — | Full catalog discoverable without scraping HTML pagination |

RSS feeds confirmed returning `200 OK` XML:
- `https://aniwatchtv.ro/feed/` — Latest published episodes (`PopoloCrois Episode 22`, etc.)
- `https://aniwatchtv.ro/anime/feed/` — Latest published/updated anime entries (`/anime/...`)
