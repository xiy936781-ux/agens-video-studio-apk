from __future__ import annotations
import copy
import unittest
from video_architecture.p7_root_cause_candidate_20261121.ir import adapt_legacy_plan
from video_architecture.p7_root_cause_candidate_20261121.validate import validate_ir
from video_architecture.p7_root_cause_candidate_20261121.compiler import compile_plan
from video_architecture.p7_root_cause_candidate_20261121.pipeline import run_p7
from video_architecture.p7_root_cause_candidate_20261121.convergence import ConvergenceController


def actor_state(tag):
    return {part: {"before": tag + "_before", "during": tag + "_during", "after": tag + "_after"}
            for part in ("left_hand", "right_hand", "tools")}

def beat(i, start, end, participants=None, action=None):
    participants = participants or []
    return {
        "beat_id": f"B{i}", "start_seconds": start, "end_seconds": end,
        "subject": ",".join(participants) or "环境", "action": action or f"执行动作{i}",
        "object": "场景对象", "visible_result": f"结果{i}", "world_state_delta": f"状态变化{i}",
        "participant_ids": participants,
        "hand_tool_state": {"participants": {x: actor_state(f"{x}_{i}") for x in participants}},
    }

def make_plan(beats=None, camera_type="static", movement="固定机位；全程无拉远、无变焦、无推近。", prompt="镜头固定，禁止拉远；人物从入口向前推进。"):
    beats = beats or [beat(1, 0, 4, ["A"]), beat(2, 4, 10, ["A"])]
    # Link the same actor's states across adjacent action events.
    previous = {}
    for row in beats:
        if not isinstance(row, dict):
            continue
        hand = row.get("hand_tool_state", {}).get("participants", {}) if isinstance(row.get("hand_tool_state"), dict) else {}
        for actor_id, actor in hand.items() if isinstance(hand, dict) else []:
            if actor_id in previous:
                for part in ("left_hand", "right_hand", "tools"):
                    actor[part]["before"] = previous[actor_id][part]["after"]
        for actor_id, actor in hand.items() if isinstance(hand, dict) else []:
            previous[actor_id] = copy.deepcopy(actor)
    return {
        "project_id": "P7-TEST", "target_seconds": 10, "segment_seconds": 10,
        "characters": [{"id": "A", "name": "A"}, {"id": "B", "name": "B"}],
        "shots": [{"shot_number": 1, "duration_seconds": 10, "action_beats": beats,
                   "action_steps": [x["action"] for x in beats],
                   "beat_schedule": [{"start_seconds": x.get("start_seconds"), "end_seconds": x.get("end_seconds"), "action": x.get("action", "")} for x in beats if "start_seconds" in x and "end_seconds" in x],
                   "camera_move_type": camera_type, "camera_position": "固定在入口斜前方",
                   "camera_movement": movement, "visual_prompt": prompt,
                   "scene_id": "SCENE", "zone_id": "ZONE", "camera_position": "固定在入口斜前方",
                   "route_from_previous": "起始镜头", "state_contract": {},
                   "world_state_before": {}, "world_state_after": {},
                   "camera_coverage": {"visible_zone_ids": ["ZONE"], "visible_actor_ids": ["A"], "offscreen_actor_ids": [],
                       "route_segments": [], "framing_priority": "balanced",
                       "geometry_note": "固定机位覆盖ZONE区域，人物无遮挡且主体尺度可辨。"}}],
    }

