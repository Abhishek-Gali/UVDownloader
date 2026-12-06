import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import download
import workflow_engine.series_detector as wf_series
import workflow_engine.stream_sniffer as wf_sniffer
from sites.base import EpisodeInfo, ResolvedStream, SeasonData, SeriesAnalysis, SiteRegistry
from workflow_engine.redirect import (
    activate_workflow_redirection,
    deactivate_workflow_redirection,
    is_redirection_active,
)


class TestWorkflowRedirectionLayer(unittest.TestCase):
    def tearDown(self):
        deactivate_workflow_redirection()

    def test_non_workflow_imports_remain_untouched_in_fresh_python(self):
        code = (
            "import sys, download, series_detector, stream_sniffer; "
            "assert 'workflow_engine' not in sys.modules; "
            "assert series_detector.__name__ == 'series_detector'; "
            "assert stream_sniffer.__name__ == 'stream_sniffer'; "
            "assert download.sniff_stream is stream_sniffer.sniff_stream; "
            "assert download.detect_episode_pattern is series_detector.detect_episode_pattern; "
            "pat = series_detector.detect_episode_pattern('https://hianime.dk/watch/show-1?ep=72122'); "
            "assert pat is not None and pat.has_opaque_episode_id; "
            "print('CLEAN_ROOT_IMPORTS_OK')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
        self.assertIn("CLEAN_ROOT_IMPORTS_OK", proc.stdout)

    def test_activate_and_deactivate_redirection_binds_download_and_domains(self):
        self.assertFalse(is_redirection_active())
        info = activate_workflow_redirection()
        self.assertTrue(info["active"])
        self.assertTrue(is_redirection_active())
        self.assertIs(sys.modules["series_detector"], wf_series)
        self.assertIs(sys.modules["stream_sniffer"], wf_sniffer)
        self.assertIs(download.sniff_stream, wf_sniffer.sniff_stream)
        self.assertIs(download.is_sniffer_available, wf_sniffer.is_sniffer_available)
        self.assertIs(download.detect_episode_pattern, wf_series.detect_episode_pattern)
        self.assertIs(download.detect_series_from_page, wf_series.detect_series_from_page)
        self.assertIs(download.probe_series_range, wf_series.probe_series_range)
        self.assertIs(download.expand_multilink_series, wf_series.expand_multilink_series)
        self.assertIn("aniwatchtv.ro", download._known_sniff_domains)

        deactivate_workflow_redirection()
        self.assertFalse(is_redirection_active())
        self.assertIsNot(sys.modules.get("series_detector"), wf_series)
        self.assertIsNot(sys.modules.get("stream_sniffer"), wf_sniffer)


class TestWorkflowSeriesDetectorAdapterIntegration(unittest.TestCase):
    def tearDown(self):
        deactivate_workflow_redirection()

    def test_collision_url_pattern_and_anime_overview_resolution(self):
        # Pure URL pattern handles -episode-1-2/ without misreading -2 as episode 2
        pat_dup = wf_series.detect_episode_pattern("https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/")
        self.assertIsNotNone(pat_dup)
        self.assertEqual(pat_dup.current_episode, 1)
        self.assertEqual(pat_dup.format_url(1), "https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/")

        # /anime/<slug>/ overview URL resolves through SiteAdapter -> EpisodePattern & MultiSeasonSeries
        analysis = SeriesAnalysis(
            site_id="aniwatchtv_ro",
            url="https://aniwatchtv.ro/anime/lets-go-kaikigumi/",
            anime_id="9641",
            title="Lets Go Kaikigumi",
            status="completed",
            is_completed=True,
            is_ongoing=False,
            total_episodes=2,
            seasons=[
                SeasonData(
                    season_number=1,
                    season_title="Season 1",
                    anime_id="9641",
                    url="https://aniwatchtv.ro/anime/lets-go-kaikigumi/",
                    episodes=[
                        EpisodeInfo(number=1, url="https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/", episode_id="9650", title="Ep 1"),
                        EpisodeInfo(number=2, url="https://aniwatchtv.ro/lets-go-kaikigumi-episode-2/", episode_id="9651", title="Ep 2"),
                    ],
                )
            ],
        )
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        with patch.object(adapter, "analyze_series", return_value=analysis) as mock_analyze:
            overview_pat = wf_series.detect_episode_pattern("https://aniwatchtv.ro/anime/lets-go-kaikigumi/")
            self.assertIsNotNone(overview_pat)
            self.assertEqual(overview_pat.series_title, "Season 1")
            self.assertEqual(overview_pat.main_series_title, "Lets Go Kaikigumi")
            self.assertEqual(overview_pat.format_url(1), "https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/")
            self.assertEqual(overview_pat.format_url(2), "https://aniwatchtv.ro/lets-go-kaikigumi-episode-2/")

            multi = wf_series.probe_all_seasons(overview_pat)
            self.assertEqual(multi.total_episodes, 2)
            ep_urls = multi.seasons[0].get_episode_urls()
            self.assertEqual(ep_urls[0][0], "https://aniwatchtv.ro/lets-go-kaikigumi-episode-1-2/")
            self.assertEqual(ep_urls[1][0], "https://aniwatchtv.ro/lets-go-kaikigumi-episode-2/")
            # Cached _adapter_multi avoids duplicate analyze_series calls
            mock_analyze.assert_called_once()

    def test_expand_multilink_series_uses_adapter_and_fallback(self):
        analysis = SeriesAnalysis(
            site_id="aniwatchtv_ro",
            url="https://aniwatchtv.ro/anime/bleach-tybw/",
            anime_id="15401",
            title="Bleach TYBW",
            status="completed",
            is_completed=True,
            is_ongoing=False,
            total_episodes=2,
            seasons=[
                SeasonData(
                    season_number=1,
                    season_title="Season 1",
                    anime_id="15401",
                    episodes=[
                        EpisodeInfo(number=1, url="https://aniwatchtv.ro/bleach-tybw-episode-1/", episode_id="101"),
                        EpisodeInfo(number=2, url="https://aniwatchtv.ro/bleach-tybw-episode-2/", episode_id="102"),
                    ],
                )
            ],
        )
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        with patch.object(adapter, "analyze_series", return_value=analysis):
            expanded, summaries = wf_series.expand_multilink_series([
                "https://aniwatchtv.ro/anime/bleach-tybw/",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            ])

        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["episodes_count"], 2)
        self.assertEqual(len(expanded), 3)
        self.assertEqual(expanded[0][0], "https://aniwatchtv.ro/bleach-tybw-episode-1/")
        self.assertEqual(expanded[2], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")


class TestWorkflowStreamSnifferAdapterIntegration(unittest.TestCase):
    def tearDown(self):
        deactivate_workflow_redirection()

    def test_sniff_stream_delegates_to_adapter_and_download_uses_redirected_sniffer(self):
        activate_workflow_redirection()
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        resolved = ResolvedStream(
            stream_url="https://hls1.drama1.cfd/p/xyz/master.m3u8",
            title="Bleach TYBW - Episode 13",
            referer="https://zokoanime.video/",
            headers={"Referer": "https://zokoanime.video/", "Origin": "https://zokoanime.video"},
            subtitles=[{"url": "https://hls1.drama1.cfd/en.vtt", "lang": "en", "label": "English", "default": True}],
            backup_urls=["https://hls.dramahot.top/p/xyz/master.m3u8"],
            skip_segments={"intro": {"start": 90, "end": 180}},
            ip_version=4,
            manifest_text="#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000\n1080.m3u8\n",
        )
        with patch.object(adapter, "resolve_stream", return_value=resolved) as mock_res:
            sniffed = download.sniff_stream("https://aniwatchtv.ro/bleach-tybw-episode-13/", browser_mode="http_only")

        mock_res.assert_called_once()
        self.assertIsNotNone(sniffed)
        self.assertEqual(sniffed["stream_url"], "https://hls1.drama1.cfd/p/xyz/master.m3u8")
        self.assertEqual(sniffed["referer"], "https://zokoanime.video/")
        self.assertEqual(sniffed["skip_segments"], {"intro": {"start": 90, "end": 180}})
        self.assertEqual(sniffed["backup_urls"], ["https://hls.dramahot.top/p/xyz/master.m3u8"])

    def test_sniff_stream_cancelled_and_cloudflare_challenge(self):
        ev = threading.Event()
        ev.set()
        self.assertIsNone(wf_sniffer.sniff_stream("https://aniwatchtv.ro/bleach-tybw-episode-1/", cancel_event=ev))

        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        cf_stream = ResolvedStream(
            stream_url=None,
            title="Blocked",
            referer="https://aniwatchtv.ro/",
            headers={},
            cloudflare_challenge=True,
        )
        with patch.object(adapter, "resolve_stream", return_value=cf_stream):
            out = wf_sniffer.sniff_stream("https://aniwatchtv.ro/bleach-tybw-episode-1/")
        self.assertTrue(out.get("cloudflare_challenge"))
        self.assertIsNone(out.get("stream_url"))

    def test_sniff_stream_cancel_during_adapter_http_only_and_sub_fallback_title(self):
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")

        # 1. cancel_event set inside adapter.resolve_stream stops before _http_sniff_stream
        ev = threading.Event()

        def cancel_mid_resolve(**kwargs):
            ev.set()
            return None

        with patch.object(adapter, "resolve_stream", side_effect=cancel_mid_resolve), \
             patch.object(wf_sniffer, "_http_sniff_stream", side_effect=AssertionError("Must not fall through after cancel")):
            self.assertIsNone(wf_sniffer.sniff_stream("https://aniwatchtv.ro/bleach-tybw-episode-1/", cancel_event=ev))

        # 2. browser_mode='http_only' returns None cleanly without redundant _http_sniff_stream
        with patch.object(adapter, "resolve_stream", return_value=None), \
             patch.object(wf_sniffer, "_http_sniff_stream", side_effect=AssertionError("Must not re-run http_only")):
            self.assertIsNone(wf_sniffer.sniff_stream("https://aniwatchtv.ro/bleach-tybw-episode-1/", browser_mode="http_only"))

        # 3. SUB fallback title is not falsely rewritten to DUB when audio_pref='dub'
        sub_fallback = ResolvedStream(
            stream_url="https://cdn.example.invalid/master.m3u8",
            title="Bleach - Episode 1 English SUB",
            referer="https://zokoanime.video/",
            headers={"Referer": "https://zokoanime.video/", "Origin": "https://zokoanime.video"},
        )
        with patch.object(adapter, "resolve_stream", return_value=sub_fallback):
            res = wf_sniffer.sniff_stream("https://aniwatchtv.ro/bleach-tybw-episode-1/", audio_pref="dub")
        self.assertEqual(res["title"], "Bleach - Episode 1 English SUB")

    def test_workflow_server_import_registers_domains_immediately(self):
        code = (
            "import os; os.environ['WORKFLOW_DISABLE_WATCHER'] = '1'; "
            "import workflow_engine.server, download; "
            "assert 'aniwatchtv.ro' in download._known_sniff_domains; "
            "print('DOMAINS_REGISTERED_ON_IMPORT')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
        self.assertIn("DOMAINS_REGISTERED_ON_IMPORT", proc.stdout)


if __name__ == "__main__":
    unittest.main()
