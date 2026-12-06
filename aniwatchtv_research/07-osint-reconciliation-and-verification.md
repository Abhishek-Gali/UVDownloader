# 07 — External OSINT Reconciliation & Verification Matrix (`aniwatchtv-research.zip`)

This document compares the external passive-OSINT dossier (`aniwatchtv-research.zip`, generated in an isolated web sandbox where outbound HTTP and live browsing were blocked) against **direct live verification** performed against `https://aniwatchtv.ro/`.

---

## 1. Why the External OSINT Dossier Diverged on Backend & Routes

In the uploaded OSINT dossier ([`evidence/observations.md`](../aniwatchtv-research/)), outbound network probes (`curl`/`dig`) were disabled and `google:browse` returned `POLICY_DECISION_DENY`. Consequently, the external report:
- Accurately captured **macro traffic, ecosystem history, and tracker telemetry** via third-party intelligence sources (Similarweb, Ghostery WhoTracks.Me, Legal 500, Guardio Labs).
- **Inferred** technical architecture from sibling `aniwatchtv.to` / `hianime.to` (Node.js + Express + MongoDB) and `aniwatchtv.ws` / `hianime.at` (Laravel), explicitly flagging `aniwatchtv.ro`'s live stack, endpoints, and DOM selectors as `INFERRED` / `UNKNOWN` pending local verification.

Direct live inspection **resolves every `UNKNOWN` item** from Section 5 of the OSINT dossier (`CONSOLIDATED-FINDINGS.md`): `aniwatchtv.ro` runs **WordPress 7.1.5 + HiAnime v2.0.0 (OtakuThemes) + LiteSpeed Cache**, not Node/Express or Laravel.

---

## 2. Claim-by-Claim Verification Matrix

| Topic | External OSINT Hypothesis (`aniwatchtv-research.zip`) | Live Verification on `https://aniwatchtv.ro/` (Dec 6, 2026) | Verdict |
|---|---|---|---|
| **Backend Stack** | Either Node.js/Express/MongoDB (`connect.sid`) or PHP/Laravel (`/storage/media/`) | **WordPress `7.1.5`** (PHP `8.2+`, theme `HiAnime v2.0.0` by OtakuThemes, LiteSpeed Cache). Neither `connect.sid` nor `/storage/media/` exists. | **Corrected (Live)** |
| **Image CDN** | `img.flawlessfiles.com/_r/...` or `cdn.anipixcdn.co` + `/storage/media/` | **WordPress `/wp-content/uploads/...`** proxied through **Jetpack Photon (`i0.wp.com/aniwatchtv.ro/wp-content/uploads/...`)**. `flawlessfiles` not present. | **Corrected (Live)** |
| **Episode List & Server APIs** | `/ajax/v2/episode/{list,servers,sources}` or `/api/theme/episode/{list,servers}` | **`/wp-json/v1/otakuthemes/episode/list/{anime_id}`** and **`/wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}`**. Both `/ajax/v2/...` and `/api/theme/...` redirect to `/`. | **Corrected (Live)** |
| **Server Embed Resolution** | Extra AJAX call `/ajax/v2/episode/sources?id=...` | **Zero server-switch API calls**: `.server-item[data-hash]` embeds plain **Base64** URLs decoded client-side via `atob()`. | **Corrected (Live)** |
| **URL Routing** | `/<slug>-<id>`, `/watch/<slug>-<id>?ep=<ep_id>`, `/search?keyword=`, `/movie`, `/tv`, `/recently-added`, `/user/mal?tab=export` | **`/anime/<slug>/`**, **`/<slug>-episode-<n>/`** (plus `-2/` duplicate slugs), **`/?s=<query>`**, **`/type/movie/`**, **`/type/tv/`**, **`/new-on-site/`**. All legacy `/watch/...`, `/search?keyword=`, `/movie`, `/tv`, `/user/mal?tab=export` URLs redirect to `/`. | **Corrected (Live)** |
| **Metadata Block** | `<script id="syncData">` JSON (`mal_id`, `anilist_id`) | **Not present** (`syncData` absent in HTML). Uses `#ani_detail[data-anime-id][data-id]`, `<meta name="hi-anime-id">`, `shortlink` (`?p=`), `hianime_comments`, Yoast JSON-LD, and empty `<div id="mal-sync">`. | **Corrected (Live)** |
| **Protocol Redirect & Proxy** | `301` HTTP→HTTPS via Cloudflare (`INFERRED` from `.to`) | **`301 Moved Permanently`** `http://aniwatchtv.ro/` → `https://aniwatchtv.ro/` at Cloudflare edge (`Server-Timing: cfEdge;dur=0`, Anycast `104.21.29.233`, `172.67.149.247`). | **Confirmed (Live)** |
| **TLS Certificate** | 90-day ECC cert (`INFERRED` from `.to`) | 90-day **Let's Encrypt (`YE1`)** cert for `aniwatchtv.ro` & `*.aniwatchtv.ro` (`Nov 21, 2026` → `Feb 19, 2027`). | **Verified (Live)** |
| **UI Framework & Selectors** | Bootstrap `4.x`, jQuery, Font Awesome, `#servers-content`, `#episodes-content`, `.ep-item`, `.flw-item` | **Confirmed exact match** on live site (Bootstrap `4.4.1`, jQuery `3.3.1`, Font Awesome `5.3.1`, `.ep-item`, `#servers-content`, `#episodes-content`, `.flw-item`). Server items use **`.server-item`** inside `#servers-content` (while `.ssl-item` is on `.ep-item` episodes, not servers!). | **Confirmed + Refined** |
| **Anti-DevTools on Main Site** | Dual-thread `performance.now()` + `debugger` + `console.clear()` on watch pages | **Absent on `aniwatchtv.ro` main pages** (`disable-devtool` not present in site HTML or JS bundle). Browser DevTools / adblock checks occur inside third-party **embed iframes** (`megaplay.buzz`, `vidmoly.org`). | **Refined (Live)** |
| **Popup / Ad Redirects** | Programmatic `window.open` / first-click redirect risks | **Confirmed live**: `//ma.inputcarping.com/rFn7BldsYhpQXx/140183` triggers popups (`glasslynx.top`, `google.com`) on UI clicks (`#mobile_menu`, `.server-item`). | **Confirmed (Live)** |
| **Trackers (Connatix / Plausible)** | Connatix (`13.86%`), Plausible (`11.98%`) reported by Ghostery | Absent from current SSR HTML (`gtag` GA4 `G-EXJTWN3SKM`, ShareThis, Cloudflare Insights, and `ma.inputcarping.com` are present; Connatix/Plausible likely originated from prior `.ro` builds or third-party ad/embed frames). | **Contextualized** |

