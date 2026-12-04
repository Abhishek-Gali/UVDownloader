import os
import tempfile
import unittest
from unittest.mock import patch


class TestSubtitleFinder(unittest.TestCase):
    def test_infer_subtitle_lang_avoids_false_positives(self):
        from stream_sniffer import _infer_subtitle_lang_and_label

        # 'index.vtt' must NOT match 'ind' (Indonesian)
        lang, label = _infer_subtitle_lang_and_label("https://cdn.example.com/subs/index.vtt")
        self.assertEqual(lang, "en")
        self.assertEqual(label, "English")

        # Explicit tokens should match accurately
        self.assertEqual(_infer_subtitle_lang_and_label("https://cdn.example.com/vtt/ep1_spa.vtt"), ("es", "Spanish"))
        self.assertEqual(_infer_subtitle_lang_and_label("https://cdn.example.com/vtt/ep1_id.srt"), ("id", "Indonesian"))
        self.assertEqual(_infer_subtitle_lang_and_label("https://cdn.example.com/vtt/ep1_en.vtt", raw_label="English (SDH)"), ("en", "English (SDH)"))

    def test_is_thumbnail_or_non_subtitle(self):
        from stream_sniffer import _is_thumbnail_or_non_subtitle

        self.assertTrue(_is_thumbnail_or_non_subtitle("https://cdn.example.com/thumbnails.vtt"))
        self.assertTrue(_is_thumbnail_or_non_subtitle("https://cdn.example.com/track.vtt", kind="thumbnails"))
        self.assertTrue(_is_thumbnail_or_non_subtitle("https://cdn.example.com/sprite_01.vtt"))
        self.assertFalse(_is_thumbnail_or_non_subtitle("https://cdn.example.com/subs/eng.vtt", label="English", kind="captions"))

    def test_extract_subtitles_from_m3u8(self):
        from stream_sniffer import _extract_subtitles_from_m3u8

        manifest = (
            "#EXTM3U\n"
            '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",LANGUAGE="en",DEFAULT=YES,URI="subs/en.m3u8"\n'
            '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="Spanish",LANGUAGE="es",DEFAULT=NO,URI="subs/es.vtt"\n'
            '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="Thumbnails",URI="thumbs.vtt"\n'
            "#EXT-X-STREAM-INF:BANDWIDTH=2000000\n"
            "video/1080p.m3u8\n"
        )
        subs = _extract_subtitles_from_m3u8(
            manifest,
            "https://cdn.example.com/hls/master.m3u8",
            "https://player.example.com/",
            {"referer": "https://player.example.com/"},
        )
        self.assertEqual(len(subs), 2)
        self.assertEqual(subs[0]["url"], "https://cdn.example.com/hls/subs/en.m3u8")
        self.assertEqual(subs[0]["lang"], "en")
        self.assertTrue(subs[0]["default"])
        self.assertEqual(subs[1]["url"], "https://cdn.example.com/hls/subs/es.vtt")
        self.assertEqual(subs[1]["lang"], "es")

    def test_extract_subtitles_from_json_nested(self):
        from stream_sniffer import _extract_subtitles_from_json

        payload = {
            "status": 200,
            "result": {
                "sources": [{"file": "https://cdn.example.com/master.m3u8"}],
                "captions": [
                    {"file": "/subs/english.vtt", "label": "English", "default": True},
                    {"file": "https://cdn.example.com/thumbs/sprite.vtt", "kind": "thumbnails"},
                    {"src": "https://cdn.example.com/subs/fr.srt", "srclang": "fr", "label": "French"},
                ],
            },
        }
        subs = _extract_subtitles_from_json(payload, "https://player.example.com/embed/1", {})
        self.assertEqual(len(subs), 2)
        self.assertEqual(subs[0]["url"], "https://player.example.com/subs/english.vtt")
        self.assertEqual(subs[0]["lang"], "en")
        self.assertEqual(subs[1]["url"], "https://cdn.example.com/subs/fr.srt")
        self.assertEqual(subs[1]["lang"], "fr")


