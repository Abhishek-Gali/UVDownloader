import base64
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from sites import (
    AniwatchTvRoAdapter,
    EpisodeInfo,
    HttpResponse,
    ResolvedStream,
    SeasonData,
    SeriesAnalysis,
    ServerOption,
    SiteAdapter,
    SiteHealth,
    SiteRegistry,
    sanitize_headers,
    sanitize_user_agent,
)
from sites.aniwatchtv_ro import catalog, extractor
from sites.aniwatchtv_ro.config import (
    ENV_BASE_URL_VAR,
    ENV_DOMAINS_VAR,
    ZOKO_XOR_KEY,
    AniwatchConfig,
    is_ad_url,
    set_base_url,
)
from sites.aniwatchtv_ro.watcher import SubscriptionWatcher


def _encode_zoko_payload(obj: dict) -> str:
    raw = json.dumps(obj).encode("utf-8")
    xored = bytes(b ^ ZOKO_XOR_KEY[i % len(ZOKO_XOR_KEY)] for i, b in enumerate(raw))
    return base64.b64encode(xored).decode("ascii")


class TestSiteRegistryAndConfig(unittest.TestCase):
    def tearDown(self):
        set_base_url(None)

    def test_auto_registered_aniwatchtv_ro_and_custom_adapter_pluggability(self):
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        self.assertIsNotNone(adapter)
        self.assertIs(SiteRegistry.get_adapter_for_url("https://aniwatchtv.ro/anime/bleach/"), adapter)
        self.assertIsNone(SiteRegistry.get_adapter_for_url("https://www.youtube.com/watch?v=abc"))

        class DummySiteAdapter(SiteAdapter):
            site_id = "dummy_example_site"
            display_name = "Dummy Example"
            domains = ("example-anime.invalid",)

            def search(self, query):
                return []

            def analyze_series(self, url_or_query, cancel_event=None):
                raise NotImplementedError

            def get_episode_servers(self, episode_url, episode_id=None):
                return []

            def resolve_stream(self, episode_url, **kwargs):
                return None

            def check_new_episodes(self, anime_id, known_episode_numbers, series_url=""):
                return []

            def check_health(self):
                return SiteHealth(
                    site_id=self.site_id,
                    base_url="https://example-anime.invalid",
                    reachable=True,
                    status_code=200,
                )

        dummy = DummySiteAdapter()
        SiteRegistry.register(dummy)
        try:
            self.assertIs(SiteRegistry.get_adapter_for_url("https://sub.example-anime.invalid/ep-1"), dummy)
            self.assertIn(dummy, SiteRegistry.list_adapters())
        finally:
            self.assertTrue(SiteRegistry.unregister("dummy_example_site"))
            self.assertIsNone(SiteRegistry.get_adapter("dummy_example_site"))

    def test_tld_rotation_and_ua_sanitization(self):
        with patch.dict(os.environ, {ENV_BASE_URL_VAR: "https://aniwatchtv.gg/", ENV_DOMAINS_VAR: "aniwatchtv.to, aniwatch.sx"}):
            cfg = AniwatchConfig()
            self.assertEqual(cfg.effective_base_url, "https://aniwatchtv.gg")
            self.assertIn("aniwatchtv.gg", cfg.domains)
            self.assertIn("aniwatchtv.to", cfg.domains)
            self.assertIn("aniwatch.sx", cfg.domains)

        set_base_url("https://aniwatchtv.cc/")
        cfg2 = AniwatchConfig()
        self.assertEqual(cfg2.effective_base_url, "https://aniwatchtv.cc")

        self.assertNotIn("brave", sanitize_user_agent("Mozilla/5.0 Brave/1.0 Chrome/130.0").lower())
        self.assertNotIn("headlesschrome", sanitize_user_agent("Mozilla/5.0 HeadlessChrome/131.0").lower())
        hdrs = sanitize_headers(
            {"User-Agent": "Brave/120", "referer": "https://aniwatchtv.ro/", "sec-ch-ua": '"Brave";v="120"'},
            referer="https://zokoanime.video/",
        )
        self.assertEqual(hdrs["Referer"], "https://zokoanime.video/")
        self.assertEqual(hdrs["Origin"], "https://zokoanime.video")
        self.assertNotIn("referer", hdrs)
        self.assertNotIn("Sec-Ch-Ua", hdrs)
        self.assertTrue(is_ad_url("https://ma.inputcarping.com/rFn7BldsYhpQXx/140183"))
        self.assertTrue(is_ad_url("https://llvpn.com/tag.min.js"))


