"""Offline tests for unattended, bounded AI Director review/repair."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="agnes_auto_repair_import_"))
os.environ["AGNES_DATA_DIR"] = str(_TMP / "data")
os.environ["AGNES_OUTPUT_DIR"] = str(_TMP / "outputs")
os.environ.pop("AGNES_API_TOKEN", None)
import server  # noqa: E402
import director_quality_review_v2 as qa  # noqa: E402
import phase3_gate  # noqa: E402


class DirectorAutoRepairTests(unittest.TestCase):
    def make_parent(self):
        return {
            "id": "lv_1795108602529",
            "created_at": 3001,  # simulated job created after the autonomous QA activation cutoff
            "long": True,
            "director_quality_enabled": True,
            "director_quality_mode": 2,
            "status": "processing",
            "progress": 66,
            "merge_status": "quality_review",
            "storyboard": {"shots": [
                {"shot_number": 1, "action_steps": ["倒汤"], "closing_state": "锅放好"},
                {"shot_number": 2, "action_steps": ["取撒料器", "撒香料", "整理袖口"],
                 "closing_state": "双手垂落", "quality_checks": ["动作真实完成"]},
                {"shot_number": 3, "action_steps": ["交接餐盘"], "closing_state": "人物离场"},
            ]},
            "segments": [
                {"index": 0, "status": "succeeded", "video_id": "video-0", "progress": 100},
                {"index": 1, "status": "succeeded", "video_id": "video-1", "progress": 100,
                 "url": "https://example.invalid/old.mp4"},
                {"index": 2, "status": "pending_creation", "progress": 0},
            ],
            "director_quality": {"status": "running", "segments": {
                "0": {"status": "human_approved"}, "1": {"status": "fail"},
            }},
        }

    def retry_required_adjudication(self, missing_action):
        """Return explicit defect evidence aligned to an actual sampled frame."""
        return {
            "verdict": "retry_required",
            "rationale": "离线夹具提供明确缺失动作及对应采样时间证据",
            "missing_actions": [missing_action],
            "critical_defects": [],
            "continuity": "consistent",
            "sample_times": [0.5, 5.0, 9.5],
            "evidence_times": [5.0],
        }

    def test_failed_segment_is_queued_for_one_automatic_repair(self):
        parent = self.make_parent()
        record = {"status": "fail", "summary": "动作没有完全执行",
                  "issues": [{"check": "action_completion", "severity": "major"}]}
        self.assertTrue(server._director_quality_auto_repair_in_parent(parent, 1, record))
        seg = parent["segments"][1]
        self.assertEqual(seg["status"], "pending_creation")
        self.assertNotIn("video_id", seg)
        self.assertEqual(seg["auto_repair_attempts"], 1)
        self.assertIn("本段必须完成的动作", seg["auto_repair_prompt_suffix"])
        self.assertIn("必须按原分镜动作顺序真实演出", seg["auto_repair_prompt_suffix"])
        self.assertNotIn("不得改变锅、盘、食物、撒料器", seg["auto_repair_prompt_suffix"])
        self.assertEqual(parent["segments"][0]["video_id"], "video-0")
        self.assertEqual(parent["segments"][2]["status"], "pending_creation")
        self.assertEqual(parent["director_quality"]["segments"]["1"]["status"], "queued")
        self.assertFalse(parent["director_quality"]["human_review_required"])
        self.assertIn("video-1", seg["auto_repair_history"][0]["superseded_video_id"])


    def test_repair_removes_only_the_superseded_segment_cache(self):
        parent = self.make_parent()
        with tempfile.TemporaryDirectory(prefix="agnes_repair_cache_") as td:
            out = Path(td)
            cache_dir = out / "segments" / parent["id"]
            cache_dir.mkdir(parents=True)
            stale = cache_dir / "seg_01.mp4"
            unrelated = cache_dir / "seg_00.mp4"
            stale.write_bytes(b"old segment")
            unrelated.write_bytes(b"previous valid segment")
            with patch.object(server, "OUT", out):
                self.assertTrue(server._director_quality_auto_repair_in_parent(
                    parent, 1, {"status": "fail", "issues": []}))
            self.assertFalse(stale.exists())
            self.assertTrue(unrelated.is_file())
            self.assertEqual(unrelated.read_bytes(), b"previous valid segment")

    def test_job_specific_retry_budget_allows_one_extra_bounded_repair(self):
        parent = self.make_parent()
        parent["director_auto_repair_max_attempts"] = 2
        seg = parent["segments"][1]
        seg["auto_repair_attempts"] = 1
        seg["poll_attempts"] = 17
        seg["next_poll_at"] = 9999999999
        self.assertTrue(server._director_quality_auto_repair_in_parent(
            parent, 1, {"status": "fail", "summary": "动作缺失", "issues": []}))
        self.assertEqual(seg["auto_repair_attempts"], 2)
        self.assertNotIn("poll_attempts", seg)
        self.assertNotIn("next_poll_at", seg)
        self.assertEqual(parent["merge_error"], "第2段正在自动返修（第2/2次）")

    def test_repair_limit_stops_without_requeue(self):
        parent = self.make_parent()
        parent["segments"][1]["auto_repair_attempts"] = 1
        before = json.dumps(parent, sort_keys=True)
        self.assertFalse(server._director_quality_auto_repair_in_parent(
            parent, 1, {"status": "fail", "issues": []}))
        self.assertEqual(json.dumps(parent, sort_keys=True), before)

    def test_auto_warning_is_a_valid_prior_segment_pass(self):
        parent = self.make_parent()
        parent["director_quality"]["segments"]["1"] = {"status": "auto_pass_with_warnings"}
        self.assertEqual(phase3_gate.segment_gate(parent, 2), "allow")


    def test_service_startup_recovers_persisted_failed_segment_automatically(self):
        with tempfile.TemporaryDirectory(prefix="agnes_startup_repair_") as td:
            root = Path(td)
            data, out = root / "data", root / "out"
            data.mkdir(); out.mkdir()
            parent = self.make_parent()
            parent["director_quality_mode"] = 2
            parent["director_quality"]["segments"]["1"] = {
                "status": "fail", "summary": "自动质检判定不确定，需要返修",
                "auto_adjudication": self.retry_required_adjudication("整理袖口"),
            }
            cache_dir = out / "segments" / parent["id"]
            cache_dir.mkdir(parents=True)
            stale_cache = cache_dir / "seg_01.mp4"
            stale_cache.write_bytes(b"old video cache")
            (data / "jobs.json").write_text(json.dumps({parent["id"]: parent}))
            (data / "director_qa_autonomous_after.txt").write_text("3000", encoding="ascii")

            class FakeThread:
                def __init__(self, *args, **kwargs): pass
                def is_alive(self): return False
                def start(self): pass

            with patch.object(server, "DATA", data), \
                 patch.object(server, "OUT", out), \
                 patch.object(server.threading, "Thread", FakeThread), \
                 patch.object(server, "_director_quality_thread", None):
                server.start_director_quality_worker()
            updated = json.loads((data / "jobs.json").read_text())[parent["id"]]
            self.assertEqual(updated["segments"][1]["status"], "pending_creation")
            self.assertEqual(updated["segments"][1]["auto_repair_attempts"], 1)
            self.assertNotIn("video_id", updated["segments"][1])
            self.assertFalse(stale_cache.exists())
            self.assertFalse(updated["director_quality"]["human_review_required"])

    def test_auto_adjudicator_accepts_only_with_grounded_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            video = Path(td) / "clip.mp4"
            video.write_bytes(b"fake-video")
            shot = {"action_steps": ["取工具", "完成动作"], "quality_checks": ["动作完成"]}
            times = [0.5, 5.0, 9.5]
            response = {"choices": [{"message": {"content": json.dumps({
                "verdict": "accept_with_warnings",
                "rationale": "两项动作均在采样画面中可见",
                "observed_actions": ["取工具", "完成动作"],
                "missing_actions": [],
                "evidence_times": [0.5, 5.0],
                "continuity": "consistent",
                "critical_defects": [],
            })}}]}
            with patch.object(qa.visual, "_video_duration", return_value=10.0), \
                 patch.object(qa, "build_sample_times", return_value=times), \
                 patch.object(qa.visual, "_ffmpeg_image_bytes", return_value=b"jpeg"):
                result = qa.auto_adjudicate(
                    video, shot, {"status": "fail", "summary": "旧结论"},
                    "offline-token", lambda *a, **k: (200, response))
            self.assertEqual(result["verdict"], "accept_with_warnings")
            self.assertEqual(result["evidence_times"], [0.5, 5.0])


    def _run_segment_quality_case(self, auto_verdict, repair_attempts=0):
        td = tempfile.TemporaryDirectory(prefix="agnes_auto_qa_flow_")
        root = Path(td.name)
        data, out = root / "data", root / "out"
        data.mkdir(); out.mkdir()
        parent = self.make_parent()
        parent["director_quality_mode"] = 2
        parent["director_quality"]["status"] = "queued"
        parent["director_quality"]["segments"] = {"0": {"status": "queued"}}
        parent["segments"][0].update({
            "status": "succeeded", "video_id": "video-0",
            "url": "https://example.invalid/seg0.mp4",
            "auto_repair_attempts": repair_attempts,
        })
        parent["segments"][1].update({"status": "pending_creation", "video_id": None})
        parent["segments"][2].update({"status": "pending_creation", "video_id": None})
        cache = out / "segments" / parent["id"] / "seg_00.mp4"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"fake-mp4")
        (data / "jobs.json").write_text(json.dumps({parent["id"]: parent}))
        (data / "director_qa_autonomous_after.txt").write_text("3000", encoding="ascii")
        patches = [
            patch.object(server, "DATA", data),
            patch.object(server, "OUT", out),
            patch.object(server, "cfg", return_value={"token": "offline-token"}),
            patch.object(server.director_quality_review_phase3, "run_review",
                         return_value={"status": "fail", "summary": "自动检测发现争议",
                                       "checks": {}, "issues": [{"check": "action_completion"}]}),
            patch.object(server.director_quality_review_phase3, "auto_adjudicate",
                         return_value=(
                             self.retry_required_adjudication("倒汤")
                             if auto_verdict == "retry_required"
                             else {"verdict": auto_verdict, "rationale": "offline adjudication"}
                         )),
        ]
        for item in patches:
            item.start()
        server._video_scheduler_wake.clear()
        try:
            server._director_quality_process_segment(parent["id"], 0)
            updated = json.loads((data / "jobs.json").read_text())[parent["id"]]
            return updated
        finally:
            for item in reversed(patches):
                item.stop()
            server._video_scheduler_wake.clear()
            td.cleanup()

    def test_segment_uncertainty_is_resolved_by_independent_machine_pass(self):
        updated = self._run_segment_quality_case("accept_with_warnings")
        self.assertEqual(updated["director_quality"]["segments"]["0"]["status"],
                         "auto_pass_with_warnings")
        self.assertEqual(updated["director_quality"]["status"], "running")
        self.assertFalse(updated["director_quality"]["human_review_required"])
        self.assertEqual(phase3_gate.segment_gate(updated, 1), "allow")

    def test_segment_failure_queues_only_one_local_repair(self):
        updated = self._run_segment_quality_case("retry_required")
        seg = updated["segments"][0]
        self.assertEqual(seg["status"], "pending_creation")
        self.assertEqual(seg["auto_repair_attempts"], 1)
        self.assertNotIn("video_id", seg)
        self.assertEqual(updated["director_quality"]["segments"]["0"]["status"], "queued")
        self.assertEqual(updated["status"], "processing")

    def test_exhausted_repair_stops_without_human_wait(self):
        updated = self._run_segment_quality_case("retry_required", repair_attempts=1)
        self.assertEqual(updated["status"], "failed")
        self.assertEqual(updated["merge_status"], "failed")
        self.assertEqual(updated["director_quality"]["status"], "failed")
        self.assertTrue(updated["director_quality"]["human_review_required"])
        self.assertTrue(updated["director_quality"]["delivery_blocked"])
        self.assertTrue(updated["director_quality"]["segments"]["0"]["auto_retry_eligible"])
        self.assertTrue(updated["director_quality"]["auto_repair_limit_reached"])

    def test_auto_adjudicator_fails_closed_on_missing_actions(self):
        with tempfile.TemporaryDirectory() as td:
            video = Path(td) / "clip.mp4"
            video.write_bytes(b"fake-video")
            shot = {"action_steps": ["取工具", "完成动作"]}
            times = [0.5, 5.0, 9.5]
            response = {"choices": [{"message": {"content": json.dumps({
                "verdict": "accept_with_warnings", "rationale": "动作不完整",
                "observed_actions": ["取工具"], "missing_actions": ["完成动作"],
                "evidence_times": [0.5, 5.0], "continuity": "consistent",
                "critical_defects": [],
            })}}]}
            with patch.object(qa.visual, "_video_duration", return_value=10.0), \
                 patch.object(qa, "build_sample_times", return_value=times), \
                 patch.object(qa.visual, "_ffmpeg_image_bytes", return_value=b"jpeg"):
                result = qa.auto_adjudicate(
                    video, shot, {"status": "fail"}, "offline-token",
                    lambda *a, **k: (200, response))
            self.assertEqual(result["verdict"], "retry_required")


if __name__ == "__main__":
    unittest.main()
