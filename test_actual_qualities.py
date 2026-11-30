"""
Unit tests for actual available video quality detection, labeling, and CLI selection.
"""

import unittest
from unittest.mock import patch, MagicMock

import download
from download import (
    get_resolution_label,
    select_quality_from_choice,
    probe_available_video_qualities,
    get_available_formats,
    _full_info_cache,
    _STREAM_CACHE
)


class TestResolutionLabels(unittest.TestCase):
    """Test resolution labeling logic across standard and widescreen tiers."""

    def test_standard_resolutions(self):
        cases = [
            (4320, "8K (4320p)", "8K", "8k", 4320),
            (2160, "4K (2160p)", "4K", "4k", 2160),
            (1440, "2K (1440p)", "2K", "2k", 1440),
            (1080, "1080p (Full HD)", "Full HD", "1080p", 1080),
            (720, "720p (HD)", "HD", "720p", 720),
            (480, "480p (SD)", "SD", "480p", 480),
            (360, "360p", "360p", "360p", 360),
            (240, "240p", "240p", "240p", 240),
            (144, "144p", "144p", "144p", 144),
        ]
        for height, expected_label, expected_cat, expected_tag, expected_target in cases:
            label, cat, tag, target_max = get_resolution_label(height)
            self.assertEqual(label, expected_label, f"Mismatch for height {height}")
            self.assertEqual(cat, expected_cat)
            self.assertEqual(tag, expected_tag)
            self.assertEqual(target_max, expected_target)

    def test_ultrawide_and_theatrical_widescreen(self):
        # 1920x804 theatrical movie (e.g. Godzilla Minus One) is 1080p tier
        label, cat, tag, target_max = get_resolution_label(804, width=1920)
        self.assertEqual(label, "1080p (Full HD)")
        self.assertEqual(cat, "Full HD")
        self.assertEqual(target_max, 1080)

        # 1280x536 theatrical widescreen is 720p tier
        label, cat, tag, target_max = get_resolution_label(536, width=1280)
        self.assertEqual(label, "720p (HD)")
        self.assertEqual(cat, "HD")
        self.assertEqual(target_max, 720)

        # 640x268 theatrical widescreen is 360p tier
        label, cat, tag, target_max = get_resolution_label(268, width=640)
        self.assertEqual(label, "360p")
        self.assertEqual(cat, "360p")
        self.assertEqual(target_max, 360)

        # 2560x1080 ultrawide is 2K tier
        label, cat, tag, target_max = get_resolution_label(1080, width=2560)
        self.assertEqual(label, "2K (1080p)")
        self.assertEqual(cat, "2K")
        self.assertEqual(target_max, 1440)

    def test_resolution_label_unpacking(self):
        # Ensure callers unpacking label with *_ succeed without ValueError
        res = get_resolution_label(1080)
        self.assertEqual(len(res), 4)
        lbl, *_ = get_resolution_label(1080)
        self.assertEqual(lbl, "1080p (Full HD)")


