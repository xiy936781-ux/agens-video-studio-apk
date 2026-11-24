from __future__ import annotations
import copy,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from repair_transaction import (RepairTransactionError,apply_repair_transaction,
    make_document,make_patch,make_set_operation,digest)

STORY={"characters":[{"id":"CHAR_001","name":"木匠"}],
 "scene_bible":[{"scene_id":"SCENE_01","location":"木工室","zones":[{"zone_id":"ZONE_WORKTOP","description":"工作台区域","props_here":["木板","砂纸"]}]}],
 "visual_bible":{"props":[{"name":"木板","initial_state":"平放于工作台中央"},{"name":"砂纸","initial_state":"平放于工作台右侧"}]},
 "story_beats":[{"beat_id":"SB_01","action":"砂纸沿木板左侧短边打磨"}]}

def hs(before,after):return {"before":before,"during":after,"after":after}
def mkbeat(action,obj,left_before,left_after,right_before,right_after):
 return {"subject":"CHAR_001","action":action,"object":obj,"world_state_delta":action,"visible_result":action,
 "hand_tool_state":{"participants":{"CHAR_001":{"left_hand":hs(left_before,left_after),"right_hand":hs(right_before,right_after),"tools":{"before":"","during":"","after":""}}}}}

def synthetic_plan():
 return {"story_bible":copy.deepcopy(STORY),"characters":copy.deepcopy(STORY["characters"]),"shots":[
  {"shot_number":1,"shot_id":"shot_0001","visual_prompt":"固定机位，右手靠近砂纸准备抓取","action_steps":["右手拿起砂纸"],"action_beats":[mkbeat("右手拿起砂纸","砂纸","左手扶木板","左手扶木板","右手空闲","右手持砂纸")]},
  {"shot_number":2,"shot_id":"shot_0002","visual_prompt":"近景，右手沿木板右侧短边打磨","action_steps":["右手沿木板右侧短边打磨"],"state_contract":{"prop_start":"砂纸沿木板右侧短边准备打磨"},"action_beats":[mkbeat("右手将砂纸沿木板右侧短边缓慢打磨","木板短边","左手扶木板","左手扶木板","右手持砂纸","右手持砂纸")]}
 ]}

