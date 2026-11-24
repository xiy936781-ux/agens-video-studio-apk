import unittest
from video_architecture.director.orchestrator import _canonical_rule_check
from video_architecture.registry import RegistryError, validate_submission
from video_architecture.director.errors import AIDirectorError


def legacy_plan():
    shots=[]
    for n in range(1,4):
        beats=[]
        for i,(start,end) in enumerate(((0,2),(2,7),(7,10)),1):
            beats.append({"start_seconds":start,"end_seconds":end,"subject":"subject",
                          "action":f"action {n}-{i}","object":"object","visible_result":"visible result",
                          "hand_tool_state":{"left_hand":{"before":"free","during":"free","after":"free"}}})
        shots.append({"shot_number":n,"duration_seconds":10,"scene_id":"scene_main","location":"same room",
                      "action_steps":["a","b","c"],"action_beats":beats,
                      "camera_move_type":"static","camera_movement":"locked camera",
                      "state_contract":{"character_start":"standing","character_end":"standing"}})
    return {"title":"legacy sample","target_seconds":30,"story_summary":"A sample story",
            "source_prompt":"sample brief","characters":[{"id":"CHAR_001","name":"Person","appearance":"visible look"}],
            "shots":shots}


class P2OrchestratorRuleTests(unittest.TestCase):
    def test_modular_director_pre_review_builds_canonical_project_and_runs_profile_rules(self):
        model="agnes-video-2.5-flash"
        workflow=validate_submission("agnes_long_video_legacy_v1",model,30)
        project,report=_canonical_rule_check(legacy_plan(),model,"run1234567890",workflow)
        self.assertEqual(project["duration_seconds"],30)
        self.assertEqual(report["status"],"pass",report["issues"])
        self.assertIn("model.segment_capability",report["rules_executed"])
        self.assertEqual(len(project["sequences"][0]["scenes"][0]["shots"]),3)

    def test_rule_gate_blocks_timeline_errors_before_review_can_proceed(self):
        model="agnes-video-2.5"
        workflow=validate_submission("agnes_long_video_legacy_v1",model,30)
        plan=legacy_plan()
        plan["shots"][1]["action_beats"][2]["end_seconds"]=11
        with self.assertRaisesRegex(AIDirectorError,"通用规则引擎阻止继续"):
            _canonical_rule_check(plan,model,"run1234567890",workflow)

    def test_profile_selection_is_config_driven_and_rejects_unsupported_combinations(self):
        with self.assertRaises(RegistryError):
            validate_submission("agnes_long_video_legacy_v1","agnes-video-v2.0",30)
        with self.assertRaises(RegistryError):
            validate_submission("agnes_long_video_legacy_v1","agnes-video-2.5",45)

if __name__ == "__main__": unittest.main()
