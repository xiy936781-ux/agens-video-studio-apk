"""Offline tests for automatic long-video FFmpeg merge scheduling."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="agnes_auto_merge_import_"))
os.environ["AGNES_DATA_DIR"] = str(_TMP / "data")
os.environ["AGNES_OUTPUT_DIR"] = str(_TMP / "outputs")
os.environ.pop("AGNES_API_TOKEN", None)
import server  # noqa: E402
import timeline_model  # noqa: E402


def make_job(jid="lv_auto_001", status="queued"):
    job = {
        "id": jid, "long": True, "created_at": 10, "segment_seconds": 10,
        "status": "succeeded", "progress": 100, "merge_status": status,
        "segments": [
            {"index": i, "video_id": "vid_%d" % i, "status": "succeeded",
             "progress": 100,
             "url": "https://platform-outputs.agnes-ai.space/seg%d.mp4" % i}
            for i in range(3)
        ],
    }
    job["edit"] = timeline_model.default_timeline_model(job)
    return job


class AutoMergeWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agnes_auto_merge_case_"))
        self.data = self.tmp / "data"
        self.out = self.tmp / "out"
        self.data.mkdir()
        self.out.mkdir()
        self.patches = [patch.object(server, "DATA", self.data),
                        patch.object(server, "OUT", self.out)]
        for item in self.patches:
            item.start()
        server._auto_merge_worker_wake.clear()
        self._write_jobs({})

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        server._auto_merge_worker_wake.clear()

    def _write_jobs(self, jobs):
        (self.data / "jobs.json").write_text(json.dumps(jobs))

    def _read_jobs(self):
        return json.loads((self.data / "jobs.json").read_text())

    def test_all_segments_succeeded_enqueues_auto_merge(self):
        job = make_job(status="pending")
        self._write_jobs({job["id"]: job})
        result = server._persist_long_video_poll_updates(job["id"], job, [], set())
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["merge_status"], "queued")
        self.assertTrue(server._auto_merge_worker_wake.is_set())

    def test_completed_job_with_merge_failure_is_not_auto_retried(self):
        job = make_job(status="failed")
        job["merge_error"] = "previous attempt failed"
        self._write_jobs({job["id"]: job})
        server._auto_merge_worker_wake.clear()
        result = server._persist_long_video_poll_updates(job["id"], job, [], set())
        self.assertEqual(result["merge_status"], "failed")
        self.assertFalse(server._auto_merge_worker_wake.is_set())

    def test_queue_selects_oldest_queued_job_only(self):
        a, b = make_job("lv_a", "queued"), make_job("lv_b", "queued")
        a["created_at"], b["created_at"] = 20, 10
        c = make_job("lv_c", "ready")
        self._write_jobs({"lv_a": a, "lv_b": b, "lv_c": c})
        self.assertEqual(server._auto_merge_next_queued_job(), "lv_b")

    def test_restart_recovers_interrupted_local_merge(self):
        job = make_job(status="merging")
        self._write_jobs({job["id"]: job})
        self.assertEqual(server._auto_merge_recover_interrupted(), 1)
        recovered = self._read_jobs()[job["id"]]
        self.assertEqual(recovered["merge_status"], "queued")
        self.assertIn("重启中断", recovered["merge_error"])

    def test_auto_executor_merges_and_persists_result(self):
        job = make_job(status="queued")
        self._write_jobs({job["id"]: job})

        def fake_download(_url, dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\\x00\\x00\\x00\\x18ftypisom" + b"x" * 32)
            return {"ok": True, "error": None}

        def fake_ffmpeg(_inputs, output):
            output.write_bytes(b"\\x00\\x00\\x00\\x18ftypisom" + b"y" * 128)
            return {"ok": True, "output": str(output)}

        with patch.object(server, "download_segment_limited", side_effect=fake_download), \
             patch.object(server, "validate_segment_files", return_value={"ok": True, "errors": []}), \
             patch.object(server, "ffmpeg_available", return_value=True), \
             patch.object(server, "ffprobe_available", return_value=True), \
             patch.object(server, "merge_timeline_segments_ffmpeg", side_effect=fake_ffmpeg):
            payload, status = server._merge_long_video_job(job["id"], auto=True)

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"))
        saved = self._read_jobs()[job["id"]]
        self.assertEqual(saved["merge_status"], "merged")
        self.assertTrue(Path(saved["merged_file"]).is_file())

    def test_auto_executor_merges_selected_clips_when_another_segment_failed(self):
        job = make_job(status="queued")
        job["status"] = "failed"
        job["segments"][1]["status"] = "failed"
        job["edit"]["clips"][1]["enabled"] = False
        job["edit"]["clips"][1]["duration"] = 10
        self._write_jobs({job["id"]: job})
        downloaded = []

        def fake_download(url, dest):
            downloaded.append(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"x" * 32)
            return {"ok": True, "error": None}

        def fake_ffmpeg(inputs, output):
            self.assertEqual(len(inputs), 2)
            output.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"y" * 128)
            return {"ok": True, "output": str(output)}

        with patch.object(server, "download_segment_limited", side_effect=fake_download), \
             patch.object(server, "validate_segment_files", return_value={"ok": True, "errors": []}), \
             patch.object(server, "ffmpeg_available", return_value=True), \
             patch.object(server, "ffprobe_available", return_value=True), \
             patch.object(server, "merge_timeline_segments_ffmpeg", side_effect=fake_ffmpeg):
            payload, status = server._merge_long_video_job(job["id"], auto=True)

        self.assertEqual(status, 200, payload)
        self.assertEqual(downloaded, [job["segments"][0]["url"], job["segments"][2]["url"]])
        self.assertEqual(self._read_jobs()[job["id"]]["merge_status"], "merged")

    def test_auto_executor_ignores_legacy_ready_state(self):
        job = make_job(status="ready")
        self._write_jobs({job["id"]: job})
        with patch.object(server, "download_segment_limited") as download:
            payload, status = server._merge_long_video_job(job["id"], auto=True)
        self.assertEqual(status, 200)
        self.assertTrue(payload.get("skipped"))
        download.assert_not_called()


if __name__ == "__main__":
    unittest.main()
