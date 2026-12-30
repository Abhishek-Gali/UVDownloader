"""Offline mocked unit tests for the isolated ``sites.cinejoy_pk`` adapter."""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from sites import CinejoyPkAdapter, SiteRegistry
from sites.base import HttpResponse
from sites.cinejoy_pk import catalog, extractor
from sites.cinejoy_pk.config import CinejoyConfig
from workflow_engine.redirect import activate_workflow_redirection, deactivate_workflow_redirection


class TestCinejoyRegistryAndCatalog(unittest.TestCase):
    def test_registry_handles_cinejoy_domains(self):
        for url in (
            "https://cinejoy.pk/watch/movie/1260649",
            "https://www.cinejoy.pk/watch/tv/1396/1/1",
            "https://cinejoy.to/watch/movie/550",
        ):
            adapter = SiteRegistry.get_adapter_for_url(url)
            self.assertIsNotNone(adapter, f"No adapter for {url}")
            self.assertEqual(adapter.site_id, "cinejoy_pk")

        self.assertIsNone(SiteRegistry.get_adapter_for_url("https://notcinejoy.example.com/watch/movie/1"))

    def test_parse_cinejoy_url_variants(self):
        m = catalog.parse_cinejoy_url("https://cinejoy.pk/watch/movie/1260649")
        self.assertEqual(m["kind"], "movie")
        self.assertEqual(m["tmdb_id"], "1260649")
        self.assertEqual(m["watch_path"], "/watch/movie/1260649")

        tv = catalog.parse_cinejoy_url("https://cinejoy.pk/watch/tv/1396/2/5")
        self.assertEqual(tv["kind"], "tv_episode")
        self.assertEqual(tv["season"], 2)
        self.assertEqual(tv["episode"], 5)

        srch = catalog.parse_cinejoy_url("https://cinejoy.pk/search/jumanji%20open")
        self.assertEqual(srch["kind"], "search")
        self.assertEqual(srch["query"], "jumanji open")

        other = catalog.parse_cinejoy_url("https://cinejoy.pk/about")
        self.assertEqual(other["kind"], "other")

    def test_derive_title_and_extract_subtitles(self):
        payload = {
            "total": 3,
            "subtitles": [
                {
                    "language": "es",
                    "url": "https://subs2.wing.st/sub/es.srt",
                    "display": "Jumanji.Open.World.2026-es-123.srt",
                },
                {
                    "language": "en",
                    "url": "https://subs2.wing.st/sub/en_cam.srt",
                    "display": "Jumanji.Open.World.2026.1080p.CAM.srt",
                },
                {
                    "language": "en",
                    "url": "https://subs2.wing.st/sub/en_clean.srt",
                    "display": "Jumanji.Open.World.2026-en-1798206382.srt",
                },
                {
                    "language": "en",
                    "url": "https://cdn.example.com/thumbnails.vtt",
                    "display": "thumbnails.vtt",
                },
            ],
        }
        self.assertEqual(catalog.derive_title_from_subtitles(payload), "Jumanji Open World (2026)")
        subs = catalog.extract_subtitles_from_payload(payload, max_per_language=1)
        self.assertEqual(len(subs), 2)
        self.assertEqual(subs[0]["lang"], "en")
        self.assertEqual(subs[0]["url"], "https://subs2.wing.st/sub/en_clean.srt")
        self.assertTrue(subs[0]["default"])
        self.assertEqual(subs[1]["lang"], "es")

    def test_analyze_movie_returns_completed_single_item(self):
        adapter = CinejoyPkAdapter(CinejoyConfig())
        mock_subs = {
            "total": 1,
            "subtitles": [
                {
                    "language": "en",
                    "url": "https://subs2.wing.st/sub/en.srt",
                    "display": "Jumanji.Open.World.2026-en-1.srt",
                }
            ],
        }
        with patch("sites.cinejoy_pk.catalog.http_get_json", return_value=mock_subs):
            analysis = adapter.analyze_series("https://cinejoy.pk/watch/movie/1260649")
        self.assertEqual(analysis.site_id, "cinejoy_pk")
        self.assertEqual(analysis.title, "Jumanji Open World (2026)")
        self.assertTrue(analysis.is_completed)
        self.assertFalse(analysis.is_ongoing)
        self.assertEqual(analysis.total_episodes, 1)
        self.assertEqual(analysis.seasons[0].episodes[0].url, "https://cinejoy.pk/watch/movie/1260649")

    def test_check_health_reports_ddos_guard(self):
        adapter = CinejoyPkAdapter(CinejoyConfig())
        fake = HttpResponse(
            status_code=200,
            text="<html><title>Cinejoy</title></html>",
            headers={"server": "ddos-guard"},
            url="https://cinejoy.pk",
        )
        with patch("sites.cinejoy_pk.adapter.http_get", return_value=fake):
            h = adapter.check_health()
        self.assertTrue(h.reachable)
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.captcha_provider, "ddos-guard")


