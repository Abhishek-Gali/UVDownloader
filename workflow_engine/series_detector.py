"""
Universal Series & Episode Sequence Detector
Detects episode patterns (e.g. episode-9, ep-09, /9/) in arbitrary streaming URLs,
probes for available episodes (min and max) on the website, and generates sequential
episode lists for playlist-style series downloads.
"""

import os
import re
import sys
import threading
from dataclasses import dataclass
from typing import Any, Optional, Tuple, List
from urllib.parse import urlparse, urlunparse, parse_qs

EXCLUDED_DOMAINS = {
    'youtube.com', 'youtu.be', 'vimeo.com', 'twitch.tv',
    'twitter.com', 'x.com', 'tiktok.com', 'instagram.com',
    'reddit.com', 'facebook.com', 'soundcloud.com', 'dailymotion.com'
}


@dataclass
class EpisodePattern:
    original_url: str
    current_episode: int
    padding: int
    series_title: str
    lead_path: str
    prefix: str
    suffix: str
    parsed_url: object
    query_param_key: Optional[str] = None
    query_params: Optional[dict] = None
    season_number: Optional[int] = None
    main_series_title: Optional[str] = None
    lead_without_season: Optional[str] = None
    season_match: Optional[dict] = None
    episode_urls_map: Optional[dict] = None
    has_opaque_episode_id: bool = False

    def format_url(self, episode_num: int) -> str:
        """Generate URL for a specific episode number while preserving padding and query params."""
        if self.episode_urls_map and episode_num in self.episode_urls_map:
            return self.episode_urls_map[episode_num]
        from urllib.parse import urlencode
        formatted_num = f"{episode_num:0{self.padding}d}" if self.padding > 1 else str(episode_num)
        if self.query_param_key and self.query_params is not None:
            new_qs = dict(self.query_params)
            new_qs[self.query_param_key] = [formatted_num]
            new_query = urlencode(new_qs, doseq=True)
            return urlunparse(self.parsed_url._replace(query=new_query))
        else:
            new_path = f"{self.lead_path}{self.prefix}{formatted_num}{self.suffix}"
            return urlunparse(self.parsed_url._replace(path=new_path))

    def format_season_url(self, season_num: int, episode_num: int = 1, omit_season_slug: bool = False) -> str:
        """Generate a URL for another season and episode number."""
        from urllib.parse import urlencode
        formatted_num = f"{episode_num:0{self.padding}d}" if self.padding > 1 else str(episode_num)
        if self.query_param_key and self.query_params is not None:
            new_qs = dict(self.query_params)
            new_qs[self.query_param_key] = [formatted_num]
            found_s = False
            for sk in ['s', 'season', 'sid', 's_num']:
                if sk in new_qs:
                    new_qs[sk] = [str(season_num)]
                    found_s = True
                    break
            if not found_s:
                new_qs['s'] = [str(season_num)]
            new_query = urlencode(new_qs, doseq=True)
            return urlunparse(self.parsed_url._replace(query=new_query))
        else:
            if omit_season_slug and self.lead_without_season:
                target_lead = self.lead_without_season
            elif self.season_match and self.lead_without_season is not None:
                sm = self.season_match
                if sm.get('sxe_x'):
                    s_width = len(sm.get('num', '')) if str(sm.get('num', '')).startswith('0') else 1
                    s_fmt = str(season_num).zfill(s_width)
                    new_path = f"{self.lead_without_season}{sm.get('sep', '/')}{s_fmt}{sm['sxe_x']}{formatted_num}{self.suffix}"
                    return urlunparse(self.parsed_url._replace(path=new_path))
                new_season_str = f"{sm.get('sep', '-')}{sm.get('word', 'season')}{sm.get('num_sep', '-')}{season_num}"
                target_lead = f"{self.lead_without_season}{new_season_str}"
            elif self.season_number is None and not omit_season_slug:
                target_lead = f"{self.lead_path}-season-{season_num}"
            else:
                target_lead = self.lead_path
            new_path = f"{target_lead}{self.prefix}{formatted_num}{self.suffix}"
            return urlunparse(self.parsed_url._replace(path=new_path))


@dataclass
class SeasonInfo:
    season_number: int
    season_title: str
    pattern: EpisodePattern
    min_episode: int
    max_episode: int
    episode_titles: Optional[dict] = None

    @property
    def episode_count(self) -> int:
        return max(0, self.max_episode - self.min_episode + 1)

    def get_episode_title(self, ep: int) -> str:
        if self.episode_titles and ep in self.episode_titles and self.episode_titles[ep]:
            return self.episode_titles[ep]
        return f"Episode {ep}"

    def get_episode_urls(self) -> List[Tuple[str, str]]:
        """Returns list of (url, subfolder_name) for all episodes in this season."""
        if self.pattern.episode_urls_map:
            return [
                (self.pattern.episode_urls_map[ep], self.season_title)
                for ep in sorted(self.pattern.episode_urls_map.keys())
                if self.min_episode <= ep <= self.max_episode
            ]
        return [
            (self.pattern.format_url(ep), self.season_title)
            for ep in range(self.min_episode, self.max_episode + 1)
        ]


@dataclass
class MultiSeasonSeries:
    main_title: str
    current_season_number: int
    seasons: List[SeasonInfo]
    poster_url: Optional[str] = None

    @property
    def has_multiple_seasons(self) -> bool:
        return len(self.seasons) > 1

    @property
    def total_episodes(self) -> int:
        return sum(s.episode_count for s in self.seasons)

    def get_all_episodes(self) -> List[Tuple[str, str]]:
        """Returns all episodes across all seasons with their respective season subfolder."""
        all_eps = []
        for s in self.seasons:
            all_eps.extend(s.get_episode_urls())
        return all_eps

    def get_current_season(self) -> Optional[SeasonInfo]:
        for s in self.seasons:
            if s.season_number == self.current_season_number:
                return s
        return self.seasons[0] if self.seasons else None

    def get_current_season_episodes(self) -> List[Tuple[str, str]]:
        """Returns list of (url, subfolder) for all episodes in the current season."""
        curr = self.get_current_season()
        return curr.get_episode_urls() if curr else []



# Pre-compiled regex patterns for series slug cleaning and detection
_LEAD_PREFIX_RE = re.compile(r'^(?:watch|anime|series|show|videos?|tv)[-_]', re.I)
_RANDOM_HASH_RE = re.compile(r'-(?=[a-z0-9]*[0-9])(?=[a-z0-9]*[a-z])[a-z0-9]{6,}$', re.I)
_EPISODE_MARKER_RE = re.compile(r'[-_/]+(?:episode|ep|e|season|s\d+)?[-_/]*$', re.I)
_HYPHEN_UNDERSCORE_RE = re.compile(r'[-_]+')

_SEASON_IN_PATH_RE = re.compile(
    r'(?P<sep>[-_/]+)(?P<word>season|s)(?P<num_sep>[-_/]?)(?P<num>\d+)(?=$|[-_/]|e\d+)',
    re.I
)

_EPISODE_KEYWORD_RE = re.compile(
    r'^(?P<lead>.*?)(?P<prefix>[-_/]?(?:episode|ep|e)[-_/]?)(?P<num>\d+)(?P<suffix>/|\.[a-zA-Z0-9]+|$)',
    re.I
)
_EPISODE_KEYWORD_COLLISION_RE = re.compile(
    r'^(?P<lead>.*?)(?P<prefix>[-_/]?(?:episode|ep|e)[-_/]?)(?P<num>\d+)-(?P<collision>\d+)(?P<suffix>/|\.[a-zA-Z0-9]+|$)',
    re.I
)
_EPISODE_S_X_E_RE = re.compile(
    r'^(?P<lead>.*?)(?P<sx_sep>[-_/]?)(?P<sx_num>\d+)(?P<sx_x>x)(?P<num>\d+)(?P<suffix>/|\.[a-zA-Z0-9]+|$)',
    re.I
)
_EPISODE_TRAILING_RE = re.compile(
    r'^(?P<lead>.*?)(?P<prefix>[-_/])(?P<num>\d+)(?P<suffix>/|\.[a-zA-Z0-9]+|$)',
    re.I
)


def clean_series_title(raw_slug: str) -> str:
    """Turn a URL slug like 'bleach-thousand-year-blood-war-the-calamity' or 'tv-avatar-the-last-airbender-31bsohpb' into a clean directory name."""
    if not raw_slug:
        return "Series Playlist"

    # Take the last meaningful path segment
    segments = [s for s in raw_slug.strip('/').split('/') if s]
    last_seg = segments[-1] if segments else raw_slug

    # Strip common leading path components like 'watch-', 'anime-', 'series-', 'tv-'
    slug = _LEAD_PREFIX_RE.sub('', last_seg)
    # Strip trailing random ID hash (contains letters AND digits, length >= 6, e.g. -1in1qc40, -31bsohpb)
    slug = _RANDOM_HASH_RE.sub('', slug)
    # Strip trailing episode markers or separators
    slug = _EPISODE_MARKER_RE.sub('', slug)
    # Strip common trailing tags like -online, -free, -hd, -sub, -dub
    slug = re.sub(r'[-_]+(?:online|free|hd|sub|dub|full|watch|stream|tv)(?=[-_]|$)', '', slug, flags=re.I)
    # Replace hyphens and underscores with spaces
    slug = _HYPHEN_UNDERSCORE_RE.sub(' ', slug).strip()

    # Title Case while keeping acronyms sensible
    words = [w.capitalize() if not w.isupper() else w for w in slug.split()]
    title = ' '.join(words)
    return title or "Series Playlist"


def extract_canonical_show_title(html: str) -> Optional[str]:
    """Extract official canonical series title from JSON-LD schema or OpenGraph meta tags."""
    if not html:
        return None
    import json
    # 1. JSON-LD schema
    for s in re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S):
        try:
            data = json.loads(s.strip())
            if isinstance(data, dict):
                if data.get("@type") in ("TVSeries", "Movie", "VideoObject", "Series") and data.get("name"):
                    return str(data["name"]).strip()
        except Exception:
            pass
    # 2. OpenGraph / Twitter meta title
    m_og = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:title|twitter:title)["\'][^>]+content=["\']([^"\']+)["\']', html, re.I)
    if m_og:
        raw = m_og.group(1).strip()
        cleaned = re.sub(r'^(?:Watch\s+)', '', raw, flags=re.I)
        cleaned = re.sub(r'\s+(?:TV\s+Online|Online\s+Free|Online|Free).*$', '', cleaned, flags=re.I)
        cleaned = re.sub(r'\s*[-|•·]\s*(?:FlixHub|FlixHQ|AniWatch|HiAnime|Fmovies|SolarMovie|SFlix|Cineb|Zoro).*$', '', cleaned, flags=re.I)
        cleaned = re.sub(r'\s*(?:[-|•·]\s*)?(?:Season\s+\d+\s*)?(?:Episode|Ep)\s*\d+.*$', '', cleaned, flags=re.I)
        cleaned = re.sub(r'\s+(?:English\s+SUB|English\s+DUB|Sub\s*&\s*Dub|SUB|DUB)\b.*$', '', cleaned, flags=re.I)
        if cleaned:
            return cleaned.strip()
    return None


