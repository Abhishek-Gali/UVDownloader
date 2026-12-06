# 01 — Infrastructure, CMS Stack, Caching, CDN & Security Profile

This document details the server, edge proxy, CMS/theme stack, caching mechanics, JavaScript hydration behavior, anti-bot configuration, and ad/telemetry ecosystem observed on `https://aniwatchtv.ro/`.

---

## 1. HTTP Edge & Origin Stack

### Observed Root Response Headers (`GET https://aniwatchtv.ro/`)
| Header | Observed Value | Technical Meaning |
|---|---|---|
| `HTTP -> HTTPS` | `301 Moved Permanently` (`http://` -> `https://`) | Enforced at Cloudflare edge (`Server-Timing: cfEdge;dur=0`). |
| `DNS / Anycast IPs` | `104.21.29.233`, `172.67.149.247` (`2606:4700:3030::6815:1de9`, `2606:4700:3032::ac43:95f7`) | Cloudflare Anycast IPv4/IPv6 edge endpoints. |
| `TLS Certificate` | Issuer: `Let's Encrypt` (`YE1`), CN: `aniwatchtv.ro`, SAN: `*.aniwatchtv.ro`, `aniwatchtv.ro` | 90-day certificate (`Nov 21, 2026` – `Feb 19, 2027`). |
| `Server` | `cloudflare` | Proxied behind Cloudflare; origin IP is masked. |
| `cf-cache-status` | `DYNAMIC` | HTML pages bypass Cloudflare static HTML cache and hit the origin LiteSpeed cache. |
| `CF-RAY` | `a65846d5182c5fa5-SIN` | Served through Cloudflare edge POP (e.g., Singapore `SIN`). |
| `alt-svc` | `h3=":443"; ma=86400` | HTTP/3 (QUIC) supported at edge. |
| `x-litespeed-cache` | `hit` (or `miss` on dynamic/uncached query params) | Origin runs **LiteSpeed Web Server + LiteSpeed Cache** WordPress plugin. |
| `vary` | `Accept-Encoding` | Compressed response variance. |
| `link` | `<https://aniwatchtv.ro/wp-json/>; rel="https://api.w.org/"` | WordPress REST API discovery header active on HTML responses. |
| `x-dns-prefetch-control` | `on` | Browser DNS prefetch enabled. |

### Image & Static Asset CDNs
- **Image Proxy (`i0.wp.com`)**: Poster thumbnails and favicons are served through Automattic/Jetpack Photon image proxy URLs, e.g.:
  `https://i0.wp.com/aniwatchtv.ro/wp-content/uploads/2026/08/Bleach-Thousand-Year-Blood-War-Arc.jpg?fit=225,318&ssl=1`
- **Combined CSS/JS Bundles**: Served locally from `/wp-content/litespeed/css/<md5>.css?ver=21a02` and `/wp-content/litespeed/js/<md5>.js?ver=21a02`.
- **External Libraries**:
  - jQuery `3.3.1` (`ajax.googleapis.com`)
  - Popper.js `1.16.0` (`cdn.jsdelivr.net`)
  - Bootstrap `4.4.1` (`stackpath.bootstrapcdn.com`)
  - Font Awesome `5.3.1` (`use.fontawesome.com/releases/v5.3.1/css/all.css?ver=2.0.0`)
  - Google Fonts (`Poppins`)
  - `emoji-picker-element@^1/` (`cdn.jsdelivr.net`, loaded on watch pages for comments)
  - ShareThis widget (`platform-api.sharethis.com/js/sharethis.js?ver=2.0.0`)

---

## 2. WordPress CMS, Theme & Plugins

Inspected via `<meta>`, `<link>`, `/wp-content/themes/hianime/style.css`, and `/wp-json/`:

- **CMS Core**: WordPress `7.1.5` (`<meta name="generator" content="WordPress 7.1.5">`), PHP `8.2+` required by theme.
- **Active Theme**: `HiAnime` v`2.0.0` (`/wp-content/themes/hianime/`), Author: `aniwatch`, License URI: `https://otakuthemes.com/product/hianime-wordpress-theme`, Text Domain: `aniwatch`.
  - Stylesheet IDs observed: `dashicons-css`, `admin-bar-css`, `style-css`, `otakuthemes-style-css`, `quick-actions-css` (watch pages), `hianime-notifications-css`, `font-awesome-css`.
- **SEO Plugin**: **Yoast SEO v29.0** (`wordpress-seo`), generating OpenGraph/Twitter tags, Schema.org JSON-LD (`@graph` with `WebSite`, `CollectionPage`, `WebPage`, `Article`, `BreadcrumbList`), `robots.txt` (`# START YOAST BLOCK`), and 41 XML sitemaps under `/sitemap_index.xml`.
- **Cache/Optimization Plugin**: **LiteSpeed Cache** (`litespeed/v1` and `litespeed/v3` REST namespaces, `guest.vary.php`, delayed JS execution).
- **XML-RPC**: Discovery header `<link rel="EditURI" ... href="https://aniwatchtv.ro/xmlrpc.php?rsd">` is present in `<head>`.

---

## 3. LiteSpeed Cache & Delayed JS Mechanics

LiteSpeed Cache applies **Guest Mode Vary** and **Delayed JS Execution** across all HTML templates:

1. **Referrer Preservation**:
   An inline `<script data-no-optimize="1">` reads `sessionStorage.getItem("litespeed_docref")` and overrides `document.referrer` if present.
