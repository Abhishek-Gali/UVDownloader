"""
Catalog discovery, metadata parsing, SSR ID extraction, schedule polling, and
release-feed helpers for ``aniwatchtv.ro`` (WordPress + HiAnime v2.0.0 theme).
"""

from __future__ import annotations

import html as html_lib
import re
import sys
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote_plus, urljoin, urlparse

from sites.base import EpisodeInfo, http_get, http_get_json, make_soup, resolve_doh_ip
from sites.aniwatchtv_ro.config import AniwatchConfig, get_config

# Episode watch slug pattern handling WordPress collision suffixes like '-episode-1-2/'
_EPISODE_WATCH_PATH_RE = re.compile(
    r"^/(?P<series_slug>.+?)-episode-(?P<ep>\d+)(?:-(?P<dup>\d+))?/?$",
    re.I,
)
_ANIME_DETAIL_PATH_RE = re.compile(r"^/anime/(?P<anime_slug>[^/]+)/?$", re.I)
_ANIME_PAGINATED_PATH_RE = re.compile(r"^/anime/page/\d+/?$", re.I)

_SEASON_TITLE_RE = re.compile(
    r"(?:\bseason\s*(\d+)|(\d+)(?:st|nd|rd|th)\s+season\b)",
    re.I,
)
_STRIP_SEASON_SUFFIX_RE = re.compile(
    r"\s*(?:[-–—:|]\s*)?(?:"
    r"season\s+\d+|"
    r"\d+(?:st|nd|rd|th)\s+season|"
    r"part\s+\d+|"
    r"cour\s+\d+|"
    r"\bfinal\s+season\b"
    r").*$",
    re.I,
)


def _clean_text(value: Optional[str]) -> str:
    """Unescape HTML entities and collapse redundant whitespace."""
    if not value:
        return ""
    return re.sub(r"\s+", " ", html_lib.unescape(str(value))).strip()


def _parse_int(value: Optional[str]) -> Optional[int]:
    """Extract first integer from a string, returning None if absent."""
    if not value:
        return None
    m = re.search(r"(\d+)", str(value))
    return int(m.group(1)) if m else None


def parse_aniwatch_url(url: str) -> Dict[str, Any]:
    """
    Classify an ``aniwatchtv.ro`` URL into ``anime_detail``, ``episode_watch``,
    ``listing``, or ``other`` without misreading WordPress ``-episode-1-2/``
    collision suffixes as episode 2.
    """
    info: Dict[str, Any] = {
        "kind": "other",
        "url": url,
        "path": "",
        "anime_slug": None,
        "series_slug": None,
        "episode_number": None,
        "duplicate_suffix": None,
    }
    if not url or not isinstance(url, str):
        return info

    parsed = urlparse(url.strip())
    path = parsed.path or "/"
    info["path"] = path

    if path in ("/", "/home/", "/home") or _ANIME_PAGINATED_PATH_RE.match(path) or path.rstrip("/") == "/anime":
        info["kind"] = "listing"
        return info

    m_anime = _ANIME_DETAIL_PATH_RE.match(path)
    if m_anime:
        slug = m_anime.group("anime_slug")
        if slug.lower() not in ("page", "feed"):
            info["kind"] = "anime_detail"
            info["anime_slug"] = slug
            return info

    m_ep = _EPISODE_WATCH_PATH_RE.match(path)
    if m_ep:
        info["kind"] = "episode_watch"
        info["series_slug"] = m_ep.group("series_slug")
        info["episode_number"] = int(m_ep.group("ep"))
        info["duplicate_suffix"] = m_ep.group("dup")
        return info

    return info