---

## 3. Validated OSINT Intelligence Preserved from External Dossier

The following macro ecosystem findings from the uploaded OSINT dossier are grounded in external analytics/public reports and add important operational context for automation design:

1. **October 2026 Traffic Surge & Domain Rollover (`CONFIRMED` via Similarweb)**:
   - `aniwatchtv.ro` jumped from Global Rank `#23,469` (Sep 2026) to `#2,682` (Oct 2026), with US traffic rising `+808.2%` MoM (`#11,615` → `#2,563`) concurrently with rank drops on `aniwatchtv.com.ro` and `aniwatchtv.to` following the 2026 HiAnime enforcement actions.
   - **Design takeaway**: Keep `BASE_URL` configurable via domain-adapter config rather than assuming permanent TLD stability.
2. **Ad-Ops & Browser Security Hygiene (`CONFIRMED`)**:
   - External telemetry (Ghostery, Guardio Labs, ANY.RUN on sibling domains, plus our live popup observation to `glasslynx.top`) reinforces running any Playwright-based inspection or fallback in an isolated context with `accept_downloads=False`, notification permissions denied, `page.on("popup", ...)` auto-close, and third-party ad-host blocking.
3. **Request Pacing (`CONFIRMED` heuristic)**:
   - External scraping reports on sibling domains noted temporary blocks when firing continuous unthrottled requests (`< 2s` intervals). On `aniwatchtv.ro`, calling `/wp-json/v1/otakuthemes/episode/list/{anime_id}` once per series (rather than probing dozens/hundreds of episode URLs) both speeds up discovery and keeps request volume minimal.
4. **Watchlist / Progress Ecosystem**:
   - External tooling references (`AniKehai/extension`, `zenjahid/Anime-Sync`) confirm active community demand for AniList/MAL sync and local watchlist portability; on `aniwatchtv.ro`, this integrates naturally with `#ani_detail[data-anime-id]`, `hianime_comments`, `#mal-sync`, and authenticated `/wp-json/v1/otakuthemes/watchlist` + `continue-watching` endpoints.
