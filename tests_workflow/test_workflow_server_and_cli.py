import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from sites import watcher as watcher_mod
from sites.watcher import SubscriptionWatcher
from sites.base import EpisodeInfo, SeasonData, SeriesAnalysis, SiteHealth, SiteRegistry
from workflow_engine import cli as wf_cli
from workflow_engine.redirect import deactivate_workflow_redirection


def _make_completed_analysis() -> SeriesAnalysis:
    return SeriesAnalysis(
        site_id="aniwatchtv_ro",
        url="https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/",
        anime_id="15401",
        title="Bleach: Thousand-Year Blood War",
        status="completed",
        is_completed=True,
        is_ongoing=False,
        total_episodes=2,
        seasons=[
            SeasonData(
                season_number=1,
                season_title="Season 1",
                anime_id="15401",
                url="https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/",
                episodes=[
                    EpisodeInfo(number=1, url="https://aniwatchtv.ro/bleach-tybw-episode-1/", episode_id="15402", title="Ep 1"),
                    EpisodeInfo(number=2, url="https://aniwatchtv.ro/bleach-tybw-episode-2/", episode_id="15403", title="Ep 2"),
                ],
            )
        ],
        genres=["Action", "Adventure"],
        sub_count=13,
        dub_count=13,
        related_arcs=[{"title": "Bleach TYBW: The Calamity", "url": "https://aniwatchtv.ro/anime/bleach-calamity/"}],
    )


def _make_ongoing_analysis() -> SeriesAnalysis:
    return SeriesAnalysis(
        site_id="aniwatchtv_ro",
        url="https://aniwatchtv.ro/anime/one-piece/",
        anime_id="10842",
        title="One Piece",
        status="ongoing",
        is_completed=False,
        is_ongoing=True,
        total_episodes=2,
        seasons=[
            SeasonData(
                season_number=1,
                season_title="Season 1",
                anime_id="10842",
                url="https://aniwatchtv.ro/anime/one-piece/",
                episodes=[
                    EpisodeInfo(number=1, url="https://aniwatchtv.ro/one-piece-episode-1/", episode_id="1001", title="Ep 1"),
                    EpisodeInfo(number=2, url="https://aniwatchtv.ro/one-piece-episode-2/", episode_id="1002", title="Ep 2"),
                ],
            )
        ],
        genres=["Action"],
        sub_count=1180,
        dub_count=1100,
    )


class TestWorkflowServerAndCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["WORKFLOW_DISABLE_WATCHER"] = "1"
        import workflow_engine.server as wf_server

        cls.wf_server = wf_server
        cls._client_cm = TestClient(wf_server.app)
        cls.client = cls._client_cm.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._client_cm.__exit__(None, None, None)
        deactivate_workflow_redirection()

    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._tmp_dir.name, "test_subs.sqlite3")
        self._test_watcher = SubscriptionWatcher(db_path=self._db_path)
        self._orig_default_watcher = watcher_mod._DEFAULT_WATCHER
        watcher_mod._DEFAULT_WATCHER = self._test_watcher

    def tearDown(self):
        watcher_mod._DEFAULT_WATCHER = self._orig_default_watcher
        self._test_watcher.close()
        self._tmp_dir.cleanup()

    def test_workflow_ui_assets_and_sites_and_health(self):
        for route in ("/", "/workflow/", "/studio/", "/tokens.css", "/base.css", "/workflow.css", "/workflow.js"):
            r = self.client.get(route)
            self.assertEqual(r.status_code, 200, f"Route failed: {route}")

        r_sites = self.client.get("/api/workflow/sites")
        self.assertEqual(r_sites.status_code, 200)
        site_ids = [s["site_id"] for s in r_sites.json()["sites"]]
        self.assertIn("aniwatchtv_ro", site_ids)

        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        with patch.object(
            adapter,
            "check_health",
            return_value=SiteHealth(
                site_id="aniwatchtv_ro",
                base_url="https://aniwatchtv.ro",
                reachable=True,
                status_code=200,
                captcha_provider="none",
                cache_header="hit",
                details="http=200, rest_api=ok",
            ),
        ):
            r_health = self.client.get("/api/workflow/health")
        self.assertEqual(r_health.status_code, 200)
        self.assertTrue(r_health.json()["redirection_active"])
        self.assertFalse(r_health.json()["watcher_running"])
        self.assertTrue(r_health.json()["sites"][0]["reachable"])

    def test_search_and_analyze_completed_vs_ongoing_and_errors(self):
        # Empty query rejected
        self.assertEqual(self.client.post("/api/workflow/search", json={"query": "  "}).status_code, 400)

        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        with patch.object(adapter, "search", return_value=[{"title": "Bleach TYBW", "url": "https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/"}]):
            r_search = self.client.post("/api/workflow/search", json={"query": "bleach"})
        self.assertEqual(r_search.status_code, 200)
        self.assertEqual(r_search.json()["count"], 1)

        with patch.object(adapter, "analyze_series", return_value=_make_completed_analysis()):
            r_comp = self.client.post("/api/workflow/analyze", json={"target": "https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/"})
        self.assertEqual(r_comp.status_code, 200)
        d_comp = r_comp.json()
        self.assertTrue(d_comp["is_completed"])
        self.assertFalse(d_comp["requires_auto_watch_prompt"])
        self.assertTrue(d_comp["dub_available"])
        self.assertEqual(len(d_comp["related_arcs"]), 1)

        with patch.object(adapter, "analyze_series", return_value=_make_ongoing_analysis()):
            r_ong = self.client.post("/api/workflow/analyze", json={"target": "https://aniwatchtv.ro/anime/one-piece/"})
        self.assertEqual(r_ong.status_code, 200)
        d_ong = r_ong.json()
        self.assertTrue(d_ong["is_ongoing"])
        self.assertTrue(d_ong["requires_auto_watch_prompt"])
        self.assertIn("ongoing", d_ong["prompt_message"].lower())

        # Soft 404 -> 404; network/unexpected error -> 502
        with patch.object(adapter, "analyze_series", side_effect=ValueError("soft-404")):
            self.assertEqual(self.client.post("/api/workflow/analyze", json={"target": "https://aniwatchtv.ro/missing/"}).status_code, 404)
        with patch.object(adapter, "analyze_series", side_effect=RuntimeError("timeout")):
            self.assertEqual(self.client.post("/api/workflow/analyze", json={"target": "https://aniwatchtv.ro/timeout/"}).status_code, 502)
        with patch.object(adapter, "analyze_series", side_effect=OSError("unexpected socket error")):
            self.assertEqual(self.client.post("/api/workflow/analyze", json={"target": "https://aniwatchtv.ro/err/"}).status_code, 502)

    @patch("workflow_engine.server.run_download_job")
    def test_download_series_completed_vs_ongoing_confirmation_and_subscriptions(self, mock_job):
        mock_job.return_value = None
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")

        # 1. Completed series queues directly without confirmation
        with patch.object(adapter, "analyze_series", return_value=_make_completed_analysis()):
            r_comp = self.client.post(
                "/api/workflow/download-series",
                json={"target": "https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/", "output_dir": self._tmp_dir.name},
            )
        self.assertEqual(r_comp.status_code, 200)
        dc = r_comp.json()
        self.assertFalse(dc["needs_confirmation"])
        self.assertEqual(dc["mode"], "completed_batch")
        self.assertEqual(dc["queued_episodes"], 2)
        self.assertIsNotNone(dc["task_id"])
        self.assertIsNone(dc["subscription"])
        with self.wf_server.tasks_lock:
            self.wf_server.tasks_store.pop(dc["task_id"], None)

        # 2. Ongoing series with auto_watch_new_episodes=None -> asks user for confirmation
        with patch.object(adapter, "analyze_series", return_value=_make_ongoing_analysis()):
            r_ask = self.client.post(
                "/api/workflow/download-series",
                json={"target": "https://aniwatchtv.ro/anime/one-piece/", "output_dir": self._tmp_dir.name},
            )
        self.assertEqual(r_ask.status_code, 200)
        da = r_ask.json()
        self.assertTrue(da["needs_confirmation"])
        self.assertIsNone(da["task_id"])
        self.assertIsNone(da["subscription"])

        # 3. Ongoing series with auto_watch_new_episodes=True -> queues & registers subscription
        with patch.object(adapter, "analyze_series", return_value=_make_ongoing_analysis()):
            r_sub = self.client.post(
                "/api/workflow/download-series",
                json={
                    "target": "https://aniwatchtv.ro/anime/one-piece/",
                    "output_dir": self._tmp_dir.name,
                    "auto_watch_new_episodes": True,
                },
            )
        self.assertEqual(r_sub.status_code, 200)
        ds = r_sub.json()
        self.assertEqual(ds["mode"], "ongoing_auto_watch")
        self.assertIsNotNone(ds["subscription"])
        sub_id = ds["subscription"]["sub_id"]
        with self.wf_server.tasks_lock:
            self.wf_server.tasks_store.pop(ds["task_id"], None)

        # 4. List, check-now (deduplicated new episode 3), toggle, delete
        r_list = self.client.get("/api/workflow/subscriptions")
        self.assertEqual(r_list.json()["count"], 1)

        with patch.object(
            adapter,
            "check_new_episodes",
            return_value=[
                EpisodeInfo(number=2, url="https://aniwatchtv.ro/one-piece-episode-2/", episode_id="1002"),
                EpisodeInfo(number=3, url="https://aniwatchtv.ro/one-piece-episode-3/", episode_id="1003"),
            ],
        ):
            r_chk = self.client.post("/api/workflow/subscriptions/check-now")
        self.assertEqual(r_chk.status_code, 200)
        dchk = r_chk.json()
        self.assertEqual(dchk["new_episodes_found"], 1)
        self.assertEqual(dchk["queued_tasks"][0]["episodes"], [3])
        for qt in dchk["queued_tasks"]:
            with self.wf_server.tasks_lock:
                self.wf_server.tasks_store.pop(qt["task_id"], None)

        # Toggle with empty body
        r_tog = self.client.post(f"/api/workflow/subscriptions/{sub_id}/toggle")
        self.assertEqual(r_tog.status_code, 200)
        self.assertFalse(r_tog.json()["subscription"]["enabled"])

        # Targeted check-now catches adapter errors without 500
        with patch.object(adapter, "check_new_episodes", side_effect=RuntimeError("upstream down")):
            r_err = self.client.post("/api/workflow/subscriptions/check-now", json={"sub_id": sub_id})
        self.assertEqual(r_err.status_code, 200)
        self.assertIn("errors", r_err.json())

        # Delete
        r_del = self.client.delete(f"/api/workflow/subscriptions/{sub_id}")
        self.assertEqual(r_del.status_code, 200)
        self.assertEqual(self.client.delete(f"/api/workflow/subscriptions/{sub_id}").status_code, 404)

        # Scope='none' (subscribe-only) registers subscription without queueing download task
        with patch.object(adapter, "analyze_series", return_value=_make_ongoing_analysis()):
            r_sub_only = self.client.post(
                "/api/workflow/download-series",
                json={
                    "target": "https://aniwatchtv.ro/anime/one-piece/",
                    "output_dir": self._tmp_dir.name,
                    "scope": "none",
                    "auto_watch_new_episodes": True,
                },
            )
        self.assertEqual(r_sub_only.status_code, 200)
        dso = r_sub_only.json()
        self.assertIsNone(dso["task_id"])
        self.assertEqual(dso["queued_episodes"], 0)
        self.assertIsNotNone(dso["subscription"])
        self.client.delete(f"/api/workflow/subscriptions/{dso['subscription']['sub_id']}")

        # 5. Ongoing series with auto_watch_new_episodes=False -> one-time download without subscribing
        with patch.object(adapter, "analyze_series", return_value=_make_ongoing_analysis()):
            r_once = self.client.post(
                "/api/workflow/download-series",
                json={
                    "target": "https://aniwatchtv.ro/anime/one-piece/",
                    "output_dir": self._tmp_dir.name,
                    "scope": "range",
                    "range_start": 2,
                    "range_end": 2,
                    "auto_watch_new_episodes": False,
                },
            )
        self.assertEqual(r_once.status_code, 200)
        do = r_once.json()
        self.assertEqual(do["mode"], "ongoing_once")
        self.assertEqual(do["queued_episodes"], 1)
        self.assertIsNone(do["subscription"])
        with self.wf_server.tasks_lock:
            self.wf_server.tasks_store.pop(do["task_id"], None)

        # 6. Classic /api/download on workflow_engine.server expands /anime/<slug>/ via redirected series_detector
        with patch.object(adapter, "analyze_series", return_value=_make_completed_analysis()):
            r_classic = self.client.post(
                "/api/download",
                json={
                    "urls": "https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/",
                    "output_dir": self._tmp_dir.name,
                    "series_scope": "season",
                },
            )
        self.assertEqual(r_classic.status_code, 200)
        dc2 = r_classic.json()
        self.assertEqual(dc2["urls_count"], 2)
        with self.wf_server.tasks_lock:
            self.wf_server.tasks_store.pop(dc2["task_id"], None)

    def test_schedule_endpoint_and_watcher_lifecycle(self):
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        with patch.object(adapter, "get_schedule", return_value=[{"title": "Bleach", "time": "20:00", "episode": "14"}]):
            r = self.client.get("/api/workflow/schedule?date=2026-12-06")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["count"], 1)

        # Verify start/stop background watcher respects env guard and cleanly shuts down when enabled
        with patch.dict(os.environ, {"WORKFLOW_DISABLE_WATCHER": "0", "WORKFLOW_WATCHER_INTERVAL": "60"}):
            started = self.wf_server.start_background_watcher(poll_interval_seconds=60.0)
            self.assertTrue(started)
            self.assertTrue(self.wf_server.is_background_watcher_running())
            self.wf_server.stop_background_watcher(timeout=2.0)
            self.assertFalse(self.wf_server.is_background_watcher_running())

    def test_cli_completed_and_ongoing_interactive_and_check_subs(self):
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")

        # Analyze JSON
        buf = io.StringIO()
        with patch.object(adapter, "analyze_series", return_value=_make_completed_analysis()), \
             patch("sys.stdout", buf):
            rc = wf_cli.main(["https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/", "--analyze", "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertTrue(parsed["is_completed"])

        # Completed direct download
        dl_calls = []
        with patch.object(adapter, "analyze_series", return_value=_make_completed_analysis()), \
             patch("workflow_engine.cli._download_items_batch", side_effect=lambda items, **kw: dl_calls.append(items) or [{"success": True}] * len(items)):
            rc_c = wf_cli.main([
                "https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/",
                "--output",
                self._tmp_dir.name,
            ])
        self.assertEqual(rc_c, 0)
        self.assertEqual(len(dl_calls[0]), 2)

        # Ongoing interactive 'y' prompt (without --json) registers subscription
        with patch.object(adapter, "analyze_series", return_value=_make_ongoing_analysis()), \
             patch("builtins.input", return_value="y") as mock_inp, \
             patch("workflow_engine.cli._download_items_batch", return_value=[{"success": True}, {"success": True}]):
            rc_o = wf_cli.main([
                "https://aniwatchtv.ro/anime/one-piece/",
                "--output",
                self._tmp_dir.name,
            ])
        self.assertEqual(rc_o, 0)
        mock_inp.assert_called_once()
        self.assertEqual(len(self._test_watcher.list_subscriptions()), 1)

        # --json without --auto-watch is non-blocking (never calls input) and defaults auto_watch=False
        buf_json_ong = io.StringIO()
        with patch.object(adapter, "analyze_series", return_value=_make_ongoing_analysis()), \
             patch("builtins.input", side_effect=AssertionError("Should not block in --json mode")), \
             patch("workflow_engine.cli._download_items_batch", return_value=[{"success": True}, {"success": True}]), \
             patch("sys.stdout", buf_json_ong):
            rc_oj = wf_cli.main([
                "https://aniwatchtv.ro/anime/one-piece/",
                "--output",
                self._tmp_dir.name,
                "--json",
            ])
        self.assertEqual(rc_oj, 0)
        self.assertFalse(json.loads(buf_json_ong.getvalue())["auto_watch_enabled"])

        # EOFError on interactive prompt degrades gracefully
        with patch("builtins.input", side_effect=EOFError):
            self.assertEqual(wf_cli._safe_prompt("Prompt: ", default="n"), "n")

        # --check-subscriptions queues new ep 3
        buf_chk = io.StringIO()
        with patch.object(
            adapter,
            "check_new_episodes",
            return_value=[EpisodeInfo(number=3, url="https://aniwatchtv.ro/one-piece-episode-3/", episode_id="1003")],
        ), patch("workflow_engine.cli._download_items_batch", return_value=[{"success": True}]), patch("sys.stdout", buf_chk):
            rc_s = wf_cli.main(["--check-subscriptions", "--json", "--output", self._tmp_dir.name])
        self.assertEqual(rc_s, 0)
        chk_doc = json.loads(buf_chk.getvalue())
        self.assertEqual(chk_doc["new_episodes_found"], 1)

        # --search JSON
        buf_srch = io.StringIO()
        with patch.object(adapter, "search", return_value=[{"title": "One Piece", "url": "https://aniwatchtv.ro/anime/one-piece/"}]), \
             patch("sys.stdout", buf_srch):
            rc_srch = wf_cli.main(["one piece", "--search", "--json"])
        self.assertEqual(rc_srch, 0)
        self.assertEqual(json.loads(buf_srch.getvalue())["results"][0]["title"], "One Piece")

        # --no-auto-watch skips subscription even on ongoing series
        buf_naw = io.StringIO()
        with patch.object(adapter, "analyze_series", return_value=_make_ongoing_analysis()), \
             patch("workflow_engine.cli._download_items_batch", return_value=[{"success": True}, {"success": True}]), \
             patch("sys.stdout", buf_naw):
            rc_naw = wf_cli.main([
                "https://aniwatchtv.ro/anime/one-piece/",
                "--no-auto-watch",
                "--output",
                self._tmp_dir.name,
                "--json",
            ])
        self.assertEqual(rc_naw, 0)
        self.assertFalse(json.loads(buf_naw.getvalue())["auto_watch_enabled"])

        # run_watch_loop with max_cycles=1 exits cleanly
        with patch("workflow_engine.cli.check_subscriptions_and_queue", return_value={"checked": 1, "new_episodes_found": 0}):
            self.assertEqual(wf_cli.run_watch_loop(interval_seconds=1.0, base_output_dir=self._tmp_dir.name, max_cycles=1), 0)

    def test_existing_folder_skip_and_high_speed_concurrency(self):
        from workflow_engine import cli as wf_cli
        from workflow_engine.workflows import (
            AggregateSpeedTracker,
            run_batch_download_items,
            scan_existing_episodes,
        )

        series_dir = os.path.join(self._tmp_dir.name, "One Piece")
        os.makedirs(series_dir, exist_ok=True)
        # Ep 1 complete (>1 MiB), Ep 2 incomplete (.part present), Ep 3 missing
        ep1_path = os.path.join(series_dir, "One Piece - Episode 1.mp4")
        ep2_path = os.path.join(series_dir, "One Piece - Episode 2.mp4")
        ep2_part = ep2_path + ".part"
        with open(ep1_path, "wb") as fh:
            fh.write(b"0" * (1024 * 1024 + 64))
        with open(ep2_path, "wb") as fh:
            fh.write(b"0" * (1024 * 1024 + 64))
        with open(ep2_part, "wb") as fh:
            fh.write(b"partial")

        items = [
            ("https://aniwatchtv.ro/one-piece-episode-1/", "One Piece"),
            ("https://aniwatchtv.ro/one-piece-episode-2/", "One Piece"),
            ("https://aniwatchtv.ro/one-piece-episode-3/", "One Piece"),
            ("https://aniwatchtv.ro/one-piece-episode-4/", "One Piece"),
        ]
        pending, skipped = scan_existing_episodes(items, self._tmp_dir.name)
        self.assertEqual([u for u, _ in pending], [
            "https://aniwatchtv.ro/one-piece-episode-2/",
            "https://aniwatchtv.ro/one-piece-episode-3/",
            "https://aniwatchtv.ro/one-piece-episode-4/",
        ])
        self.assertEqual([r["episode"] for r in skipped], [1])

        # force_redownload=True queues all items
        pending_all, skipped_none = scan_existing_episodes(items, self._tmp_dir.name, force_redownload=True)
        self.assertEqual(len(pending_all), 4)
        self.assertEqual(skipped_none, [])

        # AggregateSpeedTracker sums worker speeds in MB/s and Mbps
        tracker = AggregateSpeedTracker()
        tracker.update(0, 10_000_000)
        tracker.update(1, 15_000_000)
        snap = tracker.snapshot()
        self.assertAlmostEqual(snap["mb_per_sec"], 25.0, places=2)
        self.assertAlmostEqual(snap["mbps"], 200.0, places=2)
        self.assertEqual(int(snap["active_workers"]), 2)

        # run_batch_download_items scales workers=4 (>2) and passes concurrent_fragments
        seen_calls = []
        speed_snaps = []

        def fake_dl(**kwargs):
            seen_calls.append(kwargs)
            pcb = kwargs.get("progress_callback")
            if pcb:
                pcb({"status": "downloading", "speed": 12_000_000})
                pcb({"status": "finished"})
            return {"url": kwargs["url"], "success": True, "count": 1}

        batch_res = run_batch_download_items(
            items=items,
            target_dir=self._tmp_dir.name,
            max_workers=4,
            speed_callback=lambda s: speed_snaps.append(s),
            download_fn=fake_dl,
        )
        self.assertEqual(len(batch_res), 4)
        self.assertEqual(len(seen_calls), 3)  # Ep 1 skipped before download_fn
        self.assertEqual(seen_calls[0]["max_workers"], 4)
        self.assertEqual(seen_calls[0]["concurrent_fragments"], 6)
        self.assertTrue(any(s["mb_per_sec"] >= 12.0 for s in speed_snaps))

        # CLI --json reports skipped_existing and honors --redownload
        adapter = SiteRegistry.get_adapter("aniwatchtv_ro")
        buf = io.StringIO()
        with patch.object(adapter, "analyze_series", return_value=_make_completed_analysis()), \
             patch("workflow_engine.cli._download_items_batch", return_value=[{"success": True}]) as mock_batch, \
             patch("sys.stdout", buf):
            rc = wf_cli.main([
                "https://aniwatchtv.ro/anime/bleach-thousand-year-blood-war-arc/",
                "--output",
                self._tmp_dir.name,
                "--json",
            ])
        self.assertEqual(rc, 0)
        mock_batch.assert_called_once()
        # Both Bleach episodes had no files in Bleach folder -> 0 skipped
        self.assertEqual(json.loads(buf.getvalue())["skipped_existing"], 0)


if __name__ == "__main__":
    unittest.main()
