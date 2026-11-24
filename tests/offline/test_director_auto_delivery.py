"""Offline regression tests for the no-manual-review director delivery policy."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="agnes_auto_delivery_import_"))
os.environ["AGNES_DATA_DIR"] = str(_TMP / "data")
os.environ["AGNES_OUTPUT_DIR"] = str(_TMP / "outputs")
os.environ.pop("AGNES_API_TOKEN", None)
import server  # noqa: E402


def make_job(jid="lv_final_001"):
    return {
        "id": jid,
        "created_at": 3001,  # simulated job created after the autonomous QA activation cutoff
        "long": True,
        "director_quality_enabled": True,
        "status": "succeeded",
        "merge_status": "quality_review",
        "storyboard": {"shots": [{"shot_number": i, "action_steps": ["a", "b", "c"],
                                    "quality_checks": ["动作完整", "画面连续"]}
                                   for i in (1, 2, 3)]},
        "segments": [{"index": i, "status": "succeeded",
                      "url": "https://example.invalid/segment-%d.mp4" % i}
                     for i in range(3)],
    }


class DirectorAutoDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agnes_auto_delivery_case_"))
        self.data = self.tmp / "data"
        self.out = self.tmp / "out"
        self.data.mkdir()
        self.out.mkdir()
        (self.data / "director_qa_autonomous_after.txt").write_text("3000", encoding="ascii")
        self.patches = [patch.object(server, "DATA", self.data),
                        patch.object(server, "OUT", self.out),
                        patch.object(server, "cfg", return_value={"token": "offline-test-token"})]
        for item in self.patches:
            item.start()
        server._auto_merge_worker_wake.clear()
        job = make_job()
        cache_dir = self.out / "segments" / job["id"]
        cache_dir.mkdir(parents=True)
        for i in range(3):
            (cache_dir / ("seg_%02d.mp4" % i)).write_bytes(b"offline-video-placeholder")
        (self.data / "jobs.json").write_text(json.dumps({job["id"]: job}))
        self.job_id = job["id"]

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        server._auto_merge_worker_wake.clear()

    def _job(self):
        return json.loads((self.data / "jobs.json").read_text())[self.job_id]

    def _run(self, status):
        return {"status": status, "checks": {}, "evidence": "offline timestamped evidence",
                "issues": ["offline finding"] if status == "review" else [],
                "summary": "offline result", "human_review_required": status != "pass"}

    def test_review_findings_auto_queue_merge_with_warning(self):
        results = [self._run("pass"), self._run("review"), self._run("pass")]
        with patch.object(server.director_quality_review, "run_check", side_effect=results):
            server._director_quality_process_parent(self.job_id)
        job = self._job()
        self.assertEqual(job["director_quality"]["status"], "pass_with_warnings")
        self.assertFalse(job["director_quality"]["human_review_required"])
        self.assertEqual(job["director_quality"]["warning_count"], 1)
        self.assertEqual(job["merge_status"], "queued")
        self.assertIn("警告", job["merge_warning"])
        self.assertTrue(server._auto_merge_worker_wake.is_set())

    def test_explicit_fail_blocks_delivery_without_retry(self):
        results = [self._run("pass"), self._run("fail"), self._run("pass")]
        with patch.object(server.director_quality_review, "run_check", side_effect=results):
            server._director_quality_process_parent(self.job_id)
        job = self._job()
        self.assertEqual(job["director_quality"]["status"], "fail")
        self.assertTrue(job["director_quality"]["delivery_blocked"])
        self.assertFalse(job["director_quality"]["human_review_required"])
        self.assertEqual(job["merge_status"], "failed")
        self.assertFalse(server._auto_merge_worker_wake.is_set())
        self.assertEqual([x["status"] for x in job["segments"]], ["succeeded"] * 3)

    def test_review_service_error_blocks_delivery_without_manual_wait(self):
        with patch.object(server.director_quality_review, "run_check",
                          side_effect=server.director_quality_review.DirectorQualityError("offline QA error")):
            server._director_quality_process_parent(self.job_id)
        job = self._job()
        self.assertEqual(job["director_quality"]["status"], "error")
        self.assertTrue(job["director_quality"]["delivery_blocked"])
        self.assertFalse(job["director_quality"]["human_review_required"])
        self.assertEqual(job["merge_status"], "failed")
        self.assertFalse(server._auto_merge_worker_wake.is_set())

    def test_clean_pass_auto_queues_merge(self):
        results = [self._run("pass"), self._run("pass"), self._run("pass")]
        with patch.object(server.director_quality_review, "run_check", side_effect=results):
            server._director_quality_process_parent(self.job_id)
        job = self._job()
        self.assertEqual(job["director_quality"]["status"], "pass")
        self.assertEqual(job["merge_status"], "queued")
        self.assertFalse(job["director_quality"]["human_review_required"])

    def test_merge_gate_accepts_warning_status(self):
        job = make_job(self.job_id)
        job["director_quality"] = {"status": "pass_with_warnings", "human_review_required": False}
        job["merge_status"] = "queued"
        (self.data / "jobs.json").write_text(json.dumps({self.job_id: job}))
        with patch.object(server, "build_timeline_merge_plan", return_value={"ok": False, "error": "offline stop"}):
            _, status = server._merge_long_video_job(self.job_id, auto=False)
        self.assertEqual(status, 400)  # timeline validation reached; not rejected by QA gate (409)

    def test_merge_gate_rejects_explicit_failure(self):
        job = make_job(self.job_id)
        job["director_quality"] = {"status": "fail", "delivery_blocked": True}
        (self.data / "jobs.json").write_text(json.dumps({self.job_id: job}))
        _, status = server._merge_long_video_job(self.job_id, auto=False)
        self.assertEqual(status, 409)


if __name__ == "__main__":
    unittest.main()
