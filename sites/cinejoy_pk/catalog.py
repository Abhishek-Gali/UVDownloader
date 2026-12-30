"""URL parsing, subtitle metadata lookup, and movie/TV analysis for ``cinejoy.pk``."""

from __future__ import annotations

import re
import threading
from typing import Any, Dict, List, Optional
from urllib.parse import unquote, urlencode, urlparse

from sites.base import (
    http_get_json,
    is_non_subtitle,
    merge_subtitle_entry,
    normalize_subtitle_lang_label,
)
from sites.cinejoy_pk.config import CinejoyConfig, SERVERS_API_URL, SUBS_API_BASE_URL, get_config

_WATCH_MOVIE_RE = re.compile(r"^/watch/movie/(\d+)/?$", re.I)
_MOVIE_DETAIL_RE = re.compile(r"^/movie/(\d+)(?:-[^/]*)?/?$", re.I)
_WATCH_TV_RE = re.compile(r"^/watch/tv/(\d+)/(\d+)/(\d+)/?$", re.I)
_TV_DETAIL_RE = re.compile(r"^/(?:tv|series)/(\d+)(?:-[^/]*)?/?$", re.I)
_SEARCH_RE = re.compile(r"^/search/([^/]+)/?$", re.I)
_SUB_TITLE_RE = re.compile(
    r"^(?P<title>.+?)[._\s-]+(?P<year>(?:19|20)\d{2})(?:[._\s-]+(?:en|eng|es|fr|de|pt|hi|ar|zh|ja|ko|ru|1080p|720p|2160p|web|cam|hd|bluray|brrip|x264|x265|hevc|srt|vtt)\b|[-_]\d+|$)",
    re.I,
)


def parse_cinejoy_url(url: str) -> Dict[str, Any]:
    """
    Classify a ``cinejoy.pk`` URL into structured routing fields.

    Returns a dict with ``kind`` in ``{"movie", "tv_episode", "tv_series", "search", "other"}``.
    """
    raw = (url or "").strip()
    if not raw:
        return {"kind": "other", "url": raw}

    parsed = urlparse(raw)
    path = parsed.path or "/"

    m_movie = _WATCH_MOVIE_RE.match(path) or _MOVIE_DETAIL_RE.match(path)
    if m_movie:
        tmdb_id = m_movie.group(1)
        return {
            "kind": "movie",
            "media_type": "movie",
            "tmdb_id": tmdb_id,
            "watch_path": f"/watch/movie/{tmdb_id}",
            "url": raw,
        }

    m_tv_ep = _WATCH_TV_RE.match(path)
    if m_tv_ep:
        tmdb_id, season_s, ep_s = m_tv_ep.group(1), m_tv_ep.group(2), m_tv_ep.group(3)
        return {
            "kind": "tv_episode",
            "media_type": "tv",
            "tmdb_id": tmdb_id,
            "season": int(season_s),
            "episode": int(ep_s),
            "watch_path": f"/watch/tv/{tmdb_id}/{int(season_s)}/{int(ep_s)}",
            "url": raw,
        }

    m_tv = _TV_DETAIL_RE.match(path)
    if m_tv:
        tmdb_id = m_tv.group(1)
        return {
            "kind": "tv_series",
            "media_type": "tv",
            "tmdb_id": tmdb_id,
            "season": 1,
            "episode": 1,
            "watch_path": f"/watch/tv/{tmdb_id}/1/1",
            "url": raw,
        }

    m_search = _SEARCH_RE.match(path)
    if m_search:
        return {
            "kind": "search",
            "query": unquote(m_search.group(1)).strip(),
            "url": raw,
        }

    return {"kind": "other", "url": raw}


def fetch_servers_list(config: Optional[CinejoyConfig] = None) -> List[Dict[str, Any]]:
    """Fetch public server availability metadata from ``api2.wing.st/servers``."""
    cfg = config or get_config()
    headers = {"Referer": f"{cfg.effective_base_url}/", "Origin": cfg.effective_base_url}
    data = http_get_json(SERVERS_API_URL, headers=headers, timeout=cfg.request_timeout)
    if isinstance(data, dict) and isinstance(data.get("servers"), list):
        return [s for s in data["servers"] if isinstance(s, dict)]
    return []


