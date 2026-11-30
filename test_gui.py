"""
Unit and smoke tests for native PyQt6 desktop GUI (gui.py).
"""

import sys
import unittest

from PyQt6 import QtWidgets
from PyQt6.QtWidgets import QApplication

import gui
from gui import MainWindow


class TestDesktopGUI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        # Create a single QApplication for testing
        cls.app = QApplication.instance()
        if not cls.app:
            cls.app = QApplication([])

    def test_window_initialization(self):
        """MainWindow initializes with all controls and default location."""
        window = MainWindow()
        self.assertIsNotNone(window)
        self.assertIn("Universal Video Downloader", window.windowTitle())

        # Check Output Location input (user requirement)
        self.assertTrue(hasattr(window, "location_input"))
        self.assertTrue(len(window.location_input.text()) > 0)
        self.assertTrue(window.location_input.text().endswith("downloads"))

        # Check Format and Resolution controls
        self.assertTrue(hasattr(window, "radio_mp4"))
        self.assertTrue(hasattr(window, "radio_mp3"))
        self.assertTrue(window.radio_mp4.isChecked())
        self.assertTrue(hasattr(window, "resolution_combo"))
        self.assertGreater(window.resolution_combo.count(), 3)
        self.assertTrue(hasattr(window, "chk_subtitles"))
        self.assertTrue(window.chk_subtitles.isChecked())

        # Check Cookie and Auth controls
        self.assertTrue(hasattr(window, "cookies_combo"))
        self.assertGreaterEqual(window.cookies_combo.count(), 2)

        # Check Terminal Console (user requirement)
        self.assertTrue(hasattr(window, "terminal_console"))
        self.assertTrue(window.terminal_console.isReadOnly())

        # Check Action buttons
        self.assertTrue(hasattr(window, "start_btn"))
        self.assertTrue(hasattr(window, "inspect_btn"))
        self.assertTrue(hasattr(window, "cleanup_btn"))

        # Test URL counter
        window.url_text_edit.setText("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIn("1 YouTube URL", window.url_counter_label.text())

        window.close()

    def test_series_episode_detection_in_gui(self):
        """Entering an episodic URL detects series pattern and reveals series controls."""
        window = MainWindow()
        anime_url = "https://aniwatchtv.ro/chitose-is-in-the-ramune-bottle-part-2-episode-3/"
        window.url_text_edit.setText(anime_url)

        self.assertFalse(window.series_group.isHidden(), "Series group should not be hidden for anime/series episode URLs")
        self.assertIn("Chitose Is In The Ramune Bottle", window.series_info_label.text())
        self.assertTrue(hasattr(window, "radio_all_eps"))
        self.assertTrue(hasattr(window, "radio_custom_range"))
        self.assertTrue(hasattr(window, "spin_range_start"))
        self.assertTrue(hasattr(window, "spin_range_end"))
        self.assertTrue(hasattr(window, "chk_series_subfolder"))

        window.close()

    def test_curl_command_detection_in_gui(self):
        """Pasting a browser DevTools cURL command is recognized and handled."""
        window = MainWindow()
        curl_cmd = (
            "curl 'https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4' "
            "-H 'User-Agent: Mozilla/5.0' -H 'Referer: https://example.com/'"
        )
        window.url_text_edit.setText(curl_cmd)
        self.assertIn("cURL", window.url_counter_label.text())
        self.assertEqual(window.referer_input.text(), "https://example.com/")

        window.close()

    def test_cookie_browser_selection_and_button(self):
        """Selecting a detected browser in cookies combo reveals Open Browser button and updates its label."""
        from unittest.mock import patch

        fake_browsers = [
            {"id": "firefox", "name": "Mozilla Firefox", "executable": "C:\\firefox.exe"},
            {"id": "chrome", "name": "Google Chrome", "executable": "C:\\chrome.exe"},
        ]
        with patch("browser_launcher.detect_installed_browsers", return_value=fake_browsers):
            window = MainWindow()
        window.url_text_edit.setText("https://aniwatchtv.ro/chitose-is-in-the-ramune-bottle-part-2-episode-3/")

        self.assertTrue(hasattr(window, "open_browser_btn"))
        self.assertTrue(window.open_browser_btn.isHidden())
        # Should only have None + 2 detected browsers + Cookie File = 4 items
        self.assertEqual(window.cookies_combo.count(), 4)
        self.assertEqual(window.cookies_combo.findData("safari"), -1)

        # Select Firefox
        firefox_idx = window.cookies_combo.findData("firefox")
        self.assertGreater(firefox_idx, 0)
        window.cookies_combo.setCurrentIndex(firefox_idx)

        self.assertFalse(window.open_browser_btn.isHidden())
        self.assertIn("Firefox", window.open_browser_btn.text())

        # Select Chrome
        chrome_idx = window.cookies_combo.findData("chrome")
        window.cookies_combo.setCurrentIndex(chrome_idx)
        self.assertFalse(window.open_browser_btn.isHidden())
        self.assertIn("Chrome", window.open_browser_btn.text())

        # Select None
        window.cookies_combo.setCurrentIndex(0)
        self.assertTrue(window.open_browser_btn.isHidden())

        window.close()

    def test_media_preview_card_bento_grid(self):
        """Test MediaPreviewCard components, updates, and stream preview enablement."""
        window = MainWindow()

        # Check existence of preview card and sub-elements
        self.assertTrue(hasattr(window, "media_preview"))
        preview = window.media_preview
        self.assertTrue(hasattr(preview, "poster_viewport"))
        self.assertTrue(hasattr(preview, "title_label"))
        self.assertTrue(hasattr(preview, "badge_domain"))
        self.assertTrue(hasattr(preview, "badge_info"))
        self.assertTrue(hasattr(preview, "badge_quality"))
        self.assertTrue(hasattr(preview, "preview_btn"))
        self.assertTrue(hasattr(preview, "preview_list"))

        # Initially in placeholder state
        self.assertFalse(preview.preview_btn.isEnabled())
        self.assertIn("Paste a URL", preview.title_label.text())

        # Test updating with media stream data
        preview.update_preview(
            title="Solo Leveling Episode 1",
            thumbnail_url=None,
            domain="ANIWATCH",
            info="1 SEASON • 12 EPS",
            quality="1080P PROBED",
            stream_url="https://example.com/stream/master.m3u8",
            items=["📺 Episode 1", "📺 Episode 2"]
        )

        self.assertEqual(preview.title_label.text(), "Solo Leveling Episode 1")
        self.assertEqual(preview.badge_domain.text(), "ANIWATCH")
        self.assertEqual(preview.badge_info.text(), "1 SEASON • 12 EPS")
        self.assertTrue(preview.preview_btn.isEnabled())
        self.assertEqual(preview.preview_list.count(), 2)

        window.close()

    def test_media_preview_hwaccel_toggle(self):
        """Test that toggle_stream_preview includes -hwaccel auto in ffplay cmd."""
        from unittest.mock import patch
        window = MainWindow()
        preview = window.media_preview
        preview.current_stream_url = "https://example.com/test.m3u8"
        preview.current_title = "Test Video"

        with patch("subprocess.Popen") as mock_popen:
            mock_popen.return_value.poll.return_value = None
            preview.toggle_stream_preview()
            self.assertTrue(mock_popen.called)
            cmd_args = mock_popen.call_args[0][0]
            self.assertIn("-hwaccel", cmd_args)
            self.assertIn("auto", cmd_args)
        window.close()

    def test_download_progress_card(self):
        """Test Claude Code style DownloadProgressCard live updates and states."""
        window = MainWindow()
        self.assertTrue(hasattr(window, "progress_card"))
        card = window.progress_card
        self.assertIn("ENGINE IDLE", card.state_badge.text())
        self.assertEqual(card.bar.value(), 0)

        # Test sniffing state (indeterminate progress mode)
        card.set_sniffing("Sniffing stream from flixhub.cyou...")
        self.assertIn("SNIFFING", card.state_badge.text())
        self.assertEqual(card.bar.maximum(), 0)

        # Test live downloading state
        card.set_progress(
            pct=58.5,
            speed_str="4.8 MB/s",
            eta_str="00:23",
            size_str="145.2 MB / 250.0 MB",
            title="Avatar - S02 E03",
            current_item=3,
            total_items=20
        )
        self.assertIn("DOWNLOADING", card.state_badge.text())
        self.assertEqual(card.bar.value(), 58)
        self.assertIn("58.5%", card.percent_label.text())
        self.assertIn("4.8 MB/s", card.speed_badge.text())
        self.assertIn("00:23", card.eta_badge.text())
        self.assertIn("3/20", card.batch_badge.text())

        # Test completion state
        card.set_completed({"successful": 20, "total": 20})
        self.assertIn("COMPLETED", card.state_badge.text())
        self.assertEqual(card.bar.value(), 100)

        window.close()

    def test_url_metadata_thread_unpacks_tuple(self):
        """UrlMetadataThread unpacks (content_type, info_dict) from get_url_info."""
        from unittest.mock import patch
        received = []
        with patch("download.get_url_info", return_value=("video", {
            "title": "Sample Track",
            "duration": 125,
            "uploader": "Creator",
            "formats": [{"format_note": "1080p", "ext": "mp4"}],
        })):
            t = gui.UrlMetadataThread("https://youtu.be/dQw4w9WgXcQ", request_id=7)
            t.metadata_ready.connect(lambda rid, info: received.append((rid, info)))
            t.run()
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0][0], 7)
        self.assertEqual(received[0][1]["title"], "Sample Track")
        self.assertEqual(received[0][1]["_resolved_content_type"], "video")

        window = MainWindow()
        window._meta_req_id = 7
        window._on_metadata_ready(7, received[0][1])
        self.assertEqual(window.media_preview.title_label.text(), "Sample Track")
        window.close()

    def test_library_table_and_worker_cancel_event(self):
        """MainWindow exposes library table and DownloadWorkerThread sets cancel_event."""
        window = MainWindow()
        self.assertTrue(hasattr(window, "library_table"))
        self.assertTrue(hasattr(window, "bottom_tabs"))
        worker = gui.DownloadWorkerThread(
            urls=["https://youtu.be/dQw4w9WgXcQ"],
            output_dir=window.default_output_dir,
            audio_only=False,
            max_resolution=1080,
            max_workers=1,
        )
        self.assertFalse(worker.cancel_event.is_set())
        worker.cancel()
        self.assertTrue(worker.cancel_event.is_set())
        window.close()


if __name__ == "__main__":
    unittest.main()
