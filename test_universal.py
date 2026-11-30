"""Unit tests for universal video downloader capabilities across multiple platforms."""

import unittest
from unittest.mock import MagicMock, patch

from download import (
    parse_multiple_urls,
    parse_curl_command,
    extract_video_id,
    get_url_info,
    get_content_type,
    download_content,
    download_youtube_content,
)


class TestUniversalURLParsing(unittest.TestCase):
    """Verify parse_multiple_urls correctly parses URLs from various platforms."""

    def test_supports_multiple_platforms(self):
        urls = [
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ",
            "https://vimeo.com/76979871",
            "https://twitter.com/user/status/1234567890123456789",
            "https://x.com/user/status/1234567890123456789",
            "https://www.tiktok.com/@user/video/7123456789012345678",
            "https://www.instagram.com/reel/C1234567890/",
            "https://www.instagram.com/p/C1234567890/",
            "https://www.reddit.com/r/videos/comments/123456/sample_video/",
            "https://www.facebook.com/watch/?v=1234567890",
            "https://www.twitch.tv/videos/123456789",
            "https://soundcloud.com/artist/sample-track",
            "https://www.dailymotion.com/video/x8sample",
        ]
        input_text = " , \n".join(urls)
        parsed = parse_multiple_urls(input_text)
        self.assertEqual(parsed, urls)

    def test_normalizes_urls_missing_scheme(self):
        input_text = "vimeo.com/76979871 youtube.com/watch?v=dQw4w9WgXcQ"
        parsed = parse_multiple_urls(input_text)
        self.assertEqual(
            parsed,
            [
                "https://vimeo.com/76979871",
                "https://youtube.com/watch?v=dQw4w9WgXcQ",
            ],
        )

    def test_skips_invalid_urls(self):
        input_text = "not_a_url https://vimeo.com/12345 .justdot random_text"
        parsed = parse_multiple_urls(input_text)
        self.assertEqual(parsed, ["https://vimeo.com/12345"])


class TestUniversalVideoIdExtraction(unittest.TestCase):
    """Verify extract_video_id pulls IDs from multiple supported platforms."""

    def test_extracts_id_across_platforms(self):
        cases = {
            "https://www.youtube.com/watch?v=vid123": "vid123",
            "https://youtu.be/vid123": "vid123",
            "https://www.youtube.com/shorts/vid123": "vid123",
            "https://vimeo.com/987654321": "987654321",
            "https://twitter.com/user/status/555666777": "555666777",
            "https://x.com/user/status/888999000": "888999000",
            "https://www.tiktok.com/@creator/video/1122334455": "1122334455",
            "https://www.instagram.com/reel/Cxyz123/": "Cxyz123",
            "https://www.instagram.com/p/Dabc456/": "Dabc456",
            "https://example.com/videos/awesome_movie.mp4": "awesome_movie",
        }
        for url, expected_id in cases.items():
            with self.subTest(url=url):
                self.assertEqual(extract_video_id(url), expected_id)

    def test_returns_none_for_playlists_and_channels(self):
        non_single_urls = [
            "https://www.youtube.com/playlist?list=PL123",
            "https://www.youtube.com/@somechannel",
        ]
        for url in non_single_urls:
            with self.subTest(url=url):
                self.assertIsNone(extract_video_id(url))


class TestUniversalContentType(unittest.TestCase):
    """Verify get_content_type and get_url_info handle platforms generically."""

    @patch("download.YoutubeDL")
    def test_detects_video_type(self, mock_ydl_cls):
        mock_ydl = MagicMock()
        mock_ydl.extract_info.return_value = {
            "_type": "video",
            "id": "123",
            "title": "A Video",
        }
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl

        ctype = get_content_type("https://vimeo.com/123")
        self.assertEqual(ctype, "video")

    @patch("download.YoutubeDL")
    def test_detects_playlist_type(self, mock_ydl_cls):
        mock_ydl = MagicMock()
        mock_ydl.extract_info.return_value = {
            "_type": "playlist",
            "id": "album123",
            "title": "An Album",
            "entries": [{"id": "track1"}],
        }
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl

        ctype = get_content_type("https://soundcloud.com/artist/sets/album123")
        self.assertEqual(ctype, "playlist")

    def test_fallback_url_detection(self):
        with patch("download.YoutubeDL.extract_info", side_effect=Exception("network error")):
            # Fallback detects channel by path markers
            self.assertEqual(get_content_type("https://www.tiktok.com/@somecreator"), "channel")
            # Fallback detects playlist by query or path
            self.assertEqual(get_content_type("https://site.com/watch?list=123"), "playlist")
            self.assertEqual(get_content_type("https://site.com/album/myalbum"), "playlist")
            # Default fallback is video
            self.assertEqual(get_content_type("https://vimeo.com/123456"), "video")


