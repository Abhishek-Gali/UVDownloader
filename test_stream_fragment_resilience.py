import unittest
from unittest.mock import MagicMock, patch
import os
import download

class TestStreamFragmentResilienceAndTracking(unittest.TestCase):
    def test_fragment_stats_tracker_complete(self):
        tracker = download.FragmentStatsTracker()
        tracker.start_stream("test_movie.mp4", 100, "Test Movie")
        for i in range(1, 101):
            tracker.record_received("test_movie.mp4", i)

        stats = tracker.get_stats("test_movie.mp4")
        self.assertIsNotNone(stats)
        self.assertEqual(stats["total"], 100)
        self.assertEqual(stats["received"], 100)
        self.assertEqual(stats["skipped"], [])

    def test_fragment_stats_tracker_skipped(self):
        tracker = download.FragmentStatsTracker()
        tracker.start_stream("corrupt_movie.mp4", 50, "Corrupt Movie")
        for i in range(1, 49):
            tracker.record_received("corrupt_movie.mp4", i)
        tracker.record_skipped("corrupt_movie.mp4", 49)
        tracker.record_skipped("corrupt_movie.mp4", 50)

        stats = tracker.get_stats("corrupt_movie.mp4")
        self.assertIsNotNone(stats)
        self.assertEqual(stats["total"], 50)
        self.assertEqual(stats["received"], 48)
        self.assertEqual(stats["skipped"], [49, 50])

    def test_resilient_download_fragment_retries_on_error(self):
        from yt_dlp.downloader.fragment import FragmentFD
        from yt_dlp.utils import DownloadError

        mock_self = MagicMock()
        mock_self.temp_name = lambda x: x + ".part"
        mock_self.to_screen = MagicMock()

        ctx = {
            'filename': 'video.mp4',
            'tmpfilename': 'video.mp4.temp',
            'fragment_index': 1281
        }

        # Simulate 2 failures with DownloadError('Did not get any data blocks'), then success on attempt 3
        attempts = [0]
        def fake_orig(s, c, u, info, headers=None, request_data=None):
            attempts[0] += 1
            if attempts[0] < 3:
                raise DownloadError("Did not get any data blocks")
            return True

        with patch('download._orig_download_fragment', side_effect=fake_orig):
            with patch('time.sleep', return_value=None):
                ok = download.FragmentFD._download_fragment(mock_self, ctx, 'http://cdn/frag1281.ts', {})
                self.assertTrue(ok)
                self.assertEqual(attempts[0], 3)

    def test_live_progress_tracker_shows_frags(self):
        tracker = download.ClaudeLiveProgressTracker(total_items=1)
        tracker.update({
            'thread_id': 1,
            'status': 'downloading',
            'downloaded_bytes': 85000,
            'total_bytes': 100000,
            'speed': 10000000,
            'eta': 5,
            'fragment_index': 1280,
            'fragment_count': 1494,
            'title': 'Godzilla Minus One'
        })
        self.assertEqual(tracker.active_threads[1]['frag_idx'], 1280)
        self.assertEqual(tracker.active_threads[1]['frag_cnt'], 1494)

    def test_stream_query_forwarder_appends_token_to_same_host_without_query(self):
        from yt_dlp import YoutubeDL
        fake_ydl = YoutubeDL({'quiet': True})
        seen_urls = []
        fake_ydl.urlopen = lambda req: seen_urls.append(req.url if hasattr(req, 'url') else str(req)) or "OK"

        master = "https://cdn.example.com/pl/abc?token=secret123"
        download._attach_stream_query_forwarder(fake_ydl, master)

        class _Req:
            def __init__(self, u):
                self.url = u

        # Same host, no query -> token appended
        fake_ydl.urlopen(_Req("https://cdn.example.com/pl/abc/variant"))
        # Same host, already has query -> untouched
        fake_ydl.urlopen(_Req("https://cdn.example.com/pl/abc/seg?part=1"))
        # Different host -> untouched
        fake_ydl.urlopen(_Req("https://other.example.com/key"))

        self.assertEqual(seen_urls, [
            "https://cdn.example.com/pl/abc/variant?token=secret123",
            "https://cdn.example.com/pl/abc/seg?part=1",
            "https://other.example.com/key",
        ])

    def test_resilient_download_fragment_propagates_cancellation(self):
        from yt_dlp.downloader.fragment import FragmentFD
        from yt_dlp.utils import DownloadCancelled

        mock_self = MagicMock()
        mock_self.temp_name = lambda x: x + ".part"
        ctx = {'filename': 'video.mp4', 'tmpfilename': 'video.mp4.temp', 'fragment_index': 1}
        attempts = [0]

        def fake_orig(s, c, u, info, headers=None, request_data=None):
            attempts[0] += 1
            raise DownloadCancelled("Download cancelled by user")

        with patch('download._orig_download_fragment', side_effect=fake_orig):
            with self.assertRaises(DownloadCancelled):
                download.FragmentFD._download_fragment(mock_self, ctx, 'http://cdn/frag1.ts', {})
        self.assertEqual(attempts[0], 1)

    def test_classify_stream_url_identifies_manifests_and_rejects_segments(self):
        from stream_sniffer import _classify_stream_url

        self.assertEqual(_classify_stream_url("https://cdn.example.com/hls/master.m3u8?t=1"), 1)
        self.assertEqual(_classify_stream_url("https://cdn.example.com/hls/playlist.m3u8"), 1)
        self.assertEqual(_classify_stream_url("https://cdn.example.com/hls/720p/index.m3u8"), 2)
        self.assertEqual(_classify_stream_url("https://cdn.example.com/stream?id=9&format=m3u8"), 2)
        self.assertEqual(_classify_stream_url("https://cdn.example.com/dash/manifest.mpd"), 3)
        self.assertEqual(_classify_stream_url("https://cdn.example.com/video.mp4?token=abc"), 4)
        self.assertIsNone(_classify_stream_url("https://cdn.example.com/seg001.ts?token=abc"))
        self.assertIsNone(_classify_stream_url("https://doubleclick.net/ads/master.m3u8"))

    def test_extract_streams_from_json_finds_embedded_m3u8(self):
        from stream_sniffer import _extract_streams_from_json

        payload = {
            "sources": [
                {"file": "https://cdn.example.com/v1/master.m3u8", "type": "hls"},
                {"file": "https://cdn.example.com/v1/720p.mp4", "type": "mp4"},
            ],
            "backup": {"hls": "https://backup.example.com/stream/playlist"},
        }
        streams = _extract_streams_from_json(payload, "https://player.example.com/", {"referer": "https://player.example.com/"})
        urls = [s["url"] for s in streams]
        self.assertIn("https://cdn.example.com/v1/master.m3u8", urls)
        self.assertIn("https://cdn.example.com/v1/720p.mp4", urls)
        self.assertIn("https://backup.example.com/stream/playlist", urls)

    def test_is_stream_manifest_url_in_download(self):
        self.assertTrue(download._is_stream_manifest_url("https://cdn.example.com/master.m3u8?token=1"))
        self.assertTrue(download._is_stream_manifest_url("https://cdn.example.com/video?type=hls"))
        self.assertTrue(download._is_stream_manifest_url("https://cdn.example.com/hls3/abc/master.txt"))
        self.assertFalse(download._is_stream_manifest_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))

    def test_detect_series_from_page_finds_episode_on_landing_page(self):
        from series_detector import detect_series_from_page

        landing_url = "https://anime.example.com/watch/my-show"
        fake_html = '''
        <html><body>
            <a href="/watch/other-show-episode-5">Other</a>
            <a href="/watch/my-show-episode-2">Ep 2</a>
            <a href="/watch/my-show-episode-1">Ep 1</a>
        </body></html>
        '''
        with patch("series_detector.fetch_page_html", return_value=fake_html):
            pattern = detect_series_from_page(landing_url)

        self.assertIsNotNone(pattern)
        self.assertEqual(pattern.current_episode, 1)
        self.assertIn("my-show-episode-1", pattern.original_url)

    def test_self_update_already_up_to_date(self):
        with patch("shutil.which", return_value="git"), \
             patch("os.path.isdir", return_value=True), \
             patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0, stdout="", stderr=""),
                MagicMock(returncode=0, stdout="0\n", stderr=""),
            ]
            self.assertTrue(download.self_update())
            self.assertEqual(mock_run.call_count, 2)

    def test_stream_prefetcher_enforces_buffer_size(self):
        import threading
        urls = [f"https://anime.example.com/ep-{i}" for i in range(1, 8)]
        prefetcher = download.StreamPrefetcher(urls, max_workers=1, buffer_size=2)

        with download._STREAM_CACHE_LOCK:
            download._STREAM_CACHE.clear()

        sniff_calls = []

        def fake_sniff(u, timeout=35):
            sniff_calls.append(u)
            if len(sniff_calls) >= 2:
                # Signal stop once buffer_size (2) is reached
                threading.Timer(0.1, prefetcher.stop).start()
            return {"stream_url": f"https://cdn.example.com/{u.rsplit('/', 1)[-1]}.m3u8"}

        with patch("download.is_sniffer_available", return_value=True), \
             patch("download.sniff_stream", side_effect=fake_sniff), \
             patch("download.time.sleep", return_value=None):
            prefetcher._run()

        self.assertEqual(len(sniff_calls), 2)
        with download._STREAM_CACHE_LOCK:
            self.assertEqual(len(download._STREAM_CACHE), 2)
            download._STREAM_CACHE.clear()

    def test_check_episode_exists_retries_on_rate_limit(self):
        import series_detector
        resp_429 = MagicMock(status_code=429, text="Rate limited", url="https://anime.example.com/ep-2")
        resp_200 = MagicMock(status_code=200, text="<html><body>Episode 2</body></html>", url="https://anime.example.com/ep-2")

        with patch("curl_cffi.requests.get", side_effect=[resp_429, resp_200]) as mock_get, \
             patch("series_detector.resolve_doh_ip", return_value=None), \
             patch("series_detector.is_soft_404_or_home", return_value=False), \
             patch("time.sleep", return_value=None):
            exists = series_detector.check_episode_exists("https://anime.example.com/ep-2")

        self.assertTrue(exists)
        self.assertEqual(mock_get.call_count, 2)


if __name__ == '__main__':
    unittest.main()