def fetch_subtitles_payload(
    media_type: str,
    tmdb_id: str,
    season: Optional[int] = None,
    episode: Optional[int] = None,
    config: Optional[CinejoyConfig] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Query ``subs2.wing.st/subtitles`` for a movie or TV episode."""
    if cancel_event and cancel_event.is_set():
        return {}
    if not tmdb_id:
        return {}
    cfg = config or get_config()
    params: Dict[str, Any] = {
        "type": "tv" if media_type == "tv" else "movie",
        "tmdb": str(tmdb_id),
    }
    if params["type"] == "tv" and season is not None and episode is not None:
        params["season"] = int(season)
        params["episode"] = int(episode)
    url = f"{SUBS_API_BASE_URL}/subtitles?{urlencode(params)}"
    headers = {"Referer": f"{cfg.effective_base_url}/", "Origin": cfg.effective_base_url}
    data = http_get_json(url, headers=headers, timeout=cfg.request_timeout)
    return data if isinstance(data, dict) else {}


def derive_title_from_subtitles(payload: Dict[str, Any], fallback: str = "") -> str:
    """
    Extract a clean human-readable title (e.g. ``"Jumanji Open World (2026)"``)
    from ``subs2.wing.st`` subtitle ``display`` filenames without needing a TMDB key.
    """
    subs = payload.get("subtitles") if isinstance(payload, dict) else None
    if not isinstance(subs, list):
        return fallback
    for entry in subs:
        if not isinstance(entry, dict):
            continue
        disp = str(entry.get("display") or "").strip()
        if not disp:
            continue
        stem = re.sub(r"\.(?:srt|vtt|ass|ssa)$", "", disp, flags=re.I)
        m = _SUB_TITLE_RE.match(stem)
        if m:
            raw_title = re.sub(r"[._]+", " ", m.group("title")).strip(" -_")
            year = m.group("year").strip()
            if raw_title and len(raw_title) >= 2:
                return f"{raw_title} ({year})"
    return fallback


def extract_subtitles_from_payload(
    payload: Dict[str, Any],
    max_per_language: int = 1,
) -> List[Dict[str, Any]]:
    """
    Convert ``subs2.wing.st`` JSON into deduplicated subtitle entries matching
    the ``ResolvedStream.subtitles`` format, prioritizing English first.
    """
    subs = payload.get("subtitles") if isinstance(payload, dict) else None
    if not isinstance(subs, list):
        return []

    out: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}

    def _sort_key(item: Dict[str, Any]) -> tuple:
        lang = str(item.get("language") or "").lower()
        disp = str(item.get("display") or "").lower()
        is_en = 0 if lang.startswith("en") else 1
        is_cam = 1 if "cam" in disp else 0
        return (is_en, is_cam, lang)

    valid_items = [s for s in subs if isinstance(s, dict) and str(s.get("url") or "").startswith("http")]
    for entry in sorted(valid_items, key=_sort_key):
        sub_url = str(entry.get("url") or "").strip()
        lang_code = str(entry.get("language") or "und").strip().lower()
        disp = str(entry.get("display") or "").strip()
        if is_non_subtitle(sub_url) or is_non_subtitle(disp):
            continue
        if counts.get(lang_code, 0) >= max_per_language:
            continue
        lang, label = normalize_subtitle_lang_label(url=sub_url, raw_lang=lang_code)
        merge_subtitle_entry(
            out,
            {
                "url": sub_url,
                "lang": lang,
                "label": label,
                "default": lang == "en" and counts.get(lang_code, 0) == 0,
            },
        )
        counts[lang_code] = counts.get(lang_code, 0) + 1
    return out


def clean_page_title(raw_title: str, fallback: str = "") -> str:
    """Strip the trailing ``" - Cinejoy"`` suffix from document titles."""
    cleaned = (raw_title or "").strip()
    cleaned = re.sub(r"\s*[-|·]\s*Cinejoy\s*$", "", cleaned, flags=re.I).strip()
    if not cleaned or cleaned.lower() in ("cinejoy", "watch movie", "watch tv"):
        return fallback
    return cleaned