from workflow_engine.redirect import get_site_adapter_for_url as _get_site_adapter


def _series_analysis_to_pattern_and_multi(
    analysis: Any,
    request_url: str = "",
) -> Tuple[Optional[EpisodePattern], Optional[MultiSeasonSeries]]:
    """
    Convert a sites.base.SeriesAnalysis object into (EpisodePattern, MultiSeasonSeries)
    compatible with download.py and server.py.
    """
    if analysis is None:
        return None, None
    seasons_data = list(getattr(analysis, "seasons", None) or [])
    if not seasons_data:
        return None, None

    def _norm(u: str) -> str:
        return (u or "").strip().rstrip("/").lower()

    req_norm = _norm(request_url or getattr(analysis, "url", ""))
    main_title = str(getattr(analysis, "title", None) or "Series Playlist").strip()
    season_infos: List[SeasonInfo] = []
    matched_season_num: Optional[int] = None
    matched_ep_num: Optional[int] = None

    for s_data in seasons_data:
        eps = list(getattr(s_data, "episodes", None) or [])
        s_num = int(getattr(s_data, "season_number", 1) or 1)
        s_title = str(getattr(s_data, "season_title", None) or f"Season {s_num}").strip()
        ep_urls_map: dict = {}
        ep_titles: dict = {}
        ep_ids_map: dict = {}
        local_matched_ep: Optional[int] = None

        for ep in eps:
            try:
                ep_num = int(ep.number)
            except (TypeError, ValueError):
                continue
            ep_url = str(getattr(ep, "url", "") or "").strip()
            if ep_url:
                ep_urls_map[ep_num] = ep_url
                if req_norm and _norm(ep_url) == req_norm:
                    matched_season_num = s_num
                    matched_ep_num = ep_num
                    local_matched_ep = ep_num
            ep_title = str(getattr(ep, "title", "") or "").strip()
            if ep_title and ep_title.lower() != f"episode {ep_num}":
                ep_titles[ep_num] = ep_title
            ep_id = getattr(ep, "episode_id", None)
            if ep_id is not None:
                ep_ids_map[ep_num] = str(ep_id)

        if not ep_urls_map:
            continue

        min_ep = min(ep_urls_map.keys())
        max_ep = max(ep_urls_map.keys())
        curr_ep = local_matched_ep if local_matched_ep is not None else min_ep
        rep_url = ep_urls_map.get(curr_ep) or ep_urls_map[min_ep]

        s_pat = _detect_episode_pattern_from_url(rep_url)
        if s_pat is None:
            parsed_rep = urlparse(rep_url)
            s_pat = EpisodePattern(
                original_url=rep_url,
                current_episode=curr_ep,
                padding=1,
                series_title=s_title,
                lead_path=parsed_rep.path or "/",
                prefix="",
                suffix="",
                parsed_url=parsed_rep,
                season_number=s_num,
                main_series_title=main_title,
                lead_without_season=parsed_rep.path or "/",
            )
        else:
            s_pat.original_url = rep_url
            s_pat.current_episode = curr_ep
            s_pat.season_number = s_num
            s_pat.main_series_title = main_title
            s_pat.series_title = s_title

        s_pat.episode_urls_map = ep_urls_map
        setattr(s_pat, "_episode_ids_map", ep_ids_map)

        season_infos.append(
            SeasonInfo(
                season_number=s_num,
                season_title=s_title,
                pattern=s_pat,
                min_episode=min_ep,
                max_episode=max_ep,
                episode_titles=ep_titles,
            )
        )

    if not season_infos:
        return None, None

    if matched_season_num is None:
        analysis_id = str(getattr(analysis, "anime_id", "") or "")
        for s_data, s_info in zip(seasons_data, season_infos):
            if analysis_id and str(getattr(s_data, "anime_id", "") or "") == analysis_id:
                matched_season_num = s_info.season_number
                break
            if req_norm and _norm(getattr(s_data, "url", "")) == req_norm:
                matched_season_num = s_info.season_number
                break
        if matched_season_num is None:
            matched_season_num = season_infos[0].season_number

    multi = MultiSeasonSeries(
        main_title=main_title,
        current_season_number=matched_season_num,
        seasons=season_infos,
        poster_url=getattr(analysis, "poster_url", None),
    )
    setattr(multi, "_adapter_analysis", analysis)

    for s_info in season_infos:
        setattr(s_info.pattern, "_adapter_analysis", analysis)
        setattr(s_info.pattern, "_adapter_multi", multi)

    primary_season = multi.get_current_season() or season_infos[0]
    if matched_ep_num is not None:
        primary_season.pattern.current_episode = matched_ep_num
    return primary_season.pattern, multi


def _detect_episode_pattern_from_url(url: str) -> Optional[EpisodePattern]:
    """Pure URL pattern detector (no network calls), with WordPress duplicate-slug -episode-N-2/ support."""
    if not url or not isinstance(url, str):
        return None

    try:
        parsed = urlparse(url)
    except Exception:
        return None

    # Skip known single-video or non-series platforms
    domain = (parsed.netloc or '').lower()
    if any(ex in domain for ex in EXCLUDED_DOMAINS):
        return None

    path = parsed.path or ''
    query = parsed.query or ''

    # Pattern 1: Query parameters (e.g. ?s=1&e=1, ?season=1&episode=9, ?ep=12, ?s=2)
    if query:
        from urllib.parse import parse_qs
        qs = parse_qs(query, keep_blank_values=True)
        episode_key = None
        for k in ['e', 'ep', 'episode', 'ep_num', 'ep_id', 'eid']:
            if k in qs and qs[k] and qs[k][0].isdigit():
                episode_key = k
                break

        season_key = None
        for sk in ['s', 'season', 'sid', 's_num']:
            if sk in qs and qs[sk] and qs[sk][0].isdigit():
                season_key = sk
                break

        if episode_key or season_key:
            is_opaque_id = False
            if episode_key:
                num_str = qs[episode_key][0]
                is_opaque_id = len(num_str) > 4
                current_ep = int(num_str) if not is_opaque_id else 1
                padding = len(num_str) if num_str.startswith('0') else 1
            else:
                # Season specified without episode -> default to episode 1
                episode_key = 'e'
                qs['e'] = ['1']
                current_ep = 1
                padding = 1

            season_str = ""
            season_num = None
            if season_key:
                season_num = int(qs[season_key][0])
                season_str = f" Season {season_num}"

            base_title = clean_series_title(path)
            series_title = f"{base_title}{season_str}".strip()
            return EpisodePattern(
                original_url=url,
                current_episode=current_ep,
                padding=padding,
                series_title=series_title,
                lead_path=path,
                prefix="",
                suffix="",
                parsed_url=parsed,
                query_param_key=episode_key,
                query_params=qs,
                season_number=season_num,
                main_series_title=base_title,
                lead_without_season=path,
                has_opaque_episode_id=is_opaque_id,
            )

    # Pattern 2: Explicit episode keyword in path (episode-9, ep-09, ep9, e09, or WordPress -episode-1-2/)
    m = _EPISODE_KEYWORD_RE.search(path)
    has_collision = False
    if not m:
        m = _EPISODE_KEYWORD_COLLISION_RE.search(path)
        if m:
            has_collision = True

    if not m:
        m = _EPISODE_S_X_E_RE.search(path)

    # Pattern 3: Trailing standalone sequence number in path (/watch/slug/9 or /watch/slug-9/)
    if not m:
        m = _EPISODE_TRAILING_RE.search(path)

    if not m:
        return None

    lead = m.group('lead')
    if m.re is _EPISODE_S_X_E_RE:
        prefix = f"{m.group('sx_sep')}{m.group('sx_num')}{m.group('sx_x')}"
    else:
        prefix = m.group('prefix')
    num_str = m.group('num')
    suffix = m.group('suffix')

    # Basic sanity checks: episode number shouldn't be a 6+ digit database ID or timestamp
    if len(num_str) > 4:
        return None

    try:
        current_ep = int(num_str)
    except ValueError:
        return None

    # Detect season in lead path (or directly from 1x02 notation)
    season_num = None
    lead_no_season = lead
    season_match_dict = None
    if m.re is _EPISODE_S_X_E_RE:
        season_num = int(m.group('sx_num'))
        season_match_dict = {
            'sep': m.group('sx_sep'),
            'sxe_x': m.group('sx_x'),
            'num': m.group('sx_num'),
        }
        main_title = clean_series_title(lead)
        series_title = f"{main_title} Season {season_num}"
    else:
        m_season = _SEASON_IN_PATH_RE.search(lead)
        if m_season:
            season_num = int(m_season.group('num'))
            season_match_dict = m_season.groupdict()
            lead_no_season = lead[:m_season.start()] + lead[m_season.end():]
            main_title = clean_series_title(lead_no_season)
            series_title = f"{main_title} Season {season_num}"
        else:
            main_title = clean_series_title(lead)
            series_title = main_title

    # Only pad if original string starts with '0' (e.g. '01', '09'). Normal numbers like '13' or '1' are unpadded!
    padding = len(num_str) if num_str.startswith('0') else 1

    return EpisodePattern(
        original_url=url,
        current_episode=current_ep,
        padding=padding,
        series_title=series_title,
        lead_path=lead,
        prefix=prefix,
        suffix=suffix,
        parsed_url=parsed,
        season_number=season_num,
        main_series_title=main_title,
        lead_without_season=lead_no_season,
        season_match=season_match_dict,
        episode_urls_map={current_ep: url} if has_collision else None,
    )


