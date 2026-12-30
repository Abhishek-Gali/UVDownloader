"""``CinejoyPkAdapter`` implementing ``SiteAdapter`` for ``https://cinejoy.pk/``."""

from __future__ import annotations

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
    http_get,
)
from sites.cinejoy_pk import catalog, extractor
from sites.cinejoy_pk.config import CinejoyConfig, get_config


class CinejoyPkAdapter(SiteAdapter):
    """
    Isolated ``SiteAdapter`` implementation for ``cinejoy.pk``
    (SvelteKit movie & TV portal with public unencrypted fMP4 HLS streams).
    """

    site_id: str = "cinejoy_pk"
    display_name: str = "Cinejoy (cinejoy.pk)"

    def __init__(self, config: Optional[CinejoyConfig] = None) -> None:
        self.config = config or get_config()

    @property
    def base_url(self) -> str:
        """Return active configured base URL."""
        return self.config.effective_base_url

    @property
    def domains(self) -> Sequence[str]:
        """Return normalized host list handled by this adapter."""
        return self.config.domains

    @property
    def ad_blocklist(self) -> Sequence[str]:
        """Return ad/analytics substrings aborted during Playwright extraction."""
        return self.config.ad_blocklist

    def search(self, query: str) -> List[Dict[str, Any]]:
        """
        Cinejoy search is client-side via TMDB API; return a direct link hint when
        given a numeric TMDB ID so users can jump straight to analysis.
        """
        q = (query or "").strip()
        if q.isdigit():
            return [
                {
                    "title": f"Cinejoy Movie #{q}",
                    "url": f"{self.base_url}/watch/movie/{q}",
                    "media_type": "movie",
                }
            ]
        return []

    def analyze_series(
        self,
        url_or_query: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> SeriesAnalysis:
        """Analyze a ``cinejoy.pk`` movie or TV watch URL into a ``SeriesAnalysis``."""
        raw = (url_or_query or "").strip()
        if not raw:
            raise ValueError("url_or_query must not be empty")
        if cancel_event and cancel_event.is_set():
            return SeriesAnalysis(
                site_id=self.site_id,
                url=raw,
                anime_id=None,
                title="",
                status="unknown",
                is_completed=False,
                is_ongoing=False,
                total_episodes=0,
                seasons=[],
                raw_meta={"cancelled": True},
            )

        parsed = catalog.parse_cinejoy_url(raw)
        if parsed["kind"] == "other":
            raise ValueError(
                f"Unsupported Cinejoy URL: {raw!r} "
                "(expected /watch/movie/<tmdb_id> or /watch/tv/<tmdb_id>/<season>/<episode>)"
            )
        if parsed["kind"] == "search":
            raise ValueError(
                "Please paste a direct Cinejoy movie or episode URL "
                "(e.g. https://cinejoy.pk/watch/movie/1260649)."
            )

        tmdb_id = parsed["tmdb_id"]
        media_type = parsed["media_type"]
        season_num = int(parsed.get("season") or 1)
        ep_num = int(parsed.get("episode") or 1)
        watch_url = f"{self.base_url}{parsed['watch_path']}"

        subs_payload = catalog.fetch_subtitles_payload(
            media_type=media_type,
            tmdb_id=tmdb_id,
            season=season_num if media_type == "tv" else None,
            episode=ep_num if media_type == "tv" else None,
            config=self.config,
            cancel_event=cancel_event,
        )
        default_title = f"Cinejoy Movie #{tmdb_id}" if media_type == "movie" else f"Cinejoy TV #{tmdb_id} S{season_num:02d}E{ep_num:02d}"
        title = catalog.derive_title_from_subtitles(subs_payload, fallback=default_title)

        ep_id = f"{media_type}-{tmdb_id}" if media_type == "movie" else f"tv-{tmdb_id}-s{season_num}e{ep_num}"
        episode = EpisodeInfo(
            number=ep_num if media_type == "tv" else 1,
            url=watch_url,
            episode_id=ep_id,
            title=title if media_type == "movie" else f"S{season_num:02d}E{ep_num:02d}",
            season_number=season_num,
        )
        season_title = "Movie" if media_type == "movie" else f"Season {season_num}"
        season = SeasonData(
            season_number=season_num,
            season_title=season_title,
            episodes=[episode],
            anime_id=ep_id,
            url=watch_url,
        )

        return SeriesAnalysis(
            site_id=self.site_id,
            url=watch_url,
            anime_id=ep_id,
            title=title,
            status="completed",
            is_completed=True,
            is_ongoing=False,
            total_episodes=1,
            seasons=[season],
            sub_count=len(subs_payload.get("subtitles") or []) if isinstance(subs_payload, dict) else None,
            raw_meta={
                "media_type": media_type,
                "tmdb_id": tmdb_id,
                "input_url": raw,
                "resolved_url": watch_url,
            },
        )

    def get_episode_servers(
        self,
        episode_url: str,
        episode_id: Optional[str] = None,
    ) -> List[ServerOption]:
        """Expose live Cinejoy server status entries from ``api2.wing.st/servers``."""
        del episode_id
        servers = catalog.fetch_servers_list(config=self.config)
        options: List[ServerOption] = []
        for idx, srv in enumerate(servers):
            if str(srv.get("status") or "").lower() != "ok":
                continue
            name = str(srv.get("name") or f"Server {idx + 1}")
            options.append(
                ServerOption(
                    name=name,
                    audio_type="sub",
                    embed_url=episode_url,
                    priority=idx + 1,
                )
            )
        return options

    def resolve_stream(
        self,
        episode_url: str,
        audio_pref: str = "sub",
        episode_id: Optional[str] = None,
        browser_mode: str = "auto",
        timeout: int = 40,
        custom_headers: Optional[Dict[str, str]] = None,
        cookie_file: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[ResolvedStream]:
        """Resolve a ``cinejoy.pk`` movie/episode URL into a playable HLS stream."""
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
        """Cinejoy does not expose a public unauthenticated episode-release feed."""
        del anime_id, known_episode_numbers, series_url
        return []

    def get_schedule(self, date_str: Optional[str] = None, tz_offset: int = -330) -> List[Dict[str, Any]]:
        """Cinejoy does not expose a public airing schedule endpoint."""
        del date_str, tz_offset
        return []

    def check_health(self) -> SiteHealth:
        """Probe ``cinejoy.pk`` availability and basic anti-bot posture."""
        base = self.base_url
        try:
            resp = http_get(base, timeout=self.config.request_timeout)
            low = (resp.text or "").lower()
            server = str(resp.headers.get("server") or resp.headers.get("Server") or "")
            captcha = "turnstile" if "turnstile" in low else ("ddos-guard" if "ddos-guard" in server.lower() else "none")
            reachable = 200 <= int(resp.status_code) < 400
            return SiteHealth(
                site_id=self.site_id,
                base_url=base,
                reachable=reachable,
                status_code=int(resp.status_code),
                captcha_provider=captcha,
                cache_header=server or None,
                details="SvelteKit SPA (DoH used for api.themoviedb.org)",
            )
        except Exception as exc:
            return SiteHealth(
                site_id=self.site_id,
                base_url=base,
                reachable=False,
                status_code=None,
                captcha_provider="unknown",
                cache_header=None,
                details=str(exc),
            )
