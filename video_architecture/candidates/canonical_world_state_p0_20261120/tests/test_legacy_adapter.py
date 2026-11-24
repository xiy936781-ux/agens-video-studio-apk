from __future__ import annotations
import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from legacy_adapter import legacy_plan_to_canonical,stable_id

STORY={"characters":[{"id":"CHAR_001","name":"木匠"}],
 "scene_bible":[{"scene_id":"SCENE_01","location":"木工室","zones":[{"zone_id":"ZONE_WORKTOP","description":"工作台区域","props_here":["木板","砂纸"]}]}],
 "visual_bible":{"props":[{"name":"木板","initial_state":"平放于工作台中央"},{"name":"砂纸","initial_state":"平放于工作台右侧"}]},
 "story_beats":[{"beat_id":"SB_01","action":"用砂纸沿木板左侧短边打磨"}]}

def slot(before,after):return {"before":before,"during":after,"after":after}
def beat(action,obj,lh,rh):
 return {"subject":"CHAR_001","action":action,"object":obj,"world_state_delta":action,"visible_result":action,
 "participant_ids":["CHAR_001"],"hand_tool_state":{"participants":{"CHAR_001":{"left_hand":slot(*lh),"right_hand":slot(*rh),"tools":{"before":"","during":"","after":""}}}}}

class LegacyAdapterTests(unittest.TestCase):
 def test_stable_ids_for_known_story_props(self):
  self.assertEqual(stable_id("PROP_","木板"),"PROP_BOARD");self.assertEqual(stable_id("PROP_","砂纸"),"PROP_SANDPAPER")
 def test_authoritative_story_side_wins_but_lower_priority_flip_is_reported(self):
  plan={"story_bible":STORY,"characters":STORY["characters"],"shots":[{"shot_number":1,"action_beats":[beat("右手拿起砂纸","砂纸",("手掌扶住木板","手掌扶住木板"),("空手","持砂纸置于右手掌中")),beat("右手沿木板右侧短边打磨","木板短边",("手掌扶住木板","手掌扶住木板"),("持砂纸置于右手掌中","持砂纸置于右手掌中"))]}]}
  out=legacy_plan_to_canonical(plan,"用砂纸沿木板短边打磨")
  self.assertEqual(out["facts"]["anchors"][0]["side_in_frame"],"left")
  self.assertIn("legacy.target_side_lower_priority_conflict",{x["code"] for x in out["diagnostics"]})
 def test_hovering_over_tool_is_not_mapped_as_held(self):
  plan={"story_bible":STORY,"characters":STORY["characters"],"shots":[{"shot_number":1,"action_beats":[beat("右手悬停在砂纸上方，准备抓取","砂纸",("手掌扶住木板","手掌扶住木板"),("悬空","悬停于砂纸上方，准备抓取"))]}]}
  out=legacy_plan_to_canonical(plan,"木板短边打磨")
  self.assertEqual(out["beats"][0]["state_after"]["actors"]["CHAR_001"]["hands"]["right"],None)
 def test_unclear_tool_release_does_not_fake_verified_use(self):
  plan={"story_bible":STORY,"characters":STORY["characters"],"shots":[{"shot_number":1,"action_beats":[beat("右手拿起砂纸","砂纸",("手掌扶住木板","手掌扶住木板"),("空手","持砂纸置于右手掌中")),beat("右手沿木板左侧短边打磨","木板短边",("手掌扶住木板","手掌扶住木板"),("持砂纸置于右手掌中","砂纸停于短边，附着木屑"))]}]}
  out=legacy_plan_to_canonical(plan,"木板短边打磨")
  self.assertIn("legacy.tool_holder_unresolved",{x["code"] for x in out["diagnostics"]})
  self.assertIn("world.required_action_missing",{x["rule_id"] for x in out["validation"]})
 def test_known_sandpaper_can_be_recovered_but_descriptive_nouns_are_not_entities(self):
  story={**STORY,"visual_bible":{"props":[{"id":"PROP_BOARD","state_initial":"木板平放工作台"}]}}
  plan={"story_bible":story,"characters":STORY["characters"],"shots":[{"shot_number":1,"action_beats":[beat("右手拿起砂纸","砂纸",("无","无"),("空手","持砂纸置于右手掌中")),beat("砂纸打磨木板短边，产生木屑","木板右缘",("扶木板","扶木板"),("持砂纸","持砂纸"))]}]}
  out=legacy_plan_to_canonical(plan,"打磨木板短边")
  names={x["name"] for x in out["facts"]["entities"]}
  self.assertIn("砂纸",names);self.assertNotIn("木屑",names);self.assertNotIn("木板右缘",names)

if __name__=="__main__":unittest.main(verbosity=2)
