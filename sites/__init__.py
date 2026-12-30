"""
Pluggable site adapter package for Universal Video Downloader.

Provides the shared ``SiteAdapter`` / ``SiteRegistry`` contract and auto-registers
built-in adapters such as ``aniwatchtv_ro``.
"""

from sites.base import (
    DEFAULT_CHROME_USER_AGENT,
    EpisodeInfo,
    HttpResponse,
    ResolvedStream,
    SeasonData,
    SeriesAnalysis,
    ServerOption,
    SiteAdapter,
    SiteHealth,
    SiteRegistry,
    detect_non_brave_channel,
    extract_subtitles_from_m3u8,
    get_token_ip_version,
    http_get,
    http_get_json,
    is_non_subtitle,
    make_soup,
    merge_subtitle_entry,
    normalize_subtitle_lang_label,
    origin_from_url,
    origin_referer_from_url,
    resolve_doh_ip,
    sanitize_headers,
    sanitize_user_agent,
)
from sites.watcher import SubscriptionWatcher
from sites.aniwatchtv_ro.adapter import AniwatchTvRoAdapter
from sites.cinejoy_pk.adapter import CinejoyPkAdapter

SiteRegistry.register(AniwatchTvRoAdapter(), replace=False)
SiteRegistry.register(CinejoyPkAdapter(), replace=False)

__all__ = [
    "DEFAULT_CHROME_USER_AGENT",
    "EpisodeInfo",
    "HttpResponse",
    "ResolvedStream",
    "SeasonData",
    "SeriesAnalysis",
    "ServerOption",
    "SiteAdapter",
    "SiteHealth",
    "SiteRegistry",
    "SubscriptionWatcher",
    "AniwatchTvRoAdapter",
    "CinejoyPkAdapter",
    "detect_non_brave_channel",
    "extract_subtitles_from_m3u8",
    "get_token_ip_version",
    "http_get",
    "http_get_json",
    "is_non_subtitle",
    "make_soup",
    "merge_subtitle_entry",
    "normalize_subtitle_lang_label",
    "origin_from_url",
    "origin_referer_from_url",
    "resolve_doh_ip",
    "sanitize_headers",
    "sanitize_user_agent",
]