class TestAniwatchCatalog(unittest.TestCase):
    def test_parse_url_handles_duplicate_slug_and_anime_detail(self):
        dup = catalog.parse_aniwatch_url("https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/")
        self.assertEqual(dup["kind"], "episode_watch")
        self.assertEqual(dup["series_slug"], "lets-go-kaikigumi")
        self.assertEqual(dup["episode_number"], 1)
        self.assertEqual(dup["duplicate_suffix"], "2")

        detail = catalog.parse_aniwatch_url("https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/")
        self.assertEqual(detail["kind"], "anime_detail")
        self.assertEqual(detail["anime_slug"], "bleach-thousand-year-blood-war-arc")

        listing = catalog.parse_aniwatch_url("https://aniwatchtv.ro/anime/page/2/")
        self.assertEqual(listing["kind"], "listing")

    def test_soft_404_detection_and_terror_allowlist(self):
        home_redirect_html = (
            "<html><head><title>AniWatchTV - Watch Anime Online</title>"
            '<link rel="canonical" href="https://aniwatchtv.ro/" /></head>'
            '<body class="home">' + ("x" * 250) + "</body></html>"
        )
        self.assertTrue(
            catalog.is_soft_404_or_home(
                home_redirect_html,
                "https://aniwatchtv.ro/ajax/v2/episode/list/15401",
                expected_slug="bleach",
                final_url="https://aniwatchtv.ro/",
            )
        )
        self.assertTrue(
            catalog.is_soft_404_or_home(
                "<html><head><title>404 Page Not Found</title></head><body>" + ("x" * 250) + "</body></html>",
                "https://aniwatchtv.ro/missing-episode-1/",
            )
        )

        terror_html = (
            "<html><head><title>Watch Terror Episode 1 - AniWatchTV</title>"
            '<link rel="canonical" href="https://aniwatchtv.ro/terror-episode-1/" /></head>'
            "<body>" + ("x" * 250) + "</body></html>"
        )
        self.assertFalse(
            catalog.is_soft_404_or_home(
                terror_html,
                "https://aniwatchtv.ro/terror-episode-1/",
                expected_slug="terror",
                final_url="https://aniwatchtv.ro/terror-episode-1/",
            )
        )

    def test_extract_ids_watch_and_detail_pages(self):
        watch_html = (
            '<html><head><meta name="hi-anime-id" content="15401">'
            "<link rel='shortlink' href='https://aniwatchtv.ro/?p=15415' /></head>"
            '<body><div id="ani_detail" data-anime-id="15401" data-id="15415"></div></body></html>'
        )
        aid, pid = catalog.extract_ids_from_html(
            watch_html,
            "https://aniwatchtv.ro/bleach-thousand-year-blood-war-arc-episode-13/",
        )
        self.assertEqual((aid, pid), ("15401", "15415"))

        # Comments disabled -> shortlink & #ani_detail[data-id] still resolve post_id
        no_comments_watch = (
            '<html><head><link rel="alternate" type="application/json" '
            'href="https://aniwatchtv.ro/wp-json/wp/v2/posts/9650" /></head>'
            '<body><div class="anis-content" data-anime-id="9641"></div></body></html>'
        )
        aid2, pid2 = catalog.extract_ids_from_html(
            no_comments_watch,
            "https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/",
        )
        self.assertEqual((aid2, pid2), ("9641", "9650"))

        # Anime overview (/anime/<slug>/) uses shortlink & .wl-item[data-animeid]
        detail_html = (
            "<html><head><link rel='shortlink' href='https://aniwatchtv.ro/?p=15401' /></head>"
            '<body><a class="wl-item" data-animeid="15401">Add</a><a class="btn-play" href="/ep-1/">Play</a></body></html>'
        )
        aid3, pid3 = catalog.extract_ids_from_html(
            detail_html,
            "https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/",
        )
        self.assertEqual(aid3, "15401")
        self.assertIsNone(pid3)

    def test_qtip_status_normalization_and_episode_list_collision_urls(self):
        qtip_ongoing = (
            '<div class="pre-qtip-content"><div class="pre-qtip-title">One Piece</div>'
            '<div class="tick-sub">1180</div><div class="tick-dub">1100</div><div class="tick-eps">1180</div>'
            '<div class="pre-qtip-line"><span class="stick">Status:</span> <span class="stick-text">Currently Airing</span></div>'
            '<div class="pre-qtip-line"><span class="stick">Genres:</span> <a href="/genre/action/">Action</a>, <a href="/genre/adventure/">Adventure</a></div>'
            "</div>"
        )
        parsed = catalog.parse_qtip_html(qtip_ongoing, "https://aniwatchtv.ro")
        self.assertEqual(parsed["status"], "ongoing")
        self.assertEqual(parsed["sub_count"], 1180)
        self.assertEqual(parsed["dub_count"], 1100)
        self.assertEqual(parsed["genres"], ["Action", "Adventure"])

        self.assertEqual(catalog.normalize_status("Finished Airing"), "completed")
        self.assertEqual(catalog.normalize_status("Not yet aired"), "upcoming")

        ep_html = (
            '<a class="ssl-item ep-item" data-number="1" data-id="9650" '
            'href="https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/"><div class="ep-name">Ep 1</div></a>'
            '<a class="ssl-item ep-item" data-number="2" data-id="9651" '
            'href="https://aniwatchtv.ro/lets-go-kaikigumi-episode-2/"><div class="ep-name">Ep 2</div></a>'
        )
        eps = catalog.parse_episode_list_html(ep_html, "https://aniwatchtv.ro")
        self.assertEqual(len(eps), 2)
        self.assertEqual(eps[0].url, "https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/")
        self.assertEqual(eps[0].episode_id, "9650")
        self.assertEqual(eps[1].url, "https://aniwatchtv.ro/lets-go-kaikigumi-episode-2/")

    def test_search_schedule_rss_and_malformed_json_errors(self):
        search_payload = {
            "success": True,
            "html": (
                '<a href="https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/" class="nav-item">'
                '<img data-src="https://i0.wp.com/aniwatchtv.ro/poster.jpg">'
                '<h3 class="film-name" data-jname="Bleach TYBW">Bleach: TYBW</h3>'
                '<div class="film-infor"><span>TV</span></div></a>'
            ),
        }
        with patch("sites.aniwatchtv_ro.catalog.http_get_json", return_value=search_payload):
            hits = catalog.search_suggestions("bleach")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["slug"], "bleach-thousand-year-blood-war-arc")
        self.assertEqual(hits[0]["media_type"], "TV")

        # Schedule day -> fallback to widget when day is empty
        with patch(
            "sites.aniwatchtv_ro.catalog.http_get_json",
            side_effect=[
                {"success": True, "html": ""},
                {
                    "success": True,
                    "html": '<li class="ts-item"><span class="time">19:30</span><a href="/anime/demo/" class="film-name">Demo Show</a><span class="ep">Episode 5</span></li>',
                },
            ],
        ):
            sched = catalog.fetch_schedule(date_str="2026-12-06")
        self.assertEqual(len(sched), 1)
        self.assertEqual(sched[0]["episode_number"], 5)

        # Malformed RSS XML returns [] cleanly instead of crashing
        with patch(
            "sites.aniwatchtv_ro.catalog.http_get",
            return_value=HttpResponse(status_code=200, text="<rss><broken", headers={}, url="https://aniwatchtv.ro/feed/"),
        ):
            self.assertEqual(catalog.fetch_rss_feed(), [])

        # Malformed JSON in http_get_json returns None cleanly
        with patch(
            "sites.base.http_get",
            return_value=HttpResponse(status_code=200, text="{not json", headers={}, url="https://aniwatchtv.ro/wp-json/"),
        ):
            from sites.base import http_get_json
            self.assertIsNone(http_get_json("https://aniwatchtv.ro/wp-json/"))


