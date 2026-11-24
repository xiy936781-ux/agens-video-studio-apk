import unittest
from video_architecture.compat.legacy_plan import LegacyPlanError, legacy_plan_to_project

class LegacyPlanAdapterTests(unittest.TestCase):
    def test_maps_legacy_shots_and_characters_without_changing_content(self):
        legacy = {"title": "A small story", "target_seconds": 20, "source_prompt": "source",
          "characters": [{"id": "CHAR_001", "name": "Mina", "appearance": "short hair"}],
          "shots": [
            {"shot_number": 1, "duration_seconds": 7, "scene_id": "ROOM_A", "location": "Room A",
             "action_steps": ["opens a box", "finds a letter"], "camera_move_type": "static"},
            {"shot_number": 2, "duration_seconds": 13, "scene_id": "ROOM_A", "location": "Room A",
             "action_beats": [{"start_seconds": 0, "end_seconds": 4, "action": "reads letter", "visible_result": "smiles",
                               "hand_tool_state": {"hands": {"before": "empty", "after": "resting"}}}],
             "story_beat_ids": ["B_02"]}
          ]}
        project = legacy_plan_to_project(legacy, project_id="project_demo", created_at="2026-11-20T00:00:00Z")
        self.assertEqual(project["duration_seconds"], 20)
        shots = project["sequences"][0]["scenes"][0]["shots"]
        self.assertEqual([s["id"] for s in shots], ["shot_0001", "shot_0002"])
        self.assertEqual(len(shots[0]["beats"]), 2)
        self.assertEqual(shots[1]["beats"][0]["start_seconds"], 0)
        self.assertEqual(shots[1]["beats"][0]["state_transition"]["hands"]["before"], "empty")
        self.assertEqual(shots[1]["extensions"]["legacy_story_beat_ids"], ["B_02"])
        self.assertEqual(project["entities"][0]["name"], "Mina")
        self.assertIn("urn:termux-ai-video-studio:legacy-storyboard", project["extensions"])

    def test_supports_non_ten_second_shots_and_unspecified_beat_timing(self):
        legacy = {"shots": [
          {"shot_number": 4, "duration_seconds": 3.5, "action_steps": ["one short action"]},
          {"shot_number": 9, "duration_seconds": 6.5, "action_steps": ["another action"]}
        ]}
        project = legacy_plan_to_project(legacy, project_id="project_variable", created_at="2026-11-20")
        self.assertEqual(project["duration_seconds"], 10)
        self.assertEqual(project["sequences"][0]["scenes"][0]["shots"][0]["duration_seconds"], 3.5)
        self.assertIsNone(project["sequences"][0]["scenes"][0]["shots"][0]["beats"][0]["start_seconds"])

    def test_reentering_a_scene_creates_distinct_scene_occurrences(self):
        legacy = {"shots": [
          {"shot_number": 1, "duration_seconds": 2, "scene_id": "A", "action_steps": ["a"]},
          {"shot_number": 2, "duration_seconds": 2, "scene_id": "B", "action_steps": ["b"]},
          {"shot_number": 3, "duration_seconds": 2, "scene_id": "A", "action_steps": ["c"]}
        ]}
        project = legacy_plan_to_project(legacy, project_id="project_reentry", created_at="now")
        scenes = project["sequences"][0]["scenes"]
        self.assertEqual(len(scenes), 3)
        self.assertNotEqual(scenes[0]["id"], scenes[2]["id"])

    def test_rejects_duration_mismatch_and_missing_stable_shot_number(self):
        base = {"target_seconds": 30, "shots": [{"shot_number": 1, "duration_seconds": 10, "action_steps": ["a"]}]}
        with self.assertRaisesRegex(LegacyPlanError, "project_duration_does_not_match_shot_sum"):
            legacy_plan_to_project(base, project_id="project_bad", created_at="now")
        del base["shots"][0]["shot_number"]
        base.pop("target_seconds")
        with self.assertRaisesRegex(LegacyPlanError, "legacy_shot_number_required_for_identity"):
            legacy_plan_to_project(base, project_id="project_bad", created_at="now")

if __name__ == "__main__":
    unittest.main()
