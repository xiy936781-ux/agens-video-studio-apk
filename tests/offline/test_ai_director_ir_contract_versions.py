from __future__ import annotations
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import ai_director_task_store as store
import server

def valid_v2_plan():
    hand = {key: {"before": "自然状态", "during": "自然状态", "after": "自然状态"} for key in ("left_hand", "right_hand", "tools")}
    return {"project_id":"contract-v2-test", "target_seconds":10, "segment_seconds":10,
      "characters":[{"id":"A", "name":"测试角色"}], "shots":[{
        "shot_number":1,"shot_id":"shot-01","duration_seconds":10,
        "action_beats":[{"beat_id":"B1","start_seconds":0,"end_seconds":10,"subject":"A","action":"A保持站立并观察场景","object":"场景","visible_result":"A保持稳定站姿","world_state_delta":"位置不变","participant_ids":["A"],"hand_tool_state":{"participants":{"A":copy.deepcopy(hand)}},"presence_events":[],"operations":[]}],
        "scene_id":"SCENE","zone_id":"ZONE","route_from_previous":"起始镜头","state_contract":{},"world_state_before":{},"world_state_after":{},
        "camera_move_type":"static","camera_position":"人物正前方固定机位","camera_movement":"固定机位，全程无运镜","framing":"中景","composition":"人物居中，背景简洁","visual_prompt":"镜头固定，人物站立。",
        "camera_coverage":{"visible_zone_ids":["ZONE"],"visible_actor_ids":["A"],"offscreen_actor_ids":[],"route_segments":[],"framing_priority":"balanced","geometry_note":"摄影机在人物正前方，完整覆盖ZONE，人物无明显遮挡且主体尺度清晰。"}
      }]}