def detect_episode_pattern(url: str) -> Optional[EpisodePattern]:
    """
    Inspect a URL to check if it points to a numbered episode in a series
    (including duplicate-slug -episode-1-2/ URLs and registered SiteAdapter overview URLs).
    """
    direct = _detect_episode_pattern_from_url(url)
    if direct is not None:
        return direct

    # For adapter-supported series overview URLs (e.g. /anime/<slug>/), resolve via SiteAdapter
    adapter = _get_site_adapter(url)
    if adapter is not None:
        try:
            analysis = adapter.analyze_series(url)
            pat, _multi = _series_analysis_to_pattern_and_multi(analysis, request_url=url)
            if pat is not None:
                return pat
        except Exception:
            pass
    return None


import json
import tempfile

_DOH_LOCK = threading.RLock()
_COOKIE_LOCK = threading.RLock()
_NETOUT_SEASON_CACHE: dict = {}
_doh_cache: dict = {}
_domain_cookies: dict = {}
_domain_headers: dict = {}
_COOKIE_CACHE_FILE = os.path.join(tempfile.gettempdir(), "uvd_session_cookies.json")


def seed_session_from_headers(url: str, headers: Optional[dict]) -> None:
    """Seed per-domain session cookies and safe request headers from user-supplied browser headers (e.g. DevTools cURL)."""
    if not url or not headers or not isinstance(headers, dict):
        return
    domain = (urlparse(url).netloc or '').split(':')[0].lower()
    if not domain:
        return

    cookie_str = None
    safe_headers = {}
    skip_keys = {'cookie', 'host', 'content-length', 'accept-encoding', 'connection'}
    for k, v in headers.items():
        if not k or v is None:
            continue
        kl = k.strip().lower()
        if kl == 'cookie':
            cookie_str = str(v)
        elif kl not in skip_keys and not kl.startswith(':'):
            safe_headers[k.strip()] = str(v)

    with _COOKIE_LOCK:
        if cookie_str:
            dom_ck = _domain_cookies.setdefault(domain, {})
            for part in cookie_str.split(';'):
                part = part.strip()
                if '=' in part:
                    ck_name, ck_val = part.split('=', 1)
                    ck_name = ck_name.strip()
                    if ck_name:
                        dom_ck[ck_name] = ck_val.strip()
        if safe_headers:
            _domain_headers.setdefault(domain, {}).update(safe_headers)

    if cookie_str:
        _save_domain_cookies()