class RepairTransactionTests(unittest.TestCase):
 def setUp(self):
  self.plan=synthetic_plan();self.doc=make_document(self.plan,"用砂纸打磨木板短边")
  self.assertIn("legacy.target_side_lower_priority_conflict",{x["code"] for x in self.doc["mapping_diagnostics"]})
  self.assertEqual(self.doc["validation_issues"],[])
 def test_valid_atomic_patch_clears_semantic_conflict(self):
  ops=[make_set_operation(self.doc,2,"visual_prompt","近景，右手沿木板左侧短边打磨"),make_set_operation(self.doc,2,"action_steps/0","右手沿木板左侧短边打磨"),make_set_operation(self.doc,2,"state_contract/prop_start","砂纸沿木板左侧短边准备打磨"),make_set_operation(self.doc,2,"action_beats/0/action","右手将砂纸沿木板左侧短边缓慢打磨"),make_set_operation(self.doc,2,"action_beats/0/world_state_delta","右手沿木板左侧短边缓慢打磨"),make_set_operation(self.doc,2,"action_beats/0/visible_result","砂纸沿木板左侧短边完成打磨")]
  patch=make_patch(self.doc,ops,["legacy.target_side_lower_priority_conflict"])
  result=apply_repair_transaction(self.doc,patch)
  self.assertTrue(result["accepted"]);self.assertTrue(result["committed"])
  self.assertEqual(result["overall_shadow_status"],"pass")
  self.assertNotIn("legacy.target_side_lower_priority_conflict",result["after_issue_codes"])
  self.assertEqual(result["document"]["canonical_facts"],self.doc["canonical_facts"])
  self.assertEqual(self.doc["legacy_plan"]["shots"][1]["action_beats"][0]["action"],"右手将砂纸沿木板右侧短边缓慢打磨")
 def test_all_dependent_text_surfaces_must_be_repaired(self):
  ops=[make_set_operation(self.doc,2,"visual_prompt","近景，右手沿木板左侧短边打磨"),make_set_operation(self.doc,2,"action_beats/0/action","右手将砂纸沿木板左侧短边缓慢打磨"),make_set_operation(self.doc,2,"action_beats/0/world_state_delta","右手沿木板左侧短边缓慢打磨"),make_set_operation(self.doc,2,"action_beats/0/visible_result","砂纸沿木板左侧短边完成打磨")]
  result=apply_repair_transaction(self.doc,make_patch(self.doc,ops,["legacy.target_side_lower_priority_conflict"]))
  self.assertFalse(result["committed"]);self.assertEqual(result["reason"],"target_semantic_issues_remain")
  self.assertEqual(result["document"],self.doc)
 def test_partial_patch_rolls_back_if_target_conflict_remains(self):
  op=make_set_operation(self.doc,2,"action_beats/0/action","右手将砂纸沿木板左侧短边缓慢打磨")
  result=apply_repair_transaction(self.doc,make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]))
  self.assertFalse(result["accepted"]);self.assertFalse(result["committed"])
  self.assertEqual(result["reason"],"target_semantic_issues_remain")
  self.assertEqual(result["document"],self.doc)
 def test_failed_semantic_validation_rolls_back_even_when_text_changes(self):
  op=make_set_operation(self.doc,2,"action_beats/0/hand_tool_state/participants/CHAR_001/right_hand/after","右手悬停在砂纸上方，准备抓取")
  patch=make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"])
  # Also patch side wording, but the tool is no longer verifiably held during sanding.
  ops=[make_set_operation(self.doc,2,"visual_prompt","近景，右手沿木板左侧短边打磨"),make_set_operation(self.doc,2,"action_steps/0","右手沿木板左侧短边打磨"),make_set_operation(self.doc,2,"state_contract/prop_start","砂纸沿木板左侧短边准备打磨"),make_set_operation(self.doc,2,"action_beats/0/action","右手将砂纸沿木板左侧短边缓慢打磨"),make_set_operation(self.doc,2,"action_beats/0/world_state_delta","右手沿木板左侧短边缓慢打磨"),make_set_operation(self.doc,2,"action_beats/0/visible_result","砂纸沿木板左侧短边完成打磨"),op]
  result=apply_repair_transaction(self.doc,make_patch(self.doc,ops,["legacy.target_side_lower_priority_conflict"]))
  self.assertFalse(result["committed"]);self.assertEqual(result["reason"],"canonical_validation_failed")
  self.assertEqual(result["document"],self.doc)
 def test_fact_registry_is_not_writable(self):
  with self.assertRaisesRegex(RepairTransactionError,"patch_field_not_writable"):
   make_set_operation(self.doc,2,"story_bible/story_beats/0/action","改写故事事实")
 def test_world_state_snapshots_are_not_writable(self):
  with self.assertRaisesRegex(RepairTransactionError,"patch_field_not_writable"):
   make_set_operation(self.doc,2,"world_state_after/PROP_SANDPAPER/location_id","LOC_OTHER")
 def test_stale_patch_base_is_rejected(self):
  op=make_set_operation(self.doc,2,"visual_prompt","新描述")
  patch=make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]);patch["base_plan_sha256"]="0"*64
  with self.assertRaisesRegex(RepairTransactionError,"base_fingerprint_mismatch"):
   apply_repair_transaction(self.doc,patch)
 def test_stale_field_precondition_is_rejected(self):
  op=make_set_operation(self.doc,2,"visual_prompt","新描述");op["expected_before_sha256"]="0"*64
  with self.assertRaisesRegex(RepairTransactionError,"precondition_failed"):
   apply_repair_transaction(self.doc,make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]))
 def test_overlapping_or_duplicate_targets_are_rejected(self):
  op=make_set_operation(self.doc,2,"visual_prompt","新描述")
  with self.assertRaisesRegex(RepairTransactionError,"overlapping_patch_targets"):
   apply_repair_transaction(self.doc,make_patch(self.doc,[op,op],["legacy.target_side_lower_priority_conflict"]))
 def test_tampered_canonical_facts_are_rejected_before_patch(self):
  changed=copy.deepcopy(self.doc);changed["canonical_facts"]["anchors"][0]["side_in_frame"]="right"
  op=make_set_operation(self.doc,2,"visual_prompt","新描述")
  with self.assertRaisesRegex(RepairTransactionError,"canonical_fact_registry_mutated"):
   apply_repair_transaction(changed,make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]))
 def test_dependency_closure_includes_neighboring_cut(self):
  op=make_set_operation(self.doc,2,"action_beats/0/action","右手沿左侧打磨")
  result=apply_repair_transaction(self.doc,make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]))
  closure=result["dependency_closure"]
  self.assertEqual(closure["touched_shots"],[2]);self.assertEqual(closure["affected_shots"],[1,2])
  self.assertIn({"shot_number":1,"beat_index":0},closure["affected_beats"])
 def test_empty_or_unrelated_target_issue_is_rejected(self):
  op=make_set_operation(self.doc,2,"visual_prompt","新描述")
  with self.assertRaisesRegex(RepairTransactionError,"target_issue_not_present"):
   apply_repair_transaction(self.doc,make_patch(self.doc,[op],["world.actor_teleport"]))
 def test_only_text_patch_values_are_accepted(self):
  with self.assertRaisesRegex(RepairTransactionError,"value_must_be_text"):
   makeop=make_set_operation(self.doc,2,"visual_prompt","新描述");makeop["value"]={"rewrite":"all"}
   apply_repair_transaction(self.doc,make_patch(self.doc,[makeop],["legacy.target_side_lower_priority_conflict"]))
 def test_stale_document_plan_digest_is_rejected(self):
  changed=copy.deepcopy(self.doc);changed["legacy_plan"]["shots"][1]["visual_prompt"]="tampered"
  op=make_set_operation(self.doc,2,"visual_prompt","新描述")
  with self.assertRaisesRegex(RepairTransactionError,"stale_or_mutated"):
   apply_repair_transaction(changed,make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]))
 def test_source_prompt_fingerprint_is_immutable(self):
  changed=copy.deepcopy(self.doc);changed["source_prompt"]+="右侧短边"
  op=make_set_operation(self.doc,2,"visual_prompt","新描述")
  with self.assertRaisesRegex(RepairTransactionError,"source_prompt_fingerprint_mismatch"):
   apply_repair_transaction(changed,make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]))
 def test_derived_baseline_state_cannot_be_forged(self):
  changed=copy.deepcopy(self.doc);changed["mapping_diagnostics"]=[]
  op=make_set_operation(self.doc,2,"visual_prompt","新描述")
  with self.assertRaisesRegex(RepairTransactionError,"derived_baseline_state_tampered"):
   apply_repair_transaction(changed,make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]))
 def test_stable_shot_id_and_legacy_locator_must_match(self):
  op=make_set_operation(self.doc,2,"visual_prompt","新描述");op["target"]["shot_id"]="shot_0001"
  with self.assertRaisesRegex(RepairTransactionError,"stable_shot_id_legacy_locator_mismatch"):
   apply_repair_transaction(self.doc,make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]))
 def test_batch_preflight_rejects_second_stale_operation_without_mutation(self):
  first=make_set_operation(self.doc,2,"visual_prompt","近景，左短边打磨")
  second=make_set_operation(self.doc,2,"action_beats/0/action","左短边打磨");second["expected_before_sha256"]="0"*64
  with self.assertRaisesRegex(RepairTransactionError,"operation_1_precondition_failed"):
   apply_repair_transaction(self.doc,make_patch(self.doc,[first,second],["legacy.target_side_lower_priority_conflict"]))
  self.assertEqual(self.doc["legacy_plan"],self.plan)
 def test_patch_extra_keys_are_rejected(self):
  op=make_set_operation(self.doc,2,"visual_prompt","新描述");patch=make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]);patch["unsafe_override"]=True
  with self.assertRaisesRegex(RepairTransactionError,"patch_schema_invalid"):
   apply_repair_transaction(self.doc,patch)
 def test_operation_extra_keys_are_rejected(self):
  op=make_set_operation(self.doc,2,"visual_prompt","新描述");op["replace_world_state"]=True
  with self.assertRaisesRegex(RepairTransactionError,"strict_set"):
   apply_repair_transaction(self.doc,make_patch(self.doc,[op],["legacy.target_side_lower_priority_conflict"]))

if __name__=="__main__":unittest.main(verbosity=2)
