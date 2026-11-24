from __future__ import annotations
import json
import unittest
from pathlib import Path
from video_architecture.registry import (
    RegistryError, get_model_capability, model_capabilities,
    validate_submission, workflow_profiles,
)
ROOT = Path(__file__).resolve().parents[1]

class P0RegistryTests(unittest.TestCase):
    def test_registry_models_and_profile_references(self):
        self.assertEqual(set(model_capabilities()), {
            "agnes-3.0-flash", "agnes-video-v2.0", "agnes-video-2.5-flash", "agnes-video-2.5"})
        self.assertIn("agnes_long_video_legacy_v1", workflow_profiles())
        self.assertEqual(get_model_capability("agnes-3.0-flash")["kind"], "language_model")

    def test_legacy_profile_only_allows_current_long_video_models_and_durations(self):
        for model in ("agnes-video-2.5-flash", "agnes-video-2.5"):
            for seconds in (30, 60):
                self.assertEqual(validate_submission("agnes_long_video_legacy_v1", model, seconds)["segment_seconds"], 10)
        with self.assertRaisesRegex(RegistryError, "model_not_supported_by_workflow"):
            validate_submission("agnes_long_video_legacy_v1", "agnes-video-v2.0", 30)
        with self.assertRaisesRegex(RegistryError, "duration_not_supported_by_workflow"):
            validate_submission("agnes_long_video_legacy_v1", "agnes-video-2.5", 45)

    def test_unknown_model_and_boolean_duration_fail_closed(self):
        with self.assertRaisesRegex(RegistryError, "unknown_model"):
            get_model_capability("not-registered")
        with self.assertRaisesRegex(RegistryError, "invalid_target_duration"):
            validate_submission("agnes_long_video_legacy_v1", "agnes-video-2.5", True)

    def test_capability_constraints_are_not_claimed_as_provider_verified(self):
        for model_id in ("agnes-video-2.5-flash", "agnes-video-2.5"):
            row = get_model_capability(model_id)
            self.assertFalse(row["verification"]["upstream_constraints_verified"])
            bounds = row["workbench_observations"]["long_video"]["segment_seconds_range"]
            self.assertEqual((bounds["minimum"], bounds["maximum"]), (4, 12))

    def test_universal_contract_has_no_fixed_duration_or_beat_count(self):
        schema = json.loads((ROOT / "contracts/project.schema.json").read_text(encoding="utf-8"))
        duration = schema["properties"]["duration_seconds"]
        self.assertNotIn("enum", duration)
        self.assertNotIn("maximum", duration)
        shot = schema["$defs"]["shot"]
        self.assertNotIn("minItems", shot["properties"]["beats"])
        self.assertNotIn("maxItems", shot["properties"]["beats"])
        self.assertNotIn("const", shot["properties"]["duration_seconds"])

    def test_all_json_resources_parse(self):
        for path in (ROOT / "registry").glob("*.json"):
            json.loads(path.read_text(encoding="utf-8"))
        json.loads((ROOT / "contracts/project.schema.json").read_text(encoding="utf-8"))

if __name__ == "__main__":
    unittest.main()