class TestSubtitleExtractorAndEmbedder(unittest.TestCase):
    def test_vtt_to_srt_entities_and_dedup(self):
        from download import _vtt_to_srt

        vtt = (
            "WEBVTT\n\n"
            "NOTE this is a comment --> ignore\n\n"
            "0:01.000 --> 0:03.500 align:start position:0%\n"
            "<c.colorE5E5E5>Tom &amp; Jerry</c>\n\n"
            "0:01.000 --> 0:03.500\n"
            "Tom &amp; Jerry\n\n"
            "00:00:04.000 --> 00:00:06.250\n"
            "Hello&nbsp;World\n"
        )
        srt = _vtt_to_srt(vtt)
        self.assertIn("1\n00:00:01,000 --> 00:00:03,500\nTom & Jerry", srt)
        self.assertIn("2\n00:00:04,000 --> 00:00:06,250\nHello\xa0World", srt)
        # Duplicate cue should have been collapsed
        self.assertNotIn("\n3\n", srt)

    def test_is_thumbnail_vtt_content(self):
        from download import _is_thumbnail_vtt_content

        sprite_vtt = "WEBVTT\n\n00:00:00.000 --> 00:00:05.000\nsprite.jpg#xywh=0,0,160,90\n"
        real_vtt = "WEBVTT\n\n00:00:00.000 --> 00:00:05.000\nHello there.\n"
        self.assertTrue(_is_thumbnail_vtt_content(sprite_vtt))
        self.assertFalse(_is_thumbnail_vtt_content(real_vtt))

    def test_find_sidecar_subtitles_and_subfolder(self):
        from download import _find_sidecar_subtitles

        with tempfile.TemporaryDirectory() as tmp:
            vid = os.path.join(tmp, "Movie.mp4")
            with open(vid, "wb") as f:
                f.write(b"\x00" * 100)

            # Unrelated file sharing prefix should NOT match
            unrelated = os.path.join(tmp, "Movie 2.en.srt")
            with open(unrelated, "w", encoding="utf-8") as f:
                f.write("1\n00:00:00,000 --> 00:00:01,000\nWrong movie\n")

            # Direct match
            direct_sub = os.path.join(tmp, "Movie.en.srt")
            with open(direct_sub, "w", encoding="utf-8") as f:
                f.write("1\n00:00:00,000 --> 00:00:01,000\nRight movie\n")

            # Subfolder match
            subs_dir = os.path.join(tmp, "Subs")
            os.makedirs(subs_dir)
            sub_in_dir = os.path.join(subs_dir, "English.vtt")
            with open(sub_in_dir, "w", encoding="utf-8") as f:
                f.write("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nSubfolder sub\n")

            found = _find_sidecar_subtitles(vid)
            found_urls = {t["url"] for t in found}
            self.assertIn(direct_sub, found_urls)
            self.assertIn(sub_in_dir, found_urls)
            self.assertNotIn(unrelated, found_urls)

    def test_resolve_hls_subtitle_playlist(self):
        from download import _resolve_hls_subtitle_playlist

        m3u8 = "#EXTM3U\n#EXTINF:5.0,\nseg0.vtt\n#EXTINF:5.0,\nseg1.vtt\n"
        seg0 = b"WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:0,LOCAL:00:00:00.000\n\n00:00:00.000 --> 00:00:02.000\nFirst line\n"
        seg1 = b"WEBVTT\n\n00:00:05.000 --> 00:00:07.000\nSecond line\n"

        def fake_fetch(u, hdrs):
            return seg0 if u.endswith("seg0.vtt") else seg1

        with patch("download._fetch_subtitle_bytes", side_effect=fake_fetch):
            merged = _resolve_hls_subtitle_playlist(m3u8, "https://cdn.example.com/subs/en.m3u8", {})
        txt = merged.decode("utf-8")
        self.assertTrue(txt.startswith("WEBVTT"))
        self.assertIn("First line", txt)
        self.assertIn("Second line", txt)

    def test_embed_soft_subtitles_prefers_full_english_and_falls_back(self):
        from download import embed_soft_subtitles

        with tempfile.TemporaryDirectory() as tmp:
            vid = os.path.join(tmp, "test.mp4")
            with open(vid, "wb") as f:
                f.write(b"\x00" * 1024)

            forced_sub = os.path.join(tmp, "forced.srt")
            with open(forced_sub, "w", encoding="utf-8") as f:
                f.write("1\n00:00:00,000 --> 00:00:01,000\nForced only\n")

            full_sub = os.path.join(tmp, "full.srt")
            with open(full_sub, "w", encoding="utf-8") as f:
                f.write("1\n00:00:00,000 --> 00:00:02,000\nFull English dialogue\n")

            tracks = [
                {"url": forced_sub, "lang": "en", "label": "English (Forced)", "default": False},
                {"url": "https://broken.invalid/missing.srt", "lang": "en", "label": "English", "default": True},
                {"url": full_sub, "lang": "en", "label": "English", "default": False},
            ]

            with patch("download.has_subtitle_stream", return_value=False), \
                 patch("download._find_ffmpeg_binary", return_value=None):
                ok = embed_soft_subtitles(vid, tracks)

            self.assertTrue(ok)
            sidecar = os.path.join(tmp, "test.en.srt")
            self.assertTrue(os.path.isfile(sidecar))
            with open(sidecar, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertIn("Full English dialogue", content)

    def test_embed_soft_subtitles_uses_browser_cached_content_and_skips_blob(self):
        from download import embed_soft_subtitles
        from stream_sniffer import _merge_subtitle_entry

        subs = []
        _merge_subtitle_entry(subs, {"url": "blob:https://example.com/123", "lang": "en", "label": "English"})
        self.assertEqual(subs, [])

        with tempfile.TemporaryDirectory() as tmp:
            vid = os.path.join(tmp, "cached.mp4")
            with open(vid, "wb") as f:
                f.write(b"\x00" * 1024)

            tracks = [
                {
                    "url": "https://blocked-cdn.invalid/sub.vtt",
                    "lang": "en",
                    "label": "English",
                    "default": True,
                    "content": "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nBrowser captured line\n",
                }
            ]
            with patch("download.has_subtitle_stream", return_value=False), \
                 patch("download._find_ffmpeg_binary", return_value=None), \
                 patch("download._fetch_subtitle_bytes", side_effect=AssertionError("Should not fetch when content is cached")):
                ok = embed_soft_subtitles(vid, tracks)

            self.assertTrue(ok)
            with open(os.path.join(tmp, "cached.en.srt"), "r", encoding="utf-8") as f:
                self.assertIn("Browser captured line", f.read())


if __name__ == "__main__":
    unittest.main()
