"""Production bridge tests: temporary jobs/queue plus fake transport only."""
import copy
import tempfile
import threading
import time
import unittest
from pathlib import Path

from video_architecture.execution.bridge import make_outbox_entry, reconcile_enqueue
from video_architecture.execution.production_bridge import ProductionBridge


class ProductionBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p4-prod-bridge-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.parent_id = "lv_1795108602529"
        self.prompt = "A red paper boat crosses a calm pond at sunrise."
        entry = make_outbox_entry(self.parent_id, "agnes-video-2.5-flash", self.prompt, 4, 0)
        self.jobs = {self.parent_id: {
            "id": self.parent_id, "long": True, "model": "agnes-video-2.5-flash",
            "prompt": self.prompt, "total_seconds": 4, "segment_seconds": 4,
            "num_segments": 1, "status": "queued", "progress": 0,
            "segments": [{"index": 0, "video_id": None, "status": "pending_creation",
                          "progress": 0, "url": None, "error": None,
                          "generation_prompt": self.prompt}],
            "execution_v2": {"schema_version": 1, "engine": "p4", "canary": True,
                             "provider_submission_approved": False, "approved_at": None,
                             "outbox": {"schema_version": 1, "entries": [entry]}},
        }}
        self.lock = threading.RLock()
        self.config = {"video_p4_canary_enabled": False}
        self.token = "FAKE_RUNTIME_TOKEN_NOT_FOR_PERSISTENCE"
        self.calls = []
        self.scheduler = {}
        self.create_lock = threading.Lock()
        self.responses = []

        def load():
            return copy.deepcopy(self.jobs)

        def save(data):
            self.jobs = copy.deepcopy(data)

        def job_record(jid, model, prompt, image, video_id, response, extra):
            return {"id": jid, "model": model, "prompt": prompt,
                    "video_id": video_id, "long": False, **copy.deepcopy(extra or {})}

        def transport(method, url, token, payload):
            self.calls.append({"method": method, "url": url, "token": token,
                               "payload": copy.deepcopy(payload)})
            if self.responses:
                value = self.responses.pop(0)
                if isinstance(value, BaseException):
                    raise value
                return value
            if method == "POST":
                return 200, {"video_id": "fake_provider_video_001"}
            return 200, {"status": "completed", "progress": 100,
                         "url": "https://platform-outputs.agnes-ai.space/videos/fake_provider_video_001.mp4",
                         "api_key": "MUST_NOT_PERSIST", "message": "private-token-do-not-store"}

        self.bridge = ProductionBridge(
            data_dir=self.root / "data", web_secret="test-web-secret",
            config_getter=lambda: copy.deepcopy(self.config),
            token_getter=lambda: self.token,
            jobs_lock=self.lock, jobs_load=load, jobs_save=save,
            job_record=job_record, call_transport=transport,
            transport_error_factory=lambda exc: None,
            allowed_download_hosts={"platform-outputs.agnes-ai.space"},
            create_interval_seconds=lambda: 1,
            scheduler_state_load=lambda: copy.deepcopy(self.scheduler),
            scheduler_state_save=lambda value: self.scheduler.update(copy.deepcopy(value)),
            create_lock=self.create_lock,
        )

    def approve(self):
        with self.lock:
            self.jobs[self.parent_id]["execution_v2"]["provider_submission_approved"] = True
            self.jobs[self.parent_id]["execution_v2"]["approved_at"] = int(time.time())

    def test_global_switch_update_waits_for_current_p4_worker_cycle_lock(self):
        import threading
        entered = threading.Event()
        self.bridge._worker_lock.acquire()
        thread = threading.Thread(target=lambda: self.bridge.update_config_exclusively(entered.set))
        try:
            thread.start()
            self.assertFalse(entered.wait(0.03))
        finally:
            self.bridge._worker_lock.release()
        self.assertTrue(entered.wait(1.0))
        thread.join(timeout=1.0)
        self.assertFalse(thread.is_alive())

    def test_global_switch_off_prevents_queue_creation_and_provider_calls(self):
        self.approve()
        self.assertFalse(self.bridge.once(now=time.time() + 5))
        self.assertFalse(self.bridge.queue_path.exists())
        self.assertEqual(self.calls, [])

    def test_project_approval_missing_prevents_queue_creation_and_calls(self):
        self.config["video_p4_canary_enabled"] = True
        self.assertFalse(self.bridge.once(now=time.time() + 5))
        self.assertFalse(self.bridge.queue_path.exists())
        self.assertEqual(self.calls, [])

    def test_approved_one_segment_submits_once_then_polls_and_reconciles(self):
        self.config["video_p4_canary_enabled"] = True
        self.approve()
        now = time.time() + 5
        self.assertTrue(self.bridge.once(now=now))
        self.assertEqual([x["method"] for x in self.calls], ["POST"])
        parent = self.jobs[self.parent_id]
        entry = parent["execution_v2"]["outbox"]["entries"][0]
        segment = parent["segments"][0]
        self.assertTrue(entry["queue_task_id"])
        self.assertEqual(entry["state"], "submitted")
        self.assertEqual(segment["video_id"], "fake_provider_video_001")
        self.assertEqual(segment["status"], "queued")
        queue_raw = self.bridge.queue_path.read_text()
        self.assertNotIn(self.token, queue_raw)
        self.assertNotIn("MUST_NOT_PERSIST", queue_raw)
        self.assertNotIn("private-token-do-not-store", queue_raw)
        self.assertEqual(self.bridge.queue_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.bridge.queue_path.parent.stat().st_mode & 0o777, 0o700)

        self.assertTrue(self.bridge.once(now=now + 11))
        self.assertEqual([x["method"] for x in self.calls], ["POST", "GET"])
        parent = self.jobs[self.parent_id]
        segment = parent["segments"][0]
        self.assertEqual(parent["status"], "succeeded")
        self.assertEqual(parent["progress"], 100)
        self.assertEqual(segment["status"], "succeeded")
        self.assertEqual(segment["progress"], 100)
        self.assertEqual(segment["url"], "https://platform-outputs.agnes-ai.space/videos/fake_provider_video_001.mp4")
        self.assertIn("fake_provider_video_001", self.jobs)
        self.assertEqual(self.jobs["fake_provider_video_001"]["status"], "succeeded")
        self.assertFalse(self.bridge.once(now=now + 100))
        self.assertEqual(len(self.calls), 2)

    def test_shared_legacy_create_lock_defers_p4_submit_without_consuming_queue_task(self):
        self.config["video_p4_canary_enabled"] = True
        self.approve()
        self.create_lock.acquire()
        try:
            self.assertFalse(self.bridge.once(now=time.time() + 5))
            self.assertEqual(self.calls, [])
            entry = self.jobs[self.parent_id]["execution_v2"]["outbox"]["entries"][0]
            self.assertTrue(entry["queue_task_id"])
            self.assertEqual(entry["state"], "queued")
        finally:
            self.create_lock.release()
        self.assertTrue(self.bridge.once(now=time.time() + 6))
        self.assertEqual([x["method"] for x in self.calls], ["POST"])

    def test_ambiguous_submit_enters_needs_review_and_never_blindly_retries(self):
        self.config["video_p4_canary_enabled"] = True
        self.approve()
        self.responses.append(TimeoutError("fake network timeout"))
        now = time.time() + 5
        self.assertTrue(self.bridge.once(now=now))
        self.assertEqual([x["method"] for x in self.calls], ["POST"])
        parent = self.jobs[self.parent_id]
        self.assertEqual(parent["segments"][0]["status"], "needs_review")
        self.assertEqual(parent["execution_v2"]["outbox"]["entries"][0]["state"], "needs_review")
        self.assertFalse(self.bridge.once(now=now + 100))
        self.assertEqual(len(self.calls), 1)

    def test_provider_url_with_userinfo_is_not_saved_to_parent(self):
        self.config["video_p4_canary_enabled"] = True
        self.approve()
        self.responses = [(200, {"video_id": "fake_provider_video_001"}),
                          (200, {"status": "completed", "progress": 100,
                                 "url": "https://user:password@platform-outputs.agnes-ai.space/f.mp4"})]
        now = time.time() + 5
        self.assertTrue(self.bridge.once(now=now))
        self.assertTrue(self.bridge.once(now=now + 11))
        self.assertEqual(self.jobs[self.parent_id]["segments"][0]["status"], "needs_review")
        self.assertIsNone(self.jobs[self.parent_id]["segments"][0].get("url"))

    def test_existing_provider_task_proxy_url_must_be_allowlisted_before_release(self):
        self.config["video_p4_canary_enabled"] = True
        self.approve()
        self.responses = [(200, {"video_id": "fake_provider_video_001"}),
                          (200, {"status": "completed", "progress": 100,
                                 "url": "https://evil.example/malicious.mp4"})]
        now = time.time() + 5
        self.assertTrue(self.bridge.once(now=now))
        self.assertTrue(self.bridge.once(now=now + 11))
        self.assertEqual(self.jobs[self.parent_id]["segments"][0]["status"], "needs_review")
        self.assertIsNone(self.jobs[self.parent_id]["segments"][0].get("video_url"))

    def test_crash_after_queue_enqueue_before_parent_link_is_reconciled_by_deduplication(self):
        self.config["video_p4_canary_enabled"] = True
        self.approve()
        parent = copy.deepcopy(self.jobs[self.parent_id])
        queue, _ = self.bridge.runtime(create=True)
        owner = self.bridge.owner_token(self.parent_id)
        first_parent, first_rows = reconcile_enqueue(parent, queue, owner, now=time.time())
        self.assertEqual(len(first_rows), 1)
        self.assertIsNone(self.jobs[self.parent_id]["execution_v2"]["outbox"]["entries"][0]["queue_task_id"])
        # Replay the stale parent after simulated process loss between dual writes.
        self.assertTrue(self.bridge.reconcile_parent(self.parent_id, allow_enqueue=True))
        saved_entry = self.jobs[self.parent_id]["execution_v2"]["outbox"]["entries"][0]
        self.assertEqual(saved_entry["queue_task_id"], first_rows[0]["task_id"])
        self.assertEqual(len(queue.list_tasks(owner)), 1)

    def test_global_switch_off_pauses_queued_task_then_resumes_after_reenable(self):
        self.config["video_p4_canary_enabled"] = True
        self.approve()
        parent = copy.deepcopy(self.jobs[self.parent_id])
        queue, _ = self.bridge.runtime(create=True)
        reconciled, rows = reconcile_enqueue(parent, queue, self.bridge.owner_token(self.parent_id), now=time.time())
        self.bridge._persist_enqueued_ids(self.parent_id, reconciled)
        self.config["video_p4_canary_enabled"] = False
        self.bridge.reconcile_parent(self.parent_id, allow_enqueue=False)
        saved_entry = self.jobs[self.parent_id]["execution_v2"]["outbox"]["entries"][0]
        task = queue.get(saved_entry["queue_task_id"], self.bridge.owner_token(self.parent_id))
        self.assertEqual(task["state"], "queued")
        self.assertEqual(self.calls, [])
        self.config["video_p4_canary_enabled"] = True
        self.assertTrue(self.bridge.once(now=time.time() + 5))
        self.assertEqual([x["method"] for x in self.calls], ["POST"])

    def test_revoke_cancels_a_queue_task_created_before_parent_link(self):
        self.config["video_p4_canary_enabled"] = True
        self.approve()
        parent = copy.deepcopy(self.jobs[self.parent_id])
        queue, _ = self.bridge.runtime(create=True)
        reconciled, rows = reconcile_enqueue(parent, queue, self.bridge.owner_token(self.parent_id), now=time.time())
        # Simulate the window after queue append and before parent queue_task_id save.
        self.assertEqual(len(rows), 1)
        with self.lock:
            self.jobs[self.parent_id]["execution_v2"]["provider_submission_approved"] = False
        self.assertTrue(self.bridge.reconcile_parent(self.parent_id, allow_enqueue=False))
        saved_entry = self.jobs[self.parent_id]["execution_v2"]["outbox"]["entries"][0]
        task = queue.get(saved_entry["queue_task_id"], self.bridge.owner_token(self.parent_id))
        self.assertEqual(task["state"], "cancelled")
        self.assertEqual(self.jobs[self.parent_id]["segments"][0]["status"], "cancelled")

    def test_revoked_project_approval_does_not_enqueue(self):
        self.config["video_p4_canary_enabled"] = True
        self.approve()
        with self.lock:
            self.jobs[self.parent_id]["execution_v2"]["provider_submission_approved"] = False
        self.assertFalse(self.bridge.once(now=time.time() + 5))
        self.assertFalse(self.bridge.queue_path.exists())
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
