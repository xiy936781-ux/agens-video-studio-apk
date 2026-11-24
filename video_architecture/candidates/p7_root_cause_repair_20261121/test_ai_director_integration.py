import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = Path(__file__).with_name("ai_director_team_p7_rca_candidate.py")

class P7RcaDirectorIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT))
        spec = importlib.util.spec_from_file_location("ai_director_team_p7_rca_candidate_test", MODULE_PATH)
        cls.module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.module
        spec.loader.exec_module(cls.module)

    def test_camera_coverage_is_in_cinematographer_and_repair_whitelists(self):
        self.assertIn("camera_coverage", self.module.SHOT_FIELDS["cinematographer"])
        self.assertIn("camera_coverage", self.module.SHOT_FIELDS["continuity_supervisor"])
        self.assertIn("camera_coverage", self.module.REPAIR_FIELDS)

    def test_storyboard_cinematographer_and_repair_schemas_include_full_contract(self):
        roles = self.module.ROLE_OUTPUTS
        schemas = {
            "storyboard_director": json.loads(roles["storyboard_director"])["plan"]["shots"][0]["camera_coverage"],
            "continuity_supervisor": json.loads(roles["continuity_supervisor"])["shots"][0]["camera_coverage"],
            "cinematographer": json.loads(roles["cinematographer"])["shots"][0]["camera_coverage"],
            "repair_director": json.loads(roles["repair_director"])["shot_updates"][0]["updates"]["camera_coverage"],
        }
        required = {"visible_zone_ids", "visible_actor_ids", "offscreen_actor_ids", "route_segments", "framing_priority", "geometry_note"}
        for role, contract in schemas.items():
            self.assertTrue(required.issubset(contract), role)

    def test_camera_and_state_contract_prompts_are_present(self):
        for role in ("storyboard_director", "continuity_supervisor", "cinematographer", "repair_director"):
            self.assertIn("geometry_note", self.module.ROLE_PROMPTS[role])
        for role in ("action_director", "continuity_supervisor", "repair_director"):
            self.assertIn("托住", self.module.ROLE_PROMPTS[role])

    def test_independent_reviewers_check_camera_coverage_evidence(self):
        for role in ("continuity_reviewer", "cinematography_reviewer", "video_feasibility_reviewer"):
            self.assertIn("camera_coverage", self.module.ROLE_PROMPTS[role], role)

if __name__ == "__main__":
    unittest.main()
