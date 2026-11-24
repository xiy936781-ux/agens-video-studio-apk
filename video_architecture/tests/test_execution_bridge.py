"""Transactional Stage C outbox contract tests with temporary local queues only."""
import tempfile
import unittest
from pathlib import Path

from video_architecture.execution import (
    ExecutionQueue, ExecutionError, build_request, make_outbox_entry,
    reconcile_enqueue,
)


class ExecutionBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p4-bridge-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.prompt = "A red paper boat drifts on a calm pond at sunrise."
        self.parent = {
            "id": "lv_1795108602529", "long": True, "model": "agnes-video-2.5-flash",
            "prompt": self.prompt, "segment_seconds": 4, "total_seconds": 4,
            "segments": [{"index": 0, "generation_prompt": self.prompt,
                                                   "status": "p4_outbox_pending"}],
            "execution_v2": {"schema_version": 1, "engine": "p4",
                             "provider_submission_approved": False,
                             "outbox": {"schema_version": 1, "entries": [
                                 make_outbox_entry("lv_1795108602529", "agnes-video-2.5-flash",
                                                   self.prompt, 4, 0)]}},
        }
        self.queue = ExecutionQueue(self.root / "private" / "queue.json")

    def test_outbox_entry_is_stable_and_contains_no_api_secret_or_prompt(self):
        first = make_outbox_entry("lv_1795108602529", "agnes-video-2.5-flash", self.prompt, 4, 0)
        second = make_outbox_entry("lv_1795108602529", "agnes-video-2.5-flash", self.prompt, 4, 0)
        self.assertEqual(first, second)
        serialized = str(first)
        self.assertNotIn(self.prompt, serialized)
        self.assertEqual(first["segment_id"], "shot_0001")
        self.assertEqual(first["state"], "prepared")

    def test_queue_is_not_written_without_project_submission_approval(self):
        updated, rows = reconcile_enqueue(self.parent, self.queue, "owner", now=1)
        self.assertEqual(rows, [])
        self.assertIsNone(updated["execution_v2"]["outbox"]["entries"][0]["queue_task_id"])
        self.assertEqual(updated["execution_v2"]["outbox"]["entries"][0]["state"], "prepared")
        self.assertEqual(self.queue.list_tasks("owner"), [])

    def test_approved_outbox_reconcile_is_idempotent_after_crash_window(self):
        self.parent["execution_v2"]["provider_submission_approved"] = True
        updated1, rows1 = reconcile_enqueue(self.parent, self.queue, "owner", now=1)
        self.assertEqual(len(rows1), 1)
        # Simulate crash after durable queue enqueue but before parent save:
        # replay the stale parent snapshot, which must deduplicate to same ID.
        updated2, rows2 = reconcile_enqueue(self.parent, self.queue, "owner", now=2)
        self.assertEqual(len(rows2), 1)
        self.assertEqual(rows1[0]["task_id"], rows2[0]["task_id"])
        self.assertTrue(rows2[0]["deduplicated"])
        self.assertEqual(updated1["execution_v2"]["outbox"]["entries"][0]["queue_task_id"],
                         rows1[0]["task_id"])
        outbox_entry = updated1["execution_v2"]["outbox"]["entries"][0]
        self.assertIsInstance(outbox_entry["created_at"], int)
        self.assertIsInstance(outbox_entry["updated_at"], int)
        self.assertEqual(updated2["execution_v2"]["outbox"]["entries"][0]["queue_task_id"],
                         rows1[0]["task_id"])
        self.assertEqual(len(self.queue.list_tasks("owner")), 1)

    def test_build_request_rejects_parent_prompt_mutation(self):
        entry = self.parent["execution_v2"]["outbox"]["entries"][0]
        changed = {**self.parent, "execution_v2": {**self.parent["execution_v2"], "provider_submission_approved": True}}
        changed["segments"] = [{**self.parent["segments"][0], "generation_prompt": "changed prompt"}]
        with self.assertRaisesRegex(ExecutionError, "immutable_field_mismatch|fingerprint_mismatch|hash_mismatch"):
            build_request(changed, entry)

    def test_outbox_duration_must_match_parent_segment_duration(self):
        entry = self.parent["execution_v2"]["outbox"]["entries"][0]
        changed = {**self.parent, "segment_seconds": 5}
        with self.assertRaisesRegex(ExecutionError, "duration_or_parent_segment_mismatch"):
            build_request(changed, entry)

    def test_outbox_identity_and_duration_cannot_be_rewritten_independently(self):
        entry = dict(self.parent["execution_v2"]["outbox"]["entries"][0])
        entry["duration_seconds"] = 5
        with self.assertRaisesRegex(ExecutionError, "duration_or_parent_segment_mismatch|immutable_field_mismatch"):
            build_request(self.parent, entry)

    def test_p4_entry_cannot_be_built_for_legacy_parent(self):
        parent = {**self.parent, "execution_v2": {"engine": "legacy"}}
        with self.assertRaisesRegex(ExecutionError, "project_not_owned_by_p4"):
            build_request(parent, parent["execution_v2"].get("outbox", {}).get("entries", [{}])[0])

    def test_claim_specific_task_does_not_claim_other_projects(self):
        self.parent["execution_v2"]["provider_submission_approved"] = True
        request = build_request(self.parent, self.parent["execution_v2"]["outbox"]["entries"][0])
        row = self.queue.enqueue(request, "owner", now=1)
        other = make_outbox_entry("lv_1795108602530", "agnes-video-2.5-flash", self.prompt, 4, 0)
        other_parent = {**self.parent, "id": "lv_1795108602530", "execution_v2": {"engine": "p4"},
                        "segments": [{"index": 0, "generation_prompt": self.prompt}]}
        # Second queue item has a separate owner and remains queued.
        from video_architecture.execution import GenerationRequest
        other_req = GenerationRequest(request_id=other["request_id"], project_id="project_lv_1795108602530",
                                      segment_id=other["segment_id"], model_id=other["model_id"],
                                      prompt=self.prompt, input_mode="text", workflow_kind="long_video_segment",
                                      duration_seconds=4, output_size="720P")
        second = self.queue.enqueue(other_req, "other-owner", now=1)
        claimed = self.queue.claim_task(row["task_id"], now=2)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["state"], "claimed")
        self.assertEqual(self.queue.get(second["task_id"], "other-owner")["state"], "queued")


if __name__ == "__main__":
    unittest.main()
