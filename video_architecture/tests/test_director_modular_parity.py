from __future__ import annotations
import ast
import json
import unittest
from pathlib import Path

import director_ai2_candidate.ai_director_team as active
import video_architecture.director as modular
from video_architecture.director import provider, validation, repairs, normalization
from video_architecture.p7.ir import adapt_legacy_plan
from video_architecture.p7.validate import validate_ir
from video_architecture.p7.compiler import compile_plan
from video_architecture.p7.roles import (
    ACTION_DIRECTOR_PROMPT, REPAIR_DIRECTOR_PROMPT, CONTINUITY_REVIEWER_PROMPT,
    STORYBOARD_DIRECTOR_PROMPT, ACTION_REVIEWER_PROMPT, CONTINUITY_SUPERVISOR_PROMPT,
)

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "video_architecture" / "director"
P7_PACKAGE = ROOT / "video_architecture" / "p7"


def _state(tag):
    return {part: {"before": tag+"_before", "during": tag+"_during", "after": tag+"_after"}
            for part in ("left_hand", "right_hand", "tools")}

def _beat(i, start, end, actors):
    return {"beat_id": f"B{i}", "start_seconds": start, "end_seconds": end,
            "subject": ",".join(actors) or "环境", "action": f"动作{i}", "object": "道具",
            "visible_result": f"结果{i}", "world_state_delta": f"状态{i}",
            "participant_ids": list(actors),
            "hand_tool_state": {"participants": {a: _state(f"{a}{i}") for a in actors}}}

def _plan(count=4, *, camera="static", movement="固定机位；没有任何推近或拉远。", dynamic=True):
    spans=[(10*i/count,10*(i+1)/count) for i in range(count)]
    beats=[]
    for i,(a,b) in enumerate(spans,1):
        actors=(['A'] if not dynamic or i%2 else ['A','B'])
        row=_beat(i,a,b,actors)
        if beats:
            before=beats[-1]["hand_tool_state"]["participants"]
            current=row["hand_tool_state"]["participants"]
            for actor in set(before)&set(current):
                for part in ("left_hand","right_hand","tools"):
                    current[actor][part]["before"]=before[actor][part]["after"]
        beats.append(row)
    return {"target_seconds":10,"segment_seconds":10,"project_id":"MODULAR-P7",
            "characters":[{"id":"A","name":"A"},{"id":"B","name":"B"}],
            "shots":[{"shot_number":1,"duration_seconds":10,"action_beats":beats,
              "action_steps":[x["action"] for x in beats],"beat_schedule":[],
              "camera_move_type":camera,"camera_movement":movement,
              "camera_position":"入口斜前方固定机位","visual_prompt":"镜头保持静止",
              "scene_id":"SCENE","zone_id":"ZONE","world_state_before":{},
              "world_state_after":{},"state_contract":{}}]}