class TestQualityChoiceSelection(unittest.TestCase):
    """Test user choice matching against actual available qualities."""

    def setUp(self):
        self.qualities_1080p = [
            {'height': 1080, 'target_max_res': 1080, 'label': '1080p (Full HD)', 'category': 'Full HD', 'fps': 30, 'filesize': 36000000},
            {'height': 720, 'target_max_res': 720, 'label': '720p (HD)', 'category': 'HD', 'fps': 30, 'filesize': 19000000},
            {'height': 480, 'target_max_res': 480, 'label': '480p (SD)', 'category': 'SD', 'fps': 30, 'filesize': 10000000},
            {'height': 360, 'target_max_res': 360, 'label': '360p', 'category': '360p', 'fps': 30, 'filesize': 8000000},
            {'height': 240, 'target_max_res': 240, 'label': '240p', 'category': '240p', 'fps': 30, 'filesize': 4000000},
            {'height': 144, 'target_max_res': 144, 'label': '144p', 'category': '144p', 'fps': 30, 'filesize': 3000000},
        ]

        self.qualities_4k = [
            {'height': 2160, 'target_max_res': 2160, 'label': '4K (2160p)', 'category': '4K', 'fps': 60, 'filesize': 2000000000},
            {'height': 1440, 'target_max_res': 1440, 'label': '2K (1440p)', 'category': '2K', 'fps': 60, 'filesize': 850000000},
            {'height': 1080, 'target_max_res': 1080, 'label': '1080p (Full HD)', 'category': 'Full HD', 'fps': 60, 'filesize': 700000000},
            {'height': 720, 'target_max_res': 720, 'label': '720p (HD)', 'category': 'HD', 'fps': 60, 'filesize': 400000000},
            {'height': 480, 'target_max_res': 480, 'label': '480p (SD)', 'category': 'SD', 'fps': 30, 'filesize': 200000000},
        ]

        self.qualities_widescreen = [
            {'height': 804, 'width': 1920, 'target_max_res': 1080, 'label': '1080p (Full HD)', 'category': 'Full HD', 'short_tag': '1080p'},
            {'height': 536, 'width': 1280, 'target_max_res': 720, 'label': '720p (HD)', 'category': 'HD', 'short_tag': '720p'},
            {'height': 268, 'width': 640, 'target_max_res': 360, 'label': '360p', 'category': '360p', 'short_tag': '360p'},
        ]

    def test_default_empty_choice(self):
        # Empty string or 1 selects highest
        q, reason = select_quality_from_choice("", self.qualities_1080p)
        self.assertEqual(q['height'], 1080)
        self.assertEqual(reason, "default")

        q, reason = select_quality_from_choice("1", self.qualities_1080p)
        self.assertEqual(q['height'], 1080)
        self.assertEqual(reason, "default")

    def test_numeric_choices(self):
        # '2' selects second item (720p)
        q, reason = select_quality_from_choice("2", self.qualities_1080p)
        self.assertEqual(q['height'], 720)
        self.assertEqual(reason, "number")

        # '3' selects third item (480p)
        q, reason = select_quality_from_choice("3", self.qualities_1080p)
        self.assertEqual(q['height'], 480)
        self.assertEqual(reason, "number")

    def test_keyword_choices_4k_list(self):
        # '4k' on a 4K video selects 2160p
        q, reason = select_quality_from_choice("4k", self.qualities_4k)
        self.assertEqual(q['height'], 2160)
        self.assertEqual(reason, "alias")

        # '2k' on a 4K video selects 1440p
        q, reason = select_quality_from_choice("2k", self.qualities_4k)
        self.assertEqual(q['height'], 1440)
        self.assertEqual(reason, "alias")

        # 'HD' selects 1080p
        q, reason = select_quality_from_choice("HD", self.qualities_4k)
        self.assertEqual(q['height'], 1080)
        self.assertEqual(reason, "alias")

        # '720' selects 720p
        q, reason = select_quality_from_choice("720", self.qualities_4k)
        self.assertEqual(q['height'], 720)
        self.assertEqual(reason, "alias")

    def test_widescreen_movie_keywords(self):
        # On a 1920x804 movie stream, typing '1080' selects the 1080p tier
        q, reason = select_quality_from_choice("1080", self.qualities_widescreen)
        self.assertEqual(q['label'], "1080p (Full HD)")
        self.assertEqual(q['target_max_res'], 1080)

        # Typing '720' selects the 720p tier
        q, reason = select_quality_from_choice("720", self.qualities_widescreen)
        self.assertEqual(q['label'], "720p (HD)")
        self.assertEqual(q['target_max_res'], 720)

        # Typing '4k' shows unavailable
        q, reason = select_quality_from_choice("4k", self.qualities_widescreen)
        self.assertEqual(q['label'], "1080p (Full HD)")
        self.assertEqual(reason, "unavailable_4k")

    def test_keyword_choices_when_unavailable(self):
        # '4k' requested on a 1080p video
        q, reason = select_quality_from_choice("4k", self.qualities_1080p)
        self.assertEqual(q['height'], 1080)
        self.assertEqual(reason, "unavailable_4k")

        # '2k' requested on a 1080p video
        q, reason = select_quality_from_choice("2k", self.qualities_1080p)
        self.assertEqual(q['height'], 1080)
        self.assertEqual(reason, "unavailable_2k")

    def test_hd_alias_fallback_to_720_if_no_1080(self):
        qualities_720 = [
            {'height': 720, 'target_max_res': 720, 'label': '720p (HD)', 'category': 'HD'},
            {'height': 480, 'target_max_res': 480, 'label': '480p (SD)', 'category': 'SD'},
        ]
        q, reason = select_quality_from_choice("HD", qualities_720)
        self.assertEqual(q['height'], 720)
        self.assertEqual(reason, "alias")

    def test_unrecognised_choice(self):
        q, reason = select_quality_from_choice("banana", self.qualities_1080p)
        self.assertEqual(q['height'], 1080)
        self.assertEqual(reason, "unrecognised")


