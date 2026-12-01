"""
Unit tests for new web endpoints and static file serving.
"""

import unittest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
from server import app


class TestWebStudioEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_static_assets_served(self):
        """Root, css, js and tokens are properly served by static files."""
        res_root = self.client.get("/")
        self.assertEqual(res_root.status_code, 200)
        self.assertIn("Universal Video Downloader", res_root.text)

        res_css = self.client.get("/styles.css")
        self.assertEqual(res_css.status_code, 200)
        self.assertIn("Hallmark", res_css.text)

        res_tokens = self.client.get("/tokens.css")
        self.assertEqual(res_tokens.status_code, 200)

        res_base = self.client.get("/base.css")
        self.assertEqual(res_base.status_code, 200)

        res_js = self.client.get("/app.js")
        self.assertEqual(res_js.status_code, 200)

    def test_logs_endpoint(self):
        """GET /api/logs returns recent system log entries."""
        res = self.client.get("/api/logs")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("logs", data)
        self.assertIsInstance(data["logs"], list)

    @patch("server.get_available_formats")
    def test_inspect_formats_endpoint(self, mock_formats):
        """POST /api/inspect-formats returns format streams."""
        mock_formats.return_value = [
            {"format_id": "137", "ext": "mp4", "resolution": "1080p", "note": "video only"}
        ]
        res = self.client.post("/api/inspect-formats", json={"url": "https://youtu.be/test1234"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(len(data.get("formats", [])), 1)

    @patch("server.subprocess.Popen")
    def test_open_folder_endpoint(self, mock_popen):
        """POST /api/open-folder succeeds."""
        with patch("server.os.startfile", create=True):
            res = self.client.post("/api/open-folder")
            self.assertEqual(res.status_code, 200)
            self.assertTrue(res.json().get("success"))

    @patch("server.ask_directory_dialog", return_value="C:\\CustomDownloads")
    def test_select_folder_endpoint(self, mock_dialog):
        """POST /api/select-folder returns chosen folder."""
        res = self.client.post("/api/select-folder", json={"initial_dir": "C:\\"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("path"), "C:\\CustomDownloads")

    @patch("server.ask_file_dialog", return_value="C:\\cookies.txt")
    def test_select_file_endpoint(self, mock_dialog):
        """POST /api/select-file returns chosen file."""
        res = self.client.post("/api/select-file", json={"initial_dir": "C:\\"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("path"), "C:\\cookies.txt")

    @patch("server.run_download_job")
    def test_download_with_custom_location_and_options(self, mock_job):
        """POST /api/download handles custom output_dir, referer, and cURL."""
        res = self.client.post("/api/download", json={
            "urls": "curl 'https://www.youtube.com/watch?v=dQw4w9WgXcQ' -H 'Referer: https://example.com'",
            "format": "mp4",
            "output_dir": "downloads/custom_loc",
            "subfolder": "TestSeries",
            "referer": "https://custom-referer.com"
        })
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("urls_count"), 1)
        self.assertIn("TestSeries", data.get("target_dir", ""))

    @patch("browser_launcher.detect_installed_browsers", return_value=[
        {"id": "chrome", "name": "Google Chrome", "executable": "C:\\chrome.exe"}
    ])
    def test_get_detected_browsers_endpoint(self, mock_detect):
        """GET /api/browsers returns only detected installed browsers."""
        res = self.client.get("/api/browsers")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data.get("browsers"), [{"id": "chrome", "name": "Google Chrome"}])

    @patch("browser_launcher.find_browser_executable")
    def test_detect_installed_browsers_filters_missing(self, mock_find):
        """detect_installed_browsers skips browsers not found on the system."""
        from browser_launcher import detect_installed_browsers
        mock_find.side_effect = lambda b: "C:\\edge.exe" if b == "edge" else None
        detected = detect_installed_browsers()
        self.assertEqual(len(detected), 1)
        self.assertEqual(detected[0]["id"], "edge")

    @patch("browser_launcher.close_browser", return_value=True)
    @patch("yt_dlp.cookies.extract_cookies_from_browser", return_value=[])
    def test_extract_cookies_does_not_kill_running_browser_on_clean_read(self, mock_extract, mock_close):
        """extract_and_export_browser_cookies extracts without killing the user's browser when unlocked."""
        from download import extract_and_export_browser_cookies
        extract_and_export_browser_cookies("chrome")
        mock_extract.assert_called_once_with("chrome")
        mock_close.assert_not_called()

    @patch("browser_launcher.close_browser", return_value=True)
    @patch("yt_dlp.cookies.extract_cookies_from_browser", side_effect=[PermissionError("database is locked"), []])
    def test_extract_cookies_retries_safely_on_lock(self, mock_extract, mock_close):
        """extract_and_export_browser_cookies only closes app-launched browser processes on SQLite lock."""
        from download import extract_and_export_browser_cookies
        extract_and_export_browser_cookies("chrome")
        mock_close.assert_called_once_with("chrome", force_kill_all=False)
        self.assertEqual(mock_extract.call_count, 2)


if __name__ == "__main__":
    unittest.main()
