"""
Unit tests for server.py REST API and Web GUI backend.
"""

import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import server
from server import app


class TestServerAPI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_health_endpoint(self):
        """GET /api/health returns online status and directory information."""
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get("status"), "online")
        self.assertEqual(data.get("service"), "Universal Video Downloader")
        self.assertIn("version", data)

    def test_root_serves_frontend(self):
        """GET / serves the modern web GUI HTML."""
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Universal Video Downloader", response.text)
        self.assertIn("app.js", response.text)

    def test_stats_endpoint(self):
        """GET /api/stats returns storage, completed downloads, and task metrics."""
        response = self.client.get("/api/stats")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("total_files", data)
        self.assertIn("total_size_bytes", data)
        self.assertIn("disk", data)
        self.assertIn("free_bytes", data["disk"])

    def test_downloads_list_endpoint(self):
        """GET /api/downloads returns structured list of downloaded files."""
        response = self.client.get("/api/downloads")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("count", data)
        self.assertIn("downloads", data)
        self.assertIsInstance(data["downloads"], list)

    def test_download_endpoint_validation_rejects_empty(self):
        """POST /api/download rejects invalid or non-URL inputs with 400."""
        response = self.client.post("/api/download", json={
            "urls": "not_a_valid_url_at_all",
            "format": "mp4"
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn("No valid", response.json().get("detail", ""))

    @patch("server.threading.Thread")
    def test_download_endpoint_queues_valid_url(self, mock_thread):
        """POST /api/download queues a task when given valid URL."""
        mock_thread.return_value.start.return_value = None

        response = self.client.post("/api/download", json={
            "urls": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "format": "mp4",
            "workers": 3
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertIn("task_id", data)
        self.assertEqual(data.get("status"), "queued")

        # Verify task is readable from /api/tasks
        task_id = data["task_id"]
        task_res = self.client.get(f"/api/tasks/{task_id}")
        self.assertEqual(task_res.status_code, 200)
        self.assertEqual(task_res.json().get("id"), task_id)

    @patch("server.cleanup_incomplete_downloads", return_value=(3, 10))
    def test_cleanup_endpoint(self, mock_cleanup):
        """POST /api/cleanup triggers cleanup and returns stats."""
        response = self.client.post("/api/cleanup")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("cleaned_files"), 3)
        self.assertEqual(data.get("remaining_files"), 10)

    def test_delete_traversal_protection(self):
        """DELETE /api/downloads rejects path traversal attempts."""
        response = self.client.delete("/api/downloads/../../secret.txt")
        self.assertIn(response.status_code, (400, 403, 404, 405))

    def test_delete_sibling_prefix_traversal_rejected(self):
        """DELETE /api/downloads rejects sibling directory sharing downloads prefix."""
        sibling = os.path.abspath(server.DOWNLOADS_DIR) + "_sibling"
        os.makedirs(sibling, exist_ok=True)
        target = os.path.join(sibling, "secret.txt")
        try:
            with open(target, "w", encoding="utf-8") as f:
                f.write("keep")
            # Call endpoint function directly to avoid URL normalization stripping '..'
            from fastapi import HTTPException
            with self.assertRaises(HTTPException) as ctx:
                server.delete_download("../downloads_sibling/secret.txt")
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertTrue(os.path.isfile(target))
        finally:
            if os.path.exists(target):
                os.remove(target)
            if os.path.isdir(sibling):
                os.rmdir(sibling)

    def test_probe_series_endpoint_returns_valid_fields(self):
        """POST /api/probe-series maps EpisodePattern.current_episode and season_number accurately."""
        import series_detector
        pat = series_detector.detect_episode_pattern(
            "https://example.com/watch/my-show-season-2-episode-3/"
        )
        self.assertIsNotNone(pat)
        with patch("series_detector.probe_all_seasons", side_effect=Exception("skip multi")), \
             patch("series_detector.probe_series_range", return_value=(1, 12)) as mock_range:
            res = self.client.post("/api/probe-series", json={
                "url": "https://example.com/watch/my-show-season-2-episode-3/"
            })
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("detected"))
        self.assertEqual(data.get("season_num"), 2)
        self.assertEqual(data.get("current_episode"), 3)
        self.assertEqual(data.get("start_ep"), 1)
        self.assertEqual(data.get("end_ep"), 12)
        mock_range.assert_called_once_with(pat)

    @patch("server.threading.Thread")
    def test_download_series_scope_passes_tuples_and_stores_string_urls(self, mock_thread):
        """POST /api/download with series_scope stores string URLs and dispatches (url, subfolder) tuples."""
        import series_detector
        from urllib.parse import urlparse
        mock_thread.return_value.start.return_value = None
        pat = series_detector.detect_episode_pattern("https://example.com/show-episode-1/")
        season = series_detector.SeasonInfo(
            season_number=1,
            season_title="Season 1",
            pattern=pat,
            min_episode=1,
            max_episode=2
        )
        multi = series_detector.MultiSeasonSeries(
            main_title="Show",
            current_season_number=1,
            seasons=[season]
        )
        with patch("series_detector.probe_all_seasons", return_value=multi):
            res = self.client.post("/api/download", json={
                "urls": "https://example.com/show-episode-1/",
                "series_scope": "season"
            })
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data.get("urls_count"), 2)
        task = self.client.get(f"/api/tasks/{data['task_id']}").json()
        self.assertTrue(all(isinstance(u, str) for u in task["urls"]))
        dispatched_items = mock_thread.call_args.kwargs["args"][1]
        self.assertEqual(len(dispatched_items), 2)
        self.assertIsInstance(dispatched_items[0], tuple)
        self.assertEqual(urlparse(dispatched_items[0][0]).scheme, "https")


    def test_downloads_list_and_stream_special_characters(self):
        """GET /api/downloads URL-encodes stream_url for filenames with '#' or spaces."""
        orig_dir = server.DOWNLOADS_DIR
        with tempfile.TemporaryDirectory() as tmp:
            server.DOWNLOADS_DIR = tmp
            try:
                sub = os.path.join(tmp, "Season 1")
                os.makedirs(sub, exist_ok=True)
                fpath = os.path.join(sub, "01 - Episode #1.mp4")
                with open(fpath, "wb") as fp:
                    fp.write(b"fake-mp4-bytes")
                listed = self.client.get("/api/downloads").json()
                self.assertEqual(listed["count"], 1)
                stream_url = listed["downloads"][0]["stream_url"]
                self.assertIn("%23", stream_url)
                stream_res = self.client.get(stream_url)
                self.assertEqual(stream_res.status_code, 200)
                self.assertEqual(stream_res.content, b"fake-mp4-bytes")
            finally:
                server.DOWNLOADS_DIR = orig_dir


if __name__ == "__main__":
    unittest.main()