class TestProbeAvailableVideoQualities(unittest.TestCase):
    """Test format probing and grouping."""

    def tearDown(self):
        _full_info_cache.clear()
        _STREAM_CACHE.clear()

    @patch("download.YoutubeDL")
    def test_deduplicates_and_sorts_formats(self, mock_ydl_cls):
        mock_instance = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance

        mock_instance.extract_info.return_value = {
            "title": "Sample Video",
            "duration": 120,
            "formats": [
                # Audio format
                {"format_id": "251", "vcodec": "none", "acodec": "opus", "filesize": 2000000},
                # Duplicate 1080p formats (avc, vp9, av1)
                {"format_id": "137", "vcodec": "avc1", "acodec": "none", "height": 1080, "width": 1920, "fps": 30, "filesize": 20000000},
                {"format_id": "248", "vcodec": "vp9", "acodec": "none", "height": 1080, "width": 1920, "fps": 60, "filesize": 25000000},
                # 720p format
                {"format_id": "136", "vcodec": "avc1", "acodec": "none", "height": 720, "width": 1280, "fps": 30, "filesize": 10000000},
                # 480p format
                {"format_id": "135", "vcodec": "avc1", "acodec": "none", "height": 480, "width": 854, "fps": 30, "filesize": 5000000},
                # Storyboard format (should be ignored)
                {"format_id": "sb0", "vcodec": "none", "acodec": "none", "format_note": "storyboard", "height": 90},
            ]
        }

        qualities = probe_available_video_qualities("https://www.youtube.com/watch?v=sample123")
        self.assertEqual(len(qualities), 3)

        # Sorted descending: 1080, 720, 480
        self.assertEqual(qualities[0]['height'], 1080)
        self.assertEqual(qualities[0]['label'], "1080p (Full HD)")
        self.assertEqual(qualities[0]['fps'], 60)  # max fps among 1080p formats
        self.assertEqual(qualities[0]['filesize'], 25000000 + 2000000)  # max video + audio

        self.assertEqual(qualities[1]['height'], 720)
        self.assertEqual(qualities[1]['label'], "720p (HD)")

        self.assertEqual(qualities[2]['height'], 480)
        self.assertEqual(qualities[2]['label'], "480p (SD)")

        # Verify caching
        self.assertIn("https://www.youtube.com/watch?v=sample123", _full_info_cache)

    @patch("download.YoutubeDL")
    def test_probe_handles_empty_or_failed_info(self, mock_ydl_cls):
        mock_instance = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance
        mock_instance.extract_info.side_effect = Exception("Network offline")

        qualities = probe_available_video_qualities("https://example.com/failed")
        self.assertEqual(qualities, [])

    @patch("stream_sniffer.sniff_stream")
    @patch("download.YoutubeDL")
    def test_streaming_portal_auto_sniff(self, mock_ydl_cls, mock_sniff):
        """Streaming portal domain automatically triggers sniffer and caches stream."""
        mock_sniff.return_value = {
            "stream_url": "https://cdn.example.com/movie/master.m3u8",
            "title": "Godzilla Minus One",
            "headers": {"referer": "https://2kmovie.art/"}
        }
        mock_instance = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance
        mock_instance.extract_info.return_value = {
            "formats": [
                {"format_id": "1", "width": 1920, "height": 804, "tbr": 4200},
                {"format_id": "2", "width": 1280, "height": 536, "tbr": 2400},
                {"format_id": "3", "width": 640, "height": 268, "tbr": 600},
            ]
        }

        target_url = "https://2kmovie.art/movie/godzilla-minus-one-89516/"
        qualities = probe_available_video_qualities(target_url)

        self.assertEqual(len(qualities), 3)
        self.assertEqual(qualities[0]['label'], "1080p (Full HD)")
        self.assertEqual(qualities[0]['target_max_res'], 1080)
        self.assertEqual(qualities[1]['label'], "720p (HD)")
        self.assertEqual(qualities[1]['target_max_res'], 720)
        self.assertEqual(qualities[2]['label'], "360p")
        self.assertEqual(qualities[2]['target_max_res'], 360)

        # Verify stream was cached in _STREAM_CACHE
        self.assertIn(target_url, _STREAM_CACHE)


