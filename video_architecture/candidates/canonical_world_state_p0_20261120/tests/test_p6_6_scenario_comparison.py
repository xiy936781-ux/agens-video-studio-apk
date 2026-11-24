from __future__ import annotations
import copy, hashlib, json, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from offline_pipeline_p6_6 import run_scenario_p6_6
from scenario_variants_p6_6 import VARIANTS
TASKS = ROOT.parents[2] / "data/ai_director_tasks"

def task_plan(task_id):
    path = TASKS / f"{task_id}.json"; raw_bytes = path.read_bytes(); raw = json.loads(raw_bytes)
    return path, raw_bytes, raw, raw["resume_state"]["plan"]

def assert_all_stages_pass(test, out):
    stages = out["stages"]
    test.assertEqual(out["status"], "pass")
    for key in ("P0_facts_and_world_state", "P1_legacy_mapping", "P4_cross_shot_continuity"):
        test.assertEqual(stages[key]["status"], "pass", (key, stages[key]))
    test.assertIn(stages["P2_atomic_repair"]["status"], ("not_requested", "pass"))
    test.assertIn(stages["P3_physical_feasibility"]["status"], ("not_applicable_no_tool_use", "pass"))
    test.assertEqual(out["repair_plan_validation"]["status"], "pass")
    test.assertEqual(out["repair_plan_package"]["status"], "no_repair_needed")
    test.assertFalse(out["auto_apply"]); test.assertFalse(out["production_write"])

class P6_6ScenarioComparisonTests(unittest.TestCase):
    def test_walk_strategy_a_movement_in_shot3_passes(self):
        path, raw_bytes, raw, plan = task_plan("c7b6d84f966344779098c9f205b71693")
        before = copy.deepcopy(plan); digest = hashlib.sha256(raw_bytes).hexdigest()
        out = run_scenario_p6_6(plan, raw["input"]["prompt"], "walk_shot3", task_id=raw["task_id"], source_file_sha256=digest)
        assert_all_stages_pass(self, out)
        self.assertEqual(out["plan"]["shots"][2]["action_beats"][0]["start_seconds"], 0)
        self.assertEqual(out["plan"]["shots"][1]["zone_id"], "ZONE_COUNTER")
        self.assertEqual(plan, before); self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def test_walk_strategy_b_wide_master_in_shot2_passes(self):
        path, raw_bytes, raw, plan = task_plan("c7b6d84f966344779098c9f205b71693")
        before = copy.deepcopy(plan); digest = hashlib.sha256(raw_bytes).hexdigest()
        out = run_scenario_p6_6(plan, raw["input"]["prompt"], "walk_shot2_wide_master", task_id=raw["task_id"], source_file_sha256=digest)
        assert_all_stages_pass(self, out)
        shot2 = out["plan"]["shots"][1]
        self.assertIn("中远景", shot2["framing"])
        self.assertEqual(shot2["action_beats"][0]["start_seconds"], 0)
        self.assertEqual(shot2["action_beats"][0]["end_seconds"], 3)
        self.assertNotIn("ZONE_BAR", shot2["route_from_previous"])
        self.assertEqual(plan, before); self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def test_pickup_strategy_a_explicit_pickup_at_shot2_start_passes(self):
        path, raw_bytes, raw, plan = task_plan("4018cfff7f324e4a8952e31aa4db1590")
        before = copy.deepcopy(plan); digest = hashlib.sha256(raw_bytes).hexdigest()
        out = run_scenario_p6_6(plan, raw["input"]["prompt"], "pickup_shot2_explicit", task_id=raw["task_id"], source_file_sha256=digest)
        assert_all_stages_pass(self, out)
        shot2 = out["plan"]["shots"][1]
        self.assertIn("端起", shot2["action_beats"][0]["action"])
        self.assertIn("空手", shot2["action_beats"][0]["hand_tool_state"]["participants"]["CHAR_002"]["tools"]["before"])
        self.assertEqual(plan, before); self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def test_pickup_strategy_b_explicit_pickup_at_shot1_end_passes(self):
        path, raw_bytes, raw, plan = task_plan("4018cfff7f324e4a8952e31aa4db1590")
        before = copy.deepcopy(plan); digest = hashlib.sha256(raw_bytes).hexdigest()
        out = run_scenario_p6_6(plan, raw["input"]["prompt"], "pickup_shot1_explicit", task_id=raw["task_id"], source_file_sha256=digest)
        assert_all_stages_pass(self, out)
        shot1 = out["plan"]["shots"][0]
        self.assertIn("拿起", shot1["action_beats"][2]["action"])
        self.assertIn("PROP_002", shot1["action_beats"][2]["object"])
        self.assertEqual(plan, before); self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def test_original_five_review_records_are_preserved_not_claimed_as_rerun(self):
        for tid, expected_passed, expected_total in (("c7b6d84f966344779098c9f205b71693", 2, 5), ("4018cfff7f324e4a8952e31aa4db1590", 1, 5)):
            _, _, raw, plan = task_plan(tid)
            gate = plan["ai_quality_gate"]
            self.assertEqual(gate["reviewers_passed"], expected_passed)
            self.assertEqual(gate["reviewers_total"], expected_total)
            self.assertEqual(len(plan["ai_director_team"]["history"][-1]["reviews"]), 5)

    def test_all_variant_builders_do_not_mutate_inputs(self):
        samples = {
          "walk_shot3": task_plan("c7b6d84f966344779098c9f205b71693")[3],
          "walk_shot2_wide_master": task_plan("c7b6d84f966344779098c9f205b71693")[3],
          "pickup_shot2_explicit": task_plan("4018cfff7f324e4a8952e31aa4db1590")[3],
          "pickup_shot1_explicit": task_plan("4018cfff7f324e4a8952e31aa4db1590")[3],
        }
        for name, builder in VARIANTS.items():
            source = samples[name]; before = copy.deepcopy(source); candidate = builder(source)
            self.assertNotEqual(candidate, source); self.assertEqual(source, before)

if __name__ == "__main__": unittest.main()
