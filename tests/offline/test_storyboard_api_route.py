import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AGNES_DATA_DIR", tempfile.mkdtemp(prefix="agnes_director_api_data_"))
os.environ.setdefault("AGNES_OUTPUT_DIR", tempfile.mkdtemp(prefix="agnes_director_api_out_"))
import server
import character_consistency
from test_storyboard_director import sample_plan


class StoryboardApiRouteTests(unittest.TestCase):
    def _handler(self, body):
        h = object.__new__(server.H)
        h.path = "/api/storyboard/plan"
        h.command = "POST"
        h.client_address = ("127.0.0.1", 0)
        h.headers = {}
        h.body = lambda: body
        h._require_auth = lambda: True
        result = {}
        h.sendj = lambda payload, status=200: result.update(payload=payload, status=status) or payload
        return h, result

    def test_plan_route_is_frozen_and_does_not_call_planner(self):
        h, result = self._handler({"prompt": "雨夜书店", "target_seconds": 30,
                                   "model": "agnes-video-2.5-flash", "characters": []})
        with mock.patch.object(server, "_ai_director_is_frozen", return_value=True), \
             mock.patch.object(server.storyboard_director, "create_plan") as planner:
            server.H.do_POST(h)
        self.assertEqual(result["status"], 503)
        self.assertEqual(result["payload"]["code"], "AI_DIRECTOR_FROZEN")
        planner.assert_not_called()

    def test_plan_route_remains_frozen_without_upstream_key(self):
        h, result = self._handler({"prompt": "雨夜书店", "target_seconds": 30,
                                   "model": "agnes-video-2.5-flash"})
        with mock.patch.object(server, "_ai_director_is_frozen", return_value=True), \
             mock.patch.object(server, "cfg", return_value={"token": ""}), \
             mock.patch.object(server.storyboard_director, "create_plan") as planner:
            server.H.do_POST(h)
        self.assertEqual(result["status"], 503)
        self.assertEqual(result["payload"]["code"], "AI_DIRECTOR_FROZEN")
        planner.assert_not_called()


    def _jobs_handler(self, body):
        h = object.__new__(server.H)
        h.path = "/api/jobs"
        h.command = "POST"
        h.client_address = ("127.0.0.1", 0)
        h.headers = {}
        h.body = lambda: body
        h._require_auth = lambda: True
        result = {}
        h.sendj = lambda payload, status=200: result.update(payload=payload, status=status) or payload
        return h, result

    def test_cogvideox_validation_does_not_require_agnes_key_or_call_provider(self):
        h, result = self._jobs_handler({"prompt": "test", "model": "cogvideox-flash", "fps": 24})
        with mock.patch.object(server, "cfg", return_value={"token": "", "zhipu_api_key": "test-key"}), \
             mock.patch.object(server.cogvideox_backend, "submit_cogvideox_task") as submit:
            server.H.do_POST(h)
        self.assertEqual(result["status"], 400)
        self.assertIn("帧率仅支持 30 或 60 FPS", result["payload"]["error"])
        self.assertNotIn("Agnes 上游 API Key", result["payload"]["error"])
        submit.assert_not_called()

    def test_cogvideox_task_receives_quality_controls_without_agnes_key(self):
        payload = {"prompt": "test", "model": "cogvideox-flash", "quality": "quality",
                   "size": "3840x2160", "fps": 60, "seconds": "10", "with_audio": False}
        h, result = self._jobs_handler(payload)
        saved = {}
        fake_job = {"id": "zhipu-task-1", "model": "cogvideox-flash", "status": "queued"}
        with mock.patch.object(server, "cfg", return_value={"token": "", "zhipu_api_key": "test-key"}), \
             mock.patch.object(server.cogvideox_backend, "submit_cogvideox_task", return_value={"task_id": "zhipu-task-1"}) as submit, \
             mock.patch.object(server, "_job_record", return_value=fake_job), \
             mock.patch.object(server, "jobs_load", return_value={}), \
             mock.patch.object(server, "jobs_save", side_effect=lambda rows: saved.update(rows)):
            server.H.do_POST(h)
        self.assertEqual(result["status"], 201)
        self.assertIn("zhipu-task-1", saved)
        self.assertEqual(submit.call_args.kwargs["quality"], "quality")
        self.assertEqual(submit.call_args.kwargs["size"], "3840x2160")
        self.assertEqual(submit.call_args.kwargs["fps"], 60)
        self.assertEqual(submit.call_args.kwargs["duration"], 10)
        self.assertFalse(submit.call_args.kwargs["with_audio"])

    def test_approved_storyboard_is_persisted_before_scheduler_runs(self):
        payload = {"prompt": "雨夜书店", "model": "agnes-video-2.5-flash", "target_seconds": 30,
                   "characters": [], "storyboard": sample_plan(3)}
        h, result = self._jobs_handler(payload)
        saved = {}
        with mock.patch.object(server, "cfg", return_value={"token": "dummy"}), \
             mock.patch.object(server, "jobs_load", return_value={}), \
             mock.patch.object(server, "jobs_save_locked", side_effect=lambda x: saved.update(x)), \
             mock.patch.object(server, "_video_scheduler_wake") as wake, \
             mock.patch.object(server.character_consistency, "persist", return_value=([], [])) as persist:
            server.H.do_POST(h)
        self.assertEqual(result["status"], 201)
        parent = result["payload"]
        self.assertEqual(len(parent["storyboard"]["shots"]), 3)
        self.assertEqual(len(parent["segments"]), 3)
        self.assertEqual(parent["director_plan_fingerprint"], parent["storyboard"]["fingerprint"])
        self.assertEqual(parent["characters"][0]["name"], "女主角")
        persist.assert_called_once()
        wake.set.assert_called_once()
        self.assertIn(parent["id"], saved)

    def test_invalid_storyboard_is_rejected_before_reference_files_are_persisted(self):
        invalid = sample_plan(2)
        payload = {"prompt": "雨夜书店", "model": "agnes-video-2.5-flash", "target_seconds": 30,
                   "characters": [{"name": "女主角", "appearance": "黑色齐肩发", "images": []}],
                   "storyboard": invalid}
        h, result = self._jobs_handler(payload)
        with mock.patch.object(server, "cfg", return_value={"token": "dummy"}), \
             mock.patch.object(server.character_consistency, "persist") as persist:
            server.H.do_POST(h)
        self.assertEqual(result["status"], 422)
        persist.assert_not_called()


    def test_spatial_plan_submission_persists_connected_route_seed_and_boundary_gate(self):
        import copy, json
        spatial = json.loads((ROOT / "data/spatial_plans/wuyandushang_xilou_v1.json").read_text(encoding="utf-8"))
        links = ["https://cdn.example/k%d.jpg" % i for i in range(7)]
        for anchor, url in zip(spatial["anchors"], links):
            anchor["image_url"] = url
        payload = {"prompt": "无言独上西楼，月如钩。寂寞梧桐深院锁清秋", "model": "agnes-video-2.5-flash",
                   "target_seconds": 60, "characters": [], "spatial_plan": spatial, "seed": 12345}
        h, result = self._jobs_handler(payload)
        saved = {}
        with mock.patch.object(server, "cfg", return_value={"token": "dummy"}), \
             mock.patch.object(server, "jobs_load", return_value={}), \
             mock.patch.object(server, "jobs_save_locked", side_effect=lambda x: saved.update(x)), \
             mock.patch.object(server, "_video_scheduler_wake") as wake, \
             mock.patch.object(server.character_consistency, "persist", return_value=([], [])):
            server.H.do_POST(h)
        self.assertEqual(result["status"], 201)
        parent = result["payload"]
        self.assertEqual(parent["seed"], 12345)
        self.assertEqual(parent["keyframe_sequence"], links)
        self.assertEqual(parent["continuity"]["strategy"], "sequential_dual_keyframe")
        self.assertTrue(parent["boundary_qa_enabled"])
        self.assertEqual([x["seed"] for x in parent["segments"]], [12345 + i * 7919 for i in range(6)])
        self.assertIn("唯一楼梯", parent["segments"][0]["generation_prompt"])
        self.assertIn("月如钩", parent["segments"][5]["generation_prompt"])
        wake.set.assert_called_once()
        self.assertIn(parent["id"], saved)

    def test_disconnected_spatial_plan_is_rejected_before_persist_or_queue(self):
        import json
        spatial = json.loads((ROOT / "data/spatial_plans/wuyandushang_xilou_v1.json").read_text(encoding="utf-8"))
        spatial["shots"][2]["start_pose"] = "突然出现在庭院中央"
        h, result = self._jobs_handler({"prompt": "测试", "model": "agnes-video-2.5-flash",
                                        "target_seconds": 60, "spatial_plan": spatial})
        with mock.patch.object(server, "cfg", return_value={"token": "dummy"}), \
             mock.patch.object(server, "character_consistency", wraps=server.character_consistency) as cc, \
             mock.patch.object(server, "jobs_save_locked") as save, \
             mock.patch.object(server, "_video_scheduler_wake") as wake:
            server.H.do_POST(h)
        self.assertEqual(result["status"], 422)
        self.assertIn("空间路径断开", result["payload"]["error"])
        cc.persist.assert_not_called()
        save.assert_not_called()
        wake.set.assert_not_called()


    def test_spatial_preset_get_route_returns_validated_offline_plan(self):
        h, result = self._handler({})
        h.path = "/api/spatial-plans/wuyandushang_xilou_v1"
        with mock.patch.object(server, "ROOT", ROOT):
            server.H.do_GET(h)
        self.assertEqual(result["status"], 200)
        self.assertEqual(len(result["payload"]["anchors"]), 7)
        self.assertEqual(len(result["payload"]["shots"]), 6)

    def test_boundary_qa_manual_approval_is_bound_to_exact_report(self):
        jid = "lv_test_boundary_qa"
        report = {"status": "fail", "checked": 1,
                  "boundaries": [{"status": "fail", "left_segment": 0,
                                  "right_segment": 1, "similarity": 0.2}]}
        job = {"id": jid, "long": True, "boundary_qa_enabled": True,
               "boundary_qa": report}
        h, result = self._jobs_handler({})
        h.path = "/api/jobs/" + jid + "/boundary-qa/approve"
        saved = {}
        with mock.patch.object(server, "jobs_load", return_value={jid: job}), \
             mock.patch.object(server, "jobs_save", side_effect=lambda x: saved.update(x)):
            server.H.do_POST(h)
        self.assertEqual(result["status"], 200)
        approval = saved[jid]["boundary_qa_approval"]
        self.assertTrue(approval["approved"])
        self.assertEqual(approval["report_sha256"], server.video_boundary_qa.report_fingerprint(report))
        self.assertEqual(approval["scope"], "this_exact_boundary_report_only")

    def test_text_only_character_reference_is_supported(self):
        with tempfile.TemporaryDirectory(prefix="agnes_character_text_only_") as td:
            chars, assets = character_consistency.persist(td, "lv_1794656973000", [{
                "name": "女主角", "appearance": "黑色齐肩发，米色风衣", "wardrobe": "米色风衣", "images": []
            }], "agnes-video-2.5-flash")
            self.assertEqual(len(chars), 1)
            self.assertEqual(chars[0]["name"], "女主角")
            self.assertEqual(assets, [])
            body = character_consistency.build_body(td, {
                "model": "agnes-video-2.5-flash", "characters": chars,
                "character_reference_assets": [], "segment_seconds": 10
            }, "镜头内容")
            self.assertEqual(body["mode"], "text")
            self.assertIn("黑色齐肩发", body["prompt"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