class AIDirectorContractVersionTests(unittest.TestCase):
    def setUp(self): self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()

    def test_task_store_tags_v2_and_legacy_defaults_to_v1(self):
        v1=store.create_task(self.root,"owner","brief v1",30,"agnes-video-2.5-flash",now=100)
        v2=store.create_task(self.root,"owner","brief v2",30,"agnes-video-2.5-flash",now=101,director_ir_contract_version=2)
        self.assertEqual(store.get_task(self.root,v1["task_id"],"owner")["director_ir_contract_version"],1)
        self.assertEqual(store.get_task(self.root,v2["task_id"],"owner")["director_ir_contract_version"],2)
        self.assertEqual(store.claim_next_task(self.root)["director_ir_contract_version"],1)

    def test_legacy_task_without_version_field_is_always_v1(self):
        created=store.create_task(self.root,"owner","legacy",30,"agnes-video-2.5-flash")
        path=self.root/"ai_director_tasks"/(created["task_id"]+".json")
        record=json.loads(path.read_text()); record.pop("director_ir_contract_version",None); path.write_text(json.dumps(record))
        self.assertEqual(store.get_task(self.root,created["task_id"],"owner")["director_ir_contract_version"],1)

    def test_contract_version_is_part_of_v2_idempotency_identity(self):
        request_id="a"*32
        created=store.create_task(self.root,"owner","same",30,"agnes-video-2.5-flash",client_request_id=request_id,director_ir_contract_version=2)
        duplicate=store.create_task(self.root,"owner","same",30,"agnes-video-2.5-flash",client_request_id=request_id,director_ir_contract_version=2)
        self.assertEqual(created["task_id"],duplicate["task_id"])
        with self.assertRaises(store.TaskStoreError): store.create_task(self.root,"owner","same",30,"agnes-video-2.5-flash",client_request_id=request_id,director_ir_contract_version=1)

    def test_v1_idempotency_remains_compatible(self):
        request_id="b"*32
        first=store.create_task(self.root,"owner","same v1",30,"agnes-video-2.5-flash",client_request_id=request_id)
        again=store.create_task(self.root,"owner","same v1",30,"agnes-video-2.5-flash",client_request_id=request_id)
        self.assertEqual(first["task_id"],again["task_id"])
        self.assertTrue(again.get("existing"))

    def test_invalid_contract_version_is_rejected(self):
        for value in (0,3,True,"2",2.0):
            with self.assertRaises(store.TaskStoreError): store.create_task(self.root,"owner","brief",30,"agnes-video-2.5-flash",director_ir_contract_version=value)

    def test_v2_profile_is_applied_only_during_same_v1_planner_call(self):
        team=server.ai_director_team; original_prompts=dict(team.ROLE_PROMPTS); original_schemas=dict(team.ROLE_OUTPUTS); original_fields=team.SHOT_FIELDS; original_repairs=team.REPAIR_FIELDS
        sentinel={"plan":"same-v1-planner"}
        def fake_run(*args,**kwargs):
            self.assertIn("camera_coverage",team.ROLE_PROMPTS["cinematographer"])
            self.assertIn("camera_coverage",json.loads(team.ROLE_OUTPUTS["cinematographer"])["shots"][0])
            self.assertIn("camera_coverage",team.SHOT_FIELDS["cinematographer"])
            self.assertIn("camera_coverage",team.SHOT_FIELDS["continuity_supervisor"])
            for reviewer in ("continuity_reviewer", "cinematography_reviewer", "video_feasibility_reviewer"):
                self.assertIn("camera_coverage",team.ROLE_PROMPTS[reviewer])
            self.assertIn("camera_coverage",team.REPAIR_FIELDS)
            return sentinel
        with patch.object(team,"run_ai_director",side_effect=fake_run) as run:
            result=server._run_ai_director_for_contract("brief",30,"agnes-video-2.5-flash","token",lambda *a:None,contract_version=2)
        self.assertIs(result,sentinel); run.assert_called_once()
        self.assertEqual(team.ROLE_PROMPTS,original_prompts); self.assertEqual(team.ROLE_OUTPUTS,original_schemas)
        self.assertIs(team.SHOT_FIELDS,original_fields); self.assertIs(team.REPAIR_FIELDS,original_repairs)

    def test_new_task_contract_switch_defaults_to_v2_and_can_rollback_to_v1(self):
        with patch.object(server, "cfg", return_value={}):
            self.assertEqual(server._new_ai_director_ir_contract_version(), 2)
        with patch.object(server, "cfg", return_value={"ai_director_p7_v2_shadow_enabled": True}):
            self.assertEqual(server._new_ai_director_ir_contract_version(), 2)
        with patch.object(server, "cfg", return_value={"ai_director_p7_v2_shadow_enabled": False}):
            self.assertEqual(server._new_ai_director_ir_contract_version(), 1)

    def test_v2_profile_load_failure_falls_back_to_v1_planner(self):
        team=server.ai_director_team; sentinel={"plan":"safe-v1-fallback"}
        with patch.object(server, "_load_ai_director_v2_role_profile", side_effect=RuntimeError("missing candidate")), \
             patch.object(team, "run_ai_director", return_value=sentinel) as run:
            result=server._run_ai_director_for_contract("brief",30,"agnes-video-2.5-flash","token",lambda *a:None,contract_version=2)
        self.assertIs(result,sentinel); run.assert_called_once()
        self.assertEqual(server._AI_DIRECTOR_V2_PROFILE_LAST_STATUS,"v1_fallback")

    def test_v1_path_does_not_apply_v2_profile(self):
        team=server.ai_director_team; old=team.ROLE_PROMPTS["cinematographer"]; sentinel={"plan":"v1"}
        with patch.object(team,"run_ai_director",return_value=sentinel) as run:
            result=server._run_ai_director_for_contract("brief",30,"agnes-video-2.5-flash","token",lambda *a:None,contract_version=1)
        self.assertIs(result,sentinel); run.assert_called_once(); self.assertEqual(team.ROLE_PROMPTS["cinematographer"],old)

    def test_v2_shadow_is_read_only_and_appends_jsonl(self):
        target=self.root/"p7-v2-shadow.jsonl"; original=server._AI_DIRECTOR_P7_V2_SHADOW_FILE; server._AI_DIRECTOR_P7_V2_SHADOW_FILE=target
        plan=valid_v2_plan(); before=copy.deepcopy(plan)
        try: record=server._write_ai_director_p7_v2_shadow("task-v2-test",plan)
        finally: server._AI_DIRECTOR_P7_V2_SHADOW_FILE=original
        self.assertIsNotNone(record); self.assertEqual(record["status"],"ready_for_independent_review")
        self.assertEqual(record["mode"],"shadow_only"); self.assertEqual(record["shadow_provider_calls"],0); self.assertEqual(record["shadow_five_review_calls"],0)
        self.assertEqual(plan,before); self.assertEqual(len(target.read_text().splitlines()),1)
        self.assertEqual(json.loads(target.read_text().splitlines()[0])["task_id"],"task-v2-test")

    def test_shadow_explicitly_preserves_v1_delivery_authority(self):
        target=self.root/"p7-v2-shadow-authority.jsonl"; original=server._AI_DIRECTOR_P7_V2_SHADOW_FILE
        server._AI_DIRECTOR_P7_V2_SHADOW_FILE=target
        try: record=server._write_ai_director_p7_v2_shadow("task-v2-authority-test",valid_v2_plan())
        finally: server._AI_DIRECTOR_P7_V2_SHADOW_FILE=original
        self.assertEqual(record["delivery_gate_authority"],"p7_v1_ai_director_quality_gate")
        self.assertEqual(record["status"],"ready_for_independent_review")

if __name__ == "__main__": unittest.main()
