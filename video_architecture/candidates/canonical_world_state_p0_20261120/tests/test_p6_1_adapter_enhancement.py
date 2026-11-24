from __future__ import annotations
import copy,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from legacy_adapter_p6_1 import legacy_plan_to_canonical,location_for,prop_rows,zones_from
from offline_pipeline_p6_1 import run_legacy_plan_p6_1

COFFEE_STORY={
 "characters":[
  {"id":"CHAR_001","name":"咖啡店店员"},
  {"id":"CHAR_002","name":"避雨客人"},
 ],
 "scene_bible":[{"scene_id":"SCN_001","location":"街角咖啡店","zones":[
  {"zone_id":"Z_01","description":"吧台内侧","props":["木质吧台"]},
  {"zone_id":"Z_02","description":"吧台外侧","props":["磨砂玻璃门","窗外雨滴"]},
 ]}],
 "visual_bible":{"props":[{"name":"热咖啡","initial_state":"放在木质吧台中央"}]},
}

def coffee_plan():
 return {"story_bible":COFFEE_STORY,"characters":COFFEE_STORY["characters"],"shots":[
  {"shot_number":1,"action_beats":[
   {"subject":"CHAR_002","action":"推开磨砂玻璃门进入咖啡店","object":"磨砂玻璃门","visible_result":"玻璃门开启","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
   {"subject":"CHAR_001","action":"端出热咖啡杯","object":"热咖啡杯","visible_result":"店员双手端杯","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
   {"subject":"CHAR_002","action":"抬头看向咖啡店店员","object":"咖啡店店员","visible_result":"两人目光相接","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
   {"subject":"CHAR_002","action":"向CHAR_001点头致谢","object":"CHAR_001","visible_result":"客人点头","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
   {"subject":"CHAR_002","action":"微笑","object":"CHAR_002","visible_result":"客人露出微笑","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
  ]}
 ]}

class P6AdapterEnhancementTests(unittest.TestCase):
 def test_scene_zone_props_are_normalized_and_recovered_only_when_referenced(self):
  plan=coffee_plan(); zones=zones_from(COFFEE_STORY)
  self.assertEqual(zones[1]["props_here"],["磨砂玻璃门","窗外雨滴"])
  rows=prop_rows(COFFEE_STORY,plan); names={x.get("name") for x in rows}
  self.assertIn("磨砂玻璃门",names)
  self.assertNotIn("窗外雨滴",names)
  out=legacy_plan_to_canonical(plan,"雨夜咖啡店短片")
  entities={x["name"]:x for x in out["facts"]["entities"]}
  self.assertIn("磨砂玻璃门",entities)
  door=next(x for x in prop_rows(COFFEE_STORY,plan) if x.get("name")=="磨砂玻璃门")
  self.assertEqual(location_for(door,zones),"LOC_SCN_001_Z_02")
  self.assertNotIn("窗外雨滴",entities)
  self.assertNotIn("legacy.unregistered_object_reference",{x["code"] for x in out["diagnostics"]})
 def test_dict_zone_registry_entries_preserve_explicit_id_and_provenance(self):
  story=copy.deepcopy(COFFEE_STORY)
  story["scene_bible"][0]["zones"][1]["props"]=[{"id":"PROP_DOOR","name":"磨砂玻璃门","kind":"prop"},{"name":"窗外雨滴"}]
  plan=coffee_plan(); plan["story_bible"]=story
  rows=prop_rows(story,plan); door=next(x for x in rows if x.get("name")=="磨砂玻璃门")
  self.assertEqual(door.get("id"),"PROP_DOOR")
  self.assertEqual(door.get("registry_source"),"scene_zone")
  out=legacy_plan_to_canonical(plan,"雨夜咖啡店短片")
  entity=next(x for x in out["facts"]["entities"] if x.get("name")=="磨砂玻璃门")
  self.assertEqual(entity["id"],"PROP_DOOR")
  self.assertEqual(entity["source"],"scene_zone")
 def test_character_names_and_ids_are_not_misclassified_as_props(self):
  out=legacy_plan_to_canonical(coffee_plan(),"雨夜咖啡店短片")
  codes=[x.get("code") for x in out["diagnostics"]]
  self.assertNotIn("legacy.unregistered_object_reference",codes)
  kinds={x["id"]:x["kind"] for x in out["facts"]["entities"]}
  self.assertEqual(kinds["CHAR_001"],"character")
  self.assertEqual(kinds["CHAR_002"],"character")
 def test_non_tool_scene_does_not_require_target_anchor(self):
  out=legacy_plan_to_canonical(coffee_plan(),"雨夜咖啡店短片")
  self.assertNotIn("legacy.target_anchor_missing",{x["code"] for x in out["diagnostics"]})
  self.assertEqual(out["facts"]["anchors"],[])
 def test_registered_tool_action_still_requires_target_anchor(self):
  story={"characters":[{"id":"CHAR_001","name":"木匠"}],"visual_bible":{"props":[{"name":"砂纸","kind":"tool"}]},"scene_bible":[{"scene_id":"SCN_01","location":"工作室","zones":[{"zone_id":"Z_01","description":"工作台区","props":[]}]}]}
  plan={"story_bible":story,"characters":story["characters"],"shots":[{"shot_number":1,"action_beats":[{"subject":"CHAR_001","action":"使用砂纸打磨表面","object":"砂纸","visible_result":"表面变光滑","hand_tool_state":{"participants":{"CHAR_001":{}}}}]}]}
  out=legacy_plan_to_canonical(plan,"使用砂纸打磨表面")
  self.assertIn("legacy.target_anchor_missing",{x["code"] for x in out["diagnostics"]})
 def test_p6_offline_pipeline_passes_repaired_mapping_without_p2_patch(self):
  plan=coffee_plan(); plan["entity_registry"]={"entities":[]}; plan["world_state_ledger"]={"beats":[]}
  out=run_legacy_plan_p6_1(plan,"雨夜咖啡店短片")
  self.assertEqual(out["status"],"pass")
  self.assertEqual(out["stages"]["P0_facts_and_world_state"]["status"],"pass")
  self.assertEqual(out["stages"]["P1_legacy_mapping"]["status"],"pass")
  self.assertEqual(out["stages"]["P2_atomic_repair"]["status"],"not_requested")
  self.assertEqual(out["adapter_summary"]["diagnostic_count"],0)
  self.assertTrue(out["source_plan_unchanged"])
 def test_p6_keeps_lower_priority_target_side_conflicts_blocking(self):
  story={"characters":[{"id":"CHAR_001","name":"木匠"}],
   "scene_bible":[{"scene_id":"SCN_02","location":"木工室","zones":[{"zone_id":"Z_WORK","description":"工作台区","props":["木板","砂纸"]}]}],
   "visual_bible":{"props":[{"name":"木板"},{"name":"砂纸","kind":"tool"}]},
   "story_beats":[{"action":"砂纸沿木板左侧短边打磨"}]}
  beat={"subject":"CHAR_001","action":"右手沿木板右侧短边打磨","object":"砂纸","visible_result":"右侧短边被打磨","hand_tool_state":{"participants":{"CHAR_001":{}}}}
  plan={"story_bible":story,"characters":story["characters"],"shots":[{"shot_number":1,"action_beats":[beat]}]}
  out=legacy_plan_to_canonical(plan,"砂纸沿木板左侧短边打磨")
  self.assertEqual(out["facts"]["anchors"][0]["side_in_frame"],"left")
  self.assertIn("legacy.target_side_lower_priority_conflict",{x["code"] for x in out["diagnostics"]})
 def test_unregistered_object_remains_blocking(self):
  plan=coffee_plan(); plan["shots"][0]["action_beats"].append({"subject":"CHAR_001","action":"拿起一个陌生摆件","object":"陌生摆件","visible_result":"摆件被拿起","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}})
  out=legacy_plan_to_canonical(plan,"雨夜咖啡店短片")
  self.assertIn("legacy.unregistered_object_reference",{x["code"] for x in out["diagnostics"]})

 def test_p6_1_classifies_empty_scene_and_atmosphere_references_without_blocking(self):
  plan=coffee_plan()
  plan["shots"][0]["action_beats"].extend([
   {"subject":"CHAR_002","action":"侧身跨过门槛进入店内","object":"门槛与店内空间","visible_result":"客人完全进入店内","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
   {"subject":"CHAR_002","action":"站定并抬头，店内暖光映照面部","object":"店内暖光","visible_result":"客人注视吧台方向","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
   {"subject":"CHAR_002","action":"微微低头，向店员点头致谢","object":"无","visible_result":"客人头部轻点","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
   {"subject":"CHAR_001","action":"咖啡杯热气升腾，雨滴沿玻璃门流动","object":"热气与雨滴","visible_result":"热气袅袅，雨滴清晰","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
  ])
  converted=legacy_plan_to_canonical(plan,"雨夜咖啡店短片")
  rows=[x for x in converted["diagnostics"] if x.get("path","").startswith("shots[0].action_beats[5]") or x.get("path","").startswith("shots[0].action_beats[6]") or x.get("path","").startswith("shots[0].action_beats[7]") or x.get("path","").startswith("shots[0].action_beats[8]")]
  codes={x.get("code") for x in rows}
  self.assertIn("legacy.scene_context_reference",codes)
  self.assertIn("legacy.environmental_reference",codes)
  self.assertIn("legacy.empty_object_reference",codes)
  self.assertNotIn("legacy.unregistered_object_reference",codes)
  report=run_legacy_plan_p6_1(plan,"雨夜咖啡店短片")
  self.assertEqual(report["stages"]["P1_legacy_mapping"]["status"],"pass")
  self.assertEqual(report["status"],"pass")
  self.assertTrue(report["source_plan_unchanged"])

 def test_p6_1_empty_object_with_physical_interaction_remains_blocking(self):
  plan=coffee_plan()
  plan["shots"][0]["action_beats"].append({"subject":"CHAR_001","action":"伸手拿起并握住","object":"无","visible_result":"手中握住物体","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}})
  converted=legacy_plan_to_canonical(plan,"拿起物体")
  self.assertIn("legacy.empty_object_with_physical_action",{x.get("code") for x in converted["diagnostics"]})
  report=run_legacy_plan_p6_1(plan,"拿起物体")
  self.assertEqual(report["stages"]["P1_legacy_mapping"]["status"],"blocked")
  self.assertEqual(report["status"],"blocked")

 def test_p6_1_environmental_reference_with_manipulation_stays_blocking(self):
  plan=coffee_plan()
  plan["shots"][0]["action_beats"].append({"subject":"CHAR_001","action":"擦拭并清除玻璃上的雨滴","object":"雨滴","visible_result":"雨滴被擦去","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}})
  converted=legacy_plan_to_canonical(plan,"擦拭雨滴")
  codes={x.get("code") for x in converted["diagnostics"]}
  self.assertIn("legacy.unregistered_object_reference",codes)
  self.assertNotIn("legacy.environmental_reference",codes)
  report=run_legacy_plan_p6_1(plan,"擦拭雨滴")
  self.assertEqual(report["stages"]["P1_legacy_mapping"]["status"],"blocked")

 def test_p6_1_environment_word_with_physical_noun_suffix_stays_blocking(self):
  plan=coffee_plan()
  plan["shots"][0]["action_beats"].append({"subject":"CHAR_001","action":"展示店内暖光设备","object":"店内暖光设备","visible_result":"设备位于吧台上方","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}})
  converted=legacy_plan_to_canonical(plan,"展示设备")
  codes={x.get("code") for x in converted["diagnostics"]}
  self.assertIn("legacy.unregistered_object_reference",codes)
  self.assertNotIn("legacy.environmental_reference",codes)
  report=run_legacy_plan_p6_1(plan,"展示设备")
  self.assertEqual(report["stages"]["P1_legacy_mapping"]["status"],"blocked")

 def test_p6_1_is_only_loaded_behind_independent_p5_child_flag(self):
  server=(ROOT.parents[2]/"server.py").read_text(encoding="utf-8")
  start=server.index("def _process_ai_director_task(")
  end=server.index("def _ai_director_task_worker_loop",start)
  worker=server[start:end]
  self.assertIn('shadow_config.get("ai_director_p5_shadow_enabled") is True',worker)
  self.assertIn('p6_1_enabled = shadow_config.get("ai_director_p6_1_shadow_enabled") is True',worker)
  self.assertTrue('if p6_1_enabled:' in worker or 'if p6_1_enabled or p6_2_enabled:' in worker)
  self.assertIn('offline_pipeline_p6_1 import run_legacy_plan_p6_1',worker)
  self.assertNotIn('offline_pipeline_p6_1 import run_legacy_plan_p6_1',server[:start])

 def test_p6_1_registered_environment_named_entity_keeps_registry_priority(self):
  plan=coffee_plan()
  plan["story_bible"]["visual_bible"]["props"].append({"name":"店内暖光"})
  plan["shots"][0]["action_beats"].append({"subject":"CHAR_001","action":"打开店内暖光设备","object":"店内暖光","visible_result":"暖光亮起","hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}})
  converted=legacy_plan_to_canonical(plan,"打开灯光")
  self.assertNotIn("legacy.environmental_reference",{x.get("code") for x in converted["diagnostics"]})
  self.assertTrue(any(x.get("name")=="店内暖光" for x in converted["facts"]["entities"]))

if __name__=="__main__":unittest.main(verbosity=2)