class ModularDirectorParityTests(unittest.TestCase):
    def test_active_and_modular_role_prompts_share_p7_single_source(self):
        expected={"action_director":ACTION_DIRECTOR_PROMPT,
                  "repair_director":REPAIR_DIRECTOR_PROMPT,
                  "continuity_reviewer":CONTINUITY_REVIEWER_PROMPT,
                  "continuity_supervisor":CONTINUITY_SUPERVISOR_PROMPT,
                  "storyboard_director":STORYBOARD_DIRECTOR_PROMPT,
                  "action_reviewer":ACTION_REVIEWER_PROMPT}
        for name,value in expected.items():
            self.assertEqual(active.ROLE_PROMPTS[name],value,name+"/active")
            self.assertEqual(modular.ROLE_PROMPTS[name],value,name+"/modular")

    def test_action_steps_and_schedule_are_derived_not_repairable(self):
        self.assertNotIn("action_steps",active.REPAIR_FIELDS)
        self.assertNotIn("beat_schedule",active.REPAIR_FIELDS)
        self.assertNotIn("action_steps",modular.REPAIR_FIELDS)
        self.assertNotIn("beat_schedule",modular.REPAIR_FIELDS)
        self.assertNotIn("action_steps",active.SHOT_FIELDS["action_director"])
        self.assertNotIn("action_steps",modular.SHOT_FIELDS["action_director"])

    def test_variable_length_event_graph_compiles_through_both_packages(self):
        source=_plan(7)
        active_result=active._sync_beat_schedule(json.loads(json.dumps(source)))
        modular_result=normalization._sync_beat_schedule(json.loads(json.dumps(source)))
        a=active_result["shots"][0]; b=modular_result["shots"][0]
        self.assertEqual(len(a["action_steps"]),7)
        self.assertEqual(len(a["beat_schedule"]),7)
        self.assertEqual(a["action_steps"],b["action_steps"])
        self.assertEqual(a["beat_schedule"],b["beat_schedule"])

    def test_variable_participants_validate_in_active_modular_and_p7_core(self):
        source=_plan(4,dynamic=True)
        ir=adapt_legacy_plan(source)
        self.assertEqual([],validate_ir(ir,require_camera=False))
        active._validate_action_state(source,require_spatial=False)
        validation._validate_action_state(source,require_spatial=False)

    def test_shared_actor_state_discontinuity_blocks_in_every_entrypoint(self):
        source=_plan(4,dynamic=True)
        source["shots"][0]["action_beats"][1]["hand_tool_state"]["participants"]["A"]["left_hand"]["before"]="wrong"
        self.assertIn("p7.hands.discontinuity",{x["rule_id"] for x in validate_ir(adapt_legacy_plan(source),require_camera=False)})
        with self.assertRaises(active.AIDirectorError):
            active._validate_action_state(source,require_spatial=False)
        with self.assertRaises(modular.AIDirectorError):
            validation._validate_action_state(source,require_spatial=False)

    def test_camera_negations_are_not_motion_in_both_entrypoints(self):
        source=_plan(4,camera="static",movement="固定机位；没有任何推近或拉远。")
        active._validate_camera_motion_semantics(source)
        validation._validate_camera_motion_semantics(source)

    def test_positive_camera_motion_conflicts_with_static_in_both_entrypoints(self):
        source=_plan(4,camera="static",movement="摄影机缓慢拉远")
        with self.assertRaises(active.AIDirectorError):
            active._validate_camera_motion_semantics(source)
        with self.assertRaises(modular.AIDirectorError):
            validation._validate_camera_motion_semantics(source)

    def test_repair_preview_accepts_variable_atomic_action_count(self):
        source=_plan(3,dynamic=False)
        beats=source["shots"][0]["action_beats"]
        beats.append(_beat(4,7.5,10,['A']))
        beats[2]["end_seconds"]=7.5
        for part in ("left_hand","right_hand","tools"):
            beats[3]["hand_tool_state"]["participants"]["A"][part]["before"]=beats[2]["hand_tool_state"]["participants"]["A"][part]["after"]
        patch={"shot_updates":[{"shot_number":1,"updates":{"action_beats":beats,
               "state_contract":{},"world_state_before":{},"world_state_after":{}}}]}
        updated,applied=repairs._preview_repair_candidate(source,patch)
        self.assertEqual(len(updated["shots"][0]["action_steps"]),4)
        self.assertEqual(len(updated["shots"][0]["beat_schedule"]),4)
        self.assertEqual(len(applied),1)

    def test_compiler_is_compatible_with_legacy_plan_adapter(self):
        result=compile_plan(_plan(5))
        self.assertEqual(len(result["shots"][0]["action_steps"]),5)
        self.assertEqual(len(result["shots"][0]["beat_schedule"]),5)
        self.assertTrue(result["p7_compiler"]["action_beats_are_source_of_truth"])

    def test_provider_boundary_uses_only_injected_function(self):
        response_value={"verdict":"pass","score":93,"summary":"ok","issues":[]}
        calls=[]
        def fake_call(method,endpoint,token,payload,timeout=0):
            calls.append((method,endpoint,token,payload,timeout))
            return 200,{"choices":[{"finish_reason":"stop","message":{"content":json.dumps(response_value)}}]}
        result=provider._call_role("story_reviewer",{"project":"test"},"fake-token",fake_call)
        self.assertEqual(result,response_value)
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][0],"POST")
        self.assertEqual(calls[0][1],modular.ENDPOINT)
        self.assertEqual(calls[0][2],"fake-token")
        self.assertEqual(calls[0][3]["model"],modular.TEXT_MODEL)

    def test_invalid_duration_rejected_before_any_model_call(self):
        calls=[]
        def fake_call(*args,**kwargs):
            calls.append(args); raise AssertionError("provider must not be called")
        with self.assertRaises(modular.AIDirectorError):
            modular.run_ai_director("test",45,"agnes-video-2.5","fake",fake_call)
        self.assertEqual(calls,[])

    def test_internal_module_dependency_graph_is_acyclic(self):
        graph={}
        for path in PACKAGE.glob("*.py"):
            if path.name=="__init__.py": continue
            tree=ast.parse(path.read_text(encoding="utf-8")); deps=set()
            for node in tree.body:
                if isinstance(node,ast.ImportFrom) and node.level==1 and node.module:
                    deps.add(node.module)
            graph[path.stem]=deps
        visiting,visited=set(),set()
        def visit(name):
            if name in visiting: raise AssertionError("module_dependency_cycle:"+name)
            if name in visited: return
            visiting.add(name)
            for dep in graph.get(name,()):
                if dep in graph: visit(dep)
            visiting.remove(name); visited.add(name)
        for name in graph: visit(name)

    def test_modular_modules_do_not_import_production_server_or_legacy_implementation(self):
        for path in PACKAGE.glob("*.py"):
            source=path.read_text(encoding="utf-8")
            self.assertNotIn("import server",source)
            self.assertNotIn("from server",source)
            self.assertNotIn("director_ai2_candidate",source)

if __name__=="__main__": unittest.main()