class TestUniversalAliases(unittest.TestCase):
    """Verify download_youtube_content is an alias to download_content."""

    def test_alias_is_identical(self):
        self.assertIs(download_youtube_content, download_content)


class TestCurlCommandParsing(unittest.TestCase):
    """Verify parse_curl_command correctly extracts URL and headers."""

    def test_parses_devtools_curl(self):
        cmd = (
            'curl "https://fetch.nexabloom.top/stream.m3u8" '
            '-H "User-Agent: Mozilla/5.0" '
            '-H "Referer: https://aniwatchtv.ro/" '
            '-H "Origin: https://aniwatchtv.ro"'
        )
        url, headers = parse_curl_command(cmd)
        self.assertEqual(url, "https://fetch.nexabloom.top/stream.m3u8")
        self.assertEqual(headers.get("Referer"), "https://aniwatchtv.ro/")
        self.assertEqual(headers.get("Origin"), "https://aniwatchtv.ro")
        self.assertEqual(headers.get("User-Agent"), "Mozilla/5.0")

    def test_ignores_non_curl_input(self):
        url, headers = parse_curl_command("https://vimeo.com/12345")
        self.assertIsNone(url)
        self.assertEqual(headers, {})


class TestStreamSniffer(unittest.TestCase):
    """Verify stream sniffer functionality and title cleanup."""

    def test_clean_page_title(self):
        from stream_sniffer import clean_page_title

        cases = {
            "Watch Bleach: Thousand-Year Blood War The Calamity Episode 8 Online Free on Aniwatch.to":
                "Bleach: Thousand-Year Blood War The Calamity Episode 8",
            "One Piece Episode 1000 - Watch Free Online":
                "One Piece Episode 1000",
            "Attack on Titan Final Season | HiAnime":
                "Attack on Titan Final Season",
            "Jujutsu Kaisen Season 2 HD - Watch on 9anime":
                "Jujutsu Kaisen Season 2",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(clean_page_title(raw), expected)

    def test_sniffer_is_available(self):
        from stream_sniffer import is_sniffer_available
        self.assertTrue(is_sniffer_available())


class TestAutoSniffingFallback(unittest.TestCase):
    """Verify download_single_video automatically falls back to stream sniffer on unsupported sites."""

    @patch("download.sniff_stream")
    @patch("download.YoutubeDL")
    def test_auto_sniff_invoked_on_unsupported_url(self, mock_ydl_cls, mock_sniff):
        from download import download_single_video

        mock_instance = MagicMock()
        mock_instance.in_download_archive.return_value = False

        def mock_extract(u, download=True):
            if "random-stream-site" in u:
                raise Exception("ERROR: Unsupported URL: " + u)
            return {"_type": "video", "title": "Sniffed Title", "id": "master"}

        mock_instance.extract_info.side_effect = mock_extract
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance

        mock_sniff.return_value = {
            "stream_url": "https://cdn.example.com/stream/master.m3u8",
            "title": "Clean Anime Title Episode 1",
            "referer": "https://player.example.com/",
            "headers": {"User-Agent": "Mozilla/5.0", "Referer": "https://player.example.com/"}
        }

        result = download_single_video(
            url="https://random-stream-site.com/watch/123",
            output_path="./downloads",
            thread_id=1
        )

        # Verified sniffer was called with the unsupported URL
        mock_sniff.assert_called_once_with("https://random-stream-site.com/watch/123")
        self.assertTrue(result["success"])
        self.assertIn("Clean Anime Title Episode 1", result["message"])


class TestSeriesDetector(unittest.TestCase):
    """Verify episode pattern detection, title extraction, range parsing, and probing."""

    def test_detect_episode_pattern(self):
        from series_detector import detect_episode_pattern

        # Aniwatch format with double digits (ensure padding is 1, not 2)
        p1_13 = detect_episode_pattern("https://aniwatchtv.ro/you-and-i-are-polar-opposites-season-2-episode-13/")
        self.assertIsNotNone(p1_13)
        self.assertEqual(p1_13.current_episode, 13)
        self.assertEqual(p1_13.padding, 1)  # NOT 2! Double digits without leading 0 shouldn't force zero padding
        self.assertEqual(p1_13.season_number, 2)
        self.assertEqual(p1_13.main_series_title, "You And I Are Polar Opposites")
        self.assertEqual(p1_13.series_title, "You And I Are Polar Opposites Season 2")
        self.assertEqual(
            p1_13.format_url(1),
            "https://aniwatchtv.ro/you-and-i-are-polar-opposites-season-2-episode-1/"
        )
        self.assertEqual(
            p1_13.format_season_url(1, 1, omit_season_slug=True),
            "https://aniwatchtv.ro/you-and-i-are-polar-opposites-episode-1/"
        )
        self.assertEqual(
            p1_13.format_season_url(1, 1, omit_season_slug=False),
            "https://aniwatchtv.ro/you-and-i-are-polar-opposites-season-1-episode-1/"
        )

        # Aniwatch format
        p1 = detect_episode_pattern("https://aniwatchtv.ro/bleach-thousand-year-blood-war-the-calamity-episode-9/")
        self.assertIsNotNone(p1)
        self.assertEqual(p1.current_episode, 9)
        self.assertEqual(p1.padding, 1)
        self.assertEqual(p1.series_title, "Bleach Thousand Year Blood War The Calamity")
        self.assertEqual(
            p1.format_url(1),
            "https://aniwatchtv.ro/bleach-thousand-year-blood-war-the-calamity-episode-1/"
        )
        self.assertEqual(
            p1.format_url(10),
            "https://aniwatchtv.ro/bleach-thousand-year-blood-war-the-calamity-episode-10/"
        )

        # Zero-padded ep format (ep-05)
        p2 = detect_episode_pattern("https://site.com/watch/solo-leveling-ep-05/")
        self.assertIsNotNone(p2)
        self.assertEqual(p2.current_episode, 5)
        self.assertEqual(p2.padding, 2)
        self.assertEqual(p2.format_url(1), "https://site.com/watch/solo-leveling-ep-01/")
        self.assertEqual(p2.format_url(12), "https://site.com/watch/solo-leveling-ep-12/")

        # Trailing number format (/show/title/9)
        p3 = detect_episode_pattern("https://site.com/anime/naruto/9/")
        self.assertIsNotNone(p3)
        self.assertEqual(p3.current_episode, 9)
        self.assertEqual(p3.format_url(1), "https://site.com/anime/naruto/1/")

        # Query param format (?s=1&e=1)
        p4 = detect_episode_pattern("https://cineb.sx/watch/tv-lanterns-1in1qc40?s=1&e=1")
        self.assertIsNotNone(p4)
        self.assertEqual(p4.current_episode, 1)
        self.assertEqual(p4.series_title, "Lanterns Season 1")
        self.assertEqual(p4.format_url(2), "https://cineb.sx/watch/tv-lanterns-1in1qc40?s=1&e=2")

        # Excluded major platforms
        self.assertIsNone(detect_episode_pattern("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
        self.assertIsNone(detect_episode_pattern("https://vimeo.com/123456"))
        self.assertIsNone(detect_episode_pattern("https://tiktok.com/@user/video/12345"))

    def test_parse_range_string(self):
        from series_detector import parse_range_string

        self.assertEqual(parse_range_string("1-5"), [1, 2, 3, 4, 5])
        self.assertEqual(parse_range_string("9"), [9])
        self.assertEqual(parse_range_string("1-3, 5, 8-10"), [1, 2, 3, 5, 8, 9, 10])
        self.assertEqual(parse_range_string("all", min_bound=1, max_bound=4), [1, 2, 3, 4])
        self.assertIsNone(parse_range_string("invalid"))
        self.assertIsNone(parse_range_string(""))

    @patch("series_detector.fetch_page_html", return_value=None)
    @patch("series_detector.check_episode_exists")
    def test_probe_series_range(self, mock_exists, mock_fetch):
        from series_detector import detect_episode_pattern, probe_series_range

        p = detect_episode_pattern("https://aniwatchtv.ro/bleach-thousand-year-blood-war-the-calamity-episode-9/")

        # Mock: episodes 1 through 9 exist, episode 10 does not exist
        def exists_side_effect(url, *args, **kwargs):
            for ep in range(1, 10):
                if f"episode-{ep}/" in url:
                    return True
            return False

        mock_exists.side_effect = exists_side_effect

        min_ep, max_ep = probe_series_range(p)
        self.assertEqual(min_ep, 1)
        self.assertEqual(max_ep, 9)

    def test_extract_episodes_from_page_content(self):
        from series_detector import detect_episode_pattern, extract_episodes_from_page_content

        p = detect_episode_pattern("https://cineb.sx/watch/tv-visionquest-3tkay1f0?s=1&e=3")
        sample_html = """
        <div class="episodes">
            <a href="/watch/tv-visionquest-3tkay1f0?s=1&amp;e=1" title="Episode 1">Ep 1</a>
            <a href="/watch/tv-visionquest-3tkay1f0?s=1&amp;e=2" title="Episode 2">Ep 2</a>
            <a href="/watch/tv-visionquest-3tkay1f0?s=1&amp;e=3" title="Episode 3">Ep 3</a>
            <a href="/watch/tv-visionquest-3tkay1f0?s=1&amp;e=4" title="Episode 4">Ep 4</a>
        </div>
        """
        eps = extract_episodes_from_page_content(sample_html, p)
        self.assertEqual(eps, [1, 2, 3, 4])

    @patch("series_detector.fetch_page_html")
    def test_probe_series_range_from_html(self, mock_fetch):
        from series_detector import detect_episode_pattern, probe_series_range

        p = detect_episode_pattern("https://cineb.sx/watch/tv-visionquest-3tkay1f0?s=1&e=3")
        mock_fetch.return_value = """
        <a href="/watch/tv-visionquest-3tkay1f0?s=1&amp;e=1">1</a>
        <a href="/watch/tv-visionquest-3tkay1f0?s=1&amp;e=2">2</a>
        <a href="/watch/tv-visionquest-3tkay1f0?s=1&amp;e=3">3</a>
        <a href="/watch/tv-visionquest-3tkay1f0?s=1&amp;e=4">4</a>
        """
        min_ep, max_ep = probe_series_range(p)
        self.assertEqual(min_ep, 1)
        self.assertEqual(max_ep, 4)

    def test_multi_season_series_methods(self):
        from series_detector import MultiSeasonSeries, SeasonInfo, detect_episode_pattern

        p1 = detect_episode_pattern("https://site.com/show-season-1-episode-1/")
        p2 = detect_episode_pattern("https://site.com/show-season-2-episode-1/")

        series = MultiSeasonSeries(
            main_title="You And I Are Polar Opposites",
            current_season_number=2,
            seasons=[
                SeasonInfo(
                    season_number=1,
                    season_title="Season 1",
                    pattern=p1,
                    min_episode=1,
                    max_episode=12,
                ),
                SeasonInfo(
                    season_number=2,
                    season_title="Season 2",
                    pattern=p2,
                    min_episode=1,
                    max_episode=13,
                )
            ]
        )

        self.assertTrue(series.has_multiple_seasons)
        self.assertEqual(series.total_episodes, 25)
        all_eps = series.get_all_episodes()
        self.assertEqual(len(all_eps), 25)
        # Check first and last items
        self.assertEqual(all_eps[0], ("https://site.com/show-season-1-episode-1/", "Season 1"))
        self.assertEqual(all_eps[-1], ("https://site.com/show-season-2-episode-13/", "Season 2"))

        # Current season episodes
        curr_eps = series.get_current_season_episodes()
        self.assertEqual(len(curr_eps), 13)
        self.assertEqual(curr_eps[0], ("https://site.com/show-season-2-episode-1/", "Season 2"))

    @patch("series_detector.probe_series_range")
    @patch("series_detector.check_episode_exists")
    def test_probe_all_seasons(self, mock_exists, mock_probe):
        from series_detector import detect_episode_pattern, probe_all_seasons

        p = detect_episode_pattern("https://aniwatchtv.ro/you-and-i-are-polar-opposites-season-2-episode-13/")
        self.assertIsNotNone(p)

        # Mock check_episode_exists for season checking
        def exists_side_effect(url, *args, **kwargs):
            # Season 1 without slug exists
            if "you-and-i-are-polar-opposites-episode-1/" in url:
                return True
            # Season 2 exists
            if "season-2-episode-1/" in url:
                return True
            # Season 3 does not exist
            return False

        mock_exists.side_effect = exists_side_effect

        # Mock probe_series_range for season 1 and 2
        def probe_side_effect(pattern, *args, **kwargs):
            if pattern.season_number == 1:
                return 1, 12
            elif pattern.season_number == 2:
                return 1, 13
            return 1, 1

        mock_probe.side_effect = probe_side_effect

        multi_series = probe_all_seasons(p)
        self.assertTrue(multi_series.has_multiple_seasons)
        self.assertEqual(multi_series.total_episodes, 25)
        self.assertEqual(len(multi_series.seasons), 2)
        self.assertEqual(multi_series.seasons[0].season_number, 1)
        self.assertEqual(multi_series.seasons[0].episode_count, 12)
        self.assertEqual(multi_series.seasons[1].season_number, 2)
        self.assertEqual(multi_series.seasons[1].episode_count, 13)



class TestOptimizations(unittest.TestCase):
    """Test performance optimizations: metadata caching with cookies, cache key building."""

    def test_cache_key_generation(self):
        from download import _make_cache_key
        # Plain URL returns string
        self.assertEqual(_make_cache_key("https://example.com/v"), "https://example.com/v")

        # With cookie_opts and extra_opts returns hashable tuple
        key1 = _make_cache_key("https://example.com/v", {"cookiefile": "c.txt"}, {"referer": "https://ref.com"})
        key2 = _make_cache_key("https://example.com/v", {"cookiefile": "c.txt"}, {"referer": "https://ref.com"})
        self.assertEqual(key1, key2)
        self.assertIsInstance(key1, tuple)

    @patch('download.YoutubeDL')
    def test_url_info_caching_with_cookie_opts(self, mock_ydl_cls):
        from download import get_url_info, _url_info_cache
        mock_ydl = MagicMock()
        mock_ydl.extract_info.return_value = {'_type': 'video', 'id': 'vid1', 'title': 'Test'}
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl

        test_url = "https://example.com/cached_cookie_test"
        cookie_opts = {'cookiesfrombrowser': ('chrome',)}

        res1 = get_url_info(test_url, cookie_opts=cookie_opts)
        res2 = get_url_info(test_url, cookie_opts=cookie_opts)

        self.assertEqual(res1, res2)
        # Should only call extract_info once due to caching
        self.assertEqual(mock_ydl.extract_info.call_count, 1)

    def test_fast_detect_content_type(self):
        from download import fast_detect_content_type

        self.assertEqual(fast_detect_content_type("https://youtube.com/@somecreator"), "channel")
        self.assertEqual(fast_detect_content_type("https://youtube.com/playlist?list=PL123"), "playlist")
        self.assertEqual(fast_detect_content_type("https://site.com/stream/master.m3u8"), "video")
        self.assertEqual(fast_detect_content_type("https://cineb.sx/watch/title?s=1&e=2"), "video")

    @patch('download.is_sniffer_available', return_value=True)
    @patch('download._execute_stream_sniff')
    @patch('download.YoutubeDL')
    def test_known_sniff_domains_fast_path(self, mock_ydl, mock_sniff_exec, mock_sniffer_avail):
        from download import download_single_video, _known_sniff_domains

        mock_sniff_exec.return_value = {"success": True, "message": "Sniffed stream"}
        _known_sniff_domains.add("cineb.sx")

        res = download_single_video(
            url="https://cineb.sx/watch/tv-avatar-31bsohpb?s=1&e=2",
            output_path="./downloads",
            thread_id=2
        )

        self.assertTrue(res["success"])
        # Should directly call sniffer without calling YoutubeDL
        mock_sniff_exec.assert_called_once()
        self.assertFalse(mock_ydl.called)

    def test_safe_print_and_cookie_export_helpers(self):
        from download import safe_print, extract_and_export_browser_cookies
        # Test safe_print executes cleanly
        safe_print("Test safe print execution")
        # Test extract_and_export_browser_cookies with None returns None
        self.assertIsNone(extract_and_export_browser_cookies(None))
        self.assertIsNone(extract_and_export_browser_cookies(""))

    @patch('download.YoutubeDL')
    def test_embed_subtitles_options(self, mock_ydl):
        from download import download_single_video
        mock_instance = mock_ydl.return_value.__enter__.return_value
        mock_instance.download.return_value = 0

        download_single_video(
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            output_path="./downloads",
            embed_subtitles=True
        )
        self.assertTrue(mock_ydl.called)
        opts = mock_ydl.call_args[0][0]
        self.assertTrue(opts.get('writesubtitles'))
        self.assertTrue(opts.get('writeautomaticsub'))
        self.assertEqual(opts.get('merge_output_format'), 'mp4')
        self.assertIn('en', opts.get('subtitleslangs', []))
        pp_keys = [pp.get('key') for pp in opts.get('postprocessors', [])]
        self.assertIn('FFmpegEmbedSubtitle', pp_keys)


class TestFlixHubSeriesDetector(unittest.TestCase):
    """Verify intelligent adaptation to query-param series URLs (?s=2&e=1) and HTML parsing."""

    def test_detect_flixhub_query_pattern(self):
        from series_detector import detect_episode_pattern
        url = "https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&e=1"
        p = detect_episode_pattern(url)
        self.assertIsNotNone(p)
        self.assertEqual(p.current_episode, 1)
        self.assertEqual(p.season_number, 2)
        self.assertEqual(p.main_series_title, "Avatar The Last Airbender")
        self.assertEqual(p.series_title, "Avatar The Last Airbender Season 2")
        self.assertEqual(p.format_url(5), "https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&e=5")
        self.assertEqual(p.format_season_url(3, 1), "https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=3&e=1")

    def test_detect_season_only_url(self):
        from series_detector import detect_episode_pattern
        url = "https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=2"
        p = detect_episode_pattern(url)
        self.assertIsNotNone(p)
        self.assertEqual(p.current_episode, 1)
        self.assertEqual(p.season_number, 2)
        self.assertEqual(p.format_url(2), "https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&e=2")

    def test_extract_seasons_and_titles_from_html(self):
        from series_detector import (
            detect_episode_pattern,
            extract_seasons_from_page_content,
            extract_episodes_and_titles,
            extract_canonical_show_title
        )
        sample_html = """
        <!DOCTYPE html><html><head>
        <title>Watch Avatar: The Last Airbender TV Online - FlixHub</title>
        <script type="application/ld+json">{"@type":"TVSeries","name":"Avatar: The Last Airbender"}</script>
        </head><body>
        <div class="season-pills">
            <a class="season-pill" href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=1&amp;e=1" title="Season 1">S1</a>
            <a class="season-pill is-active" href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&amp;e=1" title="Season 2">S2</a>
            <a class="season-pill" href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=3&amp;e=1" title="Season 3">S3</a>
        </div>
        <div class="ep-cards">
            <a href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&amp;e=1" class="ep-card" title="E1 • The Avatar State">
                <span class="ep-card__n">1</span>
                <span class="ep-card__b"><span class="ep-card__t">The Avatar State</span></span>
            </a>
            <a href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&amp;e=2" class="ep-card" title="E2 • The Cave of Two Lovers">
                <span class="ep-card__n">2</span>
                <span class="ep-card__b"><span class="ep-card__t">The Cave of Two Lovers</span></span>
            </a>
            <a href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&amp;e=3" class="ep-card" title="E3 • Return to Omashu">
                <span class="ep-card__n">3</span>
                <span class="ep-card__b"><span class="ep-card__t">Return to Omashu</span></span>
            </a>
        </div>
        </body></html>
        """
        p = detect_episode_pattern("https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&e=1")
        seasons = extract_seasons_from_page_content(sample_html, p)
        self.assertEqual(seasons, [1, 2, 3])

        eps, titles = extract_episodes_and_titles(sample_html, p, season_number=2)
        self.assertEqual(eps, [1, 2, 3])
        self.assertEqual(titles[1], "The Avatar State")
        self.assertEqual(titles[2], "The Cave of Two Lovers")
        self.assertEqual(titles[3], "Return to Omashu")

        canonical = extract_canonical_show_title(sample_html)
        self.assertEqual(canonical, "Avatar: The Last Airbender")

    def test_detect_flixhub_e2_probe_range(self):
        from series_detector import detect_episode_pattern, extract_episodes_and_titles, extract_seasons_from_page_content
        sample_html = """
        <div class="season-pills">
            <a class="season-pill" href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=1&amp;e=1">S1</a>
            <a class="season-pill is-active" href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&amp;e=1">S2</a>
            <a class="season-pill" href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=3&amp;e=1">S3</a>
        </div>
        <div class="ep-cards">
            <a href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&amp;e=1" class="ep-card" title="E1 • The Avatar State"><span class="ep-card__t">The Avatar State</span></a>
            <a href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&amp;e=2" class="ep-card is-current" title="E2 • The Cave of Two Lovers"><span class="ep-card__t">The Cave of Two Lovers</span></a>
            <a href="/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&amp;e=3" class="ep-card" title="E3 • Return to Omashu"><span class="ep-card__t">Return to Omashu</span></a>
        </div>
        """
        p = detect_episode_pattern("https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&e=2")
        self.assertEqual(p.current_episode, 2)
        self.assertEqual(p.season_number, 2)
        eps, titles = extract_episodes_and_titles(sample_html, p, season_number=2)
        self.assertEqual(eps, [1, 2, 3])
        self.assertEqual(titles[2], "The Cave of Two Lovers")


class TestClaudeUX(unittest.TestCase):
    """Test Claude Code / OpenCode style UI/UX helpers and live progress tracker."""

    def test_progress_bar_rendering(self):
        from download import render_progress_bar, strip_ansi
        bar_0 = strip_ansi(render_progress_bar(0))
        self.assertIn("0.0%", bar_0)
        self.assertIn("░", bar_0)

        bar_50 = strip_ansi(render_progress_bar(50))
        self.assertIn("50.0%", bar_50)
        self.assertIn("█", bar_50)

        bar_100 = strip_ansi(render_progress_bar(100))
        self.assertIn("100.0%", bar_100)
        self.assertNotIn("░", bar_100)

    def test_formatting_helpers(self):
        from download import format_bytes_speed, format_bytes_size, format_eta
        self.assertEqual(format_bytes_speed(0), "0.0 B/s")
        self.assertEqual(format_bytes_speed(1048576 * 5.2), "5.2 MB/s")
        self.assertEqual(format_bytes_size(1048576 * 250), "250.0 MB")
        self.assertEqual(format_eta(65), "01:05")
        self.assertEqual(format_eta(3665), "01:01:05")
        self.assertEqual(format_eta(None), "--:--")

    def test_live_progress_tracker(self):
        from download import ClaudeLiveProgressTracker
        tracker = ClaudeLiveProgressTracker(total_items=3)
        self.assertEqual(tracker.total_items, 3)
        self.assertEqual(tracker.completed_items, 0)

        # Send download progress
        tracker.update({
            'thread_id': 1,
            'status': 'downloading',
            'downloaded_bytes': 5000,
            'total_bytes': 10000,
            'speed': 100000,
            'eta': 5,
            'title': 'Test Video 1'
        })
        self.assertIn(1, tracker.active_threads)
        self.assertAlmostEqual(tracker.active_threads[1]['pct'], 50.0)

        # Complete an item
        tracker.item_completed(1, 'Test Video 1', 10000)
        self.assertEqual(tracker.completed_items, 1)


class TestSoftSubtitlesAndStreamResilience(unittest.TestCase):
    """Test soft subtitles detection, embedding, and stream resilience options."""

    def test_has_subtitle_stream_and_embed(self):
        from download import has_subtitle_stream, embed_soft_subtitles
        import os
        import tempfile
        import subprocess

        # Non-existent file returns False
        self.assertFalse(has_subtitle_stream("non_existent_file.mp4"))

        # Create 1-second blank test video
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
            temp_vid = f.name
        with tempfile.NamedTemporaryFile(suffix=".vtt", delete=False, mode="w", encoding="utf-8") as f:
            f.write("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello Test Subtitle\n")
            temp_vtt = f.name

        try:
            # Create simple blank mp4
            subprocess.run([
                'ffmpeg', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=160x120:r=25',
                '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=stereo', '-t', '1',
                '-c:v', 'libx264', '-c:a', 'aac', temp_vid
            ], capture_output=True, check=True)

            self.assertFalse(has_subtitle_stream(temp_vid))

            # Embed soft subtitle
            tracks = [{
                'url': temp_vtt,
                'lang': 'eng',
                'label': 'English',
                'default': True
            }]
            success = embed_soft_subtitles(temp_vid, tracks)
            self.assertTrue(success)
            self.assertTrue(has_subtitle_stream(temp_vid))

            # Running again should return True immediately (idempotent)
            self.assertTrue(embed_soft_subtitles(temp_vid, tracks))

        finally:
            for p in (temp_vid, temp_vtt):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass

    def test_extract_canonical_show_title_cleaning(self):
        from series_detector import extract_canonical_show_title
        html = '''
        <html>
        <head>
            <meta property="og:title" content="You and I Are Polar Opposites Season 2 Episode 1 English SUB - AniWatch" />
        </head>
        </html>
        '''
        title = extract_canonical_show_title(html)
        self.assertEqual(title, "You and I Are Polar Opposites")

    @patch('download.YoutubeDL')
    def test_generic_stream_parallel_fragments_plan_a(self, mock_ydl):
        from download import download_single_video
        mock_instance = mock_ydl.return_value.__enter__.return_value
        mock_instance.download.return_value = 0
        download_single_video(
            url="https://hls.dramahot.top/master.m3u8",
            output_path="./downloads",
            max_workers=2,
            _auto_sniffed=True
        )
        self.assertTrue(mock_ydl.called)
        opts = mock_ydl.call_args[0][0]
        self.assertEqual(opts.get('concurrent_fragment_downloads'), 3)

    def test_english_only_subtitles_filter(self):
        from download import embed_soft_subtitles
        import os
        import tempfile
        import subprocess

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
            temp_vid = f.name
        with tempfile.NamedTemporaryFile(suffix=".vtt", delete=False, mode="w", encoding="utf-8") as f:
            f.write("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nEnglish Line\n")
            temp_en_vtt = f.name
        with tempfile.NamedTemporaryFile(suffix=".vtt", delete=False, mode="w", encoding="utf-8") as f:
            f.write("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nIndonesian Line\n")
            temp_id_vtt = f.name

        try:
            subprocess.run([
                'ffmpeg', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=160x120:r=25',
                '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=stereo', '-t', '1',
                '-c:v', 'libx264', '-c:a', 'aac', temp_vid
            ], capture_output=True, check=True)

            tracks = [
                {'url': temp_id_vtt, 'lang': 'ind', 'label': 'Indonesian', 'default': False},
                {'url': temp_en_vtt, 'lang': 'eng', 'label': 'English', 'default': True},
            ]
            success = embed_soft_subtitles(temp_vid, tracks)
            self.assertTrue(success)

            # Check that only 1 subtitle stream was embedded (English)
            probe_res = subprocess.run([
                'ffprobe', '-v', 'error', '-select_streams', 's',
                '-show_entries', 'stream=index,codec_name:stream_tags=language',
                '-of', 'json', temp_vid
            ], capture_output=True, text=True, check=True)
            import json
            data = json.loads(probe_res.stdout)
            streams = data.get('streams', [])
            self.assertEqual(len(streams), 1)
            self.assertEqual(streams[0].get('tags', {}).get('language'), 'eng')
        finally:
            for p in (temp_vid, temp_en_vtt, temp_id_vtt):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass

    def test_stream_prefetcher_caching_plan_b(self):
        from download import _STREAM_CACHE, _STREAM_CACHE_LOCK, StreamPrefetcher
        with _STREAM_CACHE_LOCK:
            _STREAM_CACHE['https://test.example.com/ep2'] = {
                'stream_url': 'https://cdn.example.com/stream/master.m3u8',
                'title': 'Test Ep 2'
            }

        # Verify caching works without blocking
        with _STREAM_CACHE_LOCK:
            cached = _STREAM_CACHE.get('https://test.example.com/ep2')
            self.assertIsNotNone(cached)
            self.assertEqual(cached['stream_url'], 'https://cdn.example.com/stream/master.m3u8')
            del _STREAM_CACHE['https://test.example.com/ep2']


if __name__ == "__main__":
    unittest.main()
