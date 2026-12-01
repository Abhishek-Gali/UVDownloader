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

    def test_stream_query_forwarder_supports_cdn_subdomains(self):
        from yt_dlp import YoutubeDL
        fake_ydl = YoutubeDL({'quiet': True})
        seen_urls = []
        fake_ydl.urlopen = lambda req: seen_urls.append(req.url if hasattr(req, 'url') else str(req)) or "OK"

        master = "https://master.cdn.example.com/pl/abc?token=secret123"
        download._attach_stream_query_forwarder(fake_ydl, master)

        class _Req:
            def __init__(self, u):
                self.url = u

        fake_ydl.urlopen(_Req("https://edge1.cdn.example.com/seg1.ts"))
        fake_ydl.urlopen(_Req("https://edge1.cdn.example.com/seg2.ts?part=1"))
        fake_ydl.urlopen(_Req("https://otherdomain.org/key"))

        self.assertEqual(seen_urls, [
            "https://edge1.cdn.example.com/seg1.ts?token=secret123",
            "https://edge1.cdn.example.com/seg2.ts?part=1",
            "https://otherdomain.org/key",
        ])

    def test_build_sniffed_ydl_opts_preserves_auth_headers_and_impersonation(self):
        sniffed = {
            "stream_url": "https://cdn.example.com/master.m3u8",
            "referer": "https://player.example.com/",
            "headers": {
                "referer": "https://player.example.com/",
                "origin": "https://player.example.com",
                "authorization": "Bearer abc",
                "x-stream-token": "xyz",
                "host": "cdn.example.com",
            },
        }
        with patch("download._get_impersonate_opts", return_value={"impersonate": "chrome"}):
            opts = download._build_sniffed_ydl_opts(sniffed, custom_headers={"Referer": "https://override.example.com/"})
        self.assertEqual(opts["http_headers"]["Referer"], "https://override.example.com/")
        self.assertNotIn("referer", opts["http_headers"])
        self.assertEqual(opts["http_headers"]["authorization"], "Bearer abc")
        self.assertEqual(opts["http_headers"]["x-stream-token"], "xyz")
        self.assertNotIn("host", opts["http_headers"])
        self.assertIn("impersonate", opts)

    def test_download_single_video_fails_when_fragments_skipped(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_ydl = MagicMock()
            mock_ydl.__enter__.return_value = mock_ydl
            mock_ydl.in_download_archive.return_value = False
            mock_ydl.extract_info.return_value = {
                "title": "Broken Stream",
                "fragment_stats": {"total": 100, "received": 95, "skipped": [12, 13, 14, 15, 16]},
            }
            with patch("download.YoutubeDL", return_value=mock_ydl), \
                 patch("download.get_url_info", return_value=("video", {"id": "abc", "title": "Broken Stream"})):
                res = download.download_single_video(
                    "https://cdn.example.com/master.m3u8",
                    tmpdir,
                    _auto_sniffed=True,
                )
            self.assertFalse(res["success"])
            self.assertTrue(res.get("partial"))

    def test_server_run_download_job_executes_without_urlparse_crash(self):
        import tempfile
        import server
        with tempfile.TemporaryDirectory() as tmpdir:
            tid = "testjob1"
            with server.tasks_lock:
                server.tasks_store[tid] = {
                    "id": tid,
                    "status": "queued",
                    "urls": ["https://example.com/ep-1"],
                    "results": [],
                    "completed_count": 0,
                }
            with patch("server.download_single_video", return_value={"url": "https://example.com/ep-1", "success": True, "count": 1}) as mock_dl:
                server.run_download_job(
                    task_id=tid,
                    urls=[("https://example.com/ep-1", os.path.join("Show Name", "Season 1"))],
                    target_dir=tmpdir,
                    audio_only=False,
                    max_resolution=1080,
                    max_workers=2,
                )
            with server.tasks_lock:
                st = server.tasks_store.pop(tid)
            self.assertEqual(st["status"], "completed")
            called_out = mock_dl.call_args.kwargs["output_path"]
            self.assertTrue(called_out.endswith(os.path.join("Show Name", "Season 1")))

    def test_soft_404_allows_word_terror(self):
        import series_detector
        html = "<html><head><title>Watch Terror Episode 1</title></head><body>ok</body></html>"
        self.assertFalse(series_detector.is_soft_404_or_home(html, "https://example.com/terror-episode-1"))

    def test_classify_stream_url_ignores_subdomain_sub_substring(self):
        from stream_sniffer import _classify_stream_url
        self.assertEqual(_classify_stream_url("https://sub2.cdn.example.com/hls/720p/index.m3u8"), 2)
        self.assertEqual(_classify_stream_url("https://cdn.example.com/hls/audio_eng.m3u8"), 8)

    def test_http_only_sniff_extracts_stream_without_playwright(self):
        import stream_sniffer

        class _FakeResp:
            status_code = 200
            url = "https://site.example.com/watch/ep-1"
            headers = {"content-type": "text/html; charset=utf-8"}
            text = (
                '<html><head><title>Demo Show Episode 1 - Watch Online</title></head>'
                '<body><script>window.player = {file: "https://cdn.example.com/hls/master.m3u8?token=abc"};</script></body></html>'
            )
            cookies = {}

        with patch("curl_cffi.requests.get", return_value=_FakeResp()), \
             patch("series_detector.resolve_doh_ip", return_value=None), \
             patch("stream_sniffer.is_browser_sniffer_available", return_value=False):
            res = stream_sniffer.sniff_stream(
                "https://site.example.com/watch/ep-1",
                browser_mode="http_only",
            )
        self.assertIsNotNone(res)
        self.assertEqual(res["stream_url"], "https://cdn.example.com/hls/master.m3u8?token=abc")
        self.assertIn("Demo Show Episode 1", res.get("title", ""))

    def test_identify_url_metadata_direct_stream_and_og_fallback(self):
        direct = download.identify_url_metadata("https://cdn.example.com/media/movie_1080p.m3u8")
        self.assertTrue(direct["success"])
        self.assertEqual(direct["content_type"], "stream")
        self.assertIn("movie 1080p", direct["title"])

        class _FakeMetaResp:
            status_code = 200
            text = (
                '<html><head>'
                '<meta property="og:title" content="Sample Series S01E01">'
                '<meta property="og:image" content="/posters/s1.jpg">'
                '</head><body></body></html>'
            )

        with patch("download.get_url_info", return_value=("video", None)), \
             patch("curl_cffi.requests.get", return_value=_FakeMetaResp()):
            web_meta = download.identify_url_metadata("https://portal.example.com/watch/sample-s01e01")
        self.assertTrue(web_meta["success"])
        self.assertEqual(web_meta["title"], "Sample Series S01E01")
        self.assertEqual(web_meta["thumbnail"], "https://portal.example.com/posters/s1.jpg")

    def test_series_detector_s01e02_and_1x02_patterns(self):
        import series_detector
        p1 = series_detector.detect_episode_pattern("https://portal.example.com/show/s02e05")
        self.assertIsNotNone(p1)
        self.assertEqual(p1.season_number, 2)
        self.assertEqual(p1.current_episode, 5)

        p2 = series_detector.detect_episode_pattern("https://portal.example.com/show/1x04")
        self.assertIsNotNone(p2)
        self.assertEqual(p2.season_number, 1)
        self.assertEqual(p2.current_episode, 4)

    def test_download_single_video_format_fallback_and_retry_paths(self):
        import tempfile
        from yt_dlp.utils import DownloadError

        seen_formats = []

        class _BaseMockYdl:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def add_post_processor(self, *args, **kwargs):
                pass
            def in_download_archive(self, info):
                return False

        class _OkYdl(_BaseMockYdl):
            def __init__(self, opts):
                self.opts = opts
                seen_formats.append(opts.get("format"))
            def extract_info(self, url, download=True):
                return {"title": "OK", "id": "ok1"}

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("download.YoutubeDL", side_effect=_OkYdl), \
                 patch("download.get_url_info", return_value=("video", {"id": "ok1", "title": "OK"})):
                res = download.download_single_video("https://example.com/v", tmpdir, max_resolution=1080)
            self.assertTrue(res["success"])
            self.assertIn("/bestvideo+bestaudio/best", seen_formats[0])

            # Native HLS error triggers hls_prefer_native=False retry
            calls = []
            class _HlsRetryYdl(_BaseMockYdl):
                def __init__(self, opts):
                    calls.append(dict(opts))
                def extract_info(self, url, download=True):
                    if len(calls) == 1:
                        raise DownloadError("hls fragment error: unable to open for reading")
                    return {"title": "Fixed HLS", "id": "hls1"}

            with patch("download.YoutubeDL", side_effect=_HlsRetryYdl), \
                 patch("download.get_url_info", return_value=("video", {"id": "hls1", "title": "Fixed HLS"})):
                res2 = download.download_single_video("https://cdn.example.com/master.m3u8", tmpdir, _auto_sniffed=True)
            self.assertTrue(res2["success"])
            self.assertEqual(len(calls), 2)
            self.assertIs(calls[1].get("hls_prefer_native"), False)

            # Subtitle error triggers embed_subtitles=False retry
            sub_calls = []
            class _SubRetryYdl(_BaseMockYdl):
                def __init__(self, opts):
                    sub_calls.append(dict(opts))
                def extract_info(self, url, download=True):
                    if len(sub_calls) == 1:
                        raise DownloadError("Unable to download video subtitles: HTTP Error 429")
                    return {"title": "No Sub", "id": "sub1"}

            with patch("download.YoutubeDL", side_effect=_SubRetryYdl), \
                 patch("download.get_url_info", return_value=("video", {"id": "sub1", "title": "No Sub"})):
                res3 = download.download_single_video("https://example.com/subvid", tmpdir, embed_subtitles=True)
            self.assertTrue(res3["success"])
            self.assertEqual(len(sub_calls), 2)
            self.assertFalse(sub_calls[1].get("writesubtitles", False))

    def test_server_open_browser_and_browser_mode_payload(self):
        from fastapi.testclient import TestClient
        import server

        client = TestClient(server.app)
        with patch("browser_launcher.launch_browser", return_value=True) as mock_launch:
            r = client.post("/api/open-browser", json={"browser": "chrome", "url": "https://example.com"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["success"])
        mock_launch.assert_called_once_with("chrome", "https://example.com")

        with patch("server.threading.Thread") as mock_thread:
            mock_thread.return_value.start.return_value = None
            r2 = client.post("/api/download", json={
                "urls": "https://example.com/watch/1",
                "browser_mode": "http_only",
            })
        self.assertEqual(r2.status_code, 200)
        data = r2.json()
        self.assertTrue(data["success"])
        tid = data.get("task_id")
        if tid:
            with server.tasks_lock:
                server.tasks_store.pop(tid, None)

    def test_classify_stream_url_rejects_telemetry_gif_with_embedded_m3u8(self):
        from stream_sniffer import _classify_stream_url
        self.assertIsNone(
            _classify_stream_url(
                "https://prd.jwpltx.com/v1/jwplayer6/ping.gif?mu=https://fetch.nexabloom.top/master.m3u8?token=abc"
            )
        )
        self.assertIsNone(
            _classify_stream_url(
                "https://metrics.example.org/beacon.gif?u=https://cdn.example.com/master.m3u8"
            )
        )

    def test_otakuthemes_servers_and_manifest_qualities_no_duplicate_sniff(self):
        import base64
        import json
        import stream_sniffer
        from yt_dlp.utils import DownloadError

        h_zoko = base64.b64encode(b"https://zokoanime.video/stream/mal/1/2/sub").decode()
        h_mega = base64.b64encode(b"https://megaplay.buzz/stream/mal/1/2/sub").decode()
        h_dub = base64.b64encode(b"https://zokoanime.video/stream/mal/1/2/dub").decode()
        api_html = (
            f'<div class="item server-item" data-type="dub" data-server-name="Fast Player" data-hash="{h_dub}"></div>'
            f'<div class="item server-item" data-type="sub" data-server-name="HD-1" data-hash="{h_mega}"></div>'
            f'<div class="item server-item" data-type="sub" data-server-name="Fast Player" data-hash="{h_zoko}"></div>'
        )
        page_html = '{"rest_url":"https:\\/\\/aniwatchtv.ro\\/wp-json\\/v1\\/otakuthemes\\/","post_id":"32343"}'
        servers = stream_sniffer._resolve_otakuthemes_servers(
            page_html,
            "https://aniwatchtv.ro/demo-ep-2/",
            lambda u, r: (json.dumps({"html": api_html}), u, {}),
        )
        self.assertEqual(len(servers), 3)
        self.assertEqual(servers[0][0], "https://zokoanime.video/stream/mal/1/2/sub")
        self.assertEqual(servers[1][0], "https://megaplay.buzz/stream/mal/1/2/sub")
        self.assertEqual(servers[2][0], "https://zokoanime.video/stream/mal/1/2/dub")

        manifest = (
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=2600000,RESOLUTION=1920x1080\n1080.m3u8\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=1200000,RESOLUTION=1280x720\n720.m3u8\n"
        )
        quals = download._parse_hls_manifest_qualities(manifest)
        self.assertEqual([q["height"] for q in quals], [1080, 720])

        class _ErrYdl:
            def __init__(self, opts):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def add_post_processor(self, *args, **kwargs):
                pass
            def extract_info(self, url, download=True):
                raise DownloadError("HTTP Error 403: Forbidden")

        test_url = "https://aniwatchtv.ro/unique-no-dup-sniff-ep-99/"
        download._full_info_cache.pop(test_url, None)
        with download._STREAM_CACHE_LOCK:
            download._STREAM_CACHE.pop(test_url, None)

        with patch(
            "stream_sniffer.sniff_stream",
            return_value={
                "stream_url": "https://cdn.example.com/master.m3u8",
                "referer": "https://zokoanime.video/",
                "headers": {"referer": "https://zokoanime.video/"},
                "manifest_text": manifest,
            },
        ) as mock_sniff, patch("download.YoutubeDL", side_effect=_ErrYdl):
            fallback_quals = download.probe_available_video_qualities(test_url)

        self.assertEqual(mock_sniff.call_count, 1)
        self.assertEqual([q["height"] for q in fallback_quals], [1080, 720])
        download._full_info_cache.pop(test_url, None)
        with download._STREAM_CACHE_LOCK:
            download._STREAM_CACHE.pop(test_url, None)


class TestCurlCffiHlsRelay(unittest.TestCase):
    """Tests for _get_impersonate_opts and _CurlCffiHlsRelay 403 fallback."""

    def test_edge_browser_maps_to_chrome_impersonation(self):
        """Edge cookies_from_browser should use modern chrome TLS impersonation, not legacy edge99/101."""
        from unittest.mock import patch
        with patch("yt_dlp.networking.impersonate.ImpersonateRequestHandler.__subclasses__", return_value=[object]):
            opts = download._get_impersonate_opts("edge")
        self.assertEqual(str(opts.get("impersonate")), "chrome")
        self.assertEqual(opts.get("extractor_args", {}).get("generic", {}).get("impersonate"), ["chrome"])

    def test_relay_rewrites_m3u8_and_proxies_segments(self):
        """_CurlCffiHlsRelay rewrites playlists and serves segments via curl_cffi Chrome session."""
        import urllib.request
        from unittest.mock import MagicMock, patch

        master_body = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000\n1080/index.m3u8?tok=1\n"
        variant_body = b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\nseg0.ts\n'
        seg_bytes = b"\x47\x40\x00\x10TS_DATA"

        class _FakeResp:
            def __init__(self, status_code, content, url, ctype):
                self.status_code = status_code
                self.content = content
                self.url = url
                self.headers = {"content-type": ctype}

        def _fake_get(target_u, **kwargs):
            if "master.m3u8" in target_u:
                return _FakeResp(200, master_body, target_u, "application/vnd.apple.mpegurl")
            if "1080/index.m3u8" in target_u:
                return _FakeResp(200, variant_body, target_u, "application/vnd.apple.mpegurl")
            return _FakeResp(200, seg_bytes, target_u, "video/mp2t")

        fake_session = MagicMock()
        fake_session.get.side_effect = _fake_get
        fake_session.cookies = MagicMock()

        with patch("curl_cffi.requests.Session", return_value=fake_session):
            relay = download._CurlCffiHlsRelay(
                stream_url="https://cdn.example.com/anime/master.m3u8?t=sub",
                referer="https://megaplay.buzz/",
            )
            try:
                with urllib.request.urlopen(relay.root_url, timeout=5) as r:
                    rewritten_master = r.read().decode("utf-8")
                self.assertIn("http://127.0.0.1:", rewritten_master)
                self.assertIn("/hls/stream.m3u8?u=", rewritten_master)

                variant_line = [ln for ln in rewritten_master.splitlines() if ln.startswith("http://")][0]
                with urllib.request.urlopen(variant_line, timeout=5) as r2:
                    rewritten_variant = r2.read().decode("utf-8")
                self.assertIn('URI="http://127.0.0.1:', rewritten_variant)

                seg_line = [ln for ln in rewritten_variant.splitlines() if ln.startswith("http://")][0]
                with urllib.request.urlopen(seg_line, timeout=5) as r3:
                    got_seg = r3.read()
                self.assertEqual(got_seg, seg_bytes)
            finally:
                relay.close()

    def test_download_single_video_falls_back_to_curl_cffi_relay_on_403(self):
        """When yt-dlp hits HTTP 403 on a sniffed .m3u8, download_single_video retries via _CurlCffiHlsRelay."""
        import tempfile
        from unittest.mock import MagicMock, patch

        seen_urls = []

        class _FakeYdl:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def add_post_processor(self, *args, **kwargs):
                pass

            def extract_info(self, target_url, download=True):
                seen_urls.append(target_url)
                if target_url.startswith("https://"):
                    raise Exception("ERROR: [generic] master.m3u8: HTTP Error 403: Forbidden")
                return {"title": "Episode 2", "ext": "mp4"}

        fake_relay = MagicMock()
        fake_relay.root_url = "http://127.0.0.1:55555/hls/master.m3u8?u=abc"

        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                patch("download.get_url_info", return_value=("video", {})),
                patch("download.YoutubeDL", side_effect=_FakeYdl),
                patch("download._CurlCffiHlsRelay", return_value=fake_relay),
            ):
                res = download.download_single_video(
                    url="https://fetch.nexabloom.top/anime/abc/master.m3u8?t=sub",
                    output_path=tmpdir,
                    _auto_sniffed=True,
                    source_address="0.0.0.0",
                )

        self.assertTrue(res.get("success"), msg=res)
        self.assertEqual(len(seen_urls), 2)
        self.assertTrue(seen_urls[0].startswith("https://"))
        self.assertEqual(seen_urls[1], fake_relay.root_url)
        fake_relay.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
