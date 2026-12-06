# 05 — Video Player & External Embed Ecosystem

`aniwatchtv.ro` does **not** host or stream `.m3u8` / `.mp4` / `.vtt` media directly. Its backend acts as a metadata and embed-pointer directory; all playback and media transport occur inside cross-origin `<iframe>` embeds.

---

## 1. Server Selection & `data-hash` Mechanics

When `/wp-json/v1/otakuthemes/episode/servers?episodeId={post_id}` returns HTML:
1. Servers are split into `.servers-sub` (`SUB:`) and `.servers-dub` (`DUB:`).
2. Each `.server-item` stores:
   - `data-type`: `"sub"` | `"dub"`
   - `data-server-name`: e.g. `"Fast Player"`, `"HD-1"`, `"HD-2"`, `"Vid Play"`, `"Vidstream-1"`, `"Vidstream-2"`, `"VidPlay-1"`
   - `data-hash`: **Unencrypted Base64 string** containing the embed URL.
3. Client JS runs `atob(serverHash)` and injects `<iframe src="..." allowfullscreen></iframe>` into `.player-frame`.

```mermaid
sequenceDiagram
    participant Host as aniwatchtv.ro Page
    participant Embed as Embed Iframe (e.g. zokoanime.video)
    participant CDN as HLS Edge CDN (e.g. hls.dramahot.top)

    Host->>Host: atob(data-hash) -> Embed URL
    Host->>Embed: Load iframe (Referer: https://aniwatchtv.ro/)
    Embed-->>Host: Player HTML + Config (window.__P or JS API)
    Embed->>CDN: GET master.m3u8 (Referer: https://zokoanime.video/, Origin: https://zokoanime.video)
    CDN-->>Embed: 200 OK (#EXTM3U multi-bitrate)
    Note over Embed,CDN: Missing Referer or Referer=aniwatchtv.ro -> 403 Forbidden
    Embed-->>Host: window.parent.postMessage({type:'watching-log', currentTime, duration})
```

---

## 2. Live Server Inventory (Observed Across Episodes)

Sampling recent episodes (`post=45006..45015`), Bleach TYBW Ep 13 (`post=15415`), and Bleach Calamity Ep 9 (`post=39327`) revealed **6 distinct embed URL patterns across 5 hosts**:

| Server Label(s) | Embed Host | Observed URL Pattern | Extraction Complexity |
|---|---|---|---|
| **Fast Player** | `zokoanime.video` | `https://zokoanime.video/stream/mal/<mal_id>/<ep>/<sub\|dub>` | **Tier 1 (SSR Zero-Browser)** — `window.__P` Base64 + XOR `"otaku-embed-v1"` |
| **HD-1** *(legacy)* | `megaplay.su` | `https://megaplay.su/embed.php?sid=<base64>` | **Tier 1 (SSR Zero-Browser)** — Inline `jwplayer(...).setup({ file: ".../index.m3u8" })` |
| **HD-2** *(legacy)* | `vidmoly.org` | `https://vidmoly.org/embed-<id>.html` | **Tier 1/2** — 71 KB HTML with JWPlayer `8.36.4`, inline `sources`/`file:` hints + adblock detector |
| **HD-1 / HD-2 / Vidstream-1 / Vidstream-2** | `megaplay.buzz` | `https://megaplay.buzz/stream/mal/<mal_id>/<ep>/<sub\|dub>`<br>`https://megaplay.buzz/stream/s-2/<ep_sid>/<sub\|dub>` (`?s=tcdn\|bcdn`)<br>`https://megaplay.buzz/videojs/stream/s-2/<ep_sid>/<sub\|dub>` | **Tier 2 (JS Execution)** — No `window.__P`; relies on `e1-player.min.js` + `app.main.js` + `getSources` XHR/fetch |
| **Vid Play** | `gogoanime.me.uk` | `https://gogoanime.me.uk/newplayer.php?mal_id=<id>&ep=<ep>&category=<sub\|dub>` | **Tier 2 (2-Hop Wrapper)** — Minimal HTML rendering `<iframe src="https://megaplay.buzz/stream/mal/...">` + `llvpn.com` ad tag |
| **VidPlay-1** | `vidtube.site` | `https://vidtube.site/stream/<base64_token>/<sub\|dub>` | **Unreliable / Dead Mirror** — Observed returning `<title>Error - MegaPlay</title>` (`3,335` bytes) |

---

## 3. Deep Dive: Each Embed Architecture

### 3.1 `zokoanime.video` (`Fast Player`) — Highest-Priority Automation Target
- **Response**: Lightweight `2,120`-byte HTML (`200 OK`), `<title>Player</title>`, scripts `/player.js?v=29` and popunder `//lk.butchestusker.com/...`.
- **Payload (`window.__P`)**:
  Base64-decoded bytes XORed cyclically with the 14-byte ASCII key `otaku-embed-v1` produce a rich JSON configuration object (verified live on `mal/41467/13/sub`):
  ```json
  {
    "download_url": "/download/mal/41467/13/sub",
    "src": "https://hls.dramahot.top/p/scxqicy/gbaamobbu0/gqr6kjef0m/jl1u5k0avuxpbw/master.m3u8?v=64e6e6819e",
    "edges": {
      "enabled": true,
      "ext": "jpg",
      "hosts": [
        {"key": "1", "base": "https://hls1.drama1.cfd"},
        {"key": "o", "base": "https://hls.dramahot.top"}
      ],
      "known": ["https://hls1.drama1.cfd", "https://hls.dramahot.top"]
    },
    "backup_src": "",
    "subtitles": [
      {
        "lang": "en",
        "label": "English",
        "default": true,
        "src": "https://hls.dramahot.top/v/scxqicy/gbaamobbu0/gqr6kjef0m/jl1u5k0avuxpbw/subs/n7cl1jflkv3bq9q9.vtt"
      }
    ],
    "poster": "",
    "sprite_vtt": "",
    "chapters": [],
    "video_id": 220935,
    "player": {
      "default_quality": "auto",
      "logo_text": "ZokoAnime",
      "forward_seconds": 10,
      "engine": "jwplayer",
      "show_download": true
    },
    "skip": {
      "intro": {"start": 122, "end": 224},
      "outro": null
    }
  }
  ```