class TestAniwatchExtractor(unittest.TestCase):
    def test_server_hash_decoding_filters_vidtube_and_redundant_gogoanime(self):
        srv_html = (
            '<div class="server-item" data-type="sub" data-server-name="VidPlay-1" data-hash="'
            + base64.b64encode(b"https://vidtube.site/stream/abc/sub").decode()
            + '"></div>'
            '<div class="server-item" data-type="sub" data-server-name="Vid Play" data-hash="'
            + base64.b64encode(b"https://gogoanime.me.uk/newplayer.php?mal_id=1&ep=1&category=sub").decode()
            + '"></div>'
            '<div class="server-item" data-type="sub" data-server-name="HD-1" data-hash="'
            + base64.b64encode(b"https://megaplay.buzz/stream/mal/1/1/sub").decode()
            + '"></div>'
            '<div class="server-item" data-type="sub" data-server-name="Fast Player" data-hash="'
            + base64.b64encode(b"https://zokoanime.video/stream/mal/1/1/sub").decode()
            + '"></div>'
            '<div class="server-item" data-type="dub" data-server-name="Vid Play" data-hash="'
            + base64.b64encode(b"https://gogoanime.me.uk/newplayer.php?mal_id=1&ep=1&category=dub").decode()
            + '"></div>'
        )
        opts = extractor.parse_episode_servers_html(srv_html)
        urls = [o.embed_url for o in opts]
        self.assertNotIn("https://vidtube.site/stream/abc/sub", urls)
        # sub has megaplay.buzz, so sub gogoanime wrapper is dropped; dub lacks megaplay.buzz, so dub gogoanime is kept
        self.assertNotIn("https://gogoanime.me.uk/newplayer.php?mal_id=1&ep=1&category=sub", urls)
        self.assertIn("https://gogoanime.me.uk/newplayer.php?mal_id=1&ep=1&category=dub", urls)
        self.assertEqual(opts[0].embed_url, "https://zokoanime.video/stream/mal/1/1/sub")

    def test_zoko_window_p_xor_edges_failover_and_referer_isolation(self):
        p_obj = {
            "src": "https://hls.dramahot.top/p/xyz/master.m3u8?v=1",
            "edges": {
                "enabled": True,
                "ext": "jpg",
                "hosts": [
                    {"key": "1", "base": "https://hls1.drama1.cfd"},
                    {"key": "o", "base": "https://hls.dramahot.top"},
                ],
            },
            "backup_src": "https://backup.cdn.invalid/alt/master.m3u8",
            "subtitles": [
                {
                    "lang": "en",
                    "label": "English",
                    "default": True,
                    "src": "https://hls.dramahot.top/v/xyz/en.vtt",
                },
                {
                    "lang": "en",
                    "label": "Thumbnails",
                    "src": "https://hls.dramahot.top/v/xyz/thumbnails.vtt",
                },
            ],
            "skip": {"intro": {"start": 90, "end": 180}, "outro": {"start": 1300, "end": 1390}},
        }
        zoko_html = f'<html><title>Player</title><script>window.__P = "{_encode_zoko_payload(p_obj)}";</script></html>'
        srv_html = (
            '<div class="server-item" data-type="sub" data-server-name="Fast Player" data-hash="'
            + base64.b64encode(b"https://zokoanime.video/stream/mal/41467/13/sub").decode()
            + '"></div>'
        )
        seen_requests = []

        def fake_http_get(url, headers=None, **kwargs):
            seen_requests.append((url, dict(headers or {})))
            if url == "https://zokoanime.video/stream/mal/41467/13/sub":
                return HttpResponse(200, zoko_html, {}, url)
            if url.startswith("https://hls.dramahot.top/p/"):
                # Primary CDN returns 403 -> must fail over to hls1.drama1.cfd
                return HttpResponse(403, "Forbidden", {}, url)
            if url.startswith("https://hls1.drama1.cfd/p/"):
                return HttpResponse(200, "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000\n1080.m3u8\n", {}, url)
            return None

        with patch("sites.aniwatchtv_ro.extractor.http_get_json", return_value={"status": True, "html": srv_html}), \
             patch("sites.aniwatchtv_ro.extractor.http_get", side_effect=fake_http_get):
            res = extractor.resolve_stream(
                "https://aniwatchtv.ro/bleach-thousand-year-blood-war-arc-episode-13/",
                episode_id="15415",
                browser_mode="http_only",
            )

        self.assertIsNotNone(res)
        self.assertEqual(res.stream_url, "https://hls1.drama1.cfd/p/xyz/master.m3u8?v=1")
        self.assertEqual(res.referer, "https://zokoanime.video/")
        self.assertEqual(res.headers.get("Referer"), "https://zokoanime.video/")
        self.assertEqual(res.headers.get("Origin"), "https://zokoanime.video")
        # Ensure aniwatchtv.ro referer was NOT sent to CDN edges
        cdn_reqs = [hdrs for u, hdrs in seen_requests if "hls" in u]
        self.assertEqual(len(cdn_reqs), 2)
        for hdrs in cdn_reqs:
            self.assertEqual(hdrs.get("Referer"), "https://zokoanime.video/")
            self.assertEqual(hdrs.get("Origin"), "https://zokoanime.video")
        self.assertIn("https://hls.dramahot.top/p/xyz/master.m3u8?v=1", res.backup_urls)
        self.assertIn("https://backup.cdn.invalid/alt/master.m3u8", res.backup_urls)
        self.assertEqual(res.skip_segments, {"intro": {"start": 90, "end": 180}, "outro": {"start": 1300, "end": 1390}})
        # Thumbnail track filtered out; English .vtt preserved with isolated referer
        self.assertEqual(len(res.subtitles), 1)
        self.assertEqual(res.subtitles[0]["url"], "https://hls.dramahot.top/v/xyz/en.vtt")
        self.assertEqual(res.subtitles[0]["referer"], "https://zokoanime.video/")

    def test_legacy_megaplay_su_inline_jwplayer_and_cancel_and_missing_post_id(self):
        srv_html = (
            '<div class="server-item" data-type="sub" data-server-name="HD-1" data-hash="'
            + base64.b64encode(b"https://megaplay.su/embed.php?sid=abc").decode()
            + '"></div>'
        )
        su_html = '<html><script>jwplayer("player").setup({file: "https://megaplay.su/uploads/hls/abc/index.m3u8?v=1"});</script></html>'

        def fake_get(url, **kwargs):
            if "megaplay.su/embed.php" in url:
                return HttpResponse(200, su_html, {}, url)
            if "index.m3u8" in url:
                return HttpResponse(200, "#EXTM3U\n#EXTINF:5,\nseg0.ts\n", {}, url)
            return None

        with patch("sites.aniwatchtv_ro.extractor.http_get_json", return_value={"status": True, "html": srv_html}), \
             patch("sites.aniwatchtv_ro.extractor.http_get", side_effect=fake_get):
            res = extractor.resolve_stream("https://aniwatchtv.ro/demo-episode-1/", episode_id="99", browser_mode="http_only")
        self.assertIsNotNone(res)
        self.assertEqual(res.stream_url, "https://megaplay.su/uploads/hls/abc/index.m3u8?v=1")
        self.assertEqual(res.referer, "https://megaplay.su/")

        # Cancelled upfront -> None without HTTP calls
        ev = threading.Event()
        ev.set()
        with patch("sites.aniwatchtv_ro.extractor.http_get_json", side_effect=AssertionError("Should not call")):
            self.assertIsNone(extractor.resolve_stream("https://aniwatchtv.ro/demo-ep-1/", episode_id="99", cancel_event=ev))

        # Missing post_id in SSR HTML -> returns None cleanly
        no_id_html = "<html><head><title>Demo</title></head><body>" + ("x" * 250) + "</body></html>"
        with patch("sites.aniwatchtv_ro.extractor.fetch_html_page", return_value=(no_id_html, "https://aniwatchtv.ro/demo-ep-1/")):
            self.assertIsNone(extractor.resolve_stream("https://aniwatchtv.ro/demo-ep-1/", browser_mode="http_only"))

    def test_tier2_playwright_direct_embed_blocks_ads_and_isolates_referer(self):
        srv_html = (
            '<div class="server-item" data-type="sub" data-server-name="HD-1" data-hash="'
            + base64.b64encode(b"https://megaplay.buzz/stream/mal/41467/13/sub").decode()
            + '"></div>'
        )
        handlers = {}
        route_actions = []
        closed_popups = []

        class _FakeRoute:
            def __init__(self, url):
                self.request = MagicMock(url=url)

            def abort(self):
                route_actions.append(("abort", self.request.url))

            def continue_(self):
                route_actions.append(("continue", self.request.url))

        class _FakePage:
            def on(self, ev, cb):
                handlers[ev] = cb

            def route(self, pat, cb):
                handlers["route"] = cb

            def goto(self, url, **kwargs):
                handlers["goto_kwargs"] = kwargs
                handlers["goto_url"] = url
                # Trigger ad route filter + popup + getSources JSON response + m3u8 response
                cb_route = handlers["route"]
                cb_route(_FakeRoute("https://llvpn.com/tag.min.js"))
                cb_route(_FakeRoute("https://megaplay.buzz/stream/mal/41467/13/sub"))

                bad_popup = MagicMock()
                bad_popup.is_closed.return_value = False
                bad_popup.close.side_effect = RuntimeError("popup already closed")
                try:
                    handlers["popup"](bad_popup)
                    closed_popups.append("safe")
                except RuntimeError:
                    closed_popups.append("raised")

                resp_json = MagicMock()
                resp_json.url = "https://megaplay.buzz/stream/getSources?id=123&s=tcdn"
                resp_json.status = 200
                resp_json.headers = {"content-type": "application/json"}
                resp_json.text.return_value = json.dumps({
                    "sources": [{"file": "https://edge.megaplay.invalid/master.m3u8"}],
                    "tracks": [{"file": "https://edge.megaplay.invalid/en.vtt", "kind": "captions", "label": "English", "default": True}],
                    "intro": {"start": 10, "end": 100},
                })
                handlers["response"](resp_json)

            def is_closed(self):
                return False

            def wait_for_timeout(self, ms):
                return None

            def evaluate(self, js):
                return None

        fake_page = _FakePage()
        fake_ctx = MagicMock()
        fake_ctx.new_page.return_value = fake_page
        fake_ctx.cookies.return_value = [{"name": "cf", "value": "1", "domain": "megaplay.buzz"}]
        fake_browser = MagicMock()
        fake_browser.new_context.return_value = fake_ctx
        fake_pw = MagicMock()
        fake_pw.chromium.launch.return_value = fake_browser
        fake_cm = MagicMock()
        fake_cm.__enter__.return_value = fake_pw
        fake_cm.__exit__.return_value = False

        import sys
        fake_pw_mod = MagicMock(sync_playwright=lambda: fake_cm)
        with patch("sites.aniwatchtv_ro.extractor.http_get_json", return_value={"status": True, "html": srv_html}), \
             patch("sites.aniwatchtv_ro.extractor.detect_non_brave_channel", return_value="chrome"), \
             patch("sites.aniwatchtv_ro.extractor.resolve_doh_ip", return_value=None), \
             patch.dict(sys.modules, {"playwright": fake_pw_mod, "playwright.sync_api": fake_pw_mod}):
            res = extractor.resolve_stream(
                "https://aniwatchtv.ro/bleach-episode-13/",
                episode_id="15415",
                browser_mode="auto",
                timeout=5,
            )

        self.assertIsNotNone(res)
        self.assertEqual(res.stream_url, "https://edge.megaplay.invalid/master.m3u8")
        self.assertEqual(res.referer, "https://megaplay.buzz/")
        self.assertEqual(res.headers.get("Origin"), "https://megaplay.buzz")
        self.assertEqual(handlers["goto_url"], "https://megaplay.buzz/stream/mal/41467/13/sub")
        self.assertEqual(handlers["goto_kwargs"].get("referer"), "https://aniwatchtv.ro/")
        self.assertIn(("abort", "https://llvpn.com/tag.min.js"), route_actions)
        self.assertIn(("continue", "https://megaplay.buzz/stream/mal/41467/13/sub"), route_actions)
        self.assertEqual(res.skip_segments, {"intro": {"start": 10, "end": 100}})
        self.assertEqual(len(res.subtitles), 1)
        self.assertEqual(res.subtitles[0]["url"], "https://edge.megaplay.invalid/en.vtt")
        self.assertEqual(closed_popups, ["safe"])