def is_soft_404_or_home(
    html_text: str,
    target_url: str,
    expected_slug: Optional[str] = None,
    final_url: Optional[str] = None,
) -> bool:
    """
    Return True when an HTTP 200 response is actually a soft-404, challenge page,
    or silent redirect back to the homepage (common for legacy/unknown routes).
    """
    if not html_text or len(html_text.strip()) < 200:
        return True

    target_parsed = urlparse(target_url or "")
    target_path = (target_parsed.path or "/").rstrip("/") or "/"
    is_target_root = target_path in ("/", "/home", "/index.html", "/index.php")

    if final_url and not is_target_root:
        final_path = (urlparse(final_url).path or "/").rstrip("/") or "/"
        if final_path in ("/", "/home", "/index.html", "/index.php"):
            return True

    # 1. Canonical URL check (supports both attribute orderings)
    canon_match = re.search(
        r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']',
        html_text,
        re.I,
    ) or re.search(
        r'<link[^>]+href=["\']([^"\']+)["\'][^>]+rel=["\']canonical["\']',
        html_text,
        re.I,
    )
    if canon_match and not is_target_root:
        canon_url = html_lib.unescape(canon_match.group(1).strip())
        canon_path = (urlparse(canon_url).path or "/").rstrip("/") or "/"
        if canon_path in ("/", "/home", "/index.html", "/index.php"):
            return True
        if expected_slug and expected_slug.lower().strip("/") not in canon_url.lower():
            return True

    # 2. OpenGraph URL check
    og_match = re.search(
        r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\']([^"\']+)["\']',
        html_text,
        re.I,
    ) or re.search(
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:url["\']',
        html_text,
        re.I,
    )
    if og_match and not is_target_root:
        og_url = html_lib.unescape(og_match.group(1).strip())
        og_path = (urlparse(og_url).path or "/").rstrip("/") or "/"
        if og_path in ("/", "/home", "/index.html", "/index.php"):
            return True
        if expected_slug and expected_slug.lower().strip("/") not in og_url.lower():
            return True

    # 3. Title tag check
    title_match = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.I | re.S)
    if title_match:
        title_low = _clean_text(title_match.group(1)).lower()
        if (
            any(
                err in title_low
                for err in (
                    "404",
                    "not found",
                    "page not found",
                    "oops",
                    "quick check",
                    "just a moment",
                    "attention required",
                )
            )
            or re.search(r"\berror\b", title_low)
        ):
            return True

    # 4. WordPress homepage body class without ani_detail on a non-root target
    if not is_target_root:
        body_m = re.search(r"<body\b[^>]*class=[\"']([^\"']+)[\"']", html_text, re.I)
        if body_m:
            body_classes = set(body_m.group(1).lower().split())
            if ("home" in body_classes or "error404" in body_classes) and 'id="ani_detail"' not in html_text and "id='ani_detail'" not in html_text:
                return True

    return False


def extract_ids_from_html(
    html_text: str,
    page_url: str = "",
) -> Tuple[Optional[str], Optional[str]]:
    """
    Extract ``(anime_id, post_id)`` directly from SSR HTML without launching
    a browser.

    Note: ``<link rel='shortlink' href='.../?p=ID'>`` encodes ``anime_id`` on
    ``/anime/<slug>/`` detail pages, but encodes the episode's ``post_id`` on
    ``/<slug>-episode-<n>/`` watch pages.
    """
    if not html_text:
        return None, None

    url_info = parse_aniwatch_url(page_url)
    is_anime_detail = url_info["kind"] == "anime_detail"
    is_episode_watch = url_info["kind"] == "episode_watch"

    anime_id: Optional[str] = None
    post_id: Optional[str] = None

    # --- Explicit anime_id markers (priority order from research 03) ---
    m_meta = re.search(
        r'<meta[^>]+name=["\']hi-anime-id["\'][^>]+content=["\'](\d+)["\']',
        html_text,
        re.I,
    ) or re.search(
        r'<meta[^>]+content=["\'](\d+)["\'][^>]+name=["\']hi-anime-id["\']',
        html_text,
        re.I,
    )
    if m_meta:
        anime_id = m_meta.group(1)

    if not anime_id:
        m_ani = re.search(r'id=["\']ani_detail["\'][^>]*\bdata-anime-id=["\'](\d+)["\']', html_text, re.I) or re.search(
            r'\bdata-anime-id=["\'](\d+)["\'][^>]*id=["\']ani_detail["\']', html_text, re.I
        )
        if m_ani:
            anime_id = m_ani.group(1)

    if not anime_id:
        m_anis = re.search(
            r'class=["\'][^"\']*\banis-content\b[^"\']*["\'][^>]*\bdata-anime-id=["\'](\d+)["\']',
            html_text,
            re.I,
        )
        if m_anis:
            anime_id = m_anis.group(1)

    if not anime_id:
        m_wl = re.search(
            r'class=["\'][^"\']*\bwl-item\b[^"\']*["\'][^>]*\bdata-animeid=["\'](\d+)["\']',
            html_text,
            re.I,
        ) or re.search(r'\bdata-animeid=["\'](\d+)["\']', html_text, re.I)
        if m_wl:
            anime_id = m_wl.group(1)

    m_comments_block = re.search(r"hianime_comments\s*=\s*(\{.*?\})\s*;", html_text, re.S)
    comments_json = m_comments_block.group(1) if m_comments_block else ""
    if not anime_id and comments_json:
        m_ca = re.search(r'"anime_id"\s*:\s*"?(\d+)"?', comments_json)
        if m_ca:
            anime_id = m_ca.group(1)

    m_views_block = re.search(r"views/track[^\{]*(\{[^\}]+\})", html_text, re.I | re.S)
    views_json = m_views_block.group(1) if m_views_block else ""
    if not anime_id and views_json:
        m_va = re.search(r'"anime_id"\s*:\s*"?(\d+)"?', views_json)
        if m_va:
            anime_id = m_va.group(1)

    if not anime_id:
        m_vote = re.search(r'class=["\'][^"\']*\bbtn-vote\b[^"\']*["\'][^>]*\bdata-id=["\'](\d+)["\']', html_text, re.I)
        if m_vote:
            anime_id = m_vote.group(1)

    # --- Explicit episode post_id markers ---
    m_ani_ep = re.search(r'id=["\']ani_detail["\'][^>]*\bdata-id=["\'](\d+)["\']', html_text, re.I) or re.search(
        r'\bdata-id=["\'](\d+)["\'][^>]*id=["\']ani_detail["\']', html_text, re.I
    )
    if m_ani_ep:
        post_id = m_ani_ep.group(1)

    if not post_id:
        m_alt = re.search(
            r'<link[^>]+rel=["\']alternate["\'][^>]+href=["\'][^"\']*/wp-json/wp/v2/posts/(\d+)["\']',
            html_text,
            re.I,
        ) or re.search(
            r'<link[^>]+href=["\'][^"\']*/wp-json/wp/v2/posts/(\d+)["\'][^>]+rel=["\']alternate["\']',
            html_text,
            re.I,
        )
        if m_alt:
            post_id = m_alt.group(1)

    if not post_id and comments_json:
        m_cp = re.search(r'"post_id"\s*:\s*"?(\d+)"?', comments_json)
        if m_cp:
            post_id = m_cp.group(1)

    # --- shortlink disambiguation ---
    m_short = re.search(
        r'<link[^>]+rel=["\']shortlink["\'][^>]+href=["\'][^"\']*[?&]p=(\d+)["\']',
        html_text,
        re.I,
    ) or re.search(
        r'<link[^>]+href=["\'][^"\']*[?&]p=(\d+)["\'][^>]+rel=["\']shortlink["\']',
        html_text,
        re.I,
    )
    if m_short:
        short_id = m_short.group(1)
        if is_anime_detail or (not is_episode_watch and not post_id and not anime_id and "btn-play" in html_text):
            if not anime_id:
                anime_id = short_id
        elif not post_id:
            post_id = short_id

    if not post_id and not is_anime_detail and views_json:
        m_vp = re.search(r'"post_id"\s*:\s*"?(\d+)"?', views_json)
        if m_vp and (is_episode_watch or m_vp.group(1) != anime_id):
            post_id = m_vp.group(1)

    return anime_id, post_id