- **Notable Features**:
  - **`edges` CDN Failover**: Exposes alternate edge base URLs (`hls1.drama1.cfd`, `hls.dramahot.top`) and notes segment extension masking (`ext: "jpg"`).
  - **Intro/Outro Skip Metadata**: Exact `skip.intro` / `skip.outro` timestamps (`start`, `end` seconds).
  - **Subtitles**: Explicit `subtitles` list with `lang`, `label`, `default`, and `.vtt` URLs.
  - **Native Download Endpoint**: Exposes `download_url` (`/download/mal/<id>/<ep>/<type>`).

### 3.2 `megaplay.buzz` (JWPlayer & Vidstack Variants)
- **HTML Structure** (`4,940` bytes on `/stream/...`, `5,119` bytes on `/videojs/stream/...`):
  - Root element: `#megaplay-player[data-id][data-realid][data-mediaid][data-fileversion]`
  - Early CDN health check: `GET https://megaplay.buzz/lib/check_domain.json?cache_burst=<ts>`
  - **XHR / Fetch Interceptor (`GetSourcesRewrite`)**: Monkeypatches `XMLHttpRequest.prototype.open` and `window.fetch` to append `?s=<tcdn|bcdn>` onto `getSources` requests, and overrides `URLSearchParams.prototype.get` to return `"yes"` for `"bypass"` when `s` is neither `tcdn` nor `bcdn`.
  - **Global `window.settings`**: Passes `time`, `autoPlay`, `playOriginalAudio`, `autoSkipIntro`, `base_url`, `type`, `cid`, `cidu`.
  - **Browser Check**: Includes hidden `.error-content` warning: *"Brave browser does not support our player. Please try with other browsers such as Chrome or Firefox."*
  - **Player Scripts**:
    - Standard path (`/stream/...`): `newclient.min.js`, `live-sync.min.js`, `jw/hls.js`, `app.main.js`, `jw_player.js`, `handle-bridge.min.js`, `ass-playback.js`, `e1-player.min.js`, `volume-booster.js`, `parent-fullscreen-bridge.min.js`.
    - Video.js/Vidstack path (`/videojs/stream/...`): `vidstack/assets/megaplay-player.js`, `e1-player.min.js`, `app.main.js`, `handle-bridge.min.js`.

### 3.3 `gogoanime.me.uk` (`Vid Play`)
- Minimal `1,082`-byte wrapper page:
  - Injects `<script>(s.dataset.zone='11280050', s.src='https://llvpn.com/tag.min.js')</script>`.
  - Renders a full-screen `<iframe src="https://megaplay.buzz/stream/mal/41467/13/sub?autostart=true" loading=lazy allowfullscreen></iframe>`.
  - Technically redundant with `megaplay.buzz` servers when `megaplay.buzz` is already listed, and adds an extra iframe hop + ad network.

### 3.4 `megaplay.su` (Legacy Direct JWPlayer)
- Seen on older posts (e.g., `post=39327`).
- `1,578`-byte HTML loading JWPlayer (`cdn.jwplayer.com/libraries/IDzF9Zmk.js`) and directly embedding the `.m3u8` inside inline `jwplayer("player-container").setup({ file: "https://megaplay.su/uploads/hls/<b64>/index.m3u8?v=..." })`.

---

## 4. Cross-Origin Header & CDN Transport Rules (Empirically Verified)

Testing `https://hls.dramahot.top/.../master.m3u8?v=64e6e6819e` (from `zokoanime.video` on Bleach Ep 13) proved strict **embed-origin Referer enforcement** on the media CDN:

| Request Headers Sent to `hls.dramahot.top` | HTTP Status | Result |
|---|---:|---|
| *(None — only User-Agent)* | **`403`** | `403 Forbidden (nginx)` |
| `Referer: https://aniwatchtv.ro/` + `Origin: https://aniwatchtv.ro` | **`403`** | `403 Forbidden (nginx)` |
| `Referer: https://zokoanime.video/` + `Origin: https://zokoanime.video` | **`200`** | `application/vnd.apple.mpegurl` (`#EXTM3U`, `1920x1080` variant) |

**Takeaway for Automation**:
Every downstream HLS manifest, key, segment (`.ts`/`.jpg`-masked segments), and `.vtt` subtitle request MUST carry the **embed iframe's origin** (`https://zokoanime.video/`, `https://megaplay.buzz/`, etc.) as `Referer` and `Origin` — **never** `https://aniwatchtv.ro/`.
