"""Review-only QA isolation tests; no real visual/model/HTTP calls."""
import copy
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server


class QAReviewOnlyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="qa-review-only-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.out = self.root / "outputs"
        self.data.mkdir(); self.out.mkdir()
        self.parent_id = "lv_1234567890"
        self.video_id = "task_abcdefghijklmnopqrstuvwxyz123456"
        self.prompt = "A chef carefully finishes a cooking action and places the pan down."
        self.parent = {
            "id": self.parent_id, "created_at": 3001, "long": True, "status": "succeeded",
            "director_quality_enabled": True, "director_quality_mode": 2,
            "model": "agnes-video-2.5-flash", "prompt": self.prompt,
            "merge_status": "merged", "merge_queued_at": 123,
            "director_quality": {"status": "failed", "delivery_blocked": True,
                "segments": {"0": {"status": "queued"}}},
            "storyboard": {"shots": [{"shot_number": 1,
                "action_steps": ["完成动作"], "quality_checks": ["动作完成"],
                "closing_state": "手离开道具并保持结束姿态"}]},
            "segments": [{"index": 0, "status": "succeeded", "progress": 100,
                "video_id": self.video_id,
                "url": "https://platform-outputs.agnes-ai.space/" + self.video_id + ".mp4",
                "video_url": "https://platform-outputs.agnes-ai.space/" + self.video_id + ".mp4",
                "generation_prompt": self.prompt}],
        }
        proxy_dir = self.out / "proxy"
        proxy_dir.mkdir()
        self.proxy = proxy_dir / (self.video_id + ".mp4")
        self.proxy.write_bytes(b"fake-local-mp4-for-unit-tests")
        self.store = {self.parent_id: copy.deepcopy(self.parent)}
        self.store_lock = threading.Lock()

        def load():
            return copy.deepcopy(self.store)

        def save(rows):
            self.store = copy.deepcopy(rows)

        self.patches = [
            patch.object(server, "DATA", self.data),
            patch.object(server, "OUT", self.out),
            patch.object(server, "jobs_load", side_effect=load),
            patch.object(server, "jobs_save", side_effect=save),
            patch.object(server, "_jobs_lock", self.store_lock),
            patch.object(server, "cfg", return_value={"token": "FAKE_VISUAL_TOKEN"}),
            patch.dict(os.environ, {
                "AGNES_DIRECTOR_QA_REVIEW_ONLY": "1",
                "AGNES_DIRECTOR_QA_REVIEW_ONLY_TARGET": self.parent_id + ":0",
                "AGNES_DIRECTOR_QA_AUTONOMOUS_AFTER": "3000",
            }),
        ]
        for item in self.patches: item.start()
        self.addCleanup(self._stop_patches)

    def _stop_patches(self):
        for item in reversed(self.patches): item.stop()

    def test_review_only_target_must_be_explicit_and_exact(self):
        self.assertEqual(server._director_quality_review_only_target(), (self.parent_id, 0))
        with patch.dict(os.environ, {"AGNES_DIRECTOR_QA_REVIEW_ONLY_TARGET": ""}):
            self.assertIsNone(server._director_quality_review_only_target())
            self.assertIsNone(server._director_quality_next_work())
        with patch.dict(os.environ, {"AGNES_DIRECTOR_QA_REVIEW_ONLY_TARGET": self.parent_id + ":1"}):
            self.assertIsNone(server._director_quality_next_work())

    def test_review_only_selector_can_pick_explicit_queued_segment_behind_legacy_fail_gate(self):
        with patch.object(server.phase3_gate, "segment_gate", return_value="pause") as gate:
            self.assertEqual(server._director_quality_next_work(), ("segment", self.parent_id, 0))
            gate.assert_not_called()

    def test_review_only_cache_uses_existing_exact_proxy_cache_without_download(self):
        resolved = server._director_quality_segment_cache_path(
            self.parent_id, self.parent["segments"][0], require_local=True)
        self.assertEqual(resolved, self.proxy.resolve())
        self.assertTrue(resolved.is_file())

    def test_review_only_segment_runs_one_check_and_never_repairs_or_merges(self):
        fake_result = {
            "status": "fail",
            "checks": {"action_completion": "fail", "continuity": "pass", "closing_state": "fail"},
            "summary": "Fake test result only",
            "issues": [{"check": "action_completion", "severity": "major",
                        "observation": "Fake finding", "evidence_times": [1.0],
                        "repairability": "uncertain", "minimal_rework": ""}],
            "repair_suggestions": [], "sample_times": [1.0],
            "evidence_manifest": {"video_sha256": "a" * 64},
            "evidence_frames": [], "evidence_coverage_ok": False,
            "human_review_required": True, "delivery_blocked": True,
            "model": "fake-vision-model",
        }
        review_check = Mock(return_value=copy.deepcopy(fake_result))
        auto_repair = Mock(side_effect=AssertionError("review-only must not auto-repair"))
        auto_adjudicate = Mock(side_effect=AssertionError("review-only must not auto-adjudicate"))
        download = Mock(side_effect=AssertionError("review-only must not download"))
        create_wake = Mock()
        merge_wake = Mock()
        with patch.object(server.director_quality_review_phase3, "run_check", review_check), \
             patch.object(server.director_quality_review_phase3, "run_review", side_effect=AssertionError("no second pass")), \
             patch.object(server.director_quality_review_phase3, "auto_adjudicate", auto_adjudicate), \
             patch.object(server, "_director_quality_auto_repair_in_parent", auto_repair), \
             patch.object(server, "download_segment_limited", download), \
             patch.object(server, "_video_scheduler_wake", create_wake), \
             patch.object(server, "_auto_merge_worker_wake", merge_wake):
            server._director_quality_process_segment(self.parent_id, 0)
        review_check.assert_called_once()
        self.assertTrue(review_check.call_args.kwargs["dense"] is False)
        self.assertEqual(review_check.call_args.kwargs["pass_index"], 1)
        auto_repair.assert_not_called()
        auto_adjudicate.assert_not_called()
        download.assert_not_called()
        create_wake.set.assert_not_called()
        merge_wake.set.assert_not_called()
        updated = self.store[self.parent_id]
        self.assertEqual(updated["status"], "succeeded")
        self.assertEqual(updated["merge_status"], "merged")
        self.assertEqual(updated["merge_queued_at"], 123)
        self.assertEqual(updated["director_quality"]["status"], "failed")
        record = updated["director_quality"]["segments"]["0"]
        self.assertEqual(record["status"], "fail")
        self.assertTrue(record["review_only"])
        self.assertEqual(record["review_passes"], 1)
        self.assertFalse(record.get("automatically_adjudicated", False))

    def test_startup_review_only_does_not_repair_existing_fail_or_queue_missing_records(self):
        self.parent["director_quality"]["segments"] = {
            "0": {"status": "fail"},
            "1": {"status": "running"},
        }
        self.parent["segments"].append({"index": 1, "status": "succeeded", "video_id": "video-1"})
        self.parent["storyboard"]["shots"].append({"shot_number": 2, "action_steps": ["动作"], "quality_checks": ["动作"], "closing_state": "结束"})
        self.store[self.parent_id] = copy.deepcopy(self.parent)
        repair = Mock(side_effect=AssertionError("startup review-only must not repair"))

        class FakeThread:
            def __init__(self, *args, **kwargs): pass
            def is_alive(self): return False
            def start(self): pass

        with patch.object(server, "_director_quality_thread", None), \
             patch.object(server.threading, "Thread", FakeThread), \
             patch.object(server, "_director_quality_auto_repair_in_parent", repair), \
             patch.object(server, "_video_scheduler_wake") as create_wake:
            server.start_director_quality_worker()
        repair.assert_not_called()
        create_wake.set.assert_not_called()
        records = self.store[self.parent_id]["director_quality"]["segments"]
        self.assertEqual(records["1"]["status"], "uncertain")
        self.assertTrue(records["1"]["human_review_required"])
        self.assertEqual(self.store[self.parent_id]["director_quality"]["status"], "failed")
        self.assertEqual(self.store[self.parent_id]["merge_status"], "merged")


if __name__ == "__main__":
    unittest.main()
