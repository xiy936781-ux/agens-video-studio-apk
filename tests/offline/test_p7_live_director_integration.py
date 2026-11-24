from __future__ import annotations
import copy
import json
import unittest

import director_ai2_candidate.ai_director_team as director
from video_architecture.p7.roles import ACTION_DIRECTOR_PROMPT, CONTINUITY_SUPERVISOR_PROMPT


def _actor_state(tag):
    return {part:{"before":tag+"_before","during":tag+"_during","after":tag+"_after"}
            for part in ("left_hand","right_hand","tools")}

def _action(i,start,end,actors):
    return {"beat_id":f"B{i}","start_seconds":start,"end_seconds":end,
            "subject":"、".join(actors) or "环境","action":f"原子动作{i}","object":"道具",
            "visible_result":f"结果{i}","world_state_delta":f"状态{i}",
            "participant_ids":actors,
            "hand_tool_state":{"participants":{a:_actor_state(f"{a}{i}") for a in actors}}}

def _plan(count=4):
    beats=[]
    for i in range(count):
        row=_action(i+1,10*i/count,10*(i+1)/count,["A"] if i%2==0 else ["A","B"])
        if beats:
            prior=beats[-1]["hand_tool_state"]["participants"]
            current=row["hand_tool_state"]["participants"]
            for actor in set(prior)&set(current):
                for part in ("left_hand","right_hand","tools"):
                    current[actor][part]["before"]=prior[actor][part]["after"]
        beats.append(row)
    return {"target_seconds":10,"segment_seconds":10,
      "characters":[{"id":"A","name":"A"},{"id":"B","name":"B"}],
      "shots":[{"shot_number":1,"duration_seconds":10,"action_beats":beats,
        "camera_move_type":"static","camera_movement":"固定机位，无推拉、无变焦",
        "camera_position":"入口斜前方","visual_prompt":"镜头静止",
        "scene_id":"SCENE","zone_id":"ZONE","route_from_previous":"起始镜头",
        "opening_state":"人物位于入口","closing_state":"人物位于柜台",
        "state_contract":{},"world_state_before":{},"world_state_after":{}}]}

class P7LiveDirectorIntegrationTests(unittest.TestCase):
    def test_role_policy_replaces_fixed_three_beat_and_full_cast_templates(self):
        self.assertIs(director.ROLE_PROMPTS["action_director"], ACTION_DIRECTOR_PROMPT)
        self.assertIs(director.ROLE_PROMPTS["continuity_supervisor"], CONTINUITY_SUPERVISOR_PROMPT)
        schema=json.loads(director.ROLE_OUTPUTS["action_director"])
        self.assertEqual(len(schema["shots"][0]["action_beats"]),1)
        sample=schema["shots"][0]["action_beats"][0]
        self.assertEqual(sample["participant_ids"],[])
        self.assertEqual(sample["hand_tool_state"],{"participants":{}})

    def test_active_scheduler_compiles_any_action_event_count(self):
        plan=_plan(7)
        result=director._sync_beat_schedule(copy.deepcopy(plan))
        shot=result["shots"][0]
        self.assertEqual(len(shot["action_steps"]),7)
        self.assertEqual(len(shot["beat_schedule"]),7)
        self.assertEqual(shot["beat_schedule"][-1]["end_seconds"],10)

    def test_active_gate_accepts_variable_participants_and_four_events(self):
        plan=_plan(4)
        director._sync_beat_schedule(plan)
        director._validate_action_state(plan,require_spatial=False)

    def test_active_gate_rejects_hands_break_but_does_not_reject_actor_entry(self):
        plan=_plan(4)
        plan["shots"][0]["action_beats"][1]["hand_tool_state"]["participants"]["A"]["left_hand"]["before"]="broken"
        director._sync_beat_schedule(plan)
        with self.assertRaises(director.AIDirectorError):
            director._validate_action_state(plan,require_spatial=False)

    def test_active_camera_parser_ignores_negation_and_rejects_positive_motion(self):
        plan=_plan(4)
        director._validate_camera_motion_semantics(plan)
        plan["shots"][0]["camera_movement"]="摄影机随后拉远"
        with self.assertRaises(director.AIDirectorError):
            director._validate_camera_motion_semantics(plan)

    def test_repair_loop_has_a_persisted_hard_two_round_limit(self):
        self.assertEqual(director.MAX_P7_REPAIR_ROUNDS,2)
        self.assertEqual(director.MAX_P7_REPAIR_ATTEMPTS_PER_SHOT,2)
        with open(director.__file__,encoding="utf-8") as handle:
            source=handle.read()
        self.assertIn('repair_rounds>=MAX_P7_REPAIR_ROUNDS',source)
        self.assertIn('_P7ConvergenceController.issue_fingerprint(combined)',source)
        self.assertIn('"fixed_repair_round_limit":MAX_P7_REPAIR_ROUNDS',source)

if __name__=="__main__": unittest.main()