def _load_domain_cookies() -> None:
    """Load cached domain clearance cookies from temporary disk storage."""
    global _domain_cookies
    with _COOKIE_LOCK:
        if not _domain_cookies and os.path.exists(_COOKIE_CACHE_FILE):
            try:
                with open(_COOKIE_CACHE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        _domain_cookies.update(data)
            except Exception:
                pass


def _save_domain_cookies() -> None:
    """Persist cached domain clearance cookies atomically to temporary disk storage."""
    with _COOKIE_LOCK:
        try:
            tmp_fd, tmp_path = tempfile.mkstemp(prefix="uvd_ck_", suffix=".tmp", dir=os.path.dirname(_COOKIE_CACHE_FILE))
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                json.dump(_domain_cookies, f)
            os.replace(tmp_path, _COOKIE_CACHE_FILE)
        except Exception:
            pass


def resolve_doh_ip(domain: str) -> Optional[str]:
    """Resolve domain using Cloudflare DNS-over-HTTPS (1.1.1.1) to bypass ISP DNS blocks/blackholes."""
    if not domain:
        return None
    clean_domain = domain.split(':')[0]
    with _DOH_LOCK:
        if clean_domain in _doh_cache:
            return _doh_cache[clean_domain]
    try:
        from curl_cffi import requests as c_requests
        r = c_requests.get(
            f"https://1.1.1.1/dns-query?name={clean_domain}&type=A",
            headers={"Accept": "application/dns-json"},
            timeout=3
        )
        data = r.json()
        ips = [
            ans.get("data")
            for ans in data.get("Answer", [])
            if ans.get("type") == 1 and ans.get("data")
        ]
        if ips:
            # Prioritize 104.x over 172.67.x (Cloudflare subnets commonly reset by Indian ISPs)
            ips.sort(key=lambda ip: (0 if ip.startswith("104.") else 1, ip))
            ip = ips[0]
            with _DOH_LOCK:
                _doh_cache[clean_domain] = ip
            return ip
    except Exception:
        pass
    return None


def _detect_browser_channel() -> Optional[str]:
    """Return available Chromium channel ('chrome' or 'msedge') via browser_launcher."""
    try:
        from browser_launcher import find_browser_executable
        if find_browser_executable("chrome"):
            return "chrome"
        if find_browser_executable("edge"):
            return "msedge"
    except Exception:
        pass
    return None


def _fetch_with_playwright(
    url: str,
    domain: str,
    doh_ip: Optional[str],
    cookies: dict,
    req_headers: dict,
    visible: bool = False,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """Fetch page HTML using Playwright (headless or visible UI for user-completed checks)."""
    if cancel_event and cancel_event.is_set():
        return None
    if visible and sys.platform.startswith('linux') and not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY'):
        return None

    try:
        import importlib.util
        if importlib.util.find_spec("playwright") is None:
            return None
        from playwright.sync_api import sync_playwright
        from browser_launcher import _BROWSER_SEMAPHORE
    except Exception:
        return None

    import time
    acquired = False
    sem_deadline = time.monotonic() + 20.0
    while time.monotonic() < sem_deadline:
        if cancel_event and cancel_event.is_set():
            return None
        if _BROWSER_SEMAPHORE.acquire(timeout=0.5):
            acquired = True
            break
    if not acquired:
        return None

    try:
        with sync_playwright() as p:
            channel = _detect_browser_channel()
            launch_kwargs = {
                "headless": not visible,
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--autoplay-policy=no-user-gesture-required",
                    "--enable-features=DnsOverHttps",
                    "--dns-over-https-mode=secure",
                    "--dns-over-https-templates=https://dns.google/dns-query{?dns}"
                ]
            }
            if channel:
                launch_kwargs["channel"] = channel
            rules = []
            if doh_ip:
                rules.append(f"MAP {domain} {doh_ip}")
            for host in ["vsembed.ru", "vidsrc.fyi", "stellarconductornexus.com", "vidsrc.mov"]:
                hip = resolve_doh_ip(host)
                if hip:
                    rules.append(f"MAP {host} {hip}")
            if rules:
                launch_kwargs["args"].append(f"--host-resolver-rules={', '.join(rules)}")

            try:
                browser = p.chromium.launch(**launch_kwargs)
            except Exception:
                launch_kwargs.pop("channel", None)
                browser = p.chromium.launch(**launch_kwargs)

            try:
                ctx_kwargs = {"viewport": {"width": 1280, "height": 720}}
                ua = next((v for k, v in req_headers.items() if k.lower() == 'user-agent'), None)
                if ua:
                    ctx_kwargs["user_agent"] = ua
                context = browser.new_context(**ctx_kwargs)
                context.add_init_script("Object.defineProperty(navigator, 'webdriver', { get: () => undefined });")

                if cookies:
                    try:
                        pw_cookies = [
                            {"name": k, "value": v, "domain": domain, "path": "/"}
                            for k, v in cookies.items()
                        ]
                        context.add_cookies(pw_cookies)
                    except Exception:
                        pass

                page = context.new_page()
                page.route("**/*disable-devtool*", lambda r: r.abort())
                if visible:
                    print(f"🌐 Opening browser window for {domain} — please complete any check in the window if prompted...")
                try:
                    page.goto(url, timeout=20000, wait_until="domcontentloaded")
                except Exception:
                    pass

                interstitial_selectors = [
                    '#b', 'button:has-text("Continue")', 'a:has-text("Continue")',
                    'button:has-text("Proceed")', 'a:has-text("Proceed")',
                ]

                content = None
                max_polls = 60 if visible else 25
                for _ in range(max_polls):
                    if (cancel_event and cancel_event.is_set()) or page.is_closed():
                        break
                    page.wait_for_timeout(500)
                    if not visible:
                        try:
                            for sel in interstitial_selectors:
                                btn = page.locator(sel).first
                                if btn.is_visible(timeout=80) and btn.is_enabled(timeout=80):
                                    btn.click(force=True, timeout=500)
                                    page.wait_for_timeout(300)
                                    break
                        except Exception:
                            pass

                    try:
                        curr_title = page.title().lower()
                        if curr_title and not any(x in curr_title for x in ["quick check", "just a moment", "loading", "attention required"]):
                            try:
                                page.wait_for_selector(".ep-card, #movie-episodes a, .season-pill, .ep-item, .ssl-item, .episode-item", timeout=1500)
                            except Exception:
                                pass
                            c = page.content()
                            if len(c) > 1000 and not any(x in c.lower() for x in ["quick check", "just a moment", "attention required"]):
                                if len(c) < 55000 and ".ep-card" not in c and any(kw in c.lower() for kw in ["movie-episodes", "season-pill", "episodes"]):
                                    page.wait_for_timeout(1000)
                                    c = page.content()
                                content = c
                                break
                    except Exception:
                        pass

                # Cache domain cookies and User-Agent from browser session
                try:
                    cks = context.cookies()
                    if cks:
                        with _COOKIE_LOCK:
                            for ck in cks:
                                dom = (ck.get('domain') or '').lstrip('.') or domain
                                if ck.get('name') and ck.get('value'):
                                    _domain_cookies.setdefault(dom, {})[ck['name']] = ck['value']
                        _save_domain_cookies()
                    if content and not page.is_closed():
                        browser_ua = page.evaluate("navigator.userAgent")
                        if browser_ua and "HeadlessChrome" not in browser_ua:
                            with _COOKIE_LOCK:
                                _domain_headers.setdefault(domain, {})['User-Agent'] = browser_ua
                except Exception:
                    pass

                return content
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception:
        return None
    finally:
        _BROWSER_SEMAPHORE.release()


def fetch_page_html(
    url: str,
    timeout: float = 15.0,
    allow_visible: bool = False,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """Fetch webpage HTML using curl_cffi with DoH resolution and cookie caching, falling back to headless Playwright."""
    if cancel_event and cancel_event.is_set():
        return None
    _load_domain_cookies()
    domain = (urlparse(url).netloc or '').split(':')[0].lower()
    doh_ip = resolve_doh_ip(domain)
    curl_opts = {}
    if doh_ip:
        from curl_cffi.curl import CurlOpt
        curl_opts[CurlOpt.RESOLVE] = [f"{domain}:443:{doh_ip}"]

    # 1. Fast attempt with curl_cffi using cached cookies & user-supplied headers
    with _COOKIE_LOCK:
        cookies = dict(_domain_cookies.get(domain, {}))
        req_headers = dict(_domain_headers.get(domain, {}))
    for _ in range(2):
        if cancel_event and cancel_event.is_set():
            return None
        try:
            from curl_cffi import requests as c_requests
            r = c_requests.get(
                url,
                impersonate="chrome",
                timeout=timeout,
                cookies=cookies,
                headers=req_headers or None,
                curl_options=curl_opts
            )
            if r.status_code == 200 and len(r.text) > 1000:
                t_lower = r.text.lower()
                if "quick check" not in t_lower and "just a moment" not in t_lower and "attention required" not in t_lower:
                    if hasattr(r, 'cookies') and r.cookies:
                        try:
                            with _COOKIE_LOCK:
                                _domain_cookies.setdefault(domain, {}).update(r.cookies.get_dict())
                            _save_domain_cookies()
                        except Exception:
                            pass
                    return r.text
        except Exception:
            pass

    if cancel_event and cancel_event.is_set():
        return None

    # 2. Headless Playwright fallback (only open visible browser if explicitly allowed)
    content = _fetch_with_playwright(
        url, domain, doh_ip, cookies, req_headers, visible=False, cancel_event=cancel_event
    )
    if content or not allow_visible:
        return content
    return _fetch_with_playwright(
        url, domain, doh_ip, cookies, req_headers, visible=True, cancel_event=cancel_event
    )


def is_soft_404_or_home(html: str, target_url: str, pattern: Optional[EpisodePattern] = None) -> bool:
    """
    Check if an HTTP 200 response is actually a soft-404, homepage fallback, or generic error page.
    """
    if not html:
        return True

    slug = ""
    series_title = ""
    if pattern:
        series_title = pattern.series_title
        segments = [s for s in pattern.lead_path.strip('/').split('/') if s]
        slug = segments[-1] if segments else ""

    # 1. Canonical URL check
    canon_match = re.search(r'<link[^>]+rel=[\'"]canonical[\'"][^>]+href=[\'"]([^\'"]+)[\'"]', html, re.I)
    if not canon_match:
        canon_match = re.search(r'<link[^>]+href=[\'"]([^\'"]+)[\'"][^>]+rel=[\'"]canonical[\'"]', html, re.I)
    if canon_match:
        canon_url = canon_match.group(1).strip()
        parsed_c = urlparse(canon_url)
        if parsed_c.path in ("", "/", "/index.html", "/index.php"):
            return True
        if slug and slug.lower() not in canon_url.lower():
            return True

    # 2. OpenGraph URL check
    og_url_match = re.search(r'<meta[^>]+property=[\'"]og:url[\'"][^>]+content=[\'"]([^\'"]+)[\'"]', html, re.I)
    if og_url_match:
        og_url = og_url_match.group(1).strip()
        parsed_og = urlparse(og_url)
        if parsed_og.path in ("", "/", "/index.html", "/index.php"):
            return True
        if slug and slug.lower() not in og_url.lower():
            return True

    # 3. Title tag check
    title_match = re.search(r'<title>(.*?)</title>', html, re.I | re.S)
    if title_match:
        title = title_match.group(1).strip().lower()
        if (
            any(err in title for err in ["404", "not found", "page not found", "oops", "quick check", "just a moment", "attention required"])
            or re.search(r'\berror\b', title)
        ):
            return True
        if series_title:
            words = [
                w.lower() for w in re.split(r'[^a-zA-Z0-9]+', series_title)
                if len(w) >= 3 and w.lower() not in {"the", "and", "part", "season", "series", "watch", "online", "anime", "free", "sub", "dub", "hd"}
            ]
            if words and not any(w in title for w in words):
                return True

    return False


def extract_seasons_from_page_content(html: str, pattern: EpisodePattern) -> List[int]:
    """
    Extract all season numbers present on the webpage HTML.
    Supports query parameters (?s=1, ?season=2), season navigation links/pills/buttons,
    and path-based season slugs.
    """
    if not html:
        return [pattern.season_number] if pattern.season_number else [1]

    import html as html_lib
    unescaped = html_lib.unescape(html)
    found = set()

    domain = (pattern.parsed_url.netloc or '').lower() if pattern and pattern.parsed_url else ''
    if any(k in domain for k in ('netout', 'vidout', 'watchout')):
        series_id = None
        m_id = re.search(r'(?:watch/)?tv/(\d+)', pattern.lead_path or pattern.original_url, re.I)
        if m_id:
            series_id = m_id.group(1)
        elif pattern.query_params and 'tv' in pattern.query_params:
            series_id = pattern.query_params['tv'][0]
        if series_id:
            try:
                import urllib.request, json
                for tmdb_u in [f'https://db.wecollege.net/3/tv/{series_id}', f'https://api.cinewave.qzz.io/api/tmdb?path=/tv/{series_id}']:
                    try:
                        req = urllib.request.Request(tmdb_u, headers={'User-Agent': 'Mozilla/5.0'})
                        with urllib.request.urlopen(req, timeout=4) as r:
                            data = json.loads(r.read().decode('utf-8'))
                            for s in data.get('seasons', []):
                                s_num = s.get('season_number', 0)
                                if s_num > 0:
                                    found.add(s_num)
                            if found:
                                return sorted(list(found))
                    except Exception:
                        pass
            except Exception:
                pass

    # 1. Query parameters in href or data attributes matching series
    for m in re.findall(r'[?&](?:s|season|sid|s_num)=(\d+)', unescaped, re.I):
        try:
            s = int(m)
            if 1 <= s <= 100:
                found.add(s)
        except ValueError:
            pass

    # 2. Season pills, buttons, tabs, options
    for m in re.findall(r'(?:title|aria-label|data-season|data-s)=["\'](?:Season\s*)?(\d+)["\']', unescaped, re.I):
        try:
            s = int(m)
            if 1 <= s <= 100:
                found.add(s)
        except ValueError:
            pass

    for m in re.findall(r'class=["\'][^"\']*(?:season|pill|tab|select)[^"\']*["\'][^>]*>\s*(?:Season\s*|S)(\d+)', unescaped, re.I):
        try:
            s = int(m)
            if 1 <= s <= 100:
                found.add(s)
        except ValueError:
            pass

    # 3. Path-based season slugs if pattern is path-based
    slug = ""
    if pattern.lead_path:
        segments = [s for s in pattern.lead_path.strip('/').split('/') if s]
        slug = segments[-1] if segments else ""
    if slug:
        slug_esc = re.escape(slug)
        for m in re.findall(rf'{slug_esc}[-_/]+(?:season|s)[-_/]?(\d+)', unescaped, re.I):
            try:
                s = int(m)
                if 1 <= s <= 100:
                    found.add(s)
            except ValueError:
                pass

    # 4. Total seasons badge (e.g. <span class="eps-count-s">3 seasons</span>)
    for m in re.finditer(r'class=["\'][^"\']*(?:eps-count|season-count|total-season)[^"\']*["\'][^>]*>\s*(\d+)\s*seasons?', unescaped, re.I):
        try:
            tot = int(m.group(1))
            if 1 <= tot <= 50:
                for s in range(1, tot + 1):
                    found.add(s)
        except ValueError:
            pass

    if pattern.season_number:
        found.add(pattern.season_number)

    return sorted(list(found)) if found else ([pattern.season_number] if pattern.season_number else [1])


def extract_episodes_and_titles(
    html: str,
    pattern: EpisodePattern,
    season_number: Optional[int] = None
) -> Tuple[List[int], dict]:
    """
    Extract episode numbers and clean titles present on the webpage HTML matching the series pattern and season.
    Returns (sorted_episode_numbers, {ep_num: title_string}).
    """
    if not html:
        return [pattern.current_episode], {}

    import html as html_module
    unescaped = html_module.unescape(html)
    found = set()
    titles = {}

    slug = ""
    if pattern.lead_path:
        segments = [s for s in pattern.lead_path.strip('/').split('/') if s]
        slug = segments[-1] if segments else ""

    target_season = season_number if season_number is not None else pattern.season_number

    domain = (pattern.parsed_url.netloc or '').lower() if pattern and pattern.parsed_url else ''
    if any(k in domain for k in ('netout', 'vidout', 'watchout')):
        series_id = None
        m_id = re.search(r'(?:watch/)?tv/(\d+)', pattern.lead_path or pattern.original_url, re.I)
        if m_id:
            series_id = m_id.group(1)
        elif pattern.query_params and 'tv' in pattern.query_params:
            series_id = pattern.query_params['tv'][0]

        s_num = target_season or 1
        if series_id:
            try:
                import urllib.request, json
                gh_url = f'https://raw.githubusercontent.com/Watchout2025/api/refs/heads/main/hls/tv/{series_id}/S{s_num}.json'
                req = urllib.request.Request(gh_url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=4) as r:
                    if r.status == 200:
                        ep_map = json.loads(r.read().decode('utf-8'))
                        for k in ep_map.keys():
                            try:
                                ep_int = int(str(k).replace('E', '').replace('e', ''))
                                found.add(ep_int)
                            except ValueError:
                                pass
            except Exception:
                pass
        if found:
            return sorted(list(found)), titles

    # Pattern A: Card / Link parsing (<a ... href="...">...</a>)
    card_pattern = r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>'
    for href, card_inner in re.findall(card_pattern, unescaped, re.S | re.I):
        try:
            clean_href = html_module.unescape(href)
            p_href = urlparse(clean_href)
            qs = parse_qs(p_href.query.replace('&amp;', '&'))
            ep_val = None
            s_val = None
            for ek in ['e', 'ep', 'episode', 'ep_num', 'ep_id', 'eid']:
                if ek in qs and qs[ek] and qs[ek][0].isdigit():
                    ep_val = int(qs[ek][0])
                    break
            for sk in ['s', 'season', 'sid', 's_num']:
                if sk in qs and qs[sk] and qs[sk][0].isdigit():
                    s_val = int(qs[sk][0])
                    break

            if ep_val is not None and 0 <= ep_val <= 2000:
                if target_season is not None and s_val is not None and s_val != target_season:
                    continue
                found.add(ep_val)
                t_match = re.search(r'class=["\'][^"\']*(?:ep-card__t|title|name|ep-name)[^"\']*["\']>([^<]+)<', card_inner, re.I)
                if t_match:
                    t = t_match.group(1).strip()
                    if t and not re.match(r'^Season\s*\d+$', t, re.I) and not titles.get(ep_val):
                        titles[ep_val] = t
        except Exception:
            pass

    # Pattern B: Title attributes on <a> tags with href
    title_attr_pattern = r'<a[^>]+href=["\']([^"\']+)["\'][^>]+title=["\']([^"\']+)["\']'
    for href, title_attr in re.findall(title_attr_pattern, unescaped, re.I):
        try:
            clean_href = html_module.unescape(href)
            p_href = urlparse(clean_href)
            qs = parse_qs(p_href.query.replace('&amp;', '&'))
            ep_val = None
            s_val = None
            for ek in ['e', 'ep', 'episode', 'ep_num', 'ep_id', 'eid']:
                if ek in qs and qs[ek] and qs[ek][0].isdigit():
                    ep_val = int(qs[ek][0])
                    break
            for sk in ['s', 'season', 'sid', 's_num']:
                if sk in qs and qs[sk] and qs[sk][0].isdigit():
                    s_val = int(qs[sk][0])
                    break

            if ep_val is not None and 0 <= ep_val <= 2000:
                if target_season is not None and s_val is not None and s_val != target_season:
                    continue
                found.add(ep_val)
                clean_t = re.sub(
                    r'^(?:Season\s*\d+\s*[-•·–]\s*)?(?:E(?:pisode)?\s*\d+\s*[-•·–]\s*)',
                    '',
                    title_attr,
                    flags=re.I
                ).strip()
                if clean_t and clean_t.lower() != f"episode {ep_val}" and not re.match(r'^Season\s*\d+$', clean_t, re.I) and not titles.get(ep_val):
                    titles[ep_val] = clean_t
        except Exception:
            pass

    # Pattern C: Direct query parameter regex matching if no cards matched
    if not found and pattern.query_param_key:
        k = re.escape(pattern.query_param_key)
        if target_season is not None:
            p1 = rf'[?&](?:s|season)={target_season}&(?:amp;)?{k}=(\d+)'
            p2 = rf'[?&]{k}=(\d+)&(?:amp;)?(?:s|season)={target_season}(?:&|[^\d]|$)'
            matches = re.findall(p1, unescaped) + re.findall(p2, unescaped)
        else:
            matches = (
                re.findall(rf'(?:[?&]|&amp;){k}=(\d+)', html) +
                re.findall(rf'[?&]{k}=(\d+)', unescaped)
            )
        for m in matches:
            try:
                num = int(m)
                if 0 <= num <= 2000:
                    found.add(num)
            except ValueError:
                pass

    # Pattern D: Path slug matching
    if not found and slug:
        slug_esc = re.escape(slug)
        pref = re.escape(pattern.prefix) if pattern.prefix else r'[-_/]?(?:episode|ep|e)[-_/]?'
        suf = re.escape(pattern.suffix) if pattern.suffix else r'(?:/|\.[a-z0-9]+|$|["\'])'
        matches = (
            re.findall(rf'{slug_esc}{pref}(\d+){suf}', html, flags=re.I) +
            re.findall(rf'{slug_esc}{pref}(\d+){suf}', unescaped, flags=re.I) +
            re.findall(rf'{slug_esc}[-_/]+(?:episode|ep|e)[-_/]+(\d+)', html, flags=re.I) +
            re.findall(rf'{slug_esc}[-_/]+(?:episode|ep|e)[-_/]+(\d+)', unescaped, flags=re.I)
        )
        for m in matches:
            try:
                num = int(m)
                if 0 <= num <= 2000:
                    found.add(num)
            except ValueError:
                pass

    if target_season == pattern.season_number or target_season is None:
        found.add(pattern.current_episode)

    return sorted(list(found)), titles


def extract_episodes_from_page_content(html: str, pattern: EpisodePattern) -> List[int]:
    """
    Extract episode numbers present on the webpage HTML matching the series pattern.
    Guarantees extracted episodes belong to the current series slug, ignoring sidebar / recommended links.
    """
    eps, _ = extract_episodes_and_titles(html, pattern, pattern.season_number)
    return eps


def check_episode_exists(
    url: str,
    pattern: Optional[EpisodePattern] = None,
    timeout: float = 8.0,
    cancel_event: Optional[threading.Event] = None,
) -> bool:
    """Fast check whether an episode URL exists on the target web server, filtering out soft-404 homepages."""
    if cancel_event and cancel_event.is_set():
        return False
    _load_domain_cookies()
    domain = (urlparse(url).netloc or '').split(':')[0].lower()

    if any(k in domain for k in ('netout', 'vidout', 'watchout')):
        try:
            import urllib.request, json
            m_id = re.search(r'(?:watch/)?tv/(\d+)', url, re.I)
            s_val, e_val = '1', '1'
            if m_id:
                m_se = re.search(r'S(\d+)/E(\d+)', url, re.I) or re.search(r'/(\d+)/(\d+)$', url)
                if m_se:
                    s_val, e_val = m_se.group(1), m_se.group(2)
                series_id = m_id.group(1)
            else:
                qs = parse_qs(urlparse(url).query)
                series_id = qs.get('tv', [None])[0]
                s_val = qs.get('s', ['1'])[0]
                e_val = qs.get('e', ['1'])[0]

            if series_id:
                cache_key = (series_id, str(s_val))
                with _DOH_LOCK:
                    cached_eps = _NETOUT_SEASON_CACHE.get(cache_key)
                if cached_eps is not None:
                    return int(e_val) in cached_eps

                gh_url = f'https://raw.githubusercontent.com/Watchout2025/api/refs/heads/main/hls/tv/{series_id}/S{s_val}.json'
                try:
                    req = urllib.request.Request(gh_url, headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=3.0) as r:
                        raw_body = r.read().decode('utf-8', errors='ignore').strip()
                        if r.status == 200 and raw_body:
                            ep_map = json.loads(raw_body)
                            if isinstance(ep_map, dict) and ep_map:
                                return str(e_val) in ep_map or f"E{e_val}" in ep_map or int(e_val) in ep_map
                except Exception:
                    pass

                # Fallback to TMDB season metadata via curl_cffi when GitHub S{s}.json mirror is empty/missing
                try:
                    from curl_cffi import requests as c_requests
                    for tmdb_season_url in (
                        f'https://db.wecollege.net/3/tv/{series_id}/season/{s_val}',
                        f'https://api.cinewave.qzz.io/api/tmdb?path=/tv/{series_id}/season/{s_val}',
                    ):
                        resp_t = c_requests.get(tmdb_season_url, impersonate="chrome", timeout=4.0)
                        if resp_t.status_code == 200:
                            tdata = resp_t.json()
                            eps_list = tdata.get('episodes') or []
                            ep_nums = {int(ep.get('episode_number')) for ep in eps_list if ep.get('episode_number') is not None}
                            if ep_nums:
                                with _DOH_LOCK:
                                    _NETOUT_SEASON_CACHE[cache_key] = ep_nums
                                return int(e_val) in ep_nums
                except Exception:
                    pass
            return False
        except Exception:
            return False

    # Try with curl_cffi first (bypasses Cloudflare), with rate-limit backoff retry
    try:
        import time
        from curl_cffi import requests as c_requests
        from curl_cffi.curl import CurlOpt
        doh_ip = resolve_doh_ip(domain)
        curl_opts = {}
        if doh_ip:
            curl_opts[CurlOpt.RESOLVE] = [f"{domain}:443:{doh_ip}"]
        with _COOKIE_LOCK:
            cookies = dict(_domain_cookies.get(domain, {}))
            req_headers = dict(_domain_headers.get(domain, {}))
        for attempt in range(2):
            if cancel_event and cancel_event.is_set():
                return False
            resp = c_requests.get(url, impersonate="chrome", timeout=timeout, cookies=cookies, headers=req_headers or None, allow_redirects=True, curl_options=curl_opts)
            if resp.status_code == 200:
                final_path = (urlparse(resp.url).path or '').strip()
                if final_path in ('', '/', '/index.html', '/index.php'):
                    return False
                if is_soft_404_or_home(resp.text, url, pattern):
                    return False
                return True
            if resp.status_code in (403, 429, 503) and attempt == 0:
                if cancel_event:
                    if cancel_event.wait(1.5):
                        return False
                else:
                    time.sleep(1.5)
                continue
            return False
    except Exception:
        pass

    # Fallback with standard urllib
    try:
        import urllib.request
        with _COOKIE_LOCK:
            cookies = dict(_domain_cookies.get(domain, {}))
            req_headers = dict(_domain_headers.get(domain, {}))
        fallback_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        }
        fallback_headers.update(req_headers)
        if cookies and not any(k.lower() == 'cookie' for k in fallback_headers):
            fallback_headers['Cookie'] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        req = urllib.request.Request(url, headers=fallback_headers)
        with urllib.request.urlopen(req, timeout=timeout) as response:
            if response.status == 200:
                final_url = response.geturl()
                if urlparse(final_url).path in ('', '/', '/index.html', '/index.php'):
                    return False
                html = response.read().decode('utf-8', errors='ignore')
                if is_soft_404_or_home(html, url, pattern):
                    return False
                return True
            return False
    except Exception:
        return False


def _extract_hianime_anime_id(url: str) -> Optional[str]:
    """Extract the trailing numeric anime ID from a HiAnime/AniWatch/Zoro watch URL."""
    if not url:
        return None
    p = urlparse(url)
    m = re.search(r'-(\d+)/?$', p.path or '')
    return m.group(1) if m else None


def _parse_hianime_episode_list_html(
    ep_html: str,
    base_url: str,
    current_ep_id: Optional[str] = None,
) -> Tuple[dict, dict, Optional[int]]:
    """Parse HiAnime /ajax/v2/episode/list HTML into (ep_urls_map, ep_titles_map, matched_current_ep)."""
    import html as html_lib
    from urllib.parse import urljoin

    ep_urls: dict = {}
    ep_titles: dict = {}
    matched_curr: Optional[int] = None
    if not ep_html:
        return ep_urls, ep_titles, matched_curr

    unescaped = html_lib.unescape(ep_html)
    for tag_m in re.finditer(r'<a\b([^>]+class=["\'][^"\']*ep-item[^"\']*["\'][^>]*)>(.*?)</a>', unescaped, re.S | re.I):
        attrs_str, inner = tag_m.group(1), tag_m.group(2)
        num_m = re.search(r'\bdata-number=["\'](\d+)["\']', attrs_str, re.I)
        if not num_m:
            continue
        ep_num = int(num_m.group(1))
        href_m = re.search(r'\bhref=["\']([^"\']+)["\']', attrs_str, re.I)
        id_m = re.search(r'\bdata-id=["\'](\d+)["\']', attrs_str, re.I)

        if href_m:
            ep_url = urljoin(base_url, href_m.group(1).strip())
        elif id_m:
            p_base = urlparse(base_url)
            ep_url = urlunparse(p_base._replace(query=f"ep={id_m.group(1)}"))
        else:
            continue

        ep_urls[ep_num] = ep_url
        if current_ep_id and ((id_m and id_m.group(1) == current_ep_id) or f"ep={current_ep_id}" in ep_url):
            matched_curr = ep_num

        title_m = re.search(r'\btitle=["\']([^"\']+)["\']', attrs_str, re.I)
        if title_m:
            t = title_m.group(1).strip()
        else:
            name_m = re.search(r'class=["\'][^"\']*ep-name[^"\']*["\'][^>]*>([^<]+)<', inner, re.I)
            t = name_m.group(1).strip() if name_m else ""
        if t and t.lower() != f"episode {ep_num}":
            ep_titles[ep_num] = t

    return ep_urls, ep_titles, matched_curr


def _fetch_hianime_episodes(
    pattern: EpisodePattern,
    html: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[Tuple[int, int, dict]]:
    """Fetch real episode IDs, URLs, and titles for HiAnime/AniWatch opaque ?ep=<id> URLs."""
    if cancel_event and cancel_event.is_set():
        return None
    anime_id = _extract_hianime_anime_id(pattern.original_url)
    if not anime_id:
        return None

    current_ep_id = None
    if pattern.query_params and pattern.query_param_key in pattern.query_params:
        current_ep_id = pattern.query_params[pattern.query_param_key][0]

    # 1. Check if page HTML already contains rendered .ep-item links
    if html and 'ep-item' in html and 'data-number' in html:
        ep_urls, ep_titles, matched_curr = _parse_hianime_episode_list_html(html, pattern.original_url, current_ep_id)
        if ep_urls:
            pattern.episode_urls_map = ep_urls
            if matched_curr is not None:
                pattern.current_episode = matched_curr
            return min(ep_urls), max(ep_urls), ep_titles

    # 2. Fetch /ajax/v2/episode/list/<anime_id>
    p = urlparse(pattern.original_url)
    ajax_url = f"{p.scheme}://{p.netloc}/ajax/v2/episode/list/{anime_id}"
    req_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": pattern.original_url,
    }

    ep_html = None
    try:
        from curl_cffi import requests as c_requests
        from curl_cffi.curl import CurlOpt
        _load_domain_cookies()
        domain = (p.netloc or '').split(':')[0].lower()
        c_opts = {}
        doh_ip = resolve_doh_ip(domain)
        if doh_ip:
            c_opts[CurlOpt.RESOLVE] = [f"{domain}:443:{doh_ip}"]
        with _DOH_LOCK:
            cookies = dict(_domain_cookies.get(domain, {}))
        resp = c_requests.get(
            ajax_url, headers=req_headers, cookies=cookies, impersonate="chrome", timeout=8.0, curl_options=c_opts
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict):
                ep_html = data.get("html") or ""
    except Exception:
        ep_html = None

    if not ep_html:
        try:
            import urllib.request
            import json as json_mod
            req = urllib.request.Request(ajax_url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=8.0) as r:
                if r.status == 200:
                    data = json_mod.loads(r.read().decode("utf-8", errors="replace"))
                    if isinstance(data, dict):
                        ep_html = data.get("html") or ""
        except Exception:
            ep_html = None

    if ep_html:
        ep_urls, ep_titles, matched_curr = _parse_hianime_episode_list_html(ep_html, pattern.original_url, current_ep_id)
        if ep_urls:
            pattern.episode_urls_map = ep_urls
            if matched_curr is not None:
                pattern.current_episode = matched_curr
            return min(ep_urls), max(ep_urls), ep_titles

    return None


def _extract_hianime_seasons(html: str, current_url: str) -> List[Tuple[int, str, str, bool]]:
    """
    Extract sibling seasons from HiAnime's 'More Seasons' (.os-list / .os-item) section.
    Returns list of (season_num, season_label, watch_url, is_active).
    """
    if not html or 'os-item' not in html:
        return []
    import html as html_lib
    from urllib.parse import urljoin

    unescaped = html_lib.unescape(html)
    seasons: List[Tuple[int, str, str, bool]] = []
    seen_urls: set = set()
    season_idx = 1

    for tag_m in re.finditer(r'<a\b([^>]+class=["\'][^"\']*os-item[^"\']*["\'][^>]*)>(.*?)</a>', unescaped, re.S | re.I):
        attrs_str, inner = tag_m.group(1), tag_m.group(2)
        href_m = re.search(r'\bhref=["\']([^"\']+)["\']', attrs_str, re.I)
        if not href_m:
            continue
        raw_href = href_m.group(1).strip()
        abs_url = urljoin(current_url, raw_href)
        p_abs = urlparse(abs_url)
        if not p_abs.path.startswith('/watch/'):
            abs_url = urlunparse(p_abs._replace(path='/watch' + p_abs.path))
        if abs_url in seen_urls:
            continue
        seen_urls.add(abs_url)

        title_m = re.search(r'\btitle=["\']([^"\']+)["\']', attrs_str, re.I)
        label_txt = (title_m.group(1) if title_m else re.sub(r'<[^>]+>', ' ', inner)).strip()
        label_txt = re.sub(r'\s+', ' ', label_txt)
        is_active = bool(re.search(r'\bactive\b', attrs_str, re.I))

        # Skip movies/specials if explicitly labeled as non-season, or number seasons cleanly
        if re.search(r'\b(?:movie|film|ova|ona|special)\b', label_txt, re.I) and not re.search(r'\bseason\b', label_txt, re.I):
            continue

        m_snum = re.search(r'(?:season\s*(\d+)|(\d+)(?:st|nd|rd|th)\s*season)', label_txt, re.I)
        if m_snum:
            s_num = int(m_snum.group(1) or m_snum.group(2))
        else:
            s_num = season_idx
        season_idx = max(season_idx + 1, s_num + 1)
        seasons.append((s_num, f"Season {s_num}", abs_url, is_active))

    return seasons


def _resolve_adapter_multi_for_pattern(
    pattern: EpisodePattern,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[MultiSeasonSeries]:
    """Resolve and cache MultiSeasonSeries from a matching SiteAdapter if available."""
    cached_multi = getattr(pattern, "_adapter_multi", None)
    if cached_multi is not None:
        return cached_multi
    if cancel_event and cancel_event.is_set():
        return None
    adapter = _get_site_adapter(getattr(pattern, "original_url", ""))
    if adapter is None:
        return None
    try:
        analysis = adapter.analyze_series(pattern.original_url, cancel_event=cancel_event)
        enriched, multi = _series_analysis_to_pattern_and_multi(analysis, request_url=pattern.original_url)
        if enriched is not None and multi is not None:
            pattern.episode_urls_map = enriched.episode_urls_map
            pattern.series_title = enriched.series_title
            pattern.main_series_title = enriched.main_series_title
            pattern.current_episode = enriched.current_episode
            pattern.season_number = enriched.season_number
            setattr(pattern, "_adapter_analysis", analysis)
            setattr(pattern, "_adapter_multi", multi)
            setattr(pattern, "_episode_ids_map", getattr(enriched, "_episode_ids_map", {}))
            return multi
    except Exception:
        pass
    return None


def probe_series_range(
    pattern: EpisodePattern,
    max_forward: int = 50,
    html: Optional[str] = None,
    return_titles: bool = False,
    cancel_event: Optional[threading.Event] = None,
):
    """
    Probe the website to determine the minimum and maximum available episodes in the series.
    Returns (min_episode, max_episode) or (min_episode, max_episode, titles) if return_titles=True.
    """
    current = pattern.current_episode
    ep_titles = {}
    if cancel_event and cancel_event.is_set():
        return (current, current, ep_titles) if return_titles else (current, current)

    # Step -1: Adapter fast-path via sites.SiteRegistry
    adapter_multi = _resolve_adapter_multi_for_pattern(pattern, cancel_event=cancel_event)
    if adapter_multi is not None:
        curr_s = adapter_multi.get_current_season()
        if curr_s is not None and curr_s.max_episode >= curr_s.min_episode:
            titles = dict(curr_s.episode_titles or {})
            if return_titles:
                return curr_s.min_episode, curr_s.max_episode, titles
            return curr_s.min_episode, curr_s.max_episode

    # Step 0: Opaque-ID anime portals (e.g. HiAnime ?ep=72122) — fetch real episode list via AJAX/DOM
    if pattern.has_opaque_episode_id:
        try:
            if not html:
                html = fetch_page_html(pattern.original_url, cancel_event=cancel_event) if cancel_event else fetch_page_html(pattern.original_url)
            hi_res = _fetch_hianime_episodes(pattern, html=html, cancel_event=cancel_event)
            if hi_res:
                hi_min, hi_max, hi_titles = hi_res
                if return_titles:
                    return hi_min, hi_max, hi_titles
                return hi_min, hi_max
        except Exception:
            pass
        # Never blindly probe ?ep=0..51 on an opaque database-ID URL
        if return_titles:
            return current, current, ep_titles
        return current, current

    # Step 1: Attempt to extract episode links directly from the series page
    try:
        if not html:
            html = fetch_page_html(pattern.original_url, cancel_event=cancel_event) if cancel_event else fetch_page_html(pattern.original_url)
        if html:
            discovered, ep_titles = extract_episodes_and_titles(html, pattern, pattern.season_number)
            if len(discovered) > 1:
                cand_min, cand_max = min(discovered), max(discovered)
                span = cand_max - cand_min + 1
                density = len(discovered) / span if span > 0 else 0
                # If sequence has multiple episodes and reasonable density, it's genuine!
                if density >= 0.25 or len(discovered) >= 3:
                    # If only a few episodes were found (e.g. current + next button on initial skeleton),
                    # verify whether subsequent episode exists before accepting capped range
                    if len(discovered) <= 3 and check_episode_exists(pattern.format_url(cand_max + 1), pattern=pattern):
                        pass
                    else:
                        if return_titles:
                            return cand_min, cand_max, ep_titles
                        return cand_min, cand_max
                elif check_episode_exists(pattern.format_url(cand_max), pattern=pattern):
                    if return_titles:
                        return cand_min, cand_max, ep_titles
                    return cand_min, cand_max
    except Exception:
        pass

    # Step 2: Fallback to probing downwards and upwards via HTTP checks
    import time
    from concurrent.futures import ThreadPoolExecutor

    batch_size = 3

    # 1. Probe downwards to find starting episode (usually episode 1)
    min_ep = current
    if current > 1:
        if check_episode_exists(pattern.format_url(1), pattern=pattern):
            min_ep = 1
        elif pattern.padding == 1 and check_episode_exists(pattern.format_url(1).replace(f"{pattern.prefix}1{pattern.suffix}", f"{pattern.prefix}01{pattern.suffix}"), pattern=pattern):
            pattern.padding = 2
            min_ep = 1
        elif current > 2:
            ep_cursor = current - 1
            stopped = False
            while not stopped and ep_cursor >= 1:
                if cancel_event and cancel_event.is_set():
                    break
                batch_start = max(1, ep_cursor - batch_size + 1)
                batch = list(range(ep_cursor, batch_start - 1, -1))
                if len(batch) == 1:
                    target_ep = batch[0]
                    u = pattern.format_url(target_ep)
                    if check_episode_exists(u, pattern=pattern):
                        min_ep = target_ep
                    elif pattern.padding == 1 and target_ep < 10 and check_episode_exists(u.replace(f"{pattern.prefix}{target_ep}{pattern.suffix}", f"{pattern.prefix}0{target_ep}{pattern.suffix}"), pattern=pattern):
                        pattern.padding = 2
                        min_ep = target_ep
                    else:
                        break
                else:
                    with ThreadPoolExecutor(max_workers=len(batch)) as executor:
                        futures = {ep: executor.submit(check_episode_exists, pattern.format_url(ep), pattern) for ep in batch}
                        for ep in batch:
                            try:
                                exists = futures[ep].result()
                            except Exception:
                                exists = False
                            if not exists and pattern.padding == 1 and ep < 10:
                                alt_u = pattern.format_url(ep).replace(f"{pattern.prefix}{ep}{pattern.suffix}", f"{pattern.prefix}0{ep}{pattern.suffix}")
                                exists = check_episode_exists(alt_u, pattern=pattern)
                                if exists:
                                    pattern.padding = 2
                            if exists:
                                min_ep = ep
                            else:
                                stopped = True
                                break
                if stopped:
                    break
                ep_cursor = batch_start - 1
                if cancel_event:
                    if cancel_event.wait(0.4):
                        break
                else:
                    time.sleep(0.4)
    elif current == 1:
        if check_episode_exists(pattern.format_url(0), pattern=pattern):
            min_ep = 0
        else:
            min_ep = 1

    # 2. Probe upwards from current episode to find the latest released episode in batches
    cand_max_seen = cand_max if 'cand_max' in locals() else current
    cand_min_seen = cand_min if 'cand_min' in locals() else current
    min_ep = min(min_ep, cand_min_seen)
    max_ep = max(current, cand_max_seen)
    ep_start = max_ep + 1
    stopped = False

    while not stopped and (ep_start - current) <= max_forward:
        if cancel_event and cancel_event.is_set():
            break
        batch_end = min(ep_start + batch_size, current + max_forward + 1)
        batch = list(range(ep_start, batch_end))
        if not batch:
            break

        if len(batch) == 1:
            if check_episode_exists(pattern.format_url(batch[0]), pattern=pattern):
                max_ep = batch[0]
                ep_start += 1
            else:
                break
        else:
            with ThreadPoolExecutor(max_workers=len(batch)) as executor:
                futures = {ep: executor.submit(check_episode_exists, pattern.format_url(ep), pattern) for ep in batch}
                for ep in batch:
                    try:
                        exists = futures[ep].result()
                    except Exception:
                        exists = False
                    if exists:
                        max_ep = ep
                    else:
                        stopped = True
                        break
            if stopped:
                break
            ep_start = batch_end
            if cancel_event:
                if cancel_event.wait(0.4):
                    break
            else:
                time.sleep(0.4)

    if return_titles:
        return min_ep, max_ep, ep_titles
    return min_ep, max_ep


def parse_range_string(range_str: str, min_bound: int = 1, max_bound: int = 100) -> Optional[List[int]]:
    """
    Parse a range specification like '1-12', '5-9', '1, 3, 5-8', or 'all'.
    Returns a sorted list of unique integers.
    """
    if not range_str or not range_str.strip():
        return None

    cleaned = range_str.strip().lower()
    if cleaned in ('all', '*'):
        return list(range(min_bound, max_bound + 1))

    episodes = set()
    parts = [p.strip() for p in cleaned.split(',') if p.strip()]

    for part in parts:
        if '-' in part:
            sub = part.split('-')
            if len(sub) == 2 and sub[0].strip().isdigit() and sub[1].strip().isdigit():
                start, end = int(sub[0]), int(sub[1])
                if start <= end:
                    episodes.update(range(start, end + 1))
                else:
                    episodes.update(range(end, start + 1))
        elif part.isdigit():
            episodes.add(int(part))

    return sorted(episodes) if episodes else None


def probe_all_seasons(
    pattern: EpisodePattern,
    max_forward_episodes: int = 50,
    cancel_event: Optional[threading.Event] = None,
) -> MultiSeasonSeries:
    """
    Probe the current season and all other available seasons (e.g. Season 1, Season 2, Season 3...)
    on the website, returning a MultiSeasonSeries with complete episode ranges and titles for each season.
    """
    import html as html_lib

    # 0. Adapter fast-path via sites.SiteRegistry
    adapter_multi = _resolve_adapter_multi_for_pattern(pattern, cancel_event=cancel_event)
    if adapter_multi is not None:
        return adapter_multi

    # 1. Fetch main page HTML first
    html = fetch_page_html(pattern.original_url, cancel_event=cancel_event) if cancel_event else fetch_page_html(pattern.original_url)

    # Enrich main series title and poster if canonical metadata is present in HTML
    canonical_title = None
    poster_url = None
    if html:
        canonical_title = extract_canonical_show_title(html)
        og_match = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']', html, re.I)
        if og_match:
            poster_url = html_lib.unescape(og_match.group(1).strip())

    effective_main_title = canonical_title or pattern.main_series_title or pattern.series_title

    def _safe_probe(p, h=None):
        if cancel_event:
            res = probe_series_range(p, max_forward=max_forward_episodes, html=h, return_titles=True, cancel_event=cancel_event)
        else:
            res = probe_series_range(p, max_forward=max_forward_episodes, html=h, return_titles=True)
        if isinstance(res, tuple):
            if len(res) >= 3:
                return res[0], res[1], res[2]
            elif len(res) == 2:
                return res[0], res[1], {}
        return 1, 1, {}

    # 2. Probe the current season first (using the fetched html!)
    min_curr, max_curr, curr_titles = _safe_probe(pattern, html)
    curr_season_num = pattern.season_number if pattern.season_number is not None else 1
    curr_season_title = f"Season {curr_season_num}"

    seasons_dict = {
        curr_season_num: SeasonInfo(
            season_number=curr_season_num,
            season_title=curr_season_title,
            pattern=pattern,
            min_episode=min_curr,
            max_episode=max_curr,
            episode_titles=curr_titles
        )
    }

    # 2b. Opaque-ID portals (e.g. HiAnime ?ep=72122): discover sibling seasons from .os-item, never probe ?s=2
    if pattern.has_opaque_episode_id:
        if html:
            hi_seasons = _extract_hianime_seasons(html, pattern.original_url)
            for s_num, s_label, s_url, is_active in hi_seasons:
                if cancel_event and cancel_event.is_set():
                    break
                if is_active:
                    if s_num != curr_season_num and curr_season_num in seasons_dict:
                        curr_info = seasons_dict.pop(curr_season_num)
                        curr_info.season_number = s_num
                        curr_info.season_title = s_label
                        curr_season_num = s_num
                        seasons_dict[s_num] = curr_info
                    continue
                if s_num in seasons_dict:
                    continue
                s_pat = detect_episode_pattern(s_url + ("?ep=00000" if "?" not in s_url else ""))
                if not s_pat:
                    from urllib.parse import urlparse as _up
                    s_pat = EpisodePattern(
                        original_url=s_url,
                        current_episode=1,
                        padding=1,
                        series_title=f"{effective_main_title} {s_label}",
                        lead_path=_up(s_url).path,
                        prefix="",
                        suffix="",
                        parsed_url=_up(s_url),
                        query_param_key="ep",
                        query_params={"ep": ["1"]},
                        season_number=s_num,
                        main_series_title=effective_main_title,
                        lead_without_season=_up(s_url).path,
                        has_opaque_episode_id=True,
                    )
                else:
                    s_pat.original_url = s_url
                    s_pat.season_number = s_num
                    s_pat.has_opaque_episode_id = True
                s_min, s_max, s_titles = _safe_probe(s_pat)
                if s_pat.episode_urls_map:
                    seasons_dict[s_num] = SeasonInfo(
                        season_number=s_num,
                        season_title=s_label,
                        pattern=s_pat,
                        min_episode=s_min,
                        max_episode=s_max,
                        episode_titles=s_titles,
                    )
        sorted_seasons = [seasons_dict[k] for k in sorted(seasons_dict.keys())]
        return MultiSeasonSeries(
            main_title=effective_main_title,
            current_season_number=curr_season_num,
            seasons=sorted_seasons,
            poster_url=poster_url,
        )

    # 3. Extract other seasons discovered directly from page content
    discovered_seasons = []
    if html:
        discovered_seasons = extract_seasons_from_page_content(html, pattern)

    for s in discovered_seasons:
        if cancel_event and cancel_event.is_set():
            break
        if s in seasons_dict:
            continue
        s_url = pattern.format_season_url(s, 1)
        cand_p = detect_episode_pattern(s_url)
        if not cand_p:
            cand_p = pattern
        cand_p.season_number = s

        # Check if main page already had full episodes for season s
        s_eps, s_titles = extract_episodes_and_titles(html, cand_p, season_number=s) if html else ([], {})
        if len(s_eps) >= 4 and max(s_eps) - min(s_eps) + 1 == len(s_eps):
            seasons_dict[s] = SeasonInfo(
                season_number=s,
                season_title=f"Season {s}",
                pattern=cand_p,
                min_episode=min(s_eps),
                max_episode=max(s_eps),
                episode_titles=s_titles
            )
        else:
            # Fetch the season's page HTML to get full episode list & titles
            s_html = fetch_page_html(s_url, cancel_event=cancel_event) if cancel_event else fetch_page_html(s_url)
            if s_html:
                min_s, max_s, fetched_titles = _safe_probe(cand_p, s_html)
                if s_eps and max_s < max(s_eps):
                    max_s = max(s_eps)
                    min_s = min(min_s, min(s_eps))
                if s_titles:
                    fetched_titles = {**s_titles, **fetched_titles}
                seasons_dict[s] = SeasonInfo(
                    season_number=s,
                    season_title=f"Season {s}",
                    pattern=cand_p,
                    min_episode=min_s,
                    max_episode=max_s,
                    episode_titles=fetched_titles
                )
            elif s_eps:
                seasons_dict[s] = SeasonInfo(
                    season_number=s,
                    season_title=f"Season {s}",
                    pattern=cand_p,
                    min_episode=min(s_eps),
                    max_episode=max(s_eps),
                    episode_titles=s_titles
                )
            elif check_episode_exists(s_url, pattern=cand_p):
                seasons_dict[s] = SeasonInfo(
                    season_number=s,
                    season_title=f"Season {s}",
                    pattern=cand_p,
                    min_episode=1,
                    max_episode=1,
                    episode_titles={1: f"Season {s} Episode 1"}
                )

    # 4. Fallback checks for season 1 if not discovered
    if not (cancel_event and cancel_event.is_set()) and len(seasons_dict) == 1 and curr_season_num > 1:
        candidates = [
            pattern.format_season_url(1, 1, omit_season_slug=True),
            pattern.format_season_url(1, 1, omit_season_slug=False)
        ]
        for cand in candidates:
            cand_p = detect_episode_pattern(cand)
            if cand_p:
                cand_p.padding = 1
                cand_p.season_number = 1
                if check_episode_exists(cand_p.format_url(1), pattern=cand_p):
                    min_s, max_s, t_s = _safe_probe(cand_p)
                    seasons_dict[1] = SeasonInfo(
                        season_number=1,
                        season_title="Season 1",
                        pattern=cand_p,
                        min_episode=min_s,
                        max_episode=max_s,
                        episode_titles=t_s
                    )
                    break

    # 5. Fallback checks for forward seasons if pattern had no season in original URL
    if not (cancel_event and cancel_event.is_set()) and pattern.season_number is None and 2 not in seasons_dict:
        cand2 = pattern.format_season_url(2, 1)
        cand2_p = detect_episode_pattern(cand2)
        if cand2_p:
            cand2_p.padding = 1
            cand2_p.season_number = 2
            if check_episode_exists(cand2_p.format_url(1), pattern=cand2_p):
                min_2, max_2, t_2 = _safe_probe(cand2_p)
                seasons_dict[2] = SeasonInfo(
                    season_number=2,
                    season_title="Season 2",
                    pattern=cand2_p,
                    min_episode=min_2,
                    max_episode=max_2,
                    episode_titles=t_2
                )

    sorted_seasons = [seasons_dict[k] for k in sorted(seasons_dict.keys())]
    return MultiSeasonSeries(
        main_title=effective_main_title,
        current_season_number=curr_season_num,
        seasons=sorted_seasons,
        poster_url=poster_url
    )


def detect_series_from_page(
    url: str,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[EpisodePattern]:
    """
    Detect an EpisodePattern either via registered SiteAdapter, directly from the URL, or
    if the URL is a series overview/landing page without an episode number, by scanning
    the page's links for episode URLs on the same host.
    """
    if cancel_event and cancel_event.is_set():
        return None

    adapter = _get_site_adapter(url)
    if adapter is not None:
        try:
            analysis = adapter.analyze_series(url, cancel_event=cancel_event)
            pat, _multi = _series_analysis_to_pattern_and_multi(analysis, request_url=url)
            if pat is not None:
                return pat
        except Exception:
            pass

    direct = detect_episode_pattern(url)
    if direct:
        return direct

    if not url or not isinstance(url, str):
        return None
    try:
        parsed = urlparse(url)
    except Exception:
        return None

    domain = (parsed.netloc or '').split(':')[0].lower()
    if not domain or any(ex in domain for ex in EXCLUDED_DOMAINS):
        return None

    html = fetch_page_html(url, cancel_event=cancel_event) if cancel_event else fetch_page_html(url)
    if not html:
        return None

    from urllib.parse import urljoin
    import html as html_lib

    # Extract meaningful slug tokens from the landing page URL to prefer matching series links
    page_tokens = {
        tok for tok in re.split(r'[-_/\W]+', (parsed.path or '').lower())
        if len(tok) >= 3 and tok not in ('watch', 'anime', 'series', 'show', 'tv', 'html', 'php')
    }

    best_match: Optional[Tuple[int, int, EpisodePattern]] = None
    seen_hrefs = set()

    for m in re.finditer(r'<a[^>]+href=["\']([^"\'#]+)["\']', html, re.I):
        raw_href = html_lib.unescape(m.group(1).strip())
        if not raw_href or raw_href.startswith(('javascript:', 'mailto:', 'tel:')):
            continue
        abs_url = urljoin(url, raw_href)
        if abs_url in seen_hrefs:
            continue
        seen_hrefs.add(abs_url)

        cand_parsed = urlparse(abs_url)
        cand_domain = (cand_parsed.netloc or '').split(':')[0].lower()
        if cand_domain != domain:
            continue

        cand_pattern = detect_episode_pattern(abs_url)
        if not cand_pattern:
            continue

        cand_path_lower = (cand_parsed.path or '').lower()
        overlap = sum(1 for tok in page_tokens if tok in cand_path_lower)
        # Prefer links that share slug tokens with the landing page, then lowest episode number
        score = (-overlap, cand_pattern.current_episode)
        if best_match is None or score < (best_match[0], best_match[1]):
            best_match = (score[0], score[1], cand_pattern)

    if best_match:
        chosen = best_match[2]
        canon = extract_canonical_show_title(html)
        if canon:
            chosen.main_series_title = canon
            if chosen.season_number:
                chosen.series_title = f"{canon} Season {chosen.season_number}"
            else:
                chosen.series_title = canon
        return chosen
    return None


_DIRECT_MEDIA_EXTENSIONS = (
    '.m3u8', '.mpd', '.mp4', '.mkv', '.webm', '.avi', '.mov', '.flv', '.ts', '.mp3', '.m4a', '.aac', '.wav'
)


def _sanitize_series_folder_name(name: str) -> str:
    """Sanitize a series title into a safe cross-platform directory name."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', str(name or '')).strip(' .')
    return cleaned or "Series"


def _is_direct_media_url(url: str) -> bool:
    """Return True if the URL path points directly to a media file or stream manifest."""
    try:
        path_lower = (urlparse(url).path or '').lower()
        return path_lower.endswith(_DIRECT_MEDIA_EXTENSIONS)
    except Exception:
        return False


def _expand_single_pattern(
    pattern: EpisodePattern,
    scope: str = "all_seasons",
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[str, List[Tuple[str, str]], int]:
    """
    Probe a detected EpisodePattern and return (series_title, [(ep_url, season_sub)], season_count).
    """
    multi = None
    try:
        multi = probe_all_seasons(pattern, cancel_event=cancel_event)
    except Exception:
        multi = None

    series_title = (
        (multi.main_title if multi else None)
        or pattern.main_series_title
        or pattern.series_title
        or "Series"
    )

    if multi and multi.seasons:
        if scope == "season":
            curr_s = multi.get_current_season()
            eps = curr_s.get_episode_urls() if curr_s else []
            season_count = 1
        else:
            eps = multi.get_all_episodes()
            season_count = len(multi.seasons)
        if eps:
            return series_title, eps, season_count

    try:
        probed = probe_series_range(pattern, cancel_event=cancel_event)
    except Exception:
        probed = None

    start_ep = probed[0] if probed else 1
    end_ep = probed[1] if probed else pattern.current_episode
    if end_ep < start_ep:
        start_ep, end_ep = end_ep, start_ep
    season_sub = f"Season {pattern.season_number}" if pattern.season_number else ""
    eps = [(pattern.format_url(ep), season_sub) for ep in range(start_ep, end_ep + 1)]
    return series_title, eps, 1


def expand_multilink_series(
    urls: List[str],
    scope: str = "all_seasons",
    include_subfolders: bool = True,
    cancel_event: Optional[threading.Event] = None,
    status_callback=None,
) -> Tuple[List, List[dict]]:
    """
    Inspect every URL in a multilink list; expand any URL that belongs to a series
    into its full episode list while preserving non-series URLs and deduplicating.

    Returns (expanded_items, series_summaries).
    """
    expanded_items: List = []
    series_summaries: List[dict] = []
    seen_urls = set()

    for raw_item in urls:
        if cancel_event and cancel_event.is_set():
            break

        u = raw_item[0] if isinstance(raw_item, tuple) else raw_item
        if not isinstance(u, str) or not u.strip():
            continue
        u = u.strip()

        if u in seen_urls:
            continue

        if _is_direct_media_url(u):
            seen_urls.add(u)
            expanded_items.append(raw_item)
            continue

        if status_callback:
            try:
                status_callback(f"Checking for series: {u}")
            except Exception:
                pass

        pattern = None
        try:
            pattern = detect_series_from_page(u, cancel_event=cancel_event)
        except Exception:
            pattern = None

        if not pattern:
            seen_urls.add(u)
            expanded_items.append(raw_item)
            continue

        series_title, raw_eps, season_count = _expand_single_pattern(
            pattern, scope=scope, cancel_event=cancel_event
        )
        clean_series_folder = _sanitize_series_folder_name(series_title)

        added_eps = 0
        for ep_url, season_sub in raw_eps:
            if ep_url in seen_urls:
                continue
            seen_urls.add(ep_url)
            added_eps += 1
            if include_subfolders:
                sub = os.path.join(clean_series_folder, season_sub) if season_sub else clean_series_folder
                expanded_items.append((ep_url, sub))
            else:
                expanded_items.append(ep_url)
        seen_urls.add(u)

        if added_eps > 0:
            series_summaries.append({
                "source_url": u,
                "series_title": series_title,
                "seasons_count": season_count,
                "episodes_count": added_eps,
            })

    return expanded_items, series_summaries
