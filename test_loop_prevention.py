"""Regression tests for loop prevention, circular dependency removal, cancellation, and Windows QuickEdit handling."""

import io
import subprocess
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import browser_launcher
import download
import gui
import series_detector
import server
import stream_sniffer


class TestLoopAndStallPrevention(unittest.TestCase):

    def test_no_circular_import_and_shared_browser_semaphore(self):
        """series_detector and stream_sniffer share browser_launcher._BROWSER_SEMAPHORE without circular import."""
        self.assertIs(stream_sniffer._SNIFFER_SEMAPHORE, browser_launcher._BROWSER_SEMAPHORE)

    def test_fetch_page_html_does_not_open_visible_browser_by_default(self):
        """Background fetch_page_html must not open visible=True browser windows unless allow_visible=True."""
        mock_resp = MagicMock(status_code=403, text="Just a moment...")
        with patch("series_detector.resolve_doh_ip", return_value=None), \
             patch("curl_cffi.requests.get", return_value=mock_resp), \
             patch("series_detector._fetch_with_playwright", return_value=None) as mock_pw:
            res = series_detector.fetch_page_html("https://example.com/show/ep-1")
        self.assertIsNone(res)
        mock_pw.assert_called_once()
        self.assertFalse(mock_pw.call_args.kwargs.get("visible"))

    def test_fetch_page_html_respects_cancel_event(self):
        """fetch_page_html exits immediately when cancel_event is already set."""
        ev = threading.Event()
        ev.set()
        with patch("series_detector._fetch_with_playwright") as mock_pw:
            res = series_detector.fetch_page_html("https://example.com/show/ep-1", cancel_event=ev)
        self.assertIsNone(res)
        mock_pw.assert_not_called()

    def test_download_single_video_aborts_exceeding_fallback_depth(self):
        """download_single_video must terminate cleanly if _fallback_depth exceeds _MAX_FALLBACK_DEPTH."""
        res = download.download_single_video(
            "https://example.com/video",
            "downloads",
            _fallback_depth=download._MAX_FALLBACK_DEPTH + 1,
        )
        self.assertFalse(res["success"])
        self.assertIn("Aborted fallback loop", res["message"])

    def test_download_single_video_preserves_relay_and_audio_pref_across_fallbacks(self):
        """Recursive fallbacks inside download_single_video preserve _curl_cffi_relay_attempted and audio_pref."""
        seen_calls = []

        class FakeYdl:
            def __init__(self, opts):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def add_post_processor(self, *args, **kwargs):
                pass
            def extract_info(self, url, download=True):
                seen_calls.append(url)
                if len(seen_calls) == 1:
                    raise Exception("did not get any data blocks")
                return {
                    "_type": "video",
                    "title": "Episode 1",
                    "requested_downloads": [{"filepath": "downloads/Episode 1.mp4"}],
                }

        with patch("download.get_url_info", return_value=("video", {"id": "ep1", "title": "Episode 1"})), \
             patch("download.YoutubeDL", FakeYdl), \
             patch("download._CurlCffiHlsRelay") as mock_relay, \
             patch("download._is_curl_cffi_available", return_value=True), \
             patch("download.has_subtitle_stream", return_value=True):
            mock_relay.return_value.root_url = "http://127.0.0.1:9999/hls/master.m3u8?u=x"
            res = download.download_single_video(
                "https://cdn.example.com/master.m3u8",
                "downloads",
                _auto_sniffed=True,
                _curl_cffi_relay_attempted=True,
                audio_pref="dub",
                embed_subtitles=False,
            )

        self.assertTrue(res["success"])
        # Relay should have been used on BOTH the initial attempt and the _hls_ffmpeg_fallback retry
        self.assertEqual(mock_relay.call_count, 2)

    def test_prefetcher_skips_visible_mode_and_ignores_unrelated_cache_entries(self):
        """StreamPrefetcher skips visible mode and is not blocked by unrelated _STREAM_CACHE keys."""
        pf_vis = download.StreamPrefetcher(["https://a.example/1", "https://a.example/2"], browser_mode="visible")
        pf_vis.start()
        self.assertIsNone(pf_vis.thread)

        with download._STREAM_CACHE_LOCK:
            download._STREAM_CACHE.clear()
            download._STREAM_CACHE["https://unrelated.example/probe1"] = {"stream_url": "https://cdn/1.m3u8"}
            download._STREAM_CACHE["https://unrelated.example/probe2"] = {"stream_url": "https://cdn/2.m3u8"}

        sniffed = []

        def fake_sniff(u, timeout=35, cancel_event=None):
            sniffed.append(u)
            return {"stream_url": f"https://cdn.example/{u.rsplit('/', 1)[-1]}.m3u8"}

        pf = download.StreamPrefetcher(
            ["https://series.example/ep-1", "https://series.example/ep-2"],
            max_workers=1,
            buffer_size=2,
        )
        try:
            with patch("download.is_sniffer_available", return_value=True), \
                 patch("download.sniff_stream", side_effect=fake_sniff), \
                 patch("download.time.sleep", return_value=None):
                pf._run()
            self.assertEqual(sniffed, ["https://series.example/ep-2"])
        finally:
            with download._STREAM_CACHE_LOCK:
                download._STREAM_CACHE.clear()

    def test_execute_stream_sniff_unblocks_promptly_on_cancel(self):
        """_execute_stream_sniff wakes promptly on cancel_event while awaiting active prefetch."""
        cancel_ev = threading.Event()
        target_url = "https://series.example/ep-waiting"
        with download._STREAM_CACHE_LOCK:
            download._STREAM_CACHE.clear()
            download._ACTIVE_PREFETCH_URL = target_url

        def trigger_cancel():
            time.sleep(0.05)
            cancel_ev.set()
            with download._STREAM_CACHE_LOCK:
                download._STREAM_CACHE_COND.notify_all()

        t = threading.Thread(target=trigger_cancel, daemon=True)
        t.start()
        started = time.monotonic()
        try:
            with patch("download.is_sniffer_available", return_value=True):
                res = download._execute_stream_sniff(target_url, "downloads", cancel_event=cancel_ev)
            elapsed = time.monotonic() - started
            self.assertIsNone(res)
            self.assertLess(elapsed, 2.0)
        finally:
            with download._STREAM_CACHE_LOCK:
                download._ACTIVE_PREFETCH_URL = None
                download._STREAM_CACHE.clear()

    def test_redirectors_prevent_reentrant_recursion(self):
        """ConsoleRedirector and LogTeeRedirector drop re-entrant writes and unwrap chained instances."""
        class ReentrantEmitter:
            def __init__(self):
                self.redirector = None
                self.count = 0
                class _Sig:
                    def __init__(self, outer):
                        self._outer = outer
                    def emit(self, text):
                        self._outer.count += 1
                        if self._outer.count < 5:
                            self._outer.redirector.write("reentrant")
                self.text_written = _Sig(self)

        buf = io.StringIO()
        emitter = ReentrantEmitter()
        r1 = gui.ConsoleRedirector(buf, emitter)
        emitter.redirector = r1
        r2 = gui.ConsoleRedirector(r1, emitter)
        self.assertIs(r2.original_stream, buf)
        r1.write("hello")
        self.assertEqual(emitter.count, 1)

        l1 = server.LogTeeRedirector(buf)
        l2 = server.LogTeeRedirector(l1)
        self.assertIs(l2.original_stream, buf)

    def test_subprocess_calls_use_devnull_and_timeout(self):
        """has_subtitle_stream and embed_soft_subtitles pass stdin=DEVNULL and finite timeout."""
        with patch("os.path.isfile", return_value=True), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="video\n")) as mock_run:
            self.assertFalse(download.has_subtitle_stream("fake.mp4"))
        self.assertEqual(mock_run.call_args.kwargs.get("stdin"), subprocess.DEVNULL)
        self.assertIsNotNone(mock_run.call_args.kwargs.get("timeout"))

    def test_disable_windows_quick_edit_non_tty_is_safe(self):
        """disable_windows_quick_edit returns False safely when stdin is not a TTY."""
        orig_flag = download._QUICK_EDIT_DISABLED
        try:
            download._QUICK_EDIT_DISABLED = False
            with patch.object(download.sys, "stdin", io.StringIO("")):
                self.assertFalse(download.disable_windows_quick_edit())
        finally:
            download._QUICK_EDIT_DISABLED = orig_flag

    def test_vtt_to_srt_conversion(self):
        """_vtt_to_srt converts WebVTT cues and timestamps into valid SRT format."""
        vtt = (
            "WEBVTT\n\n"
            "NOTE comment block\n\n"
            "00:01.250 --> 00:04.500 align:start\n"
            "<i>Hello</i> world!\n\n"
            "01:02:03.400 --> 01:02:05.800\n"
            "Second line\n"
        )
        srt = download._vtt_to_srt(vtt)
        self.assertIn("1\n00:00:01,250 --> 00:00:04,500\nHello world!", srt)
        self.assertIn("2\n01:02:03,400 --> 01:02:05,800\nSecond line", srt)

    def test_embed_soft_subtitles_saves_sidecar_srt_when_ffmpeg_missing(self):
        """When FFmpeg is unavailable, embed_soft_subtitles saves a sidecar .en.srt next to the video."""
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            vid_path = os.path.join(tmpdir, "Toradora Episode 1.mp4")
            sub_src = os.path.join(tmpdir, "source.vtt")
            with open(vid_path, "wb") as vf:
                vf.write(b"fake_mp4_bytes")
            with open(sub_src, "w", encoding="utf-8") as sf:
                sf.write("WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nSubtitle text here\n")

            tracks = [{"url": sub_src, "lang": "eng", "label": "English", "default": True}]
            with patch("download._find_ffmpeg_binary", return_value=None), \
                 patch("download._find_ffprobe_binary", return_value=None):
                ok = download.embed_soft_subtitles(vid_path, tracks, thread_id=1)

            self.assertTrue(ok)
            expected_srt = os.path.join(tmpdir, "Toradora Episode 1.en.srt")
            self.assertTrue(os.path.isfile(expected_srt))
            with open(expected_srt, "r", encoding="utf-8") as rf:
                content = rf.read()
            self.assertIn("00:00:01,000 --> 00:00:03,000", content)
            self.assertIn("Subtitle text here", content)

    def test_ensure_ffmpeg_installed_skips_winget_when_present(self):
        """ensure_ffmpeg_installed proceeds immediately without calling winget if FFmpeg is already present."""
        with patch("download._find_ffmpeg_binary", return_value="C:\\ffmpeg\\bin\\ffmpeg.exe"), \
             patch("download._find_ffprobe_binary", return_value="C:\\ffmpeg\\bin\\ffprobe.exe"), \
             patch("subprocess.run") as mock_run:
            self.assertTrue(download.ensure_ffmpeg_installed())
        mock_run.assert_not_called()

    def test_ensure_ffmpeg_installed_runs_winget_when_missing(self):
        """ensure_ffmpeg_installed runs winget install yt-dlp.FFmpeg when FFmpeg is missing on Windows."""
        with patch.object(download.os, "name", "nt"), \
             patch("download._find_ffmpeg_binary", side_effect=[None, "C:\\winget\\ffmpeg.exe"]), \
             patch("download._find_ffprobe_binary", return_value="C:\\winget\\ffprobe.exe"), \
             patch("shutil.which", return_value="C:\\Windows\\System32\\winget.exe"), \
             patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_run:
            self.assertTrue(download.ensure_ffmpeg_installed())
        mock_run.assert_called_once()
        cmd = mock_run.call_args[0][0]
        self.assertIn("winget.exe", cmd[0])
        self.assertEqual(cmd[1:5], ["install", "--id", "yt-dlp.FFmpeg", "-e"])

    def test_download_single_video_without_ffmpeg_no_nameerror(self):
        """download_single_video does not crash with NameError when FFmpeg is missing."""
        mock_ydl_inst = MagicMock()
        mock_ydl_inst.in_download_archive.return_value = False
        mock_ydl_inst.extract_info.return_value = {"id": "vid1", "title": "Test Video"}
        mock_ydl_cls = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl_inst

        with patch("download._find_ffmpeg_binary", return_value=None), \
             patch("download.get_url_info", return_value=("video", {"id": "vid1", "title": "Test Video"})), \
             patch("download.YoutubeDL", mock_ydl_cls):
            res = download.download_single_video(
                url="https://example.com/master.m3u8",
                output_path="./downloads",
                _auto_sniffed=True,
                external_subtitles=[{"url": "https://example.com/en.vtt", "lang": "en", "label": "English"}],
            )

        self.assertTrue(res["success"])
        ydl_opts = mock_ydl_cls.call_args[0][0]
        self.assertNotIn("writesubtitles", ydl_opts)

    def test_safe_replace_file_retries_permission_error(self):
        """_safe_replace_file retries transient Windows PermissionError before succeeding."""
        with patch("os.replace", side_effect=[PermissionError("WinError 5"), PermissionError("WinError 5"), None]) as mock_rep, \
             patch("time.sleep"):
            download._safe_replace_file("a.tmp", "a.mp4", retries=5, delay=0.01)
        self.assertEqual(mock_rep.call_count, 3)

    def test_embed_soft_subtitles_locked_file_falls_back_to_sidecar(self):
        """If _safe_replace_file raises PermissionError, embed_soft_subtitles saves sidecar .en.srt cleanly."""
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            vid_path = os.path.join(tmpdir, "Toradora! Episode 1.mp4")
            sub_src = os.path.join(tmpdir, "source.vtt")
            with open(vid_path, "wb") as vf:
                vf.write(b"0" * 2048)
            with open(sub_src, "w", encoding="utf-8") as sf:
                sf.write("WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nLocked fallback\n")

            def _fake_ffmpeg(cmd, **kwargs):
                out_file = cmd[-1]
                with open(out_file, "wb") as outf:
                    outf.write(b"1" * 2048)
                return MagicMock(returncode=0, stderr="")

            tracks = [{"url": sub_src, "lang": "en", "label": "English", "default": True}]
            with patch("download._find_ffmpeg_binary", return_value="C:\\ffmpeg\\bin\\ffmpeg.exe"), \
                 patch("download._find_ffprobe_binary", return_value="C:\\ffmpeg\\bin\\ffprobe.exe"), \
                 patch("download.has_subtitle_stream", return_value=False), \
                 patch("download._probe_container_and_audio", return_value=("mpegts", "aac")), \
                 patch("subprocess.run", side_effect=_fake_ffmpeg) as mock_run, \
                 patch("download._safe_replace_file", side_effect=PermissionError("WinError 5")):
                ok = download.embed_soft_subtitles(vid_path, tracks, thread_id=1)

            self.assertTrue(ok)
            cmd = mock_run.call_args[0][0]
            self.assertIn("aac_adtstoasc", cmd)
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "Toradora! Episode 1.en.srt")))

    def test_cross_origin_referer_normalized_in_json_stream_extraction(self):
        """Cross-origin streams from JSON APIs get origin-only Referer and stripped XHR headers."""
        full_iframe = "https://megaplay.buzz/stream/s-2/19682/sub?autostart=false&asi=0"
        xhr_hdrs = {
            "referer": full_iframe,
            "x-requested-with": "XMLHttpRequest",
            "user-agent": "Mozilla/5.0 HeadlessChrome/131.0.0.0 Safari/537.36",
        }
        payload = {"sources": [{"file": "https://fetch.nexabloom.top/anime/abc/master.m3u8?t=sub", "type": "hls"}]}
        found = stream_sniffer._extract_streams_from_json(payload, full_iframe, xhr_hdrs)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["referer"], "https://megaplay.buzz/")
        self.assertEqual(found[0]["headers"]["referer"], "https://megaplay.buzz/")
        self.assertEqual(found[0]["headers"]["origin"], "https://megaplay.buzz")
        self.assertNotIn("x-requested-with", found[0]["headers"])
        self.assertFalse(found[0]["from_network"])

    def test_stale_prefetched_stream_is_discarded_and_resniffed(self):
        """_execute_stream_sniff discards stale/expired _STREAM_CACHE entries and sniffs fresh."""
        import base64
        expired_ts = int(time.time()) - 5
        tok_head = base64.urlsafe_b64encode(f"{expired_ts}|abc".encode("utf-8")).decode("ascii").rstrip("=")
        stale_url = f"https://fetch.nexabloom.top/anime/abc/master.m3u8?token={tok_head}.sig"
        fresh_url = "https://fetch.nexabloom.top/anime/abc/master.m3u8?t=sub"
        page_url = "https://hianime.dk/watch/show-1?ep=100"

        self.assertTrue(download._is_sniffed_entry_stale({"stream_url": stale_url, "_cached_at": time.monotonic()}))
        self.assertTrue(download._is_sniffed_entry_stale({"stream_url": fresh_url, "_cached_at": time.monotonic() - 60.0}))
        self.assertFalse(download._is_sniffed_entry_stale({"stream_url": fresh_url, "_cached_at": time.monotonic()}))

        with download._STREAM_CACHE_LOCK:
            download._STREAM_CACHE.clear()
            download._STREAM_CACHE[page_url] = {
                "stream_url": stale_url,
                "_cached_at": time.monotonic(),
            }

        try:
            with patch("download.is_sniffer_available", return_value=True), \
                 patch("download.sniff_stream", return_value={"stream_url": fresh_url, "referer": "https://megaplay.buzz/", "headers": {"referer": "https://megaplay.buzz/"}}) as mock_sniff, \
                 patch("download.download_single_video", return_value={"success": True, "count": 1}) as mock_dl:
                res = download._execute_stream_sniff(page_url, "downloads", thread_id=1)
            self.assertTrue(res["success"])
            mock_sniff.assert_called_once()
            self.assertEqual(mock_dl.call_args.kwargs["url"], fresh_url)
        finally:
            with download._STREAM_CACHE_LOCK:
                download._STREAM_CACHE.clear()

    def test_origin_referer_403_recovery_and_clean_resniff(self):
        """403 on full-path Referer retries with origin-only Referer, and re-sniff drops poisoned stream headers."""
        seen_referers = []

        class FakeYdl:
            def __init__(self, opts):
                seen_referers.append(opts.get("referer"))
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def add_post_processor(self, *args, **kwargs):
                pass
            def extract_info(self, url, download=True):
                if len(seen_referers) == 1:
                    raise Exception("HTTP Error 403: Forbidden")
                return {
                    "_type": "video",
                    "title": "Episode 3",
                    "requested_downloads": [{"filepath": "downloads/Episode 3.mp4"}],
                }

        with patch("download.get_url_info", return_value=("video", {"id": "ep3", "title": "Episode 3"})), \
             patch("download.YoutubeDL", FakeYdl), \
             patch("download.has_subtitle_stream", return_value=True):
            res = download.download_single_video(
                "https://fetch.nexabloom.top/anime/abc/master.m3u8",
                "downloads",
                referer="https://megaplay.buzz/stream/s-2/19682/sub?autostart=false",
                custom_headers={"referer": "https://megaplay.buzz/stream/s-2/19682/sub?autostart=false"},
                _auto_sniffed=True,
                embed_subtitles=False,
            )

        self.assertTrue(res["success"])
        self.assertEqual(seen_referers, [
            "https://megaplay.buzz/stream/s-2/19682/sub?autostart=false",
            "https://megaplay.buzz/",
        ])

        # Verify re-sniff passes clean _orig_* values instead of poisoned stream headers
        class Always403Ydl:
            def __init__(self, opts):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def add_post_processor(self, *args, **kwargs):
                pass
            def extract_info(self, url, download=True):
                raise Exception("HTTP Error 403: Forbidden")

        with patch("download.get_url_info", return_value=("video", {"id": "ep3", "title": "Episode 3"})), \
             patch("download.YoutubeDL", Always403Ydl), \
             patch("download._is_curl_cffi_available", return_value=False), \
             patch("download.is_sniffer_available", return_value=True), \
             patch("download._execute_stream_sniff", return_value={"success": True, "count": 1}) as mock_resniff:
            res2 = download.download_single_video(
                "https://fetch.nexabloom.top/anime/abc/master.m3u8",
                "downloads",
                referer="https://megaplay.buzz/",
                custom_headers={"referer": "https://megaplay.buzz/", "origin": "https://megaplay.buzz"},
                _auto_sniffed=True,
                _origin_page_url="https://hianime.dk/watch/show-1?ep=100",
                _orig_referer=None,
                _orig_custom_headers=None,
                _orig_source_address=None,
                embed_subtitles=False,
            )
        self.assertTrue(res2["success"])
        mock_resniff.assert_called_once()
        self.assertIsNone(mock_resniff.call_args.kwargs["referer"])
        self.assertIsNone(mock_resniff.call_args.kwargs["custom_headers"])
        self.assertIsNone(mock_resniff.call_args.kwargs["source_address"])

    def test_known_sniff_domain_does_not_fallback_to_ytdlp_on_sniffer_none(self):
        """Known streaming portals must not fall back to yt-dlp's generic extractor when sniffer fails."""
        import download

        download._known_sniff_domains.add("hianime.dk")
        with patch("download.is_sniffer_available", return_value=True), \
             patch("download._execute_stream_sniff", return_value=None) as mock_sniff, \
             patch("download.YoutubeDL") as mock_ydl:
            res = download.download_single_video(
                "https://hianime.dk/watch/the-quintessential-quintuplets-4796?ep=72123",
                "downloads",
                thread_id=2,
            )

        self.assertFalse(res["success"])
        self.assertIn("hianime.dk", res["message"])
        mock_sniff.assert_called_once()
        mock_ydl.assert_not_called()

    def test_stream_prefetcher_passes_is_prefetch_and_cookie_file(self):
        """StreamPrefetcher forwards is_prefetch=True and cookie_file to sniff_stream."""
        import download

        captured_calls = []

        def fake_sniff(url, **kwargs):
            captured_calls.append((url, kwargs))
            return {"stream_url": "https://cdn.example.com/master.m3u8"}

        pf = download.StreamPrefetcher(
            [
                "https://hianime.dk/watch/show-1?ep=1",
                "https://hianime.dk/watch/show-1?ep=2",
            ],
            max_workers=1,
            buffer_size=1,
            cookie_file="cookies.txt",
        )
        with patch("download.is_sniffer_available", return_value=True), \
             patch("download.sniff_stream", side_effect=fake_sniff), \
             patch("download.time.sleep"):
            pf.start()
            if pf.thread:
                pf.thread.join(timeout=5.0)
            pf.stop()

        self.assertEqual(len(captured_calls), 1)
        self.assertEqual(captured_calls[0][0], "https://hianime.dk/watch/show-1?ep=2")
        self.assertTrue(captured_calls[0][1].get("is_prefetch"))
        self.assertEqual(captured_calls[0][1].get("cookie_file"), "cookies.txt")


if __name__ == "__main__":
    unittest.main()