class TestAniwatchWatcherAndAdapter(unittest.TestCase):
    def test_subscription_crud_dedup_and_interval_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "subs.sqlite3")
            watcher = SubscriptionWatcher(db_path=db_path)
            try:
                sub = watcher.add_subscription(
                    anime_id="10842",
                    title="One Piece",
                    series_url="https://aniwatchtv.ro/anime/one-piece/",
                    known_episodes=[1, 2, 2],
                    check_interval_minutes=30,
                )
                self.assertEqual(sub["sub_id"], "aniwatchtv_ro-10842")
                self.assertEqual(sub["known_episodes"], [1, 2])

                # Re-adding merges known_episodes without creating duplicate row
                sub2 = watcher.add_subscription(
                    anime_id="10842",
                    title="One Piece",
                    series_url="https://aniwatchtv.ro/anime/one-piece/",
                    known_episodes=[2, 3],
                )
                self.assertEqual(sub2["known_episodes"], [1, 2, 3])
                self.assertEqual(len(watcher.list_subscriptions()), 1)

                mock_adapter = MagicMock(spec=SiteAdapter)
                mock_adapter.site_id = "aniwatchtv_ro"
                mock_adapter.check_new_episodes.return_value = [
                    EpisodeInfo(number=3, url="https://aniwatchtv.ro/one-piece-episode-3/", episode_id="300"),
                    EpisodeInfo(number=4, url="https://aniwatchtv.ro/one-piece-episode-4/", episode_id="400"),
                    EpisodeInfo(number=4, url="https://aniwatchtv.ro/one-piece-episode-4/", episode_id="400"),
                ]
                queued_batches = []
                res = watcher.check_subscription_updates(
                    sub["sub_id"],
                    adapter=mock_adapter,
                    enqueue_callback=lambda s, eps: queued_batches.append([e.number for e in eps]) or "task-1",
                )
                self.assertTrue(res["queued"])
                self.assertEqual(res["new_count"], 1)
                self.assertEqual(queued_batches, [[4]])
                self.assertEqual(watcher.get_subscription(sub["sub_id"])["known_episodes"], [1, 2, 3, 4])

                # Interval check skips recently checked sub when force=False
                mock_adapter.check_new_episodes.reset_mock()
                due_none = watcher.check_all_due(force=False, adapter=mock_adapter)
                self.assertEqual(due_none, [])
                mock_adapter.check_new_episodes.assert_not_called()

                # Paused subscription must not queue updates even on targeted check_subscription_updates
                watcher.toggle_subscription(sub["sub_id"], enabled=False)
                self.assertFalse(watcher.get_subscription(sub["sub_id"])["enabled"])
                self.assertEqual(watcher.list_subscriptions(enabled_only=True), [])
                paused_queues = []
                mock_adapter.check_new_episodes.return_value = [
                    EpisodeInfo(number=5, url="https://aniwatchtv.ro/one-piece-episode-5/", episode_id="500"),
                ]
                paused_res = watcher.check_subscription_updates(
                    sub["sub_id"],
                    adapter=mock_adapter,
                    enqueue_callback=lambda s, eps: paused_queues.append([e.number for e in eps]) or "task-paused",
                )
                self.assertFalse(paused_res["queued"])
                self.assertEqual(paused_queues, [])

                # Re-enable and verify concurrent check_subscription_updates never double-queues
                watcher.toggle_subscription(sub["sub_id"], enabled=True)
                import time as _t
                from concurrent.futures import ThreadPoolExecutor

                concurrent_queues = []

                def slow_check(aid, known, series_url=""):
                    _t.sleep(0.05)
                    return [EpisodeInfo(number=6, url="https://aniwatchtv.ro/one-piece-episode-6/", episode_id="600")]

                mock_adapter.check_new_episodes.side_effect = slow_check
                with ThreadPoolExecutor(max_workers=2) as pool:
                    f1 = pool.submit(
                        watcher.check_subscription_updates,
                        sub["sub_id"],
                        adapter=mock_adapter,
                        enqueue_callback=lambda s, eps: concurrent_queues.append([e.number for e in eps]) or "t1",
                    )
                    f2 = pool.submit(
                        watcher.check_subscription_updates,
                        sub["sub_id"],
                        adapter=mock_adapter,
                        enqueue_callback=lambda s, eps: concurrent_queues.append([e.number for e in eps]) or "t2",
                    )
                    r1, r2 = f1.result(), f2.result()
                self.assertEqual(sum(1 for r in (r1, r2) if r["queued"]), 1)
                self.assertEqual(concurrent_queues, [[6]])

                # Remove
                self.assertTrue(watcher.remove_subscription(sub["sub_id"]))
                self.assertIsNone(watcher.get_subscription(sub["sub_id"]))
            finally:
                watcher.close()

    def test_adapter_base_url_and_sites_watcher_reexport(self):
        from sites import watcher as generic_watcher
        from sites.aniwatchtv_ro import watcher as compat_watcher

        self.assertIs(generic_watcher.SubscriptionWatcher, compat_watcher.SubscriptionWatcher)
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        self.assertEqual(adapter.base_url, "https://aniwatchtv.ro")
        self.assertTrue(len(adapter.ad_blocklist) > 0)

    def test_adapter_analyze_completed_ongoing_soft404_and_health(self):
        adapter = AniwatchTvRoAdapter()
        watch_html = (
            '<html><head><meta name="hi-anime-id" content="9641">'
            '<link rel="canonical" href="https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/" /></head>'
            '<body><div id="ani_detail" data-anime-id="9641" data-id="9650"></div>'
            '<h2 class="film-name">Lets Go Kaikigumi</h2>'
            + ("x" * 200)
            + "</body></html>"
        )
        ep_list_payload = {
            "status": True,
            "html": (
                '<a class="ssl-item ep-item" data-number="1" data-id="9650" '
                'href="https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/"><div class="ep-name">Ep 1</div></a>'
            ),
        }
        qtip_ongoing = {
            "html": (
                '<div class="pre-qtip-content"><div class="pre-qtip-title">Lets Go Kaikigumi</div>'
                '<div class="tick-sub">1</div><div class="pre-qtip-line"><span class="stick">Status:</span> '
                '<span class="stick-text">Currently Airing</span></div></div>'
            )
        }
        with patch("sites.aniwatchtv_ro.catalog.fetch_html_page", return_value=(watch_html, "https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/")), \
             patch("sites.aniwatchtv_ro.catalog.http_get_json", side_effect=[ep_list_payload, qtip_ongoing, {"success": True, "html": ""}]):
            analysis = adapter.analyze_series("https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/")

        self.assertEqual(analysis.anime_id, "9641")
        self.assertEqual(analysis.status, "ongoing")
        self.assertTrue(analysis.is_ongoing)
        self.assertFalse(analysis.is_completed)
        self.assertEqual(analysis.total_episodes, 1)
        self.assertEqual(analysis.seasons[0].episodes[0].url, "https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/")

        # Health check with Cloudflare Turnstile vs OK
        with patch("sites.aniwatchtv_ro.adapter.http_get", return_value=HttpResponse(200, "<html>cf-turnstile</html>", {"server": "cloudflare"}, "https://aniwatchtv.ro/")):
            cf_health = adapter.check_health()
        self.assertFalse(cf_health.reachable)
        self.assertEqual(cf_health.captcha_provider, "cloudflare")

        with patch("sites.aniwatchtv_ro.adapter.http_get", return_value=HttpResponse(200, "<html>hiCaptcha = {\"provider\":\"none\"}</html>", {"x-litespeed-cache": "hit"}, "https://aniwatchtv.ro/")), \
             patch("sites.aniwatchtv_ro.adapter.http_get_json", return_value={"logged_in": False, "v": "2.0.0"}):
            ok_health = adapter.check_health()
        self.assertTrue(ok_health.reachable)
        self.assertEqual(ok_health.cache_header, "hit")

    def test_http_get_retries_without_doh_and_upcoming_with_episodes_becomes_ongoing(self):
        from types import SimpleNamespace
        from sites.base import http_get

        calls = []

        def fake_cffi_get(url, **kwargs):
            calls.append(kwargs.get("curl_options"))
            if len(calls) == 1:
                return SimpleNamespace(status_code=503, text="edge reset", headers={}, url=url, cookies=None)
            return SimpleNamespace(status_code=200, text="ok-body", headers={}, url=url, cookies=None)

        with patch("sites.base.resolve_doh_ip", return_value="104.21.29.233"), \
             patch("curl_cffi.requests.get", side_effect=fake_cffi_get), \
             patch("urllib.request.urlopen", side_effect=AssertionError("Should not fall back to urllib")):
            resp = http_get("https://aniwatchtv.ro/dragon-ball-super-beerus-episode-10")

        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.text, "ok-body")
        self.assertEqual(len(calls), 2)
        self.assertIsNotNone(calls[0])
        self.assertIsNone(calls[1])

        adapter = AniwatchTvRoAdapter()
        watch_html = (
            '<html><head><meta name="hi-anime-id" content="39174"></head>'
            '<body><div id="ani_detail" data-anime-id="39174" data-id="39180"></div>'
            '<h2 class="film-name">Dragon Ball Super: Beerus</h2>'
            + ("x" * 200)
            + "</body></html>"
        )
        ep_list_payload = {
            "status": True,
            "html": (
                '<a class="ssl-item ep-item" data-number="1" data-id="39180" '
                'href="https://aniwatchtv.ro/dragon-ball-super-beerus-episode-1/"><div class="ep-name">Ep 1</div></a>'
            ),
        }
        qtip_upcoming = {
            "html": (
                '<div class="pre-qtip-content"><div class="pre-qtip-title">Dragon Ball Super: Beerus</div>'
                '<div class="pre-qtip-line"><span class="stick">Status:</span> '
                '<span class="stick-text">Upcoming</span></div></div>'
            )
        }
        with patch("sites.aniwatchtv_ro.catalog.fetch_html_page", return_value=(watch_html, "https://aniwatchtv.ro/dragon-ball-super-beerus-episode-10/")), \
             patch("sites.aniwatchtv_ro.catalog.http_get_json", side_effect=[ep_list_payload, qtip_upcoming, {"success": True, "html": ""}]):
            analysis = adapter.analyze_series("https://aniwatchtv.ro/dragon-ball-super-beerus-episode-10")

        self.assertEqual(analysis.status, "ongoing")
        self.assertTrue(analysis.is_ongoing)
        self.assertFalse(analysis.is_completed)
        self.assertEqual(analysis.raw_meta["raw_status"], "Upcoming")


if __name__ == "__main__":
    unittest.main()
