"""Server-side routing/isolation contracts; import only, never start server workers."""
import copy
import inspect
import unittest
from unittest import mock
from unittest.mock import patch

import server


class ServerP4IntegrationContractTests(unittest.TestCase):
    def test_p4_default_switch_is_off_and_import_does_not_start_worker_or_queue(self):
        self.assertIsNone(server._p4_execution_thread)
        self.assertFalse(server.cfg().get("video_p4_canary_enabled", False))
        self.assertFalse((server.DATA / "video_execution_v2" / "queue.json").exists())

    def test_legacy_create_and_status_scheduler_skip_p4_project(self):
        jobs = {
            "p4": {"long": True, "created_at": 1, "execution_v2": {"engine": "p4"},
                   "segments": [{"index": 0, "video_id": None, "status": "pending_creation", "next_create_at": 0},
                                {"index": 0, "video_id": "p4-video", "status": "processing", "next_poll_at": 0}]},
            "legacy": {"long": True, "created_at": 2,
                       "segments": [{"index": 0, "video_id": None, "status": "pending_creation", "next_create_at": 0},
                                    {"index": 1, "video_id": "legacy-video", "status": "processing", "next_poll_at": 0}]},
        }
        with patch.object(server, "jobs_load", return_value=copy.deepcopy(jobs)):
            self.assertEqual(server._video_scheduler_due_job(now=100), ("legacy", 0))
            self.assertEqual(server._video_status_due_job(now=100), ("legacy", 1))

    def test_legacy_qa_consistency_and_merge_workers_ignore_p4(self):
        p4 = {"long": True, "created_at": 1, "execution_v2": {"engine": "p4"},
              "director_quality_enabled": True, "director_quality_mode": 0,
              "director_quality": {"status": "queued", "segments": {"0": {"status": "queued"}}},
              "consistency_check": {"status": "queued"}, "merge_status": "queued",
              "segments": [{"index": 0, "status": "succeeded", "url": "https://platform-outputs.agnes-ai.space/f.mp4"}]}
        with patch.object(server, "jobs_load", return_value={"p4": copy.deepcopy(p4)}):
            self.assertIsNone(server._consistency_next_queued_parent())
            self.assertIsNone(server._director_quality_next_parent())
            self.assertIsNone(server._director_quality_next_work())
            self.assertIsNone(server._auto_merge_next_queued_job())

    def test_p4_api_routes_are_explicit_and_authenticated_by_common_api_guard(self):
        source = inspect.getsource(server.H.do_POST)
        self.assertIn("if p.startswith(\"/api/\")", source)
        self.assertIn("/execution-v2/approval", source)
        self.assertIn("/execution-v2/reconcile", source)
        self.assertIn("/execution-v2/close", source)
        self.assertIn("confirm_project_id", source)


    def _handler(self, path, body):
        handler = object.__new__(server.H)
        handler.path = path
        handler.command = "POST"
        handler.body = lambda: body
        handler.headers = {}
        handler.client_address = ("127.0.0.1", 12345)
        handler._require_auth = lambda: True
        result = {}
        handler.sendj = lambda payload, status=200: result.update(payload=payload, status=status) or payload
        return handler, result

    def test_p4_create_persists_parent_and_outbox_without_queue_or_provider_call(self):
        saved = {}
        def load(): return copy.deepcopy(saved)
        def save(rows): saved.clear(); saved.update(copy.deepcopy(rows))
        handler, result = self._handler("/api/jobs", {
            "prompt": "A small red paper boat crosses a calm pond at sunrise.",
            "model": "agnes-video-2.5-flash", "target_seconds": 4,
            "execution_engine": "p4",
        })
        with mock.patch.object(server, "cfg", return_value={"token": "dummy", "video_p4_canary_enabled": True}), \
             mock.patch.object(server, "jobs_load", side_effect=load), \
             mock.patch.object(server, "jobs_save", side_effect=save), \
             mock.patch.object(server.character_consistency, "persist", return_value=([], [])), \
             mock.patch.object(server, "_video_scheduler_wake") as legacy_wake, \
             mock.patch.object(server, "_p4_execution_wake") as p4_wake:
            server.H.do_POST(handler)
        self.assertEqual(result["status"], 201)
        parent = result["payload"]
        self.assertEqual(parent["execution_v2"]["engine"], "p4")
        self.assertFalse(parent["execution_v2"]["provider_submission_approved"])
        self.assertEqual(parent["execution_v2"]["outbox"]["entries"][0]["segment_id"], "shot_0001")
        self.assertEqual(parent["execution_v2"]["outbox"]["entries"][0]["state"], "prepared")
        self.assertFalse(parent["director_quality_enabled"])
        self.assertEqual(parent["director_quality_mode"], 0)
        self.assertNotIn("prompt", parent["execution_v2"]["outbox"]["entries"][0])
        self.assertIn(parent["id"], saved)
        self.assertFalse((server.DATA / "video_execution_v2" / "queue.json").exists())
        legacy_wake.set.assert_called_once()
        p4_wake.set.assert_called_once()

    def test_p4_create_is_rejected_when_global_feature_switch_is_off(self):
        handler, result = self._handler("/api/jobs", {
            "prompt": "A paper boat.", "model": "agnes-video-2.5-flash",
            "target_seconds": 4, "execution_engine": "p4",
        })
        with mock.patch.object(server, "cfg", return_value={"token": "dummy", "video_p4_canary_enabled": False}), \
             mock.patch.object(server, "jobs_load", return_value={}), \
             mock.patch.object(server.character_consistency, "persist") as persist:
            server.H.do_POST(handler)
        self.assertEqual(result["status"], 409)
        persist.assert_not_called()

    def test_p4_create_rejects_non_integer_duration_and_image_inputs(self):
        for extra in ({"target_seconds": 4.5}, {"target_seconds": 4, "input_mode": "keyframe", "first_frame_uri": "https://example.com/f.jpg"}):
            body = {"prompt": "A paper boat.", "model": "agnes-video-2.5-flash",
                    "target_seconds": 4, "execution_engine": "p4", **extra}
            handler, result = self._handler("/api/jobs", body)
            with mock.patch.object(server, "cfg", return_value={"token": "dummy", "video_p4_canary_enabled": True}), \
                 mock.patch.object(server, "jobs_load", return_value={}), \
                 mock.patch.object(server.character_consistency, "persist") as persist:
                server.H.do_POST(handler)
            self.assertEqual(result["status"], 400)
            persist.assert_not_called()

    def test_project_approval_requires_exact_project_confirmation(self):
        parent_id = "lv_1795108602529"
        parent = {"id": parent_id, "long": True, "segments": [{"index": 0}],
                  "execution_v2": {"engine": "p4", "provider_submission_approved": False,
                                   "outbox": {"entries": [{"segment_index": 0, "queue_task_id": None}]}}}
        saved = {parent_id: copy.deepcopy(parent)}
        handler, result = self._handler(f"/api/jobs/{parent_id}/execution-v2/approval", {
            "approve_provider_submission": True, "confirm_project_id": "wrong-project"})
        with mock.patch.object(server, "cfg", return_value={"video_p4_canary_enabled": True}), \
             mock.patch.object(server, "jobs_load", return_value=copy.deepcopy(saved)), \
             mock.patch.object(server, "jobs_save") as save:
            server.H.do_POST(handler)
        self.assertEqual(result["status"], 400)
        save.assert_not_called()

    def test_director_quality_worker_can_be_paused_for_quota_safe_restart(self):
        with mock.patch.dict("os.environ", {"AGNES_PAUSE_DIRECTOR_QUALITY_WORKER": "1"}):
            self.assertFalse(server._director_quality_worker_startup_enabled())
        with mock.patch.dict("os.environ", {"AGNES_PAUSE_DIRECTOR_QUALITY_WORKER": "0"}):
            self.assertTrue(server._director_quality_worker_startup_enabled())

    def test_p4_parent_is_excluded_from_startup_director_qa_recovery(self):
        source = inspect.getsource(server.start_director_quality_worker)
        self.assertIn('execution_v2', source)
        self.assertIn('get("engine") == "p4"', source)

    def test_p4_projects_cannot_use_legacy_merge_or_timeline_edit(self):
        source = inspect.getsource(server._merge_long_video_job)
        self.assertIn("P4 canary 尚未接入 Stage D", source)
        edit_source = inspect.getsource(server.H._post_timeline_edit)
        self.assertIn("P4 canary", edit_source)


if __name__ == "__main__":
    unittest.main()