def extract_rest_url_from_html(html_text: str, config: Optional[AniwatchConfig] = None) -> str:
    """Extract custom OtakuThemes ``rest_url`` from inline page JS or fall back to config."""
    cfg = config or get_config()
    if html_text:
        m_rest = re.search(r'"rest_url"\s*:\s*"([^"]+)"', html_text)
        if m_rest:
            cand = m_rest.group(1).replace("\\/", "/").strip().rstrip("/")
            if cand.startswith(("http://", "https://")):
                return cand
    return cfg.rest_base


def fetch_html_page(
    url: str,
    config: Optional[AniwatchConfig] = None,
    referer: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[Tuple[str, str]]:
    """
    Fetch an HTML page and return ``(html_text, final_url)`` if HTTP 200 OK,
    falling back to headless Playwright when HTTP hits a Cloudflare JS challenge.
    """
    cfg = config or get_config()
    headers = cfg.build_headers(referer=referer or f"{cfg.effective_base_url}/")
    resp = http_get(url, headers=headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
    if resp and resp.status_code == 200 and resp.text:
        low = resp.text.lower()
        if "just a moment" not in low and "quick check" not in low and "attention required" not in low:
            return resp.text, resp.url

    # If HTTP hit Cloudflare JS check (403/503/interstitial), try headless Playwright if loaded
    if resp is not None and resp.status_code in (200, 403, 503):
        sd_mod = sys.modules.get("series_detector")
        pw_fetch = getattr(sd_mod, "_fetch_with_playwright", None) if sd_mod else None
        if callable(pw_fetch):
            parsed = urlparse(url)
            domain = (parsed.netloc or "").split(":")[0].lower()
            dip = resolve_doh_ip(domain)
            try:
                content = pw_fetch(url, domain, dip, {}, headers, visible=False, cancel_event=cancel_event)
                if content:
                    return content, url
            except Exception:
                pass

    return None


def search_suggestions(
    query: str,
    config: Optional[AniwatchConfig] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[Dict[str, Any]]:
    """
    Search anime series via ``/wp-json/v1/otakuthemes/search/suggestions?keyword=``.
    Returns normalized series summaries pointing to ``/anime/<slug>/`` pages.
    """
    cleaned_q = (query or "").strip()
    if not cleaned_q:
        return []
    if cancel_event and cancel_event.is_set():
        return []

    cfg = config or get_config()
    api_url = f"{cfg.rest_base}/search/suggestions?keyword={quote_plus(cleaned_q)}"
    headers = cfg.build_headers(
        referer=f"{cfg.effective_base_url}/",
        extra={"Accept": "application/json, text/plain, */*"},
    )
    payload = http_get_json(api_url, headers=headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
    if not isinstance(payload, dict):
        return []
    frag_html = payload.get("html") or ""
    if not frag_html.strip():
        return []

    soup = make_soup(frag_html)
    results: List[Dict[str, Any]] = []
    seen_urls = set()

    for anchor in soup.select("a.nav-item[href], a[href*='/anime/']"):
        raw_href = (anchor.get("href") or "").strip()
        if not raw_href or raw_href.startswith(("javascript:", "#")):
            continue
        abs_url = urljoin(cfg.effective_base_url + "/", raw_href)
        url_info = parse_aniwatch_url(abs_url)
        if url_info["kind"] != "anime_detail":
            continue
        norm_url = abs_url.split("#", 1)[0]
        if norm_url in seen_urls:
            continue
        seen_urls.add(norm_url)

        title_el = anchor.select_one(".film-name") or anchor.select_one("h3")
        title = _clean_text(title_el.get_text(" ", strip=True) if title_el else anchor.get("title") or anchor.get_text(" ", strip=True))
        jname = _clean_text(
            (title_el.get("data-jname") if title_el else "")
            or (anchor.select_one(".alias-name").get_text(" ", strip=True) if anchor.select_one(".alias-name") else "")
        )

        img_el = anchor.select_one("img")
        poster = ""
        if img_el:
            for attr in ("data-src", "data-lazy-src", "src"):
                cand = (img_el.get(attr) or "").strip()
                if cand and not cand.startswith("data:"):
                    poster = urljoin(cfg.effective_base_url + "/", cand)
                    break

        infor_el = anchor.select_one(".film-infor")
        meta_text = _clean_text(infor_el.get_text(" | ", strip=True) if infor_el else "")
        media_type = ""
        if infor_el:
            for token in re.split(r"\s*[|•·]\s*", meta_text):
                if token.upper() in ("TV", "MOVIE", "ONA", "OVA", "SPECIAL", "MUSIC", "TV SPECIAL", "TV SHORT"):
                    media_type = token
                    break

        results.append(
            {
                "site_id": "aniwatchtv_ro",
                "title": title or url_info["anime_slug"].replace("-", " ").title(),
                "jname": jname,
                "url": norm_url,
                "slug": url_info["anime_slug"],
                "poster_url": poster or None,
                "media_type": media_type,
                "meta_text": meta_text,
            }
        )

    return results


def parse_episode_list_html(
    ep_html: str,
    base_url: str,
    season_number: int = 1,
) -> List[EpisodeInfo]:
    """
    Parse ``/wp-json/v1/otakuthemes/episode/list/{anime_id}`` HTML fragment into
    an ordered list of ``EpisodeInfo`` objects, preserving exact canonical URLs
    even for WordPress duplicate-slug ``-episode-1-2/`` posts.
    """
    if not ep_html or not ep_html.strip():
        return []

    soup = make_soup(ep_html)
    episodes_by_num: Dict[int, EpisodeInfo] = {}
    root = base_url.rstrip("/") + "/"

    for anchor in soup.select("a.ep-item"):
        num_raw = anchor.get("data-number")
        ep_num = _parse_int(str(num_raw)) if num_raw is not None else None
        raw_href = (anchor.get("href") or "").strip()
        if ep_num is None or not raw_href:
            continue

        abs_url = urljoin(root, html_lib.unescape(raw_href))
        ep_id_raw = anchor.get("data-id")
        ep_id = str(ep_id_raw).strip() if ep_id_raw is not None and str(ep_id_raw).strip() else None

        name_el = anchor.select_one(".ep-name")
        title = _clean_text(
            (name_el.get_text(" ", strip=True) if name_el else "")
            or anchor.get("title")
            or (name_el.get("data-jname") if name_el else "")
        )
        if not title:
            title = f"Episode {ep_num}"

        if ep_num not in episodes_by_num:
            episodes_by_num[ep_num] = EpisodeInfo(
                number=ep_num,
                url=abs_url,
                episode_id=ep_id,
                title=title,
                season_number=season_number,
            )

    return [episodes_by_num[n] for n in sorted(episodes_by_num.keys())]


def fetch_episode_list(
    anime_id: str,
    config: Optional[AniwatchConfig] = None,
    rest_base: Optional[str] = None,
    season_number: int = 1,
    referer: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[EpisodeInfo]:
    """
    Fetch the complete episode map for ``anime_id`` in a single REST request via
    ``GET /wp-json/v1/otakuthemes/episode/list/{anime_id}``.
    """
    if not anime_id or (cancel_event and cancel_event.is_set()):
        return []
    cfg = config or get_config()
    api_root = (rest_base or cfg.rest_base).rstrip("/")
    api_url = f"{api_root}/episode/list/{str(anime_id).strip()}"
    headers = cfg.build_headers(
        referer=referer or f"{cfg.effective_base_url}/",
        extra={"Accept": "application/json, text/plain, */*"},
    )
    payload = http_get_json(api_url, headers=headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
    if not isinstance(payload, dict):
        return []
    ep_html = payload.get("html") or ""
    return parse_episode_list_html(ep_html, cfg.effective_base_url, season_number=season_number)


def normalize_status(raw_status: Optional[str]) -> str:
    """Map HiAnime / OtakuThemes status labels to ``completed``/``ongoing``/``upcoming``."""
    low = _clean_text(raw_status).lower()
    if not low:
        return "unknown"
    if "finished" in low or "completed" in low:
        return "completed"
    if "currently airing" in low or "airing" in low or "ongoing" in low or "releasing" in low:
        return "ongoing"
    if "not yet aired" in low or "upcoming" in low:
        return "upcoming"
    return "unknown"


def _extract_label_value_from_lines(lines: Iterable[Any]) -> Dict[str, Any]:
    """Parse ``Label: Value`` pairs across ``.pre-qtip-line`` or ``.anisc-info .item``."""
    extracted: Dict[str, Any] = {}
    for line in lines:
        head_el = line.select_one(".stick, .item-head")
        if head_el:
            key = _clean_text(head_el.get_text(" ", strip=True)).rstrip(":").lower()
            genre_links = [_clean_text(a.get_text(" ", strip=True)) for a in line.select("a")]
            val_el = line.select_one(".stick-text, .name")
            if key == "genres" and genre_links:
                extracted["genres"] = [g for g in genre_links if g]
            elif val_el:
                extracted[key] = _clean_text(val_el.get_text(" ", strip=True))
            else:
                full = _clean_text(line.get_text(" ", strip=True))
                head_txt = _clean_text(head_el.get_text(" ", strip=True))
                val = full[len(head_txt):].strip(" :") if full.lower().startswith(head_txt.lower()) else full
                if key == "genres" and val:
                    extracted["genres"] = [g.strip() for g in val.split(",") if g.strip()]
                else:
                    extracted[key] = val
        else:
            full = _clean_text(line.get_text(" ", strip=True))
            if ":" in full:
                raw_k, raw_v = full.split(":", 1)
                key = raw_k.strip().lower()
                if key == "genres":
                    extracted["genres"] = [g.strip() for g in raw_v.split(",") if g.strip()]
                else:
                    extracted[key] = raw_v.strip()
    return extracted


def parse_qtip_html(qtip_html: str, base_url: str = "") -> Dict[str, Any]:
    """
    Parse HTML returned by ``/wp-json/v1/otakuthemes/anime/qtip?animeId=...``
    into normalized status, audio counts, genres, title, and synopsis.
    """
    if not qtip_html or not qtip_html.strip():
        return {}

    soup = make_soup(qtip_html)
    title_el = soup.select_one(".pre-qtip-title")
    desc_el = soup.select_one(".pre-qtip-description")
    quality_el = soup.select_one(".tick-quality")
    sub_el = soup.select_one(".tick-sub")
    dub_el = soup.select_one(".tick-dub")
    eps_el = soup.select_one(".tick-eps")
    badge_el = soup.select_one(".badge-quality")
    btn_el = soup.select_one(".pre-qtip-button a[href]")

    kv = _extract_label_value_from_lines(soup.select(".pre-qtip-line"))
    raw_status = str(kv.get("status") or "")
    status = normalize_status(raw_status)

    detail_url = ""
    if btn_el and btn_el.get("href"):
        raw_u = btn_el.get("href").strip()
        detail_url = urljoin(base_url.rstrip("/") + "/", raw_u) if base_url else raw_u

    genres = kv.get("genres")
    if not isinstance(genres, list):
        genres = [_clean_text(a.get_text(" ", strip=True)) for a in soup.select('a[href*="/genre/"]') if a.get_text(strip=True)]

    return {
        "title": _clean_text(title_el.get_text(" ", strip=True) if title_el else ""),
        "description": _clean_text(desc_el.get_text(" ", strip=True) if desc_el else ""),
        "quality": _clean_text(quality_el.get_text(" ", strip=True) if quality_el else ""),
        "media_type": _clean_text(badge_el.get_text(" ", strip=True) if badge_el else ""),
        "sub_count": _parse_int(sub_el.get_text(" ", strip=True)) if sub_el else None,
        "dub_count": _parse_int(dub_el.get_text(" ", strip=True)) if dub_el else None,
        "eps_count": _parse_int(eps_el.get_text(" ", strip=True)) if eps_el else None,
        "japanese_title": str(kv.get("japanese") or ""),
        "synonyms": str(kv.get("synonyms") or ""),
        "aired": str(kv.get("aired") or ""),
        "raw_status": raw_status,
        "status": status,
        "genres": genres or [],
        "detail_url": detail_url,
    }


def fetch_anime_qtip(
    anime_id: str,
    config: Optional[AniwatchConfig] = None,
    rest_base: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Fetch series metadata via ``GET /wp-json/v1/otakuthemes/anime/qtip?animeId=``."""
    if not anime_id or (cancel_event and cancel_event.is_set()):
        return {}
    cfg = config or get_config()
    api_root = (rest_base or cfg.rest_base).rstrip("/")
    api_url = f"{api_root}/anime/qtip?animeId={str(anime_id).strip()}"
    headers = cfg.build_headers(
        referer=f"{cfg.effective_base_url}/",
        extra={"Accept": "application/json, text/plain, */*"},
    )
    payload = http_get_json(api_url, headers=headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
    if not isinstance(payload, dict):
        return {}
    return parse_qtip_html(payload.get("html") or "", base_url=cfg.effective_base_url)


def parse_anime_detail_html(html_text: str, page_url: str) -> Dict[str, Any]:
    """
    Extract title, poster URL, synopsis, counts, status, genres, and Watch Now
    CTA URL from ``/anime/<slug>/`` or ``/<slug>-episode-<n>/`` SSR HTML.
    """
    if not html_text:
        return {}

    soup = make_soup(html_text)
    root = page_url or ""

    # Title: prefer .anisc-detail h2.film-name, fall back to og:title / <title>
    title = ""
    jname = ""
    name_el = soup.select_one(".anisc-detail .film-name, h2.film-name")
    if name_el:
        title = _clean_text(name_el.get_text(" ", strip=True))
        jname = _clean_text(name_el.get("data-jname"))

    if not title:
        og_t = soup.select_one('meta[property="og:title"], meta[name="twitter:title"]')
        if og_t and og_t.get("content"):
            title = _clean_text(og_t.get("content"))
        elif soup.title and soup.title.string:
            title = _clean_text(soup.title.string)
        title = re.sub(r"^(?:Watch\s+)", "", title, flags=re.I)
        title = re.sub(r"\s*[-|•·]\s*(?:AniWatch|HiAnime|AniWatchTV).*$", "", title, flags=re.I)
        title = re.sub(r"\s+(?:Episode|Ep)\s*\d+.*$", "", title, flags=re.I)
        title = re.sub(r"\s+(?:English\s+SUB|English\s+DUB|Sub\s*&\s*Dub|SUB|DUB|Online\s+Free)\b.*$", "", title, flags=re.I).strip()

    # Poster image: prefer data-src over base64 placeholder src, fallback to og:image
    poster_url: Optional[str] = None
    for img in soup.select(".anisc-poster img.film-poster-img, .film-poster img.film-poster-img"):
        for attr in ("data-src", "data-lazy-src", "src"):
            cand = (img.get(attr) or "").strip()
            if cand and not cand.startswith("data:"):
                poster_url = urljoin(root, cand)
                break
        if poster_url:
            break
    if not poster_url:
        og_img = soup.select_one('meta[property="og:image"], meta[name="twitter:image"]')
        if og_img and og_img.get("content"):
            cand = og_img.get("content").strip()
            if cand and not cand.startswith("data:"):
                poster_url = urljoin(root, cand)

    sub_el = soup.select_one(".anisc-detail .tick-sub, .film-stats .tick-sub")
    dub_el = soup.select_one(".anisc-detail .tick-dub, .film-stats .tick-dub")
    eps_el = soup.select_one(".anisc-detail .tick-eps, .film-stats .tick-eps")
    desc_el = soup.select_one(".film-description .text, .film-description")
    play_el = soup.select_one(".film-buttons a.btn-play[href], a.btn-play[href]")

    kv = _extract_label_value_from_lines(soup.select(".anisc-info .item"))
    raw_status = str(kv.get("status") or "")
    status = normalize_status(raw_status)
    genres = kv.get("genres")
    if not isinstance(genres, list):
        genres = [
            _clean_text(a.get_text(" ", strip=True))
            for a in soup.select('.anisc-info a[href*="/genre/"]')
            if a.get_text(strip=True)
        ]

    first_ep_url = ""
    if play_el and play_el.get("href"):
        first_ep_url = urljoin(root, play_el.get("href").strip())

    return {
        "title": title,
        "jname": jname or str(kv.get("japanese") or ""),
        "poster_url": poster_url,
        "description": _clean_text(desc_el.get_text(" ", strip=True) if desc_el else ""),
        "sub_count": _parse_int(sub_el.get_text(" ", strip=True)) if sub_el else None,
        "dub_count": _parse_int(dub_el.get_text(" ", strip=True)) if dub_el else None,
        "eps_count": _parse_int(eps_el.get_text(" ", strip=True)) if eps_el else None,
        "raw_status": raw_status,
        "status": status,
        "genres": genres or [],
        "synonyms": str(kv.get("synonyms") or ""),
        "aired": str(kv.get("aired") or ""),
        "mal_score": str(kv.get("mal score") or ""),
        "first_episode_url": first_ep_url,
    }


def detect_season_number_from_title(title: str) -> int:
    """Infer season number from titles such as 'Solo Leveling Season 2' (default 1)."""
    if not title:
        return 1
    m = _SEASON_TITLE_RE.search(title)
    if m:
        val = m.group(1) or m.group(2)
        if val and val.isdigit():
            return max(1, int(val))
    return 1


def _derive_franchise_queries(title: str) -> List[str]:
    """Generate concise base-title keywords for related-arc search discovery."""
    clean = _clean_text(title)
    if not clean:
        return []

    queries: List[str] = []
    no_season = _STRIP_SEASON_SUFFIX_RE.sub("", clean).strip(" :-–—")
    if len(no_season) >= 3:
        queries.append(no_season)

    for sep in (":", " - ", " – "):
        if sep in no_season:
            prefix = no_season.split(sep, 1)[0].strip()
            if len(prefix) >= 5 and prefix not in queries:
                queries.append(prefix)
            break

    if not queries and len(clean) >= 3:
        queries.append(clean)
    return queries[:2]


def _tokenize_title(value: str) -> set:
    """Extract normalized alphanumeric word tokens (>= 3 chars) for arc matching."""
    stop = {"the", "and", "arc", "season", "part", "cour", "tv", "ova", "ona", "movie", "special"}
    return {
        tok
        for tok in re.split(r"[^a-z0-9]+", (value or "").lower())
        if len(tok) >= 3 and tok not in stop
    }


def discover_related_arcs(
    title: str,
    current_url: str = "",
    current_anime_id: Optional[str] = None,
    config: Optional[AniwatchConfig] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[Dict[str, Any]]:
    """
    Discover sibling seasons, cours, and story arcs via ``search/suggestions``.
    Because ``aniwatchtv.ro`` does not render ``.os-list`` / ``.os-item``,
    related arcs live as separate ``/anime/<slug>/`` posts.
    """
    if not title or (cancel_event and cancel_event.is_set()):
        return []

    cfg = config or get_config()
    curr_path = (urlparse(current_url).path or "").rstrip("/").lower() if current_url else ""
    queries = _derive_franchise_queries(title)
    if not queries:
        return []

    base_tokens = _tokenize_title(queries[-1]) or _tokenize_title(title)
    arcs: List[Dict[str, Any]] = []
    seen_paths = set()
    if curr_path:
        seen_paths.add(curr_path)

    for q in queries:
        if cancel_event and cancel_event.is_set():
            break
        candidates = search_suggestions(q, config=cfg, cancel_event=cancel_event)
        for item in candidates:
            cand_url = item.get("url") or ""
            cand_path = (urlparse(cand_url).path or "").rstrip("/").lower()
            if not cand_path or cand_path in seen_paths:
                continue

            cand_tokens = _tokenize_title(f"{item.get('title', '')} {item.get('jname', '')}")
            if base_tokens and not (base_tokens & cand_tokens):
                continue

            seen_paths.add(cand_path)
            arcs.append(
                {
                    "title": item.get("title") or "",
                    "jname": item.get("jname") or "",
                    "url": cand_url,
                    "slug": item.get("slug") or "",
                    "poster_url": item.get("poster_url"),
                    "media_type": item.get("media_type") or "",
                    "anime_id": None,
                    "related_to_anime_id": current_anime_id,
                }
            )

    return arcs


def _parse_schedule_html(sched_html: str, base_url: str, date_str: str) -> List[Dict[str, Any]]:
    """Parse ``schedule/day`` or ``schedule/widget`` HTML into structured rows."""
    if not sched_html or not sched_html.strip():
        return []

    soup = make_soup(sched_html)
    root = base_url.rstrip("/") + "/"
    entries: List[Dict[str, Any]] = []
    seen = set()

    selectors = "li, .ts-item, .tsk-item, a.tsk-link, .schedule-item"
    candidates = soup.select(selectors)
    if not candidates:
        candidates = soup.select("a[href]")

    for node in candidates:
        link = node if node.name == "a" else node.select_one("a[href]")
        if not link or not link.get("href"):
            continue
        href = link.get("href").strip()
        if not href or href.startswith(("javascript:", "#")):
            continue
        abs_url = urljoin(root, href)

        time_el = node.select_one(".time")
        title_el = node.select_one(".film-name, .dynamic-name, .name")
        ep_el = node.select_one(".btn-play, .ep, .episode")

        time_str = _clean_text(time_el.get_text(" ", strip=True) if time_el else "")
        title = _clean_text(title_el.get_text(" ", strip=True) if title_el else link.get("title") or link.get_text(" ", strip=True))
        jname = _clean_text(title_el.get("data-jname") if title_el else "")
        ep_text = _clean_text(ep_el.get_text(" ", strip=True) if ep_el else "")
        if not title:
            continue

        dedup_key = (abs_url, time_str, ep_text)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        entries.append(
            {
                "date": date_str,
                "time": time_str,
                "title": title,
                "jname": jname,
                "episode": ep_text,
                "episode_number": _parse_int(ep_text),
                "url": abs_url,
            }
        )

    return entries


def fetch_schedule(
    date_str: Optional[str] = None,
    tz_offset: int = -330,
    config: Optional[AniwatchConfig] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[Dict[str, Any]]:
    """
    Fetch airing schedule via ``/wp-json/v1/otakuthemes/schedule/day`` with
    fallback to ``schedule/widget``. ``tz_offset`` follows JS ``getTimezoneOffset()``
    (e.g. ``-330`` for UTC+05:30).
    """
    if cancel_event and cancel_event.is_set():
        return []

    cfg = config or get_config()
    if not date_str:
        tz = timezone(timedelta(minutes=-int(tz_offset)))
        eff_date = datetime.now(tz).strftime("%Y-%m-%d")
    else:
        eff_date = date_str.strip()

    headers = cfg.build_headers(
        referer=f"{cfg.effective_base_url}/",
        extra={"Accept": "application/json, text/plain, */*"},
    )

    day_url = f"{cfg.rest_base}/schedule/day?tzOffset={int(tz_offset)}&date={quote_plus(eff_date)}"
    payload = http_get_json(day_url, headers=headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
    if isinstance(payload, dict) and payload.get("html"):
        parsed = _parse_schedule_html(payload["html"], cfg.effective_base_url, eff_date)
        if parsed:
            return parsed

    widget_url = f"{cfg.rest_base}/schedule/widget?tzOffset={int(tz_offset)}"
    w_payload = http_get_json(widget_url, headers=headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
    if isinstance(w_payload, dict) and w_payload.get("html"):
        return _parse_schedule_html(w_payload["html"], cfg.effective_base_url, eff_date)

    return []


def fetch_recent_posts(
    per_page: int = 20,
    page: int = 1,
    search: Optional[str] = None,
    config: Optional[AniwatchConfig] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[Dict[str, Any]]:
    """
    Poll standard WordPress REST ``/wp-json/wp/v2/posts`` for recent episode posts.
    Returns normalized dicts containing ``post_id`` so callers can query
    ``episode/servers`` without fetching HTML.
    """
    if cancel_event and cancel_event.is_set():
        return []

    cfg = config or get_config()
    api_url = f"{cfg.wp_v2_base}/posts?per_page={int(per_page)}&page={int(page)}&orderby=date&order=desc"
    if search:
        api_url += f"&search={quote_plus(search.strip())}"

    headers = cfg.build_headers(
        referer=f"{cfg.effective_base_url}/",
        extra={"Accept": "application/json, text/plain, */*"},
    )
    payload = http_get_json(api_url, headers=headers, timeout=cfg.http_timeout, cancel_event=cancel_event)
    if not isinstance(payload, list):
        return []

    items: List[Dict[str, Any]] = []
    for row in payload:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        title_obj = row.get("title")
        raw_title = title_obj.get("rendered") if isinstance(title_obj, dict) else str(title_obj or "")
        items.append(
            {
                "post_id": str(row["id"]),
                "slug": str(row.get("slug") or ""),
                "url": str(row.get("link") or ""),
                "date": str(row.get("date_gmt") or row.get("date") or ""),
                "title": _clean_text(raw_title),
            }
        )
    return items


def fetch_rss_feed(
    feed_path: str = "/feed/",
    config: Optional[AniwatchConfig] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[Dict[str, Any]]:
    """Poll RSS 2.0 XML feed (``/feed/`` or ``/anime/feed/``) for latest items."""
    if cancel_event and cancel_event.is_set():
        return []

    cfg = config or get_config()
    target = urljoin(cfg.effective_base_url + "/", feed_path.lstrip("/"))
    resp = http_get(target, headers=cfg.build_headers(), timeout=cfg.http_timeout, cancel_event=cancel_event)
    if not resp or resp.status_code != 200 or not resp.text:
        return []

    # Strip any DOCTYPE declaration defensively before XML parsing
    clean_xml = re.sub(r"<!DOCTYPE[^>]*>", "", resp.text, flags=re.I)
    try:
        root = ET.fromstring(clean_xml)
    except ET.ParseError:
        return []

    items: List[Dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = _clean_text(item.findtext("title"))
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        guid = (item.findtext("guid") or "").strip()
        if link or title:
            items.append(
                {
                    "title": title,
                    "url": link,
                    "pub_date": pub_date,
                    "guid": guid,
                }
            )
    return items


def check_new_episodes(
    anime_id: str,
    known_episode_numbers: Iterable[int],
    series_url: str = "",
    config: Optional[AniwatchConfig] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[EpisodeInfo]:
    """
    Check ``episode/list/{anime_id}`` and return sorted ``EpisodeInfo`` objects
    for any episodes not yet present in ``known_episode_numbers``.
    """
    if cancel_event and cancel_event.is_set():
        return []

    cfg = config or get_config()
    eff_anime_id = str(anime_id).strip() if anime_id else ""
    if not eff_anime_id and series_url:
        fetched = fetch_html_page(series_url, config=cfg, cancel_event=cancel_event)
        if fetched:
            resolved_id, _ = extract_ids_from_html(fetched[0], fetched[1])
            eff_anime_id = resolved_id or ""

    if not eff_anime_id:
        return []

    known_set = {int(n) for n in known_episode_numbers if n is not None}
    episodes = fetch_episode_list(eff_anime_id, config=cfg, referer=series_url or None, cancel_event=cancel_event)
    return [ep for ep in episodes if ep.number not in known_set]
