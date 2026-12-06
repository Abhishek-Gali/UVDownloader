# `aniwatchtv.ro` Deep Technical Research & Automation Knowledge Base

> **Scope:** Pure technical architecture research on [`https://aniwatchtv.ro/`](https://aniwatchtv.ro/) (frontend, backend, routing, REST APIs, player embed ecosystem, caching/CDN, and integration audit against the Universal Video Downloader codebase).
> **Research Date:** December 6, 2026
> **Status:** Research phase only — no existing project source files were modified.

---

## Executive Summary

`https://aniwatchtv.ro/` is **not** a Node.js/Next.js HiAnime mirror (such as `hianime.to` or `hianime.dk`). Technically, it is a **WordPress 7.1.5** application running the commercial **HiAnime v2.0.0** theme (by `aniwatch` / OtakuThemes, REST namespace `v1/otakuthemes`), accelerated by **LiteSpeed Cache** on the origin, fronted by **Cloudflare** (`cf-cache-status: DYNAMIC`), and backed by **Jetpack/WordPress.com Photon** (`i0.wp.com`) for image resizing.

Crucially for automation workflows:
1. **Episodes and Anime Series are separate WordPress post types**: Episodes are standard WordPress `post` entries (`30,909` total) at `/<slug>-episode-<n>/`, while series overview pages are an `anime` custom post type (`2,066` total) at `/anime/<slug>/` (which is **not** registered with `show_in_rest` under `/wp-json/wp/v2/`).
2. **Episode lists and player servers are NOT in initial SSR HTML**: On watch pages, `#episodes-content` and `#servers-content` start empty and are hydrated client-side via unauthenticated GET calls to `/wp-json/v1/otakuthemes/episode/list/{anime_id}` and `/wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}`.
3. **Server switching is 100% client-side Base64 decoding**: Each `.server-item` carries a plain Base64 `data-hash` attribute that client JS decodes with `atob()` and mounts into `.player-frame iframe[src]`.
4. **Video playback is delegated to decoupled cross-origin embed hosts**: Observed embed servers include `zokoanime.video` (SSR `window.__P` Base64 + XOR key `otaku-embed-v1` pointing to HLS CDNs such as `hls.dramahot.top` / `hls1.drama1.cfd`), `megaplay.buzz` (JS-driven `e1-player` + JWPlayer/Vidstack + `getSources` `?s=` rewrite), `gogoanime.me.uk` (iframe wrapper around `megaplay.buzz`), `megaplay.su` (inline JWPlayer `.m3u8`), `vidmoly.org` (JWPlayer `8.36.4`), and `vidtube.site`.
5. **HLS CDNs enforce embed-origin `Referer` headers**: Verified live against `hls.dramahot.top` — requests with no `Referer` or `Referer: https://aniwatchtv.ro/` return **HTTP 403 Forbidden**, whereas `Referer: https://zokoanime.video/` + `Origin: https://zokoanime.video` returns **HTTP 200 OK**.

---

## System Architecture Overview

```mermaid
flowchart TD
    Client["Client / Automation Runner"] -->|HTTPS GET| CF["Cloudflare Edge (DYNAMIC)"]
    CF --> Origin["Origin: WordPress 7.1.5 + PHP 8.2+ + LiteSpeed Cache"]
    Origin -->|SSR HTML| WatchDOM["Watch Page: #ani_detail[data-anime-id][data-id] + empty #episodes-content / #servers-content"]
    Origin -->|REST GET| EpList["/wp-json/v1/otakuthemes/episode/list/{anime_id}"]
    Origin -->|REST GET| SrvList["/wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}"]
    Origin -->|REST GET| WPPosts["/wp-json/wp/v2/posts & /v1/otakuthemes/search/suggestions"]
    SrvList -->|Base64 data-hash| AtOb["Client JS atob(data-hash) -> Embed URL"]

    AtOb -->|Fast Player| Zoko["zokoanime.video (SSR window.__P XOR 'otaku-embed-v1')"]
    AtOb -->|HD-1 / HD-2 / Vidstream| Mega["megaplay.buzz (JS e1-player / Vidstack + getSources)"]
    AtOb -->|Vid Play| Gogo["gogoanime.me.uk (Wrapper iframe -> megaplay.buzz)"]
    AtOb -->|Legacy HD-1 / HD-2| Legacy["megaplay.su / vidmoly.org (Inline JWPlayer .m3u8)"]

    Zoko -->|"Referer: https://zokoanime.video/"| HLS["HLS Edge CDNs (hls.dramahot.top / hls1.drama1.cfd)"]
    Mega -->|"Referer: https://megaplay.buzz/"| HLS2["MegaPlay Edge CDNs"]
```

---

## Catalog Scale Snapshot (Observed Live)

| Resource | Count | Discovery Source |
|---|---:|---|
| Episode posts (`post`) | **30,909** | `X-WP-Total` header on `/wp-json/wp/v2/posts?per_page=1` (`31` `post-sitemap*.xml` files) |
| Anime series (`anime` CPT) | **2,066** | `anime-sitemap.xml` (`1,001` incl. archive) + `anime-sitemap2.xml` (`1,000`) + `anime-sitemap3.xml` (`67`) |
| WordPress Pages (`page`) | **20** | `X-WP-Total` on `/wp-json/wp/v2/pages?per_page=1` (`21` URLs in `page-sitemap.xml` incl. `/`) |
| Genres (`genre`) | **62** | `/genre-sitemap.xml` & `/filter/` genre chips |
| Format Types (`type`) | **9** | `/type-sitemap.xml` (`movie`, `music`, `ona`, `ova`, `scripted-anime-inspired`, `special`, `tv`, `tv-special`, `tv_short`) |
| Studios (`studio`) | **415** | `/studio-sitemap.xml` |
| Seasons/Years (`season`) | **188** | `/season-sitemap.xml` |
| News (`news`) | **1** (+ archive) | `/news-sitemap.xml` |

---

## Categorized Documentation Index

> **Single-File Summary:** Looking for everything in one place? Read [`CONSOLIDATED-RESEARCH.md`](CONSOLIDATED-RESEARCH.md), which merges all live verification, codebase audit findings, and reconciled OSINT intelligence into one unified reference.

| Document | Focus & Contents |
|---|---|
| [CONSOLIDATED-RESEARCH.md](CONSOLIDATED-RESEARCH.md) | **Master Consolidated Dossier** combining all useful verified findings across live HTTP/REST/JS analysis, embed servers, Universal Video Downloader codebase gaps, workflow blueprints, and reconciled OSINT context. |
| [01 — Infrastructure & Tech Stack](01-infrastructure-and-tech-stack.md) | Cloudflare edge headers, WordPress 7.1.5 / HiAnime v2.0.0 theme, LiteSpeed Cache delayed JS (`DOMContentLiteSpeedLoaded` & `guest.vary.php`), Jetpack CDN, `hiCaptcha`, ad networks & telemetry. |
| [02 — URL Routing & Sitemaps](02-url-routing-and-sitemaps.md) | Complete route map, CPT/taxonomy architecture, search (`/?s=`) vs `/filter/` parameters & bugs, `-2` duplicate-slug collision (`-episode-1-2/`), `/az-list//` double-slash quirk, multi-season structure, RSS & 41 Yoast sitemaps. |
| [03 — Frontend Architecture & DOM](03-frontend-architecture-and-dom.md) | Page DOM anatomy (`/anime/<slug>/`, `/<slug>-episode-<n>/`, `/filter/`), SSR ID extraction (`#ani_detail`, `meta[name="hi-anime-id"]`, `shortlink`, `hianime_comments`), custom JS bundle dissection (`HiAuth`, `loadEpisodeList`, `loadSources`, `watching-log`, QTip2, `#search-ep`). |
| [04 — Backend REST API Reference](04-backend-rest-api-reference.md) | All 285 WP REST routes across 11 namespaces, complete endpoint tables for `v1/otakuthemes`, `hianime/v1`, `v1`, and `wp/v2` with exact query parameters, methods, cache status, and verified JSON/HTML payloads. |
| [05 — Video Player & Embed Ecosystem](05-video-player-and-embed-ecosystem.md) | `data-hash` Base64 mechanics, server inventory across recent & legacy posts, `zokoanime.video` (`window.__P` XOR schema + `edges` failover + `skip` timestamps + `.vtt`), `megaplay.buzz` (`GetSourcesRewrite`, `check_domain.json`, `e1-player`), `gogoanime.me.uk`, `megaplay.su`, `vidmoly.org`, `vidtube.site`, and live-verified `403` Referer rules. |
| [06 — Codebase Audit & Workflow Blueprints](06-codebase-analysis-and-workflow-blueprints.md) | Line-by-line audit of Universal Video Downloader (`series_detector.py`, `stream_sniffer.py`, `download.py`, `server.py`, `gui.py`, `web/app.js`), 7 critical bugs/gaps uncovered on `aniwatchtv.ro`, and 4 modular automated workflow blueprints. |
| [07 — OSINT Reconciliation & Verification](07-osint-reconciliation-and-verification.md) | Claim-by-claim cross-check of the external `aniwatchtv-research.zip` OSINT dossier against live site verification (correcting Node/Laravel & `/ajax/v2/` assumptions and preserving verified macro traffic/security intelligence). |
