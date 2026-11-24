"""Offline tests for persistent, rate-limited long-video segment creation."""
import importlib.util
import os
import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
TMP_IMPORT = Path(tempfile.mkdtemp(prefix="agnes_scheduler_import_"))
os.environ["AGNES_DATA_DIR"] = str(TMP_IMPORT / "data")
os.environ["AGNES_OUTPUT_DIR"] = str(TMP_IMPORT / "outputs")
os.environ["AGNES_API_TOKEN"] = "test-web-token"
spec = importlib.util.spec_from_file_location("server_video_scheduler", ROOT / "server.py")
SERVER = importlib.util.module_from_spec(spec)
spec.loader.exec_module(SERVER)


class VideoCreateSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agnes_scheduler_case_"))
        self.data = self.tmp / "data"; self.out = self.tmp / "outputs"
        self.data.mkdir(); self.out.mkdir()
        self.patches = [patch.object(SERVER, "DATA", self.data), patch.object(SERVER, "OUT", self.out),
                        patch.dict(os.environ, {"AGNES_VIDEO_CREATE_INTERVAL_SECONDS": "60"})]
        for p in self.patches: p.start()
        SERVER._video_scheduler_state_save({})
        SERVER._video_status_poller_last_at = 0.0
        SERVER._video_scheduler_stop.clear(); SERVER._video_scheduler_wake.clear()
        SERVER._video_scheduler_wake.clear(); SERVER._video_status_poller_wake.clear()

    def tearDown(self):
        for p in reversed(self.patches): p.stop()

    def seed_job(self, count=3, statuses=None):
        statuses = statuses or ["pending_creation"] * count
        parent = {"id": "lv_test", "long": True, "model": "agnes-video-2.5-flash",
                  "prompt": "wide cinematic scene; the traveler walks; the traveler stops; the traveler waves",
                  "created_at": 1000, "total_seconds": count * 10, "segment_seconds": 10,
                  "num_segments": count, "status": "queued", "progress": 0, "merge_status": "pending",
                  "segments": [{"index": i, "video_id": None, "status": statuses[i], "progress": 0,
                                "error": None, "next_create_at": 900, "create_attempts": 0,
                                "auto_create_attempts": 0, "rate_limit_attempts": 0} for i in range(count)]}
        SERVER.jobs_save({"lv_test": parent})
        return parent

    def test_failed_parent_never_submits_or_selects_leftover_pending_segments(self):
        parent = self.seed_job(count=3)
        parent["status"] = "failed"
        SERVER.jobs_save({"lv_test": parent})
        self.assertIsNone(SERVER._video_scheduler_due_job(now=2000))
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call") as mock_call:
            self.assertFalse(SERVER._video_create_scheduler_once(now=2000))
            mock_call.assert_not_called()


    def test_preplanned_dual_keyframes_and_stable_seed_are_sent_for_each_segment(self):
        parent = self.seed_job(count=3)
        parent["seed"] = 500
        parent["continuity"] = {"enabled": True, "strategy": "sequential_dual_keyframe"}
        parent["keyframe_sequence"] = [
            "https://cdn.example/k0.jpg", "https://cdn.example/k1.jpg",
            "https://cdn.example/k2.jpg", "https://cdn.example/k3.jpg"]
        parent["segments"][0]["seed"] = 500
        parent["segments"][1]["seed"] = 8419
        parent["segments"][0]["status"] = "pending_creation"
        parent["segments"][1]["status"] = "pending_creation"
        SERVER.jobs_save({"lv_test": parent})
        calls = []
        def fake_call(method, url, token, body):
            calls.append(body)
            return 200, {"video_id": "dual-%d" % len(calls)}
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", side_effect=fake_call):
            self.assertTrue(SERVER._video_create_scheduler_once(now=2000))
            first_parent = SERVER.jobs_load()["lv_test"]
            first_parent["segments"][0]["status"] = "succeeded"
            first_parent["segments"][0]["progress"] = 100
            first_parent["segments"][1]["next_create_at"] = 2000
            SERVER.jobs_save({"lv_test": first_parent})
            self.assertTrue(SERVER._video_create_scheduler_once(now=2060))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["first_frame"], parent["keyframe_sequence"][0])
        self.assertEqual(calls[0]["last_frame"], parent["keyframe_sequence"][1])
        self.assertEqual(calls[1]["first_frame"], parent["keyframe_sequence"][1])
        self.assertEqual(calls[1]["last_frame"], parent["keyframe_sequence"][2])
        self.assertEqual([x["seed"] for x in calls], [500, 8419])
        self.assertEqual([x["mode"] for x in calls], ["keyframe", "keyframe"])
        self.assertEqual([x["aspect_ratio"] for x in calls], ["16:9", "16:9"])

    def test_submits_only_one_segment_and_persists_video_id(self):
        self.seed_job()
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", return_value=(200, {"video_id": "video-0"})) as mock_call:
            self.assertTrue(SERVER._video_create_scheduler_once(now=2000))
            self.assertEqual(mock_call.call_count, 1)
            jobs = SERVER.jobs_load(); parent = jobs["lv_test"]
            self.assertEqual(parent["segments"][0]["video_id"], "video-0")
            self.assertEqual(parent["segments"][0]["status"], "queued")
            self.assertEqual(parent["segments"][1]["status"], "pending_creation")
            self.assertIn("video-0", jobs)
            self.assertFalse(SERVER._video_create_scheduler_once(now=2059))
            self.assertTrue(SERVER._video_create_scheduler_once(now=2060))
            self.assertEqual(mock_call.call_count, 2)

    def test_429_honors_retry_after_and_never_recreates_early(self):
        self.seed_job(count=3, statuses=["pending_creation", "succeeded", "succeeded"])
        failure = SERVER.UpstreamHTTPError("http_error: HTTP 429", 429, 120)
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", side_effect=[failure, (200, {"video_id": "video-retry"})]) as mock_call:
            self.assertTrue(SERVER._video_create_scheduler_once(now=3000))
            segment = SERVER.jobs_load()["lv_test"]["segments"][0]
            self.assertEqual(segment["status"], "retry_wait")
            self.assertEqual(segment["next_create_at"], 3120)
            self.assertEqual(segment["last_retry_after_seconds"], 120)
            self.assertFalse(SERVER._video_create_scheduler_once(now=3119))
            self.assertEqual(mock_call.call_count, 1)
            self.assertTrue(SERVER._video_create_scheduler_once(now=3120))
            segment = SERVER.jobs_load()["lv_test"]["segments"][0]
            self.assertEqual(segment["video_id"], "video-retry")
            self.assertEqual(mock_call.call_count, 2)

    def test_429_fallback_exponential_backoff(self):
        self.seed_job(count=3, statuses=["pending_creation", "succeeded", "succeeded"])
        failure = SERVER.UpstreamHTTPError("http_error: HTTP 429", 429, None)
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", side_effect=failure):
            SERVER._video_create_scheduler_once(now=4000)
        segment = SERVER.jobs_load()["lv_test"]["segments"][0]
        self.assertEqual(segment["status"], "retry_wait")
        self.assertEqual(segment["next_create_at"], 4060)

    def test_missing_upstream_key_fails_without_consuming_create_attempt(self):
        self.seed_job(count=3, statuses=["pending_creation", "succeeded", "succeeded"])
        with patch.object(SERVER, "cfg", return_value={"token": ""}), \
             patch.object(SERVER, "call") as mock_call:
            self.assertTrue(SERVER._video_create_scheduler_once(now=4800))
            mock_call.assert_not_called()
        segment = SERVER.jobs_load()["lv_test"]["segments"][0]
        self.assertEqual(segment["status"], "failed")
        self.assertEqual(segment["create_attempts"], 0)
        self.assertNotIn("last_create_attempt_at", SERVER._video_scheduler_state_load())

    def test_timeout_is_needs_review_not_automatic_retry(self):
        self.seed_job(count=3, statuses=["pending_creation", "succeeded", "succeeded"])
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", side_effect=RuntimeError("timeout: request exceeded deadline")) as mock_call:
            SERVER._video_create_scheduler_once(now=5000)
            self.assertFalse(SERVER._video_create_scheduler_once(now=6000))
            self.assertEqual(mock_call.call_count, 1)
        segment = SERVER.jobs_load()["lv_test"]["segments"][0]
        self.assertEqual(segment["status"], "needs_review")
        self.assertNotIn("next_create_at", segment)

    def test_restart_converts_inflight_create_to_needs_review(self):
        self.seed_job(count=1, statuses=["creating"])
        self.assertTrue(SERVER._video_scheduler_recover_interrupted())
        segment = SERVER.jobs_load()["lv_test"]["segments"][0]
        self.assertEqual(segment["status"], "needs_review")
        self.assertNotIn("next_create_at", segment)

    def test_global_throttle_applies_across_distinct_tasks(self):
        parent = self.seed_job(count=3, statuses=["pending_creation", "succeeded", "succeeded"])
        second = dict(parent); second["id"] = "lv_second"; second["created_at"] = 1001
        second["segments"] = [dict(parent["segments"][0], index=0)]
        jobs = SERVER.jobs_load(); jobs["lv_second"] = second; SERVER.jobs_save(jobs)
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", side_effect=[(200, {"video_id": "a"}), (200, {"video_id": "b"})]) as mock_call:
            SERVER._video_create_scheduler_once(now=7000)
            self.assertFalse(SERVER._video_create_scheduler_once(now=7059))
            self.assertEqual(mock_call.call_count, 1)
            self.assertTrue(SERVER._video_create_scheduler_once(now=7060))
            self.assertEqual(mock_call.call_count, 2)

    def test_parent_and_child_video_records_are_saved_together(self):
        self.seed_job()
        with patch.object(SERVER, "jobs_save", wraps=SERVER.jobs_save) as mock_save:
            self.assertTrue(SERVER._video_parent_and_child_created(
                "lv_test", 0, "atomic-video-id", "agnes-video-2.5-flash"))
            self.assertEqual(mock_save.call_count, 1)
        jobs = SERVER.jobs_load()
        self.assertEqual(jobs["lv_test"]["segments"][0]["video_id"], "atomic-video-id")
        self.assertEqual(jobs["atomic-video-id"]["video_id"], "atomic-video-id")
        self.assertEqual(jobs["atomic-video-id"]["parent_id"], "lv_test")

    def test_stale_poll_snapshot_cannot_overwrite_new_video_id(self):
        latest = self.seed_job(count=3, statuses=["pending_creation", "processing", "succeeded"])
        latest["segments"][1]["video_id"] = "vid-poll"
        latest["segments"][2]["video_id"] = "vid-done"
        latest["segments"][2]["progress"] = 100
        SERVER.jobs_save({"lv_test": latest, "vid-poll": {"id": "vid-poll", "status": "processing"}})
        stale = json.loads(json.dumps(latest))
        stale["segments"][0]["video_id"] = None
        stale["segments"][0]["status"] = "pending_creation"
        stale["segments"][1]["progress"] = 10
        stale["segments"][1]["next_poll_at"] = 2222
        # Simulate the create worker persisting a new video_id after this GET
        # took its original snapshot but before it persists poll results.
        SERVER._video_parent_update("lv_test", 0, lambda _p, seg: seg.update(
            {"video_id": "vid-created-concurrently", "status": "queued", "progress": 0}))
        merged = SERVER._persist_long_video_poll_updates("lv_test", stale, stale["segments"], {1})
        self.assertEqual(merged["segments"][0]["video_id"], "vid-created-concurrently")
        self.assertEqual(merged["segments"][0]["status"], "queued")
        self.assertEqual(merged["segments"][1]["next_poll_at"], 2222)


    def test_common_poll_persistence_revokes_public_keyframe_on_terminal_status(self):
        parent = self.seed_job(count=1, statuses=["processing"])
        parent["continuity"] = {"enabled": True, "strategy": "sequential_keyframe"}
        asset = {"provider": "rclone-google-drive",
                 "remote_path": "gdrive:AgnesVideoStudio/continuity/lv_test/seg_00_" + "a" * 16 + ".jpg"}
        parent["segments"][0].update({"video_id": "vid-terminal", "continuity_public_asset": asset})
        SERVER.jobs_save({"lv_test": parent, "vid-terminal": {"id": "vid-terminal", "status": "processing"}})
        polled = json.loads(json.dumps(parent["segments"]))
        polled[0].update({"status": "succeeded", "progress": 100,
                          "url": "https://cdn.example/seg0.mp4", "video_url": "https://cdn.example/seg0.mp4"})
        with patch.object(SERVER.video_continuity, "revoke_public_end_frame", return_value=True) as revoke:
            SERVER._persist_long_video_poll_updates("lv_test", parent, polled, {0})
        revoke.assert_called_once_with(asset)
        saved = SERVER.jobs_load()["lv_test"]["segments"][0]
        self.assertNotIn("continuity_public_asset", saved)
        self.assertIsInstance(saved.get("continuity_public_asset_revoked_at"), int)

    def test_director_continuity_waits_for_previous_segment_success(self):
        parent = self.seed_job(count=3)
        parent["continuity"] = {"enabled": True, "strategy": "sequential_keyframe"}
        parent["segments"][0]["status"] = "processing"
        SERVER.jobs_save({"lv_test": parent})
        self.assertIsNone(SERVER._video_scheduler_due_job(now=2000))
        parent["segments"][0]["status"] = "succeeded"
        parent["segments"][0]["url"] = "https://cdn.example/seg0.mp4"
        SERVER.jobs_save({"lv_test": parent})
        self.assertEqual(SERVER._video_scheduler_due_job(now=2000), ("lv_test", 1))

    def test_director_continuity_submits_next_shot_as_keyframe(self):
        parent = self.seed_job(count=3)
        parent["continuity"] = {"enabled": True, "strategy": "sequential_keyframe"}
        parent["segments"][0].update({"status": "succeeded", "url": "https://cdn.example/seg0.mp4"})
        SERVER.jobs_save({"lv_test": parent})
        uri = "https://drive.usercontent.google.com/download?id=test-image&export=download"
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER.video_continuity, "prepare_end_frame", return_value={
                 "relative_path": "continuity_frames/lv_test/seg_00_end.jpg", "sha256": "a" * 64,
                 "bytes": 20, "source_segment_index": 0}), \
             patch.object(SERVER.video_continuity, "publish_end_frame_url", return_value=(uri, {"provider": "rclone-google-drive", "remote_path": "gdrive:AgnesVideoStudio/continuity/lv_test/seg_00_aaaaaaaaaaaaaaaa.jpg"})), \
             patch.object(SERVER, "call", return_value=(200, {"video_id": "video-1"})) as mock_call:
            self.assertTrue(SERVER._video_create_scheduler_once(now=2000))
            body = mock_call.call_args.args[3]
            self.assertEqual(body["mode"], "keyframe")
            self.assertEqual(body["first_frame"], uri)
            self.assertTrue(body["first_frame"].startswith("https://"))
            self.assertNotIn("images", body)
        latest = SERVER.jobs_load()["lv_test"]
        self.assertEqual(latest["segments"][1]["continuity_mode"], "keyframe")
        self.assertEqual(latest["segments"][1]["continuity_source_segment_index"], 0)

    def test_director_continuity_frame_failure_stops_before_upstream_call(self):
        parent = self.seed_job(count=3)
        parent["continuity"] = {"enabled": True, "strategy": "sequential_keyframe"}
        parent["segments"][0].update({"status": "succeeded", "url": "https://cdn.example/seg0.mp4"})
        SERVER.jobs_save({"lv_test": parent})
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER.video_continuity, "prepare_end_frame",
                          side_effect=SERVER.video_continuity.ContinuityFrameError("无法提取末帧")), \
             patch.object(SERVER, "call") as mock_call:
            self.assertTrue(SERVER._video_create_scheduler_once(now=2000))
            mock_call.assert_not_called()
        latest = SERVER.jobs_load()["lv_test"]
        self.assertEqual(latest["segments"][1]["status"], "needs_review")
        self.assertNotIn("last_create_attempt_at", SERVER._video_scheduler_state_load())


    def test_background_status_poller_persists_success_and_wakes_next_shot(self):
        parent = self.seed_job(count=3)
        parent["continuity"] = {"enabled": True, "strategy": "sequential_keyframe"}
        parent["segments"][0].update({"video_id": "vid-0", "status": "processing", "progress": 80})
        SERVER.jobs_save({"lv_test": parent, "vid-0": {"id": "vid-0", "status": "processing"}})
        live = {"status": "completed", "progress": 100, "url": "https://cdn.example/seg0.mp4"}
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", return_value=(200, live)) as mock_call:
            self.assertTrue(SERVER._video_status_poller_once(now=9000))
            mock_call.assert_called_once()
        latest = SERVER.jobs_load()["lv_test"]
        self.assertEqual(latest["segments"][0]["status"], "succeeded")
        self.assertEqual(latest["segments"][0]["video_url"], live["url"])
        self.assertEqual(SERVER._video_scheduler_due_job(now=9000), ("lv_test", 1))
        self.assertTrue(SERVER._video_scheduler_wake.is_set())

    def test_background_status_poller_uses_backoff_after_error(self):
        parent = self.seed_job(count=1)
        parent["segments"][0].update({"video_id": "vid-0", "status": "processing", "poll_attempts": 1})
        SERVER.jobs_save({"lv_test": parent})
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", side_effect=RuntimeError("timeout")):
            self.assertTrue(SERVER._video_status_poller_once(now=9100))
        segment = SERVER.jobs_load()["lv_test"]["segments"][0]
        self.assertEqual(segment["poll_attempts"], 2)
        self.assertEqual(segment["next_poll_at"], 9120)
        self.assertIn("后台状态查询暂时失败", segment["last_poll_error"])

    def test_background_status_poller_global_throttle(self):
        parent = self.seed_job(count=1)
        parent["segments"][0].update({"video_id": "vid-0", "status": "processing"})
        SERVER.jobs_save({"lv_test": parent})
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", return_value=(200, {"status": "processing"})) as mock_call:
            self.assertTrue(SERVER._video_status_poller_once(now=9200))
            self.assertFalse(SERVER._video_status_poller_once(now=9202))
            self.assertEqual(mock_call.call_count, 1)

    def test_retry_after_parser_accepts_seconds_http_date_and_bounds_large_value(self):
        from email.utils import formatdate
        self.assertEqual(SERVER._parse_retry_after("17", now=100), 17)
        self.assertEqual(SERVER._parse_retry_after(formatdate(160, usegmt=True), now=100), 60)
        self.assertIsNone(SERVER._parse_retry_after("invalid", now=100))
        self.assertEqual(SERVER._parse_retry_after("999999", now=100), 86400)

    def test_automatic_429_retries_stop_after_five_attempts(self):
        self.seed_job(count=3, statuses=["pending_creation", "succeeded", "succeeded"])
        failures = [SERVER.UpstreamHTTPError("http_error: HTTP 429", 429, None) for _ in range(5)]
        times = [10000, 10060, 10180, 10420, 10900]
        with patch.object(SERVER, "cfg", return_value={"token": "upstream-test"}), \
             patch.object(SERVER, "call", side_effect=failures) as mock_call:
            for stamp in times:
                self.assertTrue(SERVER._video_create_scheduler_once(now=stamp))
        segment = SERVER.jobs_load()["lv_test"]["segments"][0]
        self.assertEqual(mock_call.call_count, 5)
        self.assertEqual(segment["status"], "failed")
        self.assertNotIn("next_create_at", segment)
        self.assertIn("自动重试上限", segment["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
