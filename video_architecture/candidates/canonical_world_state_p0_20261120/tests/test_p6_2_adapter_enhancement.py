from __future__ import annotations
import copy,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from legacy_adapter_p6_2 import legacy_plan_to_canonical,zones_from
from offline_pipeline_p6_2 import run_legacy_plan_p6_2

STORY={"characters":[{"id":"CHAR_001","name":"避雨客人"},{"id":"CHAR_002","name":"咖啡店员"}],
 "scene_bible":[{"scene_id":"SCN_01","name":"街角咖啡店吧台","zones":["吧台操作区","入口处磨砂玻璃门"]}],
 "visual_bible":{"props":[{"id":"PROP_DOOR","name":"磨砂玻璃门","kind":"prop","location":"ZONE_ENTRY"},{"id":"PROP_UMBRELLA","name":"黑色雨伞","kind":"prop","location":"ZONE_ENTRY"},{"id":"PROP_CUP","name":"热咖啡杯","kind":"prop","location":"ZONE_BAR"}]}}

def hands(*ids):
 return {"participants":{x:{"left_hand":{"before":"自然放松","during":"自然放松","after":"自然放松"},"right_hand":{"before":"自然放松","during":"自然放松","after":"自然放松"},"tools":{"before":"无","during":"无","after":"无"}} for x in ids}}

def plan_fixture():
 return {"story_bible":copy.deepcopy(STORY),"characters":copy.deepcopy(STORY["characters"]),"shots":[
  {"shot_number":1,"zone_id":"ZONE_ENTRY","location":"街角咖啡店入口及店内玄关","action_beats":[{"subject":"避雨客人","action":"推开磨砂玻璃门进入","object":"磨砂玻璃门","participant_ids":["CHAR_001"],"visible_result":"客人进入店内","hand_tool_state":hands("CHAR_001")}]},
  {"shot_number":2,"zone_id":"ZONE_BAR","location":"街角咖啡店吧台操作区","action_beats":[{"subject":"咖啡店员","action":"双手端起热咖啡杯","object":"热咖啡杯","participant_ids":["CHAR_002"],"visible_result":"店员端着咖啡杯","hand_tool_state":hands("CHAR_002")}]},
  {"shot_number":3,"zone_id":"ZONE_BAR","location":"街角咖啡店吧台前方","action_beats":[{"subject":"店员","action":"微笑注视客人","object":"客人","participant_ids":["CHAR_001","CHAR_002"],"visible_result":"店员注视避雨客人","hand_tool_state":hands("CHAR_001","CHAR_002")}]},
 ]}

class P6_2AdapterEnhancementTests(unittest.TestCase):
 def test_string_zones_bind_to_unique_plan_zone_ids(self):
  p=plan_fixture(); zones=zones_from(p["story_bible"],p); mapping={z["name"]:z["zone_id"] for z in zones}
  self.assertEqual(mapping["吧台操作区"],"ZONE_BAR"); self.assertEqual(mapping["入口处磨砂玻璃门"],"ZONE_ENTRY")
  self.assertEqual({z["id"] for z in zones},{"LOC_SCN_01_ZONE_BAR","LOC_SCN_01_ZONE_ENTRY"})

 def test_registered_character_suffix_requires_participant_evidence(self):
  p=plan_fixture(); out=legacy_plan_to_canonical(p,"雨夜咖啡店短片"); codes={x.get("code") for x in out["diagnostics"]}
  self.assertIn("legacy.character_reference_resolved",codes); self.assertNotIn("legacy.unregistered_object_reference",codes)
  report=run_legacy_plan_p6_2(p,"雨夜咖啡店短片")
  self.assertEqual(report["stages"]["P0_facts_and_world_state"]["status"],"pass")
  self.assertEqual(report["stages"]["P1_legacy_mapping"]["status"],"pass"); self.assertEqual(report["status"],"pass")
  self.assertTrue(report["source_plan_unchanged"])

 def test_snapshot_location_follows_each_shot_zone(self):
  out=legacy_plan_to_canonical(plan_fixture(),"雨夜咖啡店短片")
  self.assertEqual([b["legacy_source"]["location_id"] for b in out["beats"]],["LOC_SCN_01_ZONE_ENTRY","LOC_SCN_01_ZONE_BAR","LOC_SCN_01_ZONE_BAR"])
  self.assertTrue(all(b["state_before"]["actors"]["CHAR_001"]["location_id"]=="LOC_UNRESOLVED" for b in out["beats"]))

 def test_short_name_without_matching_participant_remains_blocking(self):
  p=plan_fixture(); b=p["shots"][2]["action_beats"][0]; b["participant_ids"]=["CHAR_002"]; b["hand_tool_state"]=hands("CHAR_002")
  self.assertIn("legacy.unregistered_object_reference",{x.get("code") for x in legacy_plan_to_canonical(p)["diagnostics"]})
  self.assertEqual(run_legacy_plan_p6_2(p)["stages"]["P1_legacy_mapping"]["status"],"blocked")

 def test_registered_prop_takes_priority_over_character_suffix(self):
  p=plan_fixture(); p["story_bible"]["visual_bible"]["props"].append({"id":"PROP_GUEST","name":"客人","kind":"prop","location":"ZONE_BAR"})
  out=legacy_plan_to_canonical(p); codes={x.get("code") for x in out["diagnostics"]}
  self.assertNotIn("legacy.character_reference_resolved",codes)
  guest=next(x for x in out["facts"]["entities"] if x["id"]=="PROP_GUEST")
  self.assertEqual(guest["kind"],"prop")

 def test_unknown_physical_object_remains_blocking(self):
  p=plan_fixture(); p["shots"][2]["action_beats"].append({"subject":"店员","action":"拿起陌生摆件","object":"陌生摆件","participant_ids":["CHAR_002"],"visible_result":"陌生摆件被拿起","hand_tool_state":hands("CHAR_002")})
  self.assertIn("legacy.unregistered_object_reference",{x.get("code") for x in legacy_plan_to_canonical(p)["diagnostics"]})
  self.assertEqual(run_legacy_plan_p6_2(p)["stages"]["P1_legacy_mapping"]["status"],"blocked")

 def test_ambiguous_string_zone_binding_fails_closed(self):
  p=plan_fixture(); p["story_bible"]["scene_bible"][0]["zones"]=["咖啡店内区域"]
  p["shots"][0]["location"]="咖啡店内区域"; p["shots"][1]["location"]="咖啡店内区域"
  zones=zones_from(p["story_bible"],p); self.assertTrue(zones[0]["zone_id"].startswith("ZONE_DECLARED_"))
  codes={x.get("code") for x in legacy_plan_to_canonical(p)["diagnostics"]}
  self.assertIn("legacy.zone_binding_ambiguous",codes)
  self.assertEqual(run_legacy_plan_p6_2(p)["stages"]["P1_legacy_mapping"]["status"],"blocked")

 def test_dict_zone_shape_remains_supported(self):
  p=plan_fixture(); p["story_bible"]["scene_bible"][0]["zones"]=[{"zone_id":"Z_01","description":"吧台内侧","props":["木质吧台"]}]
  z=zones_from(p["story_bible"])[0]; self.assertEqual(z["zone_id"],"Z_01"); self.assertEqual(z["props_here"],["木质吧台"])

if __name__=="__main__":unittest.main(verbosity=2)
