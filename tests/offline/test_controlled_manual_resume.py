import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TMP = Path(tempfile.mkdtemp(prefix="agnes_controlled_resume_import_"))
os.environ.setdefault("AGNES_DATA_DIR", str(TMP / "data"))
os.environ.setdefault("AGNES_OUTPUT_DIR", str(TMP / "outputs"))
sys.path.insert(0, str(ROOT))
import server


class ControlledManualResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agnes_controlled_resume_case_"))
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.evidence = (self.data / "director_quality_evidence" / "lv_1795354976608" /
                         "seg_00" / "qa_only_strict_20261122_231238_504204")
        self.evidence.mkdir(parents=True)
        (self.evidence / "human_review_evidence_note.json").write_text("{}")
        self.parent = {
            "id": "lv_1795354976608", "long": True, "status": "failed",
            "director_quality_enabled": True, "director_quality_mode": 2,
            "merge_status": "failed", "segments": [
                {"index": 0, "status": "succeeded", "video_id": "vid0", "video_url": "https://cdn.example/vid0.mp4"},
                {"index": 1, "status": "pending_manual_approval", "video_id": None, "create_attempts": 0},
                {"index": 2, "status": "pending_manual_approval", "video_id": None, "create_attempts": 0}],
            "director_quality": {"status": "uncertain", "delivery_blocked": True,
                "human_review_required": True,
                "segments": {"0": {"status": "uncertain", "checks": {"action_completion": "uncertain"}}}},
            "continuity": {"enabled": True, "strategy": "sequential_keyframe"}}

    def _handler(self, path, body):
        h = object.__new__(server.H)
        h.path = path; h.command = "POST"; h.client_address = ("127.0.0.1", 0)
        h.headers = {}; h.body = lambda: body; h._require_auth = lambda: True
        result = {}
        h.sendj = lambda payload, status=200: result.update(payload=payload, status=status) or payload
        return h, result

    def test_exact_task_resume_accepts_seg0_and_releases_only_seg1(self):
        h, result = self._handler("/api/jobs/lv_1795354976608/controlled-resume", {
            "accept_segment_index": 0,
            "confirm_scope": "ACCEPT_SEGMENT_0_CREATE_SEGMENT_1_ONLY",
            "note": "接受第1段作为后续镜头的叙事衔接依据；不等于确认其全部动作质检通过。"})
        saved = {}
        with mock.patch.object(server, "DATA", self.data), \
             mock.patch.object(server, "jobs_load", return_value={"lv_1795354976608": self.parent}), \
             mock.patch.object(server, "jobs_save", side_effect=lambda rows: saved.update(rows)), \
             mock.patch.object(server, "_ai_director_is_frozen", return_value=True), \
             mock.patch.object(server, "_video_scheduler_wake") as wake:
            server.H.do_POST(h)
        self.assertEqual(result["status"], 202)
        parent = saved["lv_1795354976608"]
        self.assertEqual(parent["status"], "processing")
        self.assertEqual(parent["director_quality"]["segments"]["0"]["status"], "human_approved")
        self.assertEqual(parent["segments"][1]["status"], "pending_creation")
        self.assertEqual(parent["segments"][2]["status"], "pending_manual_approval")
        self.assertTrue(parent["manual_merge_required"])
        self.assertFalse(parent["controlled_manual_resume"]["automatic_adjudication"])
        self.assertFalse(parent["controlled_manual_resume"]["automatic_video_retry"])
        self.assertFalse(parent["controlled_manual_resume"]["automatic_merge"])
        wake.set.assert_called_once()

    def test_next_segment_helper_never_skips_a_segment(self):
        parent = dict(self.parent)
        parent["status"] = "processing"
        parent["controlled_manual_resume"] = {"version": 1, "enabled": True}
        parent["director_quality"]["segments"]["0"].update({"status": "human_approved"})
        self.assertTrue(server._controlled_manual_queue_next(parent, 0, "test"))
        self.assertEqual(parent["segments"][1]["status"], "pending_creation")
        self.assertEqual(parent["segments"][2]["status"], "pending_manual_approval")
        self.assertEqual(server.phase3_gate.segment_gate(parent, 1), "allow")
        self.assertEqual(server.phase3_gate.segment_gate(parent, 2), "wait_for_previous_segment")

    def test_controlled_qa_uses_one_call_and_does_not_adjudicate_or_retry(self):
        import json
        from unittest.mock import patch
        data = self.data
        out = self.tmp / "out"; out.mkdir()
        parent = self.parent
        parent["created_at"] = 1001
        parent["controlled_manual_resume"] = {"version": 1, "enabled": True}
        parent["manual_merge_required"] = True
        parent["status"] = "processing"
        parent["director_quality"]["status"] = "running"
        parent["director_quality"]["segments"]["0"]["status"] = "queued"
        parent["segments"][0]["url"] = parent["segments"][0]["video_url"]
        parent["storyboard"] = {"shots": [{"shot_number": 1, "action_steps": ["walk"]}]}
        cache = out / "segments" / parent["id"] / "seg_00.mp4"
        cache.parent.mkdir(parents=True); cache.write_bytes(b"fake mp4")
        (data / "jobs.json").write_text(json.dumps({parent["id"]: parent}))
        (data / "director_qa_autonomous_after.txt").write_text("1000")
        server._video_scheduler_wake.clear(); server._auto_merge_worker_wake.clear()
        with patch.object(server, "DATA", data), patch.object(server, "OUT", out), \
             patch.object(server, "cfg", return_value={"token": "offline-token"}), \
             patch.object(server.director_quality_review_phase3, "run_check", return_value={
                 "status": "review", "summary": "人工复核", "checks": {}, "issues": []}) as check, \
             patch.object(server.director_quality_review_phase3, "run_review") as review, \
             patch.object(server.director_quality_review_phase3, "auto_adjudicate") as adjudicate:
            server._director_quality_process_segment(parent["id"], 0)
        updated = json.loads((data / "jobs.json").read_text())[parent["id"]]
        check.assert_called_once(); review.assert_not_called(); adjudicate.assert_not_called()
        rec = updated["director_quality"]["segments"]["0"]
        self.assertTrue(rec["controlled_manual_review"])
        self.assertFalse(rec["auto_retry_eligible"])
        self.assertEqual(updated["director_quality"]["status"], "uncertain")
        self.assertEqual(updated["segments"][0]["status"], "succeeded")
        self.assertEqual(updated["segments"][1]["status"], "pending_manual_approval")
        self.assertEqual(updated["merge_status"], "failed")
        self.assertFalse(server._video_scheduler_wake.is_set())
        self.assertFalse(server._auto_merge_worker_wake.is_set())

    def test_controlled_final_pass_marks_ready_without_auto_merge(self):
        import json
        from unittest.mock import patch
        data=self.data; out=self.tmp/"out"; out.mkdir()
        parent=self.parent; parent["created_at"]=1001; parent["status"]="succeeded"
        parent["controlled_manual_resume"]={"version":1,"enabled":True}
        parent["manual_merge_required"]=True
        parent["director_quality"]={"status":"running","delivery_blocked":True,
            "segments":{"0":{"status":"human_approved"},"1":{"status":"human_approved"},
                        "2":{"status":"queued"}}}
        parent["storyboard"]={"shots":[{"shot_number":1},{"shot_number":2},{"shot_number":3}]}
        for seg in parent["segments"]:
            seg.update({"status":"succeeded","url":"https://cdn.example/v%d.mp4"%seg["index"],
                        "video_url":"https://cdn.example/v%d.mp4"%seg["index"],"video_id":"v%d"%seg["index"]})
        parent["segments"][1]["end_frame_reference"]={"sha256":"boundary"}
        parent["segments"][2]["continuity_frame_sha256"]="boundary"
        cache=out/"segments"/parent["id"]/"seg_02.mp4"; cache.parent.mkdir(parents=True); cache.write_bytes(b"fake")
        (data/"jobs.json").write_text(json.dumps({parent["id"]:parent}))
        (data/"director_qa_autonomous_after.txt").write_text("1000")
        server._auto_merge_worker_wake.clear()
        with patch.object(server,"DATA",data), patch.object(server,"OUT",out), \
             patch.object(server,"cfg",return_value={"token":"offline-token"}), \
             patch.object(server.video_continuity,"load_frame_data_uri",return_value="data:image/jpeg;base64,YQ=="), \
             patch.object(server.director_quality_review_phase3,"run_check",return_value={
                 "status":"pass","summary":"pass","checks":{},"issues":[]}) as check:
            server._director_quality_process_segment(parent["id"],2)
        updated=json.loads((data/"jobs.json").read_text())[parent["id"]]
        check.assert_called_once()
        self.assertEqual(updated["director_quality"]["status"],"pass")
        self.assertEqual(updated["merge_status"],"ready")
        self.assertTrue(updated["manual_merge_required"])
        self.assertFalse(server._auto_merge_worker_wake.is_set())
        with patch.object(server,"jobs_load",return_value={parent["id"]:updated}):
            self.assertIsNone(server._auto_merge_next_queued_job())

    def test_auto_merge_selector_skips_manual_merge_jobs(self):
        rows = {
            "lv_manual": {"long": True, "merge_status": "queued", "manual_merge_required": True},
            "lv_normal": {"long": True, "merge_status": "queued", "created_at": 2}}
        with mock.patch.object(server, "jobs_load", return_value=rows):
            self.assertEqual(server._auto_merge_next_queued_job(), "lv_normal")


if __name__ == "__main__":
    unittest.main(verbosity=2)
