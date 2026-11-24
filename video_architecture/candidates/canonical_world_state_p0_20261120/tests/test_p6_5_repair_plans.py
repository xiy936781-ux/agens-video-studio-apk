from __future__ import annotations
import copy, hashlib, json, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cross_shot_continuity_p6_4 import validate_cross_shot_continuity_p6_4
from repair_plan_builder_p6_5 import build_repair_plans_p6_5, validate_repair_package_p6_5
from offline_pipeline_p6_5 import run_legacy_plan_p6_5
TASKS = ROOT.parents[2] / "data/ai_director_tasks"

def read_task(task_id):
    path = TASKS / f"{task_id}.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    plan = raw["resume_state"]["plan"]
    return path, raw, plan

class P6_5RepairPlanTests(unittest.TestCase):
    def test_live_missing_walk_gets_narrow_manual_plan_and_no_mutation(self):
        path, raw, plan = read_task("c7b6d84f966344779098c9f205b71693")
        file_before = hashlib.sha256(path.read_bytes()).hexdigest(); plan_before = copy.deepcopy(plan)
        out = run_legacy_plan_p6_5(plan, raw["input"]["prompt"], task_id=raw["task_id"], source_file_sha256=file_before)
        package = out["repair_plan_package"]
        self.assertEqual(plan, plan_before); self.assertEqual(file_before, hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(out["stages"]["P4_cross_shot_continuity"]["status"], "blocked")
        self.assertEqual(package["issue_count"], 1); self.assertEqual(package["proposal_count"], 1)
        item = package["plans"][0]
        self.assertEqual(item["issue_code"], "continuity.cross_zone_move_not_visible")
        self.assertIn("shots[2].action_beats", item["field_scope"]["required_paths"])
        self.assertIn("shots[2].world_state_before.CHAR_001", item["field_scope"]["required_paths"])
        self.assertFalse(package["auto_apply"]); self.assertNotIn("change_preview", item)
        self.assertEqual(out["repair_plan_validation"]["status"], "pass")
        self.assertIn("时间预算", item["authoring_instruction"])

    def test_human_authored_sandbox_example_passes_p0_to_p4_without_touching_source(self):
        path, raw, source_plan = read_task("c7b6d84f966344779098c9f205b71693")
        source_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        plan = copy.deepcopy(source_plan)
        shot = plan["shots"][2]
        # Deliberately authored test-only example: not a recommendation or source-plan edit.
        shot["route_from_previous"] = "CHAR_001从入口区域（ZONE_ENTRY）沿店内通道走到吧台前方等待位置（ZONE_BAR），本镜头内完成步行到达后再接取咖啡杯。"
        shot["opening_state"] = "客人（CHAR_001）从入口区域（ZONE_ENTRY）沿通道走向吧台前方等待位置；店员（CHAR_002）在吧台内侧持杯等待。"
        shot["world_state_before"]["CHAR_001"] = "位于入口区域（ZONE_ENTRY），双手自然下垂空手，面向吧台。"
        shot["state_contract"]["character_start"] = "CHAR_001从入口区域（ZONE_ENTRY）开始本镜头走位，尚未到达吧台前方等待位置。"
        shot["state_contract"]["cut_in_anchor"] = "CHAR_001位于入口区域（ZONE_ENTRY），店员在吧台内侧持杯等待。"
        hand = {"before": "自然垂放空手", "during": "自然摆臂行走", "after": "自然垂放空手"}
        tools = {"before": "无工具", "during": "无工具", "after": "无工具"}
        movement = {"start_seconds": 0, "end_seconds": 3, "subject": "避雨客人（CHAR_001）",
          "action": "从入口区域（ZONE_ENTRY）沿店内通道走到吧台前方等待位置（ZONE_BAR）并停步", "object": "无",
          "visible_result": "CHAR_001从入口走到吧台前方并停步，双手仍为空",
          "world_state_delta": "CHAR_001从ZONE_ENTRY移动至ZONE_BAR前方等待位置", "participant_ids": ["CHAR_001"],
          "hand_tool_state": {"participants": {"CHAR_001": {"left_hand": copy.deepcopy(hand), "right_hand": copy.deepcopy(hand), "tools": copy.deepcopy(tools)}}}}
        shot["action_beats"] = [movement] + [copy.deepcopy(x) for x in shot["action_beats"]]
        for beat, (start, end) in zip(shot["action_beats"][1:], [(3, 5), (5, 7), (7, 10)]):
            beat["start_seconds"], beat["end_seconds"] = start, end
        shot["action_steps"] = ["客人（CHAR_001）从入口沿店内通道走到吧台前方等待位置并停步。", "客人伸手接杯，店员松手完成交接。", "客人捧杯至胸前，热气清晰升起。", "客人点头致谢，店员回应平静微笑。"]
        shot["beat_schedule"] = [{"start_seconds": a, "end_seconds": b, "action": text} for (a, b), text in zip([(0, 3), (3, 5), (5, 7), (7, 10)], shot["action_steps"])]
        shot["visual_prompt"] = "离线人工示例。0-3秒：客人从入口区（ZONE_ENTRY）沿通道走到吧台前方等待位置（ZONE_BAR）并停步；3-5秒：客人接住店员递出的咖啡杯并完成交接；5-7秒：客人把杯子捧至胸前；7-10秒：客人点头致谢。"
        out = run_legacy_plan_p6_5(plan, raw["input"]["prompt"], task_id=raw["task_id"], source_file_sha256=source_digest,
          p3_policy={"schema_version": 1, "require_reachability": True, "require_tool_path": True, "require_timing": False}, require_p3=True)
        self.assertEqual(out["status"], "pass")
        self.assertEqual(out["stages"]["P0_facts_and_world_state"]["status"], "pass")
        self.assertEqual(out["stages"]["P1_legacy_mapping"]["status"], "pass")
        self.assertEqual(out["stages"]["P2_atomic_repair"]["status"], "not_requested")
        self.assertEqual(out["stages"]["P3_physical_feasibility"]["status"], "not_applicable_no_tool_use")
        self.assertEqual(out["stages"]["P4_cross_shot_continuity"]["status"], "pass")
        self.assertEqual(out["repair_plan_package"]["status"], "no_repair_needed")
        self.assertEqual(out["repair_plan_validation"]["status"], "pass")
        self.assertEqual(source_plan, raw["resume_state"]["plan"])
        self.assertEqual(source_digest, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_hidden_pickup_sample_gets_specific_beat_scope(self):
        path, raw, plan = read_task("4018cfff7f324e4a8952e31aa4db1590")
        digest = hashlib.sha256(path.read_bytes()).hexdigest(); before = copy.deepcopy(plan)
        p4 = validate_cross_shot_continuity_p6_4(plan)
        package = build_repair_plans_p6_5(plan, p4, task_id=raw["task_id"], source_file_sha256=digest)
        self.assertEqual(plan, before)
        self.assertEqual([x["code"] for x in p4["issues"]], ["continuity.prop_pickup_without_visible_contact"])
        item = package["plans"][0]
        self.assertIn("shots[0].action_beats[2].action", item["field_scope"]["required_paths"])
        self.assertIn("shots[0].action_beats[2].hand_tool_state", item["field_scope"]["optional_paths"])
        self.assertEqual(item["status"], "awaiting_director_authored_content")

    def test_exact_copy_is_explicit_preview_and_still_not_applied(self):
        state1 = {"left_hand": {"before": "空手", "after": "手自然垂放空手"}}
        state2 = {"left_hand": {"before": "双手自然下垂空手", "after": "双手自然下垂空手"}}
        plan = {"characters": [{"id": "CHAR_001", "name": "客人"}], "shots": [
          {"shot_number": 1, "action_beats": [{"participant_ids": ["CHAR_001"], "hand_tool_state": {"participants": {"CHAR_001": state1}}}]},
          {"shot_number": 2, "action_beats": [{"participant_ids": ["CHAR_001"], "hand_tool_state": {"participants": {"CHAR_001": state2}}}]}
        ]}
        before = copy.deepcopy(plan); p4 = validate_cross_shot_continuity_p6_4(plan)
        package = build_repair_plans_p6_5(plan, p4)
        self.assertTrue(p4["proposals"]); item = package["plans"][0]
        self.assertEqual(item["change_preview"]["operation"], "replace_exact_value")
        self.assertEqual(item["change_preview"]["expected_current_value"], "双手自然下垂空手")
        self.assertEqual(item["change_preview"]["proposed_value"], "手自然垂放空手")
        self.assertEqual(plan, before); self.assertEqual(item["execution_mode"], "proposal_only_no_auto_apply")

    def test_scope_and_auto_apply_tampering_fail_closed(self):
        _, raw, plan = read_task("c7b6d84f966344779098c9f205b71693")
        package = build_repair_plans_p6_5(plan, validate_cross_shot_continuity_p6_4(plan), task_id=raw["task_id"])
        self.assertEqual(validate_repair_package_p6_5(package, plan)["status"], "pass")
        bad = copy.deepcopy(package); bad["plans"][0]["field_scope"]["required_paths"].append("task.state")
        bad["plans"][0]["change_preview"] = {"path": "task.state", "proposed_value": "passed"}
        self.assertEqual(validate_repair_package_p6_5(bad, plan)["status"], "blocked")
        bad2 = copy.deepcopy(package); bad2["auto_apply"] = True
        self.assertEqual(validate_repair_package_p6_5(bad2, plan)["status"], "blocked")
        bad3 = copy.deepcopy(package); bad3["plans"][0]["evidence"]["shot"] = 2
        self.assertEqual(validate_repair_package_p6_5(bad3, plan)["status"], "blocked")

    def test_stale_source_plan_hash_rejected(self):
        _, raw, plan = read_task("c7b6d84f966344779098c9f205b71693")
        package = build_repair_plans_p6_5(plan, validate_cross_shot_continuity_p6_4(plan), task_id=raw["task_id"])
        changed = copy.deepcopy(plan); changed["title"] = "stale"
        self.assertEqual(validate_repair_package_p6_5(package, changed)["status"], "blocked")

if __name__ == "__main__": unittest.main()