class TestCinejoyExtractor(unittest.TestCase):
    def test_http_only_returns_none_without_browser(self):
        res = extractor.resolve_stream(
            "https://cinejoy.pk/watch/movie/1260649",
            browser_mode="http_only",
        )
        self.assertIsNone(res)

    def test_headers_preserve_cinejoy_referer_not_cdn(self):
        h = extractor.build_cinejoy_headers(CinejoyConfig())
        self.assertEqual(h["Referer"], "https://cinejoy.pk/")
        self.assertEqual(h["Origin"], "https://cinejoy.pk")
        self.assertNotIn("HeadlessChrome", h["User-Agent"])
        self.assertNotIn("Brave", h["User-Agent"])

    def test_playwright_intercepts_disguised_jpeg_m3u8_and_filters_thumbs(self):
        handlers = {}
        fake_page = MagicMock()
        fake_page.title.return_value = "Jumanji: Open World - Cinejoy"
        fake_page.evaluate.return_value = "Jumanji: Open World 2026"
        fake_page.on.side_effect = lambda ev, fn: handlers.setdefault(ev, []).append(fn)

        def _goto(_url, **_kw):
            # Simulate thumbnails.vtt (must be filtered), real eng VTT, and image/jpeg master.m3u8
            for fn in handlers.get("response", []):
                thumb = MagicMock(url="https://nebula.bright67.online/hls/x/thumbnails/thumbnails.vtt", status=200, headers={"content-type": "text/vtt"})
                fn(thumb)
                eng = MagicMock(url="https://nebula.bright67.online/hls/x/subtitles/sub_eng_2.vtt", status=200, headers={"content-type": "text/vtt"})
                fn(eng)
                m3u8 = MagicMock(url="https://nebula.bright67.online/hls/x/master.m3u8", status=200, headers={"content-type": "image/jpeg"})
                m3u8.text.return_value = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=1920x1080\n1080p/playlist.jpg\n"
                fn(m3u8)

        fake_page.goto.side_effect = _goto
        fake_ctx = MagicMock()
        fake_ctx.new_page.return_value = fake_page
        fake_browser = MagicMock()
        fake_browser.new_context.return_value = fake_ctx
        fake_pw = MagicMock()
        fake_pw.chromium.launch.return_value = fake_browser
        pw_cm = MagicMock()
        pw_cm.__enter__.return_value = fake_pw
        pw_cm.__exit__.return_value = False

        with (
            patch("sites.cinejoy_pk.catalog.fetch_subtitles_payload", return_value={"subtitles": []}),
            patch("sites.cinejoy_pk.extractor.resolve_doh_ip", return_value="3.175.86.103"),
            patch("sites.cinejoy_pk.extractor.detect_non_brave_channel", return_value="chrome"),
            patch("playwright.sync_api.sync_playwright", return_value=pw_cm),
        ):
            res = extractor.resolve_stream("https://cinejoy.pk/watch/movie/1260649", timeout=15)

        self.assertIsNotNone(res)
        self.assertEqual(res.stream_url, "https://nebula.bright67.online/hls/x/master.m3u8")
        self.assertEqual(res.title, "Jumanji: Open World")
        self.assertEqual(res.referer, "https://cinejoy.pk/")
        self.assertEqual(res.headers["Origin"], "https://cinejoy.pk")
        self.assertEqual(len(res.subtitles), 1)
        self.assertEqual(res.subtitles[0]["url"], "https://nebula.bright67.online/hls/x/subtitles/sub_eng_2.vtt")

        # Verify Chromium received DoH host-resolver rule for api.themoviedb.org
        launch_args = fake_pw.chromium.launch.call_args.kwargs.get("args", [])
        self.assertIn("--host-resolver-rules=MAP api.themoviedb.org 3.175.86.103", launch_args)

        # Verify sandboxed context settings
        ctx_kwargs = fake_browser.new_context.call_args.kwargs
        self.assertFalse(ctx_kwargs.get("accept_downloads"))
        self.assertEqual(ctx_kwargs.get("permissions"), [])

    def test_gate_page_returns_challenge_without_bypass(self):
        fake_page = MagicMock()
        fake_page.title.return_value = "Quick check"
        fake_page.evaluate.return_value = "We make sure you're a real person, not a bot."

        fake_ctx = MagicMock()
        fake_ctx.new_page.return_value = fake_page
        fake_browser = MagicMock()
        fake_browser.new_context.return_value = fake_ctx
        fake_pw = MagicMock()
        fake_pw.chromium.launch.return_value = fake_browser
        pw_cm = MagicMock()
        pw_cm.__enter__.return_value = fake_pw
        pw_cm.__exit__.return_value = False

        with (
            patch("sites.cinejoy_pk.catalog.fetch_subtitles_payload", return_value={"subtitles": []}),
            patch("sites.cinejoy_pk.extractor.resolve_doh_ip", return_value="3.175.86.103"),
            patch("sites.cinejoy_pk.extractor.detect_non_brave_channel", return_value="chrome"),
            patch("playwright.sync_api.sync_playwright", return_value=pw_cm),
            patch("sites.cinejoy_pk.extractor.time.monotonic", side_effect=[0, 1, 5, 10, 20]),
            patch("sites.cinejoy_pk.extractor.time.sleep"),
        ):
            res = extractor.resolve_stream("https://cinejoy.pk/watch/movie/1260649", timeout=15)

        self.assertIsNotNone(res)
        self.assertIsNone(res.stream_url)
        self.assertTrue(res.cloudflare_challenge)
        self.assertTrue(res.to_sniffer_dict()["cloudflare_challenge"])

    def test_workflow_redirection_dispatches_cinejoy_url(self):
        activate_workflow_redirection(bind_download=False)
        try:
            from workflow_engine import stream_sniffer as wf_ss
            from sites.base import ResolvedStream

            fake_stream = ResolvedStream(
                stream_url="https://nebula.bright67.online/hls/x/master.m3u8",
                title="Jumanji: Open World",
                referer="https://cinejoy.pk/",
                headers={"Referer": "https://cinejoy.pk/", "Origin": "https://cinejoy.pk"},
            )
            adapter = SiteRegistry.get_adapter("cinejoy_pk")
            with patch.object(adapter, "resolve_stream", return_value=fake_stream) as mocked:
                out = wf_ss.sniff_stream("https://cinejoy.pk/watch/movie/1260649", browser_mode="auto")
            mocked.assert_called_once()
            self.assertEqual(out["stream_url"], "https://nebula.bright67.online/hls/x/master.m3u8")
            self.assertEqual(out["referer"], "https://cinejoy.pk/")
        finally:
            deactivate_workflow_redirection()


if __name__ == "__main__":
    unittest.main()