class TestGetAvailableFormats(unittest.TestCase):
    """Test get_available_formats returns structured list."""

    @patch("download.YoutubeDL")
    def test_returns_format_list(self, mock_ydl_cls):
        mock_instance = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance
        mock_instance.extract_info.return_value = {
            "formats": [
                {"format_id": "137", "ext": "mp4", "resolution": "1920x1080", "height": 1080, "fps": 30, "format_note": "1080p", "filesize": 1000},
                {"format_id": "251", "ext": "webm", "resolution": "audio only", "height": None, "fps": None, "format_note": "medium", "filesize": 500},
            ]
        }

        fmts = get_available_formats("https://example.com/test")
        self.assertEqual(len(fmts), 2)
        self.assertEqual(fmts[0]["format_id"], "137")
        self.assertEqual(fmts[0]["resolution"], "1920x1080")
        self.assertEqual(fmts[1]["format_id"], "251")

    @patch("stream_sniffer.sniff_stream")
    @patch("download.YoutubeDL")
    def test_sniffed_stream_passes_headers_and_ipv6_binding(self, mock_ydl_cls, mock_sniff):
        """get_available_formats passes sniffed headers, referer, and IPv6 source_address."""
        _full_info_cache.clear()
        _STREAM_CACHE.clear()
        mock_sniff.return_value = {
            "stream_url": "https://cdn.example.com/pl/abc?token=tok",
            "referer": "https://player.example.com/",
            "headers": {"origin": "https://player.example.com", "user-agent": "UA"},
            "ip_version": 6,
        }
        mock_instance = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance
        mock_instance.extract_info.return_value = {
            "formats": [
                {"format_id": "4372", "ext": "mp4", "resolution": "1920x800", "height": 800, "fps": 24}
            ]
        }

        fmts = get_available_formats("https://flixhub.cyou/watch/movie-sample-123?x=1")
        self.assertEqual(len(fmts), 1)
        self.assertEqual(fmts[0]["format_id"], "4372")
        ydl_opts = mock_ydl_cls.call_args[0][0]
        self.assertEqual(ydl_opts.get("source_address"), "::")
        self.assertEqual(ydl_opts.get("referer"), "https://player.example.com/")
        self.assertEqual(ydl_opts.get("http_headers", {}).get("origin"), "https://player.example.com")


if __name__ == "__main__":
    unittest.main()
