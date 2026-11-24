"""Stage A shadow observation storage tests; use only temporary paths."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from video_architecture.observability.stage_a import write_observation, _segment_cache_path


class StageAStorageTests(unittest.TestCase):
    def test_observation_is_written_only_to_private_shadow_store_and_is_idempotent(self):
        with tempfile.TemporaryDirectory(prefix="stage-a-shadow-test-") as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            jobs = root / "data" / "jobs.json"
            jobs.write_text("{}")
            source_before = jobs.read_bytes()
            obs = {"job_id": "lv_1234567890", "observation_id": "a" * 24,
                   "protocol_version": "stage-a.shadow.v1", "result": "shadow-only"}
            path1 = write_observation(root, obs)
            path2 = write_observation(root, obs)
            self.assertEqual(path1, path2)
            self.assertEqual(json.loads(path1.read_text()), obs)
            self.assertEqual(jobs.read_bytes(), source_before)
            self.assertEqual(path1.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path1.parent.stat().st_mode & 0o777, 0o700)
            self.assertFalse((root / "data" / "jobs.json.tmp").exists())

    def test_same_core_observation_with_new_timestamp_reuses_existing_file(self):
        with tempfile.TemporaryDirectory(prefix="stage-a-shadow-idempotent-") as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            first = {"job_id": "lv_1234567890", "observation_id": "c" * 24,
                     "observed_at": "2026-11-20T10:00:00+00:00", "value": 7}
            second = {**first, "observed_at": "2026-11-20T10:05:00+00:00"}
            one = write_observation(root, first)
            two = write_observation(root, second)
            self.assertEqual(one, two)
            self.assertEqual(json.loads(one.read_text())["observed_at"], first["observed_at"])

    def test_stage_a_resolves_exact_task_keyed_proxy_cache_when_segment_cache_is_missing(self):
        with tempfile.TemporaryDirectory(prefix="stage-a-proxy-cache-") as tmp:
            root = Path(tmp) / "outputs"
            (root / "proxy").mkdir(parents=True)
            video_id = "task_abcdefghijklmnopqrstuvwxyz123456"
            proxy = root / "proxy" / (video_id + ".mp4")
            proxy.write_bytes(b"local video bytes")
            segment = {"index": 2, "video_id": video_id,
                       "url": "https://platform-outputs.agnes-ai.space/" + video_id + ".mp4"}
            resolved = _segment_cache_path(root, "lv_1234567890", segment)
            self.assertEqual(resolved, proxy.resolve())

    def test_stage_a_rejects_proxy_cache_when_url_key_does_not_match_task_id(self):
        with tempfile.TemporaryDirectory(prefix="stage-a-proxy-mismatch-") as tmp:
            root = Path(tmp) / "outputs"
            (root / "proxy").mkdir(parents=True)
            proxy = root / "proxy" / "task_AAAAAAAAAAAAAAAA.mp4"
            proxy.write_bytes(b"unmatched local video")
            segment = {"index": 2, "video_id": "task_AAAAAAAAAAAAAAAA",
                       "url": "https://platform-outputs.agnes-ai.space/another-task.mp4"}
            self.assertIsNone(_segment_cache_path(root, "lv_1234567890", segment))

    def test_existing_observation_conflict_is_not_overwritten(self):
        with tempfile.TemporaryDirectory(prefix="stage-a-shadow-conflict-") as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            obs = {"job_id": "lv_1234567890", "observation_id": "b" * 24, "value": 1}
            path = write_observation(root, obs)
            original = path.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "existing_shadow_observation_conflict"):
                write_observation(root, {**obs, "value": 2})
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
