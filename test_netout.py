import pytest
from stream_sniffer import sniff_stream
from download import probe_available_video_qualities
from series_detector import detect_episode_pattern, probe_series_range, probe_all_seasons


def test_netout_movie_resolution():
    url = "https://netout.pages.dev/watch/movie/1215889"
    res = sniff_stream(url, timeout=10)
    assert res is not None, "Failed to resolve stream for netout movie"
    assert "stream_url" in res
    assert "master.txt" in res["stream_url"] or ".m3u8" in res["stream_url"]
    assert res.get("title") == "Daayra"
    assert res.get("referer") == "https://vidout.pages.dev/"
    assert "referer" in [k.lower() for k in res.get("headers", {}).keys()]
    assert len(res.get("subtitles", [])) >= 1


def test_netout_qualities_probing():
    url = "https://netout.pages.dev/watch/movie/1215889"
    qualities = probe_available_video_qualities(url)
    assert len(qualities) >= 1
    heights = [q["height"] for q in qualities]
    assert 1080 in heights
    assert 720 in heights


def test_netout_tv_resolution():
    url = "https://netout.pages.dev/watch/tv/66732/S1/E1"
    res = sniff_stream(url, timeout=10)
    assert res is not None, "Failed to resolve TV stream"
    assert "stream_url" in res
    assert "Stranger Things" in res.get("title", "")
    assert "S01E01" in res.get("title", "")


def test_netout_tv_series_range_detection():
    url = "https://netout.pages.dev/watch/tv/66732/S1/E1"
    pat = detect_episode_pattern(url)
    assert pat is not None
    min_ep, max_ep = probe_series_range(pat)
    assert min_ep == 1
    assert max_ep == 8