2. **Guest Mode Vary (`_lscache_vary`)**:
   An inline script checks `document.cookie` for `_lscache_vary`. If missing and `sessionStorage.getItem("litespeed_reloaded")` is unset, it issues a background `POST` to `/wp-content/plugins/litespeed-cache/guest.vary.php`.
3. **Delayed JavaScript (`type="litespeed/javascript"`)**:
   - Virtually all inline config scripts (`window.user`, `hianime_ajax`, `hianime_ep_ajax`, `hianime_comments`, `hianime_notif`) and the combined theme JS bundle (`/wp-content/litespeed/js/<hash>.js?ver=21a02`) are emitted with `type="litespeed/javascript"` (or `data:text/javascript;base64,...` stubs).
   - Theme scripts wait on the custom event **`DOMContentLiteSpeedLoaded`** instead of (or in addition to) `DOMContentLoaded`.
   - **Automation implication**: In headless browsers (Playwright/Puppeteer), LiteSpeed delayed JS **will not execute** until user interaction (`mousemove`, `wheel`, `click`, or timeout hydration) triggers LiteSpeed's loader! Without interaction, `#episodes-content` and `#servers-content` remain stuck at loading spinners. Conversely, HTTP-only clients that extract `anime_id`/`post_id` directly from SSR HTML and query `/wp-json/v1/otakuthemes/...` bypass LiteSpeed JS delay completely.
4. **Speculation Rules Prefetch**:
   Pages include `<script type="speculationrules">` (`"eagerness": "conservative"`) prefetching internal `/*` links except `/wp-*.php`, `/wp-admin/*`, `/wp-content/*`, and query-string URLs.

### Page-Specific LiteSpeed JS Bundles Observed
| Page Type | Bundle Path | Observed Size |
|---|---|---:|
| Homepage (`/`) & `/filter/` | `/wp-content/litespeed/js/9dad7af12c39eec95e2d8d8360bbe5e9.js?ver=21a02` | `225,193` bytes |
| Anime Detail (`/anime/<slug>/`) | `/wp-content/litespeed/js/670d0dea1d484662b78833cf8bc37f95.js?ver=21a02` | `241,193` bytes |
| Episode Watch (`/<slug>-episode-<n>/`) | `/wp-content/litespeed/js/da4bfd8ea2af3f49728077b93b45aa4d.js?ver=21a02` | `274,001` bytes |
| Combined CSS (all pages) | `/wp-content/litespeed/css/fad145650669000149c36750d6378376.css?ver=21a02` | — |

---

## 4. Anti-Bot, CAPTCHA & Protection Posture

- **Cloudflare Bot Gate**: **None observed** on `aniwatchtv.ro` during live Chromium browsing or standard `urllib` / `curl_cffi` HTTP GET requests (`200 OK` directly, no Turnstile / `Just a moment...` interstitial).
- **Theme-Level CAPTCHA Framework (`hiCaptcha`)**:
  Every page embeds inline JS defining `window.hiCaptcha`:
  ```js
  var hiCaptcha = {"provider":"none","siteKey":"","loginEnabled":false,"registerEnabled":false};
  ```
  The helper `hiLoadCaptchaScript()` supports swapping dynamically between Google reCAPTCHA (`recaptcha`) and Cloudflare Turnstile (`challenges.cloudflare.com/turnstile/v0/api.js?render=explicit`), meaning the site owner can flip a backend option to enforce CAPTCHA on login/registration without changing theme templates.
- **WordPress REST Nonce**: Currently `"nonce": ""` for anonymous guests in `window.user`, `hianime_ajax`, and `hianime_comments`. Public read endpoints (`episode/list`, `episode/servers`, `anime/qtip`, `search/suggestions`, `schedule/*`, `wp/v2/posts`) require no authentication or nonce.

---

## 5. Ad Networks, Popunders & Analytics

Because `aniwatchtv.ro` monetizes with popunder/redirect scripts, browser-based automation encounters aggressive UI interference:
- **Popunder script on page**: `<script type="text/javascript" src="//ma.inputcarping.com/rFn7BldsYhpQXx/140183"></script>`
- **Popup/Redirect origins observed in live browser**: Clicking `#mobile_menu` or `.server-item` spawned popups to `https://glasslynx.top` and `https://www.google.com`.
- **Ad & tracking domains observed in network/DOM**:
  - `ma.inputcarping.com`
  - `vinnyvower.cfd`, `ixil.flottenhagdenmaiming.cfd`, `cursive.whorishcropped.rest`, `tort.excuditcycle.cfd`
  - `tracking.eu.erdpeo.com`
  - `www.googletagmanager.com/gtag/js?id=G-EXJTWN3SKM` (GA4)
  - `static.cloudflareinsights.com`
  - `platform-api.sharethis.com`
- **Embed-level ad scripts**:
  - `zokoanime.video`: `//lk.butchestusker.com/rUHT96BrdJU09ShGx/157490`
  - `gogoanime.me.uk`: `https://llvpn.com/tag.min.js` (zone `11280050`)
  - `vidmoly.org`: `adblockDetector.js`, `pagead2.googlesyndication.com`
- **Console Bug on Episode Pages**: Episode HTML includes a broken relative script reference resolving to `/<episode-slug>/js/main.js`, which returns HTML and logs `Uncaught SyntaxError: Unexpected token '<'` in browser DevTools.
