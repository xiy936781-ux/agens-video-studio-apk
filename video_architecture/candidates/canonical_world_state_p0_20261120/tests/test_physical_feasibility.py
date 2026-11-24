from __future__ import annotations
import copy, json, unittest
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from physical_feasibility import validate_physical_feasibility
from rule_adapter import canonical_world_state_rule
F = json.loads((ROOT / "fixtures/carpenter_sandpaper_world_state.json").read_text())
FACTS, BASE = F["canonical_facts"], F["beats"]
POLICY = {"schema_version": 1, "require_reachability": True, "require_tool_path": True, "require_timing": True}

def valid():
    b = copy.deepcopy(BASE)
    b[0]["physical"] = {"timing": {"duration_ms": 800, "provenance": {"source": "creative_brief"}}}
    b[1]["physical"] = {
      "reach_checks": [{"operation_index": 0, "actor_id": "CHAR_001", "hand": "right", "target_anchor_id": "EDGE_A", "status": "reachable", "basis": "measured", "coordinate_frame_id": "FRAME_CARPENTER", "target_distance_mm": 280, "max_reach_mm": 550, "evidence": "Measured wrist-to-target distance"}],
      "tool_paths": [{"operation_index": 0, "tool_id": "PROP_SANDPAPER", "actor_id": "CHAR_001", "hand": "right", "target_anchor_id": "EDGE_A", "nodes": ["LOC_WORKBENCH", "EDGE_A"], "clearance_status": "clear", "basis": "measured", "coordinate_frame_id": "FRAME_CARPENTER", "minimum_clearance_mm": 12, "required_clearance_mm": 5, "evidence": "Measured swept-volume clearance"}],
      "timing": {"duration_ms": 3000, "minimum_duration_ms": 1500, "provenance": {"source": "creative_brief"}}}
    b[2]["physical"] = {"timing": {"duration_ms": 500, "provenance": {"source": "creative_brief"}}}
    return b

class PhysicalFeasibilityTests(unittest.TestCase):
    def codes(self, b, p=POLICY): return {x["rule_id"] for x in validate_physical_feasibility(FACTS, b, p)}
    def test_measured_reach_path_timing_pass(self): self.assertEqual(validate_physical_feasibility(FACTS, valid(), POLICY), [])
    def test_missing_geometry_blocks(self):
        b=copy.deepcopy(BASE); b[1]["physical"]={"reach_checks":[{"operation_index":0,"actor_id":"CHAR_001","hand":"right","target_anchor_id":"EDGE_A","status":"unknown"}],"tool_paths":[{"operation_index":0,"tool_id":"PROP_SANDPAPER","actor_id":"CHAR_001","hand":"right","target_anchor_id":"EDGE_A","nodes":["LOC_WORKBENCH","EDGE_A"],"clearance_status":"unknown"}]}
        self.assertTrue({"physical.reachability_unknown","physical.tool_path_clearance_unknown"}.issubset(self.codes(b)))
    def test_reach_limit(self):
        b=valid(); b[1]["physical"]["reach_checks"][0]["target_distance_mm"]=700
        self.assertIn("physical.reach_limit_exceeded", self.codes(b))
    def test_tool_clearance_limit(self):
        b=valid(); b[1]["physical"]["tool_paths"][0]["minimum_clearance_mm"]=2
        self.assertIn("physical.tool_path_clearance_insufficient", self.codes(b))
    def test_path_ends_at_canonical_anchor(self):
        b=valid(); b[1]["physical"]["tool_paths"][0]["nodes"][-1]="LOC_TOOL_AREA"
        self.assertIn("physical.tool_path_nodes", self.codes(b))
    def test_unreachable_target_blocks(self):
        b=valid(); b[1]["physical"]["reach_checks"][0]["status"]="unreachable"
        self.assertIn("physical.target_unreachable", self.codes(b))
    def test_path_actor_tool_hand_target_match(self):
        b=valid(); b[1]["physical"]["tool_paths"][0]["tool_id"]="PROP_BOARD"
        self.assertIn("physical.tool_path_mismatch", self.codes(b))
    def test_touch_does_not_imply_grip(self):
        b=valid(); c={"actor_id":"CHAR_001","hand":"left","entity_id":"PROP_BOARD","relation":"touch","visible":True,"evidence":"Fingertips touch edge"}; b[1]["physical"]["contacts"]=[c]
        self.assertNotIn("physical.grip_contact_mismatch", self.codes(b)); c["relation"]="grip"
        self.assertIn("physical.grip_contact_mismatch", self.codes(b))
    def test_support_is_not_grip(self):
        b=valid(); b[1]["physical"]["contacts"]=[{"actor_id":"CHAR_001","hand":"left","entity_id":"PROP_BOARD","relation":"support","support_surface_id":"LOC_WORKBENCH","visible":True,"evidence":"Palm supports board on bench"}]
        self.assertNotIn("physical.support_not_grip", self.codes(b)); b[1]["state_before"]["actors"]["CHAR_001"]["hands"]["left"]="PROP_BOARD"
        self.assertIn("physical.support_not_grip", self.codes(b))
    def test_operation_minimum_duration(self):
        b=valid(); b[1]["operations"][0]["minimum_duration_ms"]=4000
        self.assertIn("physical.operation_time_budget", self.codes(b))
    def test_shot_budget_aggregates_duration(self):
        p=dict(POLICY,shot_budgets=[{"shot_id":"SHOT_002","max_duration_ms":2000,"provenance":{"source":"creative_brief"}}])
        self.assertIn("physical.shot_budget_exceeded", self.codes(valid(),p))
    def test_budget_requires_complete_timing(self):
        b=valid(); del b[1]["physical"]["timing"]; p=dict(POLICY,shot_budgets=[{"shot_id":"SHOT_002","max_duration_ms":8000,"provenance":{"source":"creative_brief"}}])
        self.assertIn("physical.shot_timing_incomplete", self.codes(b,p))
    def test_policy_version(self): self.assertIn("physical.policy_schema", self.codes(BASE,{"schema_version":2}))
    def test_path_origin_matches_actor_scene_location(self):
        b=valid(); b[1]["physical"]["tool_paths"][0]["nodes"][0]="LOC_TOOL_AREA"
        self.assertIn("physical.tool_path_origin_mismatch", self.codes(b))
    def test_p3_is_an_opt_in_shadow_extension(self):
        legacy={"extensions":{"ai_video_studio":{"canonical_world_state":{"canonical_facts":FACTS,"beats":BASE}}}}
        self.assertEqual(canonical_world_state_rule(legacy,{}), [])
        project={"extensions":{"ai_video_studio":{"canonical_world_state":{"canonical_facts":FACTS,"beats":valid(),"physical_feasibility":POLICY}}}}
        self.assertEqual(canonical_world_state_rule(project,{}), [])
        blocked={"extensions":{"ai_video_studio":{"canonical_world_state":{"canonical_facts":FACTS,"beats":BASE,"physical_feasibility":POLICY}}}}
        self.assertIn("physical.reach_check_missing", {x["rule_id"] for x in canonical_world_state_rule(blocked,{})})
    def test_explicit_p3_requirement_without_policy_blocks(self):
        project={"extensions":{"ai_video_studio":{"canonical_world_state":{"canonical_facts":FACTS,"beats":BASE,"require_physical_feasibility":True}}}}
        self.assertIn("physical.policy_missing", {x["rule_id"] for x in canonical_world_state_rule(project,{})})

if __name__ == "__main__": unittest.main(verbosity=2)
