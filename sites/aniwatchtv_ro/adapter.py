"""
``AniwatchTvRoAdapter`` implementing the pluggable ``SiteAdapter`` contract for
``https://aniwatchtv.ro/``.
"""

from __future__ import annotations

import re
import threading
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sites.base import (
    EpisodeInfo,
    ResolvedStream,
    SeasonData,
    SeriesAnalysis,
    ServerOption,
    SiteAdapter,
    SiteHealth,
    get_last_http_error,
    http_get,
    http_get_json,
)
from sites.aniwatchtv_ro import catalog, extractor
from sites.aniwatchtv_ro.config import AniwatchConfig, get_config


def _cancelled_analysis(site_id: str, target: str) -> SeriesAnalysis:
    """Return an empty ``SeriesAnalysis`` placeholder when cancelled."""
    return SeriesAnalysis(
        site_id=site_id,
        url=target,
        anime_id=None,
        title="",
        status="unknown",
        is_completed=False,
        is_ongoing=False,
        total_episodes=0,
        seasons=[],
        raw_meta={"cancelled": True},
    )


class AniwatchTvRoAdapter(SiteAdapter):
    """
    Full isolated ``SiteAdapter`` implementation for ``aniwatchtv.ro``
    (WordPress 7.1.5 + HiAnime v2.0.0 + LiteSpeed Cache).
    """

    site_id: str = "aniwatchtv_ro"
    display_name: str = "AniWatchTV (aniwatchtv.ro)"

    def __init__(self, config: Optional[AniwatchConfig] = None) -> None:
        self.config = config or get_config()

    @property
    def base_url(self) -> str:
        """Return active configured base URL (supports TLD rotation)."""
        return self.config.effective_base_url

    @property
    def domains(self) -> Sequence[str]:
        """Return currently configured domain list (supports TLD rotation)."""
        return self.config.domains

    @property
    def ad_blocklist(self) -> Sequence[str]:
        """Return known popunder, ad-network, and tracker URL substrings."""
        return self.config.ad_blocklist

    def search(self, query: str) -> List[Dict[str, Any]]:
        """Search anime titles via ``/wp-json/v1/otakuthemes/search/suggestions``."""
        return catalog.search_suggestions(query, config=self.config)

    def analyze_series(
        self,
        url_or_query: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> SeriesAnalysis:
        """
        Resolve any ``/anime/<slug>/`` URL, ``/<slug>-episode-<n>/`` watch URL,
        ``-episode-1-2/`` duplicate-slug URL, or keyword query into a structured
        ``SeriesAnalysis`` using REST endpoints (zero browser launches).
        """
        raw_input = (url_or_query or "").strip()
        if not raw_input:
            raise ValueError("url_or_query must not be empty")
        if cancel_event and cancel_event.is_set():
            return _cancelled_analysis(self.site_id, raw_input)

        search_meta: Optional[Dict[str, Any]] = None
        if re.match(r"^https?://", raw_input, re.I):
            target_url = raw_input
        else:
            matches = self.search(raw_input)
            if cancel_event and cancel_event.is_set():
                return _cancelled_analysis(self.site_id, raw_input)
            if not matches:
                raise ValueError(f"No matching anime found for query: {raw_input!r}")
            low_q = raw_input.lower()
            exact = next(
                (
                    item
                    for item in matches
                    if (item.get("title") or "").lower() == low_q
                    or (item.get("jname") or "").lower() == low_q
                ),
                None,
            )
            search_meta = exact or matches[0]
            target_url = search_meta["url"]

        url_info = catalog.parse_aniwatch_url(target_url)
        fetched = catalog.fetch_html_page(target_url, config=self.config, cancel_event=cancel_event)
        if cancel_event and cancel_event.is_set():
            return _cancelled_analysis(self.site_id, target_url)
        if not fetched:
            detail = get_last_http_error()
            reason = f"{detail}; " if detail else ""
            raise RuntimeError(
                f"Failed to fetch series page: {target_url} "
                f"({reason}check ISP/VPN/Cloudflare access or try searching by title)"
            )

        html_text, final_url = fetched
        final_info = catalog.parse_aniwatch_url(final_url)
        active_info = final_info if final_info["kind"] != "other" else url_info
        expected_slug = active_info.get("anime_slug") or active_info.get("series_slug")

        if catalog.is_soft_404_or_home(html_text, target_url, expected_slug=expected_slug, final_url=final_url):
            raise ValueError(f"Target URL returned soft-404 or redirected to homepage: {target_url}")

        anime_id, post_id = catalog.extract_ids_from_html(html_text, final_url)
        if not anime_id:
            raise ValueError(f"Could not extract anime_id from SSR HTML for: {target_url}")

        rest_base = catalog.extract_rest_url_from_html(html_text, config=self.config)
        page_meta = catalog.parse_anime_detail_html(html_text, final_url)

        episodes = catalog.fetch_episode_list(
            anime_id,
            config=self.config,
            rest_base=rest_base,
            season_number=1,
            referer=final_url,
            cancel_event=cancel_event,
        )
        if cancel_event and cancel_event.is_set():
            return _cancelled_analysis(self.site_id, final_url)

        if not episodes and active_info["kind"] == "episode_watch" and post_id:
            ep_num = active_info.get("episode_number") or 1
            episodes = [
                EpisodeInfo(
                    number=ep_num,
                    url=final_url,
                    episode_id=post_id,
                    title=f"Episode {ep_num}",
                    season_number=1,
                )
            ]

        qtip_meta = catalog.fetch_anime_qtip(
            anime_id,
            config=self.config,
            rest_base=rest_base,
            cancel_event=cancel_event,
        )
        if cancel_event and cancel_event.is_set():
            return _cancelled_analysis(self.site_id, final_url)

        title = (
            qtip_meta.get("title")
            or page_meta.get("title")
            or (search_meta.get("title") if search_meta else "")
            or (expected_slug or "").replace("-", " ").title()
            or f"Anime {anime_id}"
        )

        season_num = catalog.detect_season_number_from_title(title)
        for ep in episodes:
            ep.season_number = season_num

        status = qtip_meta.get("status") or "unknown"
        if status == "unknown" and page_meta.get("status"):
            status = page_meta["status"]
        # Some airing shows carry stale "Upcoming" / "Not yet aired" metadata even after episodes drop
        if status == "upcoming" and episodes:
            status = "ongoing"

        is_completed = status == "completed"
        is_ongoing = status == "ongoing"

        poster_url = page_meta.get("poster_url") or (search_meta.get("poster_url") if search_meta else None)
        genres = qtip_meta.get("genres") or page_meta.get("genres") or []
        sub_count = qtip_meta.get("sub_count") if qtip_meta.get("sub_count") is not None else page_meta.get("sub_count")
        dub_count = qtip_meta.get("dub_count") if qtip_meta.get("dub_count") is not None else page_meta.get("dub_count")

        series_url = final_url
        if active_info["kind"] != "anime_detail":
            qtip_detail = qtip_meta.get("detail_url") or ""
            if qtip_detail and catalog.parse_aniwatch_url(qtip_detail)["kind"] == "anime_detail":
                series_url = qtip_detail
            elif active_info.get("series_slug"):
                series_url = f"{self.config.effective_base_url}/anime/{active_info['series_slug']}/"

        try:
            related_arcs = catalog.discover_related_arcs(
                title,
                current_url=series_url,
                current_anime_id=anime_id,
                config=self.config,
                cancel_event=cancel_event,
            )
        except Exception:
            related_arcs = []

        season_data = SeasonData(
            season_number=season_num,
            season_title=f"Season {season_num}",
            episodes=episodes,
            anime_id=anime_id,
            url=series_url,
        )

        raw_meta: Dict[str, Any] = {
            "input_url": raw_input,
            "resolved_url": final_url,
            "post_id": post_id,
            "rest_base": rest_base,
            "raw_status": qtip_meta.get("raw_status") or page_meta.get("raw_status") or "",
            "japanese_title": qtip_meta.get("japanese_title") or page_meta.get("jname") or "",
            "synonyms": qtip_meta.get("synonyms") or page_meta.get("synonyms") or "",
            "description": qtip_meta.get("description") or page_meta.get("description") or "",
            "media_type": qtip_meta.get("media_type") or (search_meta.get("media_type") if search_meta else "") or "",
            "quality": qtip_meta.get("quality") or "",
            "aired": qtip_meta.get("aired") or page_meta.get("aired") or "",
            "mal_score": page_meta.get("mal_score") or "",
            "reported_eps_count": qtip_meta.get("eps_count") or page_meta.get("eps_count"),
            "first_episode_url": page_meta.get("first_episode_url") or (episodes[0].url if episodes else ""),
        }

        return SeriesAnalysis(
            site_id=self.site_id,
            url=series_url,
            anime_id=anime_id,
            title=title,
            status=status,
            is_completed=is_completed,
            is_ongoing=is_ongoing,
            total_episodes=len(episodes),
            seasons=[season_data] if episodes or anime_id else [],
            poster_url=poster_url,
            genres=list(genres),
            sub_count=sub_count,
            dub_count=dub_count,
            related_arcs=related_arcs,
            raw_meta=raw_meta,
        )

    def get_episode_servers(
        self,
        episode_url: str,
        episode_id: Optional[str] = None,
    ) -> List[ServerOption]:
        """Return ranked embed servers for ``episode_url`` or ``episode_id``."""
        servers, _title = extractor.get_episode_servers(
            episode_url,
            episode_id=episode_id,
            config=self.config,
        )
        return servers

    def resolve_stream(
        self,
        episode_url: str,
        audio_pref: str = "sub",
        episode_id: Optional[str] = None,
        browser_mode: str = "auto",
        timeout: int = 35,
        custom_headers: Optional[Dict[str, str]] = None,
        cookie_file: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[ResolvedStream]:
        """Resolve an episode URL/ID into a verified ``ResolvedStream``."""
        return extractor.resolve_stream(
            episode_url=episode_url,
            audio_pref=audio_pref,
            episode_id=episode_id,
            browser_mode=browser_mode,
            timeout=timeout,
            custom_headers=custom_headers,
            cookie_file=cookie_file,
            cancel_event=cancel_event,
            config=self.config,
        )

    def check_new_episodes(
        self,
        anime_id: str,
        known_episode_numbers: Iterable[int],
        series_url: str = "",
    ) -> List[EpisodeInfo]:
        """Return any newly published episodes not in ``known_episode_numbers``."""
        return catalog.check_new_episodes(
            anime_id=anime_id,
            known_episode_numbers=known_episode_numbers,
            series_url=series_url,
            config=self.config,
        )

    def get_schedule(
        self,
        date_str: Optional[str] = None,
        tz_offset: int = -330,
    ) -> List[Dict[str, Any]]:
        """Fetch estimated airing schedule via ``schedule/day`` or ``schedule/widget``."""
        return catalog.fetch_schedule(
            date_str=date_str,
            tz_offset=tz_offset,
            config=self.config,
        )

    def check_health(self) -> SiteHealth:
        """Probe site homepage, LiteSpeed/Cloudflare cache headers, CAPTCHA config, and REST API."""
        base_url = self.config.effective_base_url
        resp = http_get(
            f"{base_url}/",
            headers=self.config.build_headers(),
            timeout=self.config.probe_timeout,
        )
        if not resp:
            return SiteHealth(
                site_id=self.site_id,
                base_url=base_url,
                reachable=False,
                status_code=None,
                captcha_provider="none",
                cache_header=None,
                details="HTTP request failed or timed out",
            )

        hdrs_low = {k.lower(): v for k, v in resp.headers.items()}
        cache_hdr = hdrs_low.get("x-litespeed-cache") or hdrs_low.get("cf-cache-status")
        captcha_provider = "none"
        m_cap = re.search(r'"provider"\s*:\s*"([^"]+)"', resp.text or "")
        if m_cap:
            captcha_provider = m_cap.group(1)

        low_body = (resp.text or "").lower()
        if any(tok in low_body for tok in ("cf-turnstile", "just a moment", "attention required")):
            if captcha_provider == "none":
                captcha_provider = "cloudflare"

        rest_ok = False
        if resp.status_code == 200:
            auth_state = http_get_json(
                f"{self.config.rest_base}/auth/state",
                headers=self.config.build_headers(referer=f"{base_url}/"),
                timeout=self.config.probe_timeout,
            )
            rest_ok = isinstance(auth_state, dict) and ("v" in auth_state or "logged_in" in auth_state)

        details_parts = [f"http={resp.status_code}"]
        if hdrs_low.get("server"):
            details_parts.append(f"server={hdrs_low['server']}")
        if hdrs_low.get("x-litespeed-cache"):
            details_parts.append(f"litespeed={hdrs_low['x-litespeed-cache']}")
        if hdrs_low.get("cf-cache-status"):
            details_parts.append(f"cf={hdrs_low['cf-cache-status']}")
        details_parts.append(f"rest_api={'ok' if rest_ok else 'unverified'}")

        reachable = resp.status_code == 200 and captcha_provider != "cloudflare"
        return SiteHealth(
            site_id=self.site_id,
            base_url=base_url,
            reachable=reachable,
            status_code=resp.status_code,
            captcha_provider=captcha_provider,
            cache_header=cache_hdr,
            details=", ".join(details_parts),
        )
