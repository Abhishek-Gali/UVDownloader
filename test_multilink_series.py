import os
import threading
import unittest
from unittest.mock import patch

import series_detector
from fastapi.testclient import TestClient


class TestExpandMultilinkSeries(unittest.TestCase):
    def test_mixed_multilink_expands_series_and_preserves_non_series(self):
        pat_a = series_detector.detect_episode_pattern("https://example.com/alpha-episode-1/")
        season_a1 = series_detector.SeasonInfo(
            season_number=1,
            season_title="Season 1",
            pattern=pat_a,
            min_episode=1,
            max_episode=2,
        )
        multi_a = series_detector.MultiSeasonSeries(
            main_title="Alpha Show",
            current_season_number=1,
            seasons=[season_a1],
        )

        pat_b = series_detector.detect_episode_pattern("https://example.org/beta-episode-1/")
        season_b1 = series_detector.SeasonInfo(
            season_number=1,
            season_title="Season 1",
            pattern=pat_b,
            min_episode=1,
            max_episode=3,
        )
        multi_b = series_detector.MultiSeasonSeries(
            main_title="Beta: Chronicles",
            current_season_number=1,
            seasons=[season_b1],
        )

        def fake_detect(url, cancel_event=None):
            if "alpha-episode" in url:
                return pat_a
            if "beta-episode" in url:
                return pat_b
            return None

        def fake_probe_all(pat, cancel_event=None):
            if pat is pat_a:
                return multi_a
            if pat is pat_b:
                return multi_b
            return None

        urls = [
            "https://example.com/alpha-episode-1/",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://example.org/beta-episode-1/",
            "https://cdn.example.net/stream/master.m3u8",
        ]

        with patch("series_detector.detect_series_from_page", side_effect=fake_detect), \
             patch("series_detector.probe_all_seasons", side_effect=fake_probe_all):
            expanded, summaries = series_detector.expand_multilink_series(urls)

        self.assertEqual(len(summaries), 2)
        self.assertEqual(summaries[0]["series_title"], "Alpha Show")
        self.assertEqual(summaries[0]["episodes_count"], 2)
        self.assertEqual(summaries[1]["series_title"], "Beta: Chronicles")
        self.assertEqual(summaries[1]["episodes_count"], 3)

        # 2 eps from Alpha + 1 YouTube + 3 eps from Beta + 1 m3u8 = 7
        self.assertEqual(len(expanded), 7)
        self.assertEqual(
            expanded[0],
            ("https://example.com/alpha-episode-1/", os.path.join("Alpha Show", "Season 1")),
        )
        self.assertEqual(
            expanded[1],
            ("https://example.com/alpha-episode-2/", os.path.join("Alpha Show", "Season 1")),
        )
        self.assertEqual(expanded[2], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(
            expanded[3],
            ("https://example.org/beta-episode-1/", os.path.join("Beta_ Chronicles", "Season 1")),
        )
        self.assertEqual(expanded[6], "https://cdn.example.net/stream/master.m3u8")

    def test_deduplicates_multiple_links_from_same_series(self):
        pat = series_detector.detect_episode_pattern("https://example.com/show-episode-1/")
        season = series_detector.SeasonInfo(
            season_number=1,
            season_title="Season 1",
            pattern=pat,
            min_episode=1,
            max_episode=2,
        )
        multi = series_detector.MultiSeasonSeries(
            main_title="Show",
            current_season_number=1,
            seasons=[season],
        )

        urls = [
            "https://example.com/show-episode-1/",
            "https://example.com/show-episode-2/",
        ]

        with patch("series_detector.detect_series_from_page", return_value=pat) as mock_detect, \
             patch("series_detector.probe_all_seasons", return_value=multi):
            expanded, summaries = series_detector.expand_multilink_series(urls)

        # Second URL is already in seen_urls from expanding the first URL
        mock_detect.assert_called_once()
        self.assertEqual(len(summaries), 1)
        self.assertEqual(len(expanded), 2)

    def test_respects_cancel_event(self):
        cancel_event = threading.Event()
        cancel_event.set()
        expanded, summaries = series_detector.expand_multilink_series(
            ["https://example.com/show-episode-1/", "https://example.com/show-episode-2/"],
            cancel_event=cancel_event,
        )
        self.assertEqual(expanded, [])
        self.assertEqual(summaries, [])


class TestServerMultilinkSeries(unittest.TestCase):
    @patch("server.threading.Thread")
    def test_api_download_multilink_expands_series(self, mock_thread):
        import server

        mock_thread.return_value.start.return_value = None
        client = TestClient(server.app)

        pat = series_detector.detect_episode_pattern("https://example.com/show-episode-1/")
        season = series_detector.SeasonInfo(
            season_number=1,
            season_title="Season 1",
            pattern=pat,
            min_episode=1,
            max_episode=2,
        )
        multi = series_detector.MultiSeasonSeries(
            main_title="Show",
            current_season_number=1,
            seasons=[season],
        )

        with patch("series_detector.detect_series_from_page", side_effect=lambda u, cancel_event=None: pat if "show-episode" in u else None), \
             patch("series_detector.probe_all_seasons", return_value=multi):
            res = client.post("/api/download", json={
                "urls": "https://example.com/show-episode-1/\nhttps://www.youtube.com/watch?v=dQw4w9WgXcQ",
            })

        self.assertEqual(res.status_code, 200)
        data = res.json()
        with server.tasks_lock:
            server.tasks_store.pop(data.get("task_id"), None)
        self.assertEqual(data["urls_count"], 3)
        dispatched_items = mock_thread.call_args.kwargs["args"][1]
        self.assertEqual(len(dispatched_items), 3)
        self.assertIsInstance(dispatched_items[0], tuple)
        self.assertEqual(dispatched_items[2], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")


class TestGuiMultilinkWorker(unittest.TestCase):
    def test_download_worker_thread_expands_multilink_series(self):
        import gui

        pat = series_detector.detect_episode_pattern("https://example.com/show-episode-1/")
        season = series_detector.SeasonInfo(
            season_number=1,
            season_title="Season 1",
            pattern=pat,
            min_episode=1,
            max_episode=2,
        )
        multi = series_detector.MultiSeasonSeries(
            main_title="Show",
            current_season_number=1,
            seasons=[season],
        )

        seen_calls = []

        def fake_download_single_video(**kwargs):
            seen_calls.append((kwargs["url"], kwargs["output_path"]))
            return {"url": kwargs["url"], "success": True, "count": 1, "message": "ok"}

        worker = gui.DownloadWorkerThread(
            urls=[
                "https://example.com/show-episode-1/",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            ],
            output_dir=os.path.join(os.getcwd(), "test_downloads"),
            audio_only=False,
            max_resolution=None,
            max_workers=1,
        )

        with patch("series_detector.detect_series_from_page", side_effect=lambda u, cancel_event=None: pat if "show-episode" in u else None), \
             patch("series_detector.probe_all_seasons", return_value=multi), \
             patch("download.is_sniffer_available", return_value=False), \
             patch("gui.download_single_video", side_effect=fake_download_single_video):
            worker.run()

        self.assertEqual(len(seen_calls), 3)
        downloaded_urls = [c[0] for c in seen_calls]
        self.assertIn("https://example.com/show-episode-1/", downloaded_urls)
        self.assertIn("https://example.com/show-episode-2/", downloaded_urls)
        self.assertIn("https://www.youtube.com/watch?v=dQw4w9WgXcQ", downloaded_urls)


if __name__ == "__main__":
    unittest.main()
