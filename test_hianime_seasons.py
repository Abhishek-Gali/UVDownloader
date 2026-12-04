import json
import unittest
from unittest.mock import patch


class TestHiAnimeOpaqueEpisodeProbing(unittest.TestCase):
    def test_opaque_ep_id_detected_and_never_probes_0_to_51(self):
        from series_detector import detect_episode_pattern, probe_series_range, probe_all_seasons

        url = "https://hianime.dk/watch/the-quintessential-quintuplets-4796?ep=72122"
        pat = detect_episode_pattern(url)
        self.assertIsNotNone(pat)
        self.assertTrue(pat.has_opaque_episode_id)
        self.assertEqual(pat.current_episode, 1)

        # Even if HTML/AJAX fail, probe_series_range must NOT blindly probe ep=0..51
        with patch("series_detector.fetch_page_html", return_value=None), \
             patch("series_detector._fetch_hianime_episodes", return_value=None), \
             patch("series_detector.check_episode_exists") as mock_exists:
            min_ep, max_ep = probe_series_range(pat)
            self.assertEqual((min_ep, max_ep), (1, 1))
            mock_exists.assert_not_called()

            multi = probe_all_seasons(pat)
            self.assertEqual(len(multi.seasons), 1)
            self.assertEqual(multi.total_episodes, 1)
            mock_exists.assert_not_called()

    def test_hianime_2_seasons_24_episodes_exact_urls(self):
        from series_detector import detect_episode_pattern, probe_all_seasons

        url = "https://hianime.dk/watch/the-quintessential-quintuplets-4796?ep=72122"
        pat = detect_episode_pattern(url)

        s1_page_html = (
            "<html><head><title>The Quintessential Quintuplets | HiAnime</title></head><body>"
            '<div class="os-list">'
            '<a href="/the-quintessential-quintuplets-4796" class="os-item active" title="Season 1">Season 1</a>'
            '<a href="/the-quintessential-quintuplets-2nd-season-16645" class="os-item" title="Season 2">Season 2</a>'
            '<a href="/the-quintessential-quintuplets-movie-18000" class="os-item" title="Movie">Movie</a>'
            "</div></body></html>"
        )
        s1_ajax_html = "".join(
            f'<a class="ssl-item ep-item" data-number="{i}" data-id="{72121 + i}" '
            f'href="/watch/the-quintessential-quintuplets-4796?ep={72121 + i}" title="Ep {i} Title"></a>'
            for i in range(1, 13)
        )
        s2_ajax_html = "".join(
            f'<a class="ssl-item ep-item" data-number="{i}" data-id="{82000 + i}" '
            f'href="/watch/the-quintessential-quintuplets-2nd-season-16645?ep={82000 + i}" title="S2 Ep {i}"></a>'
            for i in range(1, 13)
        )

        class FakeResp:
            def __init__(self, payload):
                self.status_code = 200
                self._payload = payload

            def json(self):
                return self._payload

        def fake_cffi_get(req_url, **kwargs):
            if "/ajax/v2/episode/list/4796" in req_url:
                return FakeResp({"status": True, "html": s1_ajax_html})
            if "/ajax/v2/episode/list/16645" in req_url:
                return FakeResp({"status": True, "html": s2_ajax_html})
            raise AssertionError(f"Unexpected URL: {req_url}")

        with patch("series_detector.fetch_page_html", return_value=s1_page_html), \
             patch("curl_cffi.requests.get", side_effect=fake_cffi_get):
            multi = probe_all_seasons(pat)

        self.assertEqual(len(multi.seasons), 2)
        self.assertEqual(multi.total_episodes, 24)
        self.assertEqual((multi.seasons[0].min_episode, multi.seasons[0].max_episode), (1, 12))
        self.assertEqual((multi.seasons[1].min_episode, multi.seasons[1].max_episode), (1, 12))

        s1_urls = multi.seasons[0].get_episode_urls()
        s2_urls = multi.seasons[1].get_episode_urls()
        self.assertEqual(s1_urls[0][0], "https://hianime.dk/watch/the-quintessential-quintuplets-4796?ep=72122")
        self.assertEqual(s1_urls[11][0], "https://hianime.dk/watch/the-quintessential-quintuplets-4796?ep=72133")
        self.assertEqual(s2_urls[0][0], "https://hianime.dk/watch/the-quintessential-quintuplets-2nd-season-16645?ep=82001")
        self.assertEqual(s2_urls[11][0], "https://hianime.dk/watch/the-quintessential-quintuplets-2nd-season-16645?ep=82012")


if __name__ == "__main__":
    unittest.main()
