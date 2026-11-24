import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from video_architecture.candidates.canonical_world_state_p0_20261120 import shadow_sink

GOOD = {
    "status": "observed", "shadow_status": "blocked", "event_id": "a" * 64,
    "source_plan_sha256": "b" * 64, "prompt_sha256": "c" * 64,
    "stage_statuses": {"P0_facts": "pass", "P1_legacy": "blocked"},
    "stage_issue_counts": {"P0_facts": 0, "P1_legacy": 2},
    "issue_codes": ["world.side_conflict", "physical.tool_path_missing", "unsafe value with spaces"],
    "delivery_gate_unchanged": True, "source_plan_unchanged": True,
    "advisory_only": True, "may_change_delivery": False,
    "plan_mutated": False, "persistent_writes": 0, "provider_calls": 0, "vision_calls": 0, "video_calls": 0,
    "prompt": "MUST_NEVER_BE_WRITTEN", "plan": {"private": "MUST_NEVER_BE_WRITTEN"},
}


class ShadowSinkTests(unittest.TestCase):
    def test_allowlisted_record_and_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(shadow_sink.append_shadow_report(d, GOOD, production_outcome="completed"))
            path = Path(d) / shadow_sink.LOG_NAME
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            record = json.loads(path.read_text().strip())
            self.assertEqual(record["issue_codes"], ["physical.tool_path_missing", "world.side_conflict"])
            self.assertNotIn("prompt", record)
            self.assertNotIn("plan", record)
            self.assertNotIn("MUST_NEVER_BE_WRITTEN", path.read_text())
            self.assertEqual(record["source_plan_sha256"], "b" * 64)

    def test_validator_profile_is_allowlisted_and_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(shadow_sink.append_shadow_report(d, dict(GOOD, validator_profile="p6")))
            path = Path(d) / shadow_sink.LOG_NAME
            record = json.loads(path.read_text().strip())
            self.assertEqual(record["validator_profile"], "p6")
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(shadow_sink.append_shadow_report(d, dict(GOOD, validator_profile="unknown")))
            self.assertFalse((Path(d) / shadow_sink.LOG_NAME).exists())

    def test_p6_1_profile_is_allowlisted_and_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(shadow_sink.append_shadow_report(d, dict(GOOD, validator_profile="p6_1")))
            record = json.loads((Path(d) / shadow_sink.LOG_NAME).read_text().strip())
            self.assertEqual(record["validator_profile"], "p6_1")
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(shadow_sink.append_shadow_report(d, dict(GOOD, validator_profile="p6_1_unsafe")))

    def test_rejects_non_advisory_or_mutating_reports(self):
        with tempfile.TemporaryDirectory() as d:
            bad = dict(GOOD, may_change_delivery=True)
            self.assertFalse(shadow_sink.append_shadow_report(d, bad))
            bad = dict(GOOD, plan_mutated=True)
            self.assertFalse(shadow_sink.append_shadow_report(d, bad))
            self.assertFalse((Path(d) / shadow_sink.LOG_NAME).exists())

    def test_rejects_any_gate_or_source_plan_mutation_claim(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(shadow_sink.append_shadow_report(d, dict(GOOD, delivery_gate_unchanged=False)))
            self.assertFalse(shadow_sink.append_shadow_report(d, dict(GOOD, source_plan_unchanged=False)))
            self.assertFalse((Path(d) / shadow_sink.LOG_NAME).exists())

    def test_rejects_unverified_event_identity_and_status(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(shadow_sink.append_shadow_report(d, dict(GOOD, event_id="bad")))
            self.assertFalse(shadow_sink.append_shadow_report(d, dict(GOOD, status="skipped")))

    def test_rotates_at_active_size_and_stays_bounded(self):
        with tempfile.TemporaryDirectory() as d, patch.object(shadow_sink, "MAX_ACTIVE_BYTES", 700):
            for i in range(30):
                record = dict(GOOD, event_id=f"{i:064x}")
                self.assertTrue(shadow_sink.append_shadow_report(d, record))
            files = [Path(d) / shadow_sink.LOG_NAME] + [Path(d) / f"{shadow_sink.LOG_NAME}.{i}" for i in range(1, shadow_sink.BACKUP_COUNT + 1)]
            present = [p for p in files if p.exists()]
            self.assertLessEqual(len(present), shadow_sink.BACKUP_COUNT + 1)
            self.assertLessEqual(sum(p.stat().st_size for p in present), (shadow_sink.BACKUP_COUNT + 1) * 700)
            for p in present:
                self.assertLessEqual(p.stat().st_size, 700)

    def test_concurrent_appends_remain_valid_jsonl(self):
        with tempfile.TemporaryDirectory() as d:
            errors = []
            def worker(i):
                r = dict(GOOD, event_id=f"{i:064x}")
                if not shadow_sink.append_shadow_report(d, r):
                    errors.append(i)
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
            for t in threads: t.start()
            for t in threads: t.join()
            self.assertEqual(errors, [])
            lines = (Path(d) / shadow_sink.LOG_NAME).read_text().splitlines()
            self.assertEqual(len(lines), 20)
            for line in lines: json.loads(line)

    def test_sink_failure_is_fail_open(self):
        self.assertFalse(shadow_sink.append_shadow_report("/path/does/not/exist", GOOD))


if __name__ == "__main__":
    unittest.main()