class P7PipelineTests(unittest.TestCase):
    def test_variable_action_counts_one_four_and_seven_are_valid(self):
        for count in (1, 4, 7):
            bounds = [round(10*i/count, 6) for i in range(count+1)]
            beats = [beat(i+1, bounds[i], bounds[i+1], ["A"]) for i in range(count)]
            issues = validate_ir(adapt_legacy_plan(make_plan(beats)))
            self.assertEqual([], issues, (count, issues))

    def test_participant_set_can_change_between_atomic_actions(self):
        beats = [beat(1, 0, 3, ["A"]), beat(2, 3, 7, ["A", "B"]), beat(3, 7, 10, ["B"])]
        # Only the same actor's state needs to carry across the adjacent events.
        beats[1]["hand_tool_state"]["participants"]["A"] = copy.deepcopy(beats[0]["hand_tool_state"]["participants"]["A"])
        beats[2]["hand_tool_state"]["participants"]["B"] = copy.deepcopy(beats[1]["hand_tool_state"]["participants"]["B"])
        issues = validate_ir(adapt_legacy_plan(make_plan(beats)))
        self.assertFalse([x for x in issues if x["rule_id"] == "p7.participants.shape"])
        self.assertFalse([x for x in issues if x["rule_id"] == "p7.hands.discontinuity"])

    def test_shared_actor_hand_discontinuity_is_blocked(self):
        beats = [beat(1, 0, 5, ["A"]), beat(2, 5, 10, ["A"])]
        plan = make_plan(beats)
        plan["shots"][0]["action_beats"][1]["hand_tool_state"]["participants"]["A"]["left_hand"]["before"] = "broken_state"
        issues = validate_ir(adapt_legacy_plan(plan))
        self.assertIn("p7.hands.discontinuity", {x["rule_id"] for x in issues})

    def test_timeline_gap_and_overlap_are_blocked(self):
        for second_start in (4.2, 3.8):
            beats = [beat(1, 0, 4, ["A"]), beat(2, second_start, 10, ["A"])]
            issues = validate_ir(adapt_legacy_plan(make_plan(beats)))
            self.assertIn("p7.timeline.gap_overlap", {x["rule_id"] for x in issues})

    def test_missing_timing_is_not_guessed(self):
        plan = make_plan([{"action": "完成一个动作"}])
        ir = adapt_legacy_plan(plan)
        self.assertIsNone(ir["shots"][0]["actions"][0]["start_seconds"])
        self.assertIn("p7.timeline.missing_time", {x["rule_id"] for x in validate_ir(ir)})

    def test_negative_camera_motion_phrases_do_not_conflict_with_static(self):
        for movement, prompt in (
            ("固定机位；无拉远、无变焦", "镜头固定，不推近、不横移"),
            ("静态构图，没有任何推近或拉远", "禁止摄影机跟拍，人物自行向前走"),
        ):
            issues = validate_ir(adapt_legacy_plan(make_plan(camera_type="static", movement=movement, prompt=prompt)))
            self.assertNotIn("p7.camera.conflict", {x["rule_id"] for x in issues})

    def test_coordinated_negation_does_not_turn_static_camera_motion_positive(self):
        plan = make_plan(camera_type="static", movement="固定中远景机位，无摇移、推拉或变焦。", prompt="固定中远景，禁止摄影机运动。")
        self.assertNotIn("p7.camera.conflict", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_high_confidence_hand_state_aliases_are_canonicalized(self):
        plan = make_plan([beat(1, 0, 5, ["A"]), beat(2, 5, 10, ["A"])])
        rows = plan["shots"][0]["action_beats"]
        rows[0]["hand_tool_state"]["participants"]["A"]["right_hand"]["after"] = "扶住杯身右侧"
        rows[1]["hand_tool_state"]["participants"]["A"]["right_hand"]["before"] = "托住杯身右侧"
        self.assertNotIn("p7.hands.discontinuity", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_real_hand_state_contradictions_remain_blocked(self):
        plan = make_plan([beat(1, 0, 5, ["A"]), beat(2, 5, 10, ["A"])])
        rows = plan["shots"][0]["action_beats"]
        rows[0]["hand_tool_state"]["participants"]["A"]["left_hand"]["after"] = "指尖接触杯身"
        rows[1]["hand_tool_state"]["participants"]["A"]["left_hand"]["before"] = "自然垂放身侧"
        self.assertIn("p7.hands.discontinuity", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_camera_coverage_is_required_and_route_endpoints_must_be_visible(self):
        plan = make_plan(); plan["shots"][0].pop("camera_coverage")
        self.assertIn("p7.camera.coverage_required", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})
        plan = make_plan()
        plan["shots"][0]["camera_coverage"]["route_segments"] = [{"actor_id":"A", "from_zone_id":"ENTRY", "to_zone_id":"ZONE", "visibility":"continuous", "beat_ids":["B1"]}]
        self.assertIn("p7.camera.coverage_route_not_visible", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_camera_coverage_explicitly_accounts_for_offscreen_participants(self):
        plan=make_plan(); plan["shots"][0]["camera_coverage"]["visible_actor_ids"]=[]
        issues=validate_ir(adapt_legacy_plan(plan))
        self.assertIn("p7.camera.coverage_actor_missing",{x["rule_id"] for x in issues})
        plan["shots"][0]["camera_coverage"]["offscreen_actor_ids"]=["A"]
        issues=validate_ir(adapt_legacy_plan(plan))
        self.assertNotIn("p7.camera.coverage_actor_missing",{x["rule_id"] for x in issues})

    def test_explicit_character_movement_requires_camera_route_coverage(self):
        plan=make_plan([beat(1,0,10,["A"],"A从入口步行至柜台并停下")])
        codes={x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))}
        self.assertIn("p7.camera.coverage_route_missing",codes)

    def test_valid_camera_route_contract_covers_both_zones_and_actor(self):
        plan=make_plan([beat(1,0,10,["A"],"A从入口步行至柜台并停下")])
        coverage=plan["shots"][0]["camera_coverage"]
        coverage["visible_zone_ids"]=["ENTRY","ZONE"]
        coverage["route_segments"]=[{"actor_id":"A","from_zone_id":"ENTRY","to_zone_id":"ZONE","visibility":"continuous","beat_ids":["B1"]}]
        codes={x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))}
        self.assertNotIn("p7.camera.coverage_route_missing",codes)
        self.assertNotIn("p7.camera.coverage_route_not_visible",codes)

    def test_positive_correction_after_negated_camera_clause_is_still_detected(self):
        plan=make_plan(camera_type="static",movement="不拉远，但镜头随后推进。",prompt="人物静止")
        self.assertIn("p7.camera.conflict",{x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_positive_camera_motion_conflicts_with_static(self):
        plan = make_plan(camera_type="static", movement="镜头随后缓慢拉远", prompt="人物站立")
        self.assertIn("p7.camera.conflict", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_actor_motion_is_not_camera_motion(self):
        plan = make_plan(camera_type="static", movement="固定机位", prompt="人物从入口向前推进并走到柜台")
        self.assertNotIn("p7.camera.conflict", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_camera_move_type_mismatch_is_blocked(self):
        plan = make_plan(camera_type="pan_left", movement="镜头缓慢推近", prompt="人物站立")
        self.assertIn("p7.camera.motion_type_mismatch", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_moving_camera_conflicts_with_static_prompt_claim(self):
        plan = make_plan(camera_type="pull_out", movement="镜头缓慢拉远", prompt="镜头固定，人物走向远处")
        self.assertIn("p7.camera.static_conflict", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_cross_shot_shared_actor_state_must_carry(self):
        first = make_plan([beat(1, 0, 10, ["A"])])
        second = make_plan([beat(1, 0, 10, ["A"])])
        first["shots"][0]["shot_number"] = 1
        second["shots"][0]["shot_number"] = 2
        second["shots"][0]["shot_id"] = "shot-02"
        second["shots"][0]["scene_id"] = "SCENE"
        second["shots"][0]["zone_id"] = "ZONE_COUNTER"
        second["shots"][0]["route_from_previous"] = "人物由入口走到柜台"
        first_after = first["shots"][0]["action_beats"][0]["hand_tool_state"]["participants"]["A"]
        second_before = second["shots"][0]["action_beats"][0]["hand_tool_state"]["participants"]["A"]
        second_before["left_hand"]["before"] = "not_the_previous_after"
        plan = {**first, "shots": [first["shots"][0], second["shots"][0]]}
        issues = validate_ir(adapt_legacy_plan(plan))
        self.assertIn("p7.hands.cross_shot_discontinuity", {x["rule_id"] for x in issues})

    def test_camera_type_is_structured_and_fail_closed(self):
        plan = make_plan(camera_type="handheld")
        self.assertIn("p7.camera.type", {x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_identical_entity_registry_rows_are_canonicalized_but_conflicts_block(self):
        plan=make_plan()
        record={"id":"PROP_001","type":"prop"}
        plan["entity_registry"]=[record,dict(record)]
        ir=adapt_legacy_plan(plan)
        self.assertEqual(len(ir["entity_registry"]),1)
        self.assertNotIn("p7.entity.duplicate",{x["rule_id"] for x in validate_ir(ir)})
        plan["entity_registry"]=[record,{"id":"PROP_001","type":"character"}]
        self.assertIn("p7.entity.duplicate",{x["rule_id"] for x in validate_ir(adapt_legacy_plan(plan))})

    def test_compiler_derives_action_steps_and_schedule_from_beats(self):
        beats = [beat(1, 0, 2, ["A"], "伸手"), beat(2, 2, 6, ["A"], "抓住"), beat(3, 6, 10, ["A"], "松手")]
        plan = make_plan(beats)
        plan["action_steps"] = ["旧副本1", "旧副本2", "旧副本3"]
        compiled = compile_plan(plan)
        shot = compiled["shots"][0]
        self.assertEqual(shot["action_steps"], ["伸手", "抓住", "松手"])
        self.assertEqual(len(shot["beat_schedule"]), 3)
        self.assertEqual([x["start_seconds"] for x in shot["beat_schedule"]], [0, 2, 6])
        self.assertEqual(shot["camera_coverage"], plan["shots"][0]["camera_coverage"])
        self.assertTrue(compiled["p7_compiler"]["action_beats_are_source_of_truth"])

    def test_compiler_is_idempotent(self):
        plan = make_plan()
        once = compile_plan(plan)
        twice = compile_plan(once)
        self.assertEqual(once["shots"], twice["shots"])

    def test_pipeline_never_mutates_source_and_no_provider_side_effects(self):
        plan = make_plan()
        before = copy.deepcopy(plan)
        result = run_p7(plan)
        self.assertEqual(plan, before)
        self.assertTrue(result["source_unchanged"])
        self.assertEqual(result["provider_calls"], 0)
        self.assertEqual(result["vision_calls"], 0)
        self.assertEqual(result["video_calls"], 0)
        self.assertEqual(result["persistent_writes"], 0)
        self.assertEqual(result["five_review_calls"], 0)
        self.assertEqual(result["status"], "ready_for_independent_review")

    def test_convergence_is_bounded_and_never_claims_success_on_no_progress(self):
        candidate = {"v": 0}
        def validate(x): return [] if x["v"] else [{"rule_id": "x", "field_path": "v", "severity": "block"}]
        same = ConvergenceController(max_rounds=2).run(candidate, validate, lambda x, issues, n: x)
        self.assertEqual(same["status"], "needs_review")
        self.assertEqual(same["stop_reason"], "no_progress")
        self.assertEqual(same["repair_calls"], 1)
        fixed = ConvergenceController(max_rounds=2).run(candidate, validate, lambda x, issues, n: {"v": 1})
        self.assertEqual(fixed["status"], "converged")
        self.assertEqual(fixed["repair_calls"], 1)

    def test_convergence_max_rounds_is_hard_bounded(self):
        with self.assertRaises(ValueError):
            ConvergenceController(max_rounds=4)

if __name__ == "__main__":
    unittest.main()
