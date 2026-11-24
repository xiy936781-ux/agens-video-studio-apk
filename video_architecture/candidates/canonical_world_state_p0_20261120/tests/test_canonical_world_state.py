from __future__ import annotations
import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from canonical_world_state import WorldStateError,assert_fact_registry_unchanged,describe_anchor,validate_fact_registry,validate_world_state
from rule_adapter import canonical_world_state_rule
from video_architecture.rules.engine import RuleEngine

FACTS={"schema_version":1,"entities":[{"id":"CHAR_001","kind":"character"},{"id":"PROP_BOARD","kind":"prop"},{"id":"PROP_SANDPAPER","kind":"tool"}],
"locations":[{"id":"LOC_WORKBENCH"},{"id":"LOC_TOOL_AREA"}],"coordinate_frames":[{"id":"FRAME_CARPENTER","origin_actor_id":"CHAR_001","orientation_owner_label":"木工师傅视角"}],
"anchors":[{"id":"EDGE_A","entity_id":"PROP_BOARD","semantic_identity":"A短边","frame_id":"FRAME_CARPENTER","side_in_frame":"left","provenance":{"source":"creative_brief"}},{"id":"EDGE_B","entity_id":"PROP_BOARD","semantic_identity":"B短边","frame_id":"FRAME_CARPENTER","side_in_frame":"right","provenance":{"source":"creative_brief"}}],
"action_constraints":[{"id":"SAND_A","action":"sand","tool_id":"PROP_SANDPAPER","target_entity_id":"PROP_BOARD","target_anchor_id":"EDGE_A","must_occur":True,"provenance":{"source":"creative_brief"}}]}
S0={"objects":{"PROP_BOARD":{"holders":[],"location_id":"LOC_WORKBENCH","orientation_anchor_id":None},"PROP_SANDPAPER":{"holders":[],"location_id":"LOC_TOOL_AREA","orientation_anchor_id":None}},"actors":{"CHAR_001":{"location_id":"LOC_WORKBENCH","hands":{"left":None,"right":None}}}}
S1=copy.deepcopy(S0);S1["objects"]["PROP_SANDPAPER"]={"holders":[{"actor_id":"CHAR_001","hand":"right"}],"location_id":None,"orientation_anchor_id":None};S1["actors"]["CHAR_001"]["hands"]["right"]="PROP_SANDPAPER"
S2=copy.deepcopy(S1);S2["objects"]["PROP_SANDPAPER"]={"holders":[],"location_id":"LOC_WORKBENCH","orientation_anchor_id":None};S2["actors"]["CHAR_001"]["hands"]["right"]=None
BEATS=[{"id":"B_01","order":1,"shot_id":"SHOT_001","state_before":S0,"state_after":S1,"operations":[{"type":"pick_up","entity_id":"PROP_SANDPAPER","actor_id":"CHAR_001","hand":"right","visible":True,"evidence":"右手拿起砂纸"}]},
{"id":"B_02","order":2,"shot_id":"SHOT_002","state_before":S1,"state_after":S1,"operations":[{"type":"use","action":"sand","tool_id":"PROP_SANDPAPER","actor_id":"CHAR_001","hand":"right","target_entity_id":"PROP_BOARD","target_anchor_id":"EDGE_A","visible":True,"evidence":"砂纸沿A短边打磨"}],"camera_position":"相机位于木工左侧"},
{"id":"B_03","order":3,"shot_id":"SHOT_003","state_before":S1,"state_after":S2,"operations":[{"type":"put_down","entity_id":"PROP_SANDPAPER","actor_id":"CHAR_001","hand":"right","visible":True,"evidence":"右手放下砂纸"}]}]

class CanonicalWorldStateTests(unittest.TestCase):
 def test_valid_timeline(self): self.assertEqual(validate_fact_registry(FACTS)[1],[]);self.assertEqual(validate_world_state(FACTS,BEATS),[])
 def test_camera_side_does_not_change_feature_identity(self):
  rows=copy.deepcopy(BEATS);rows[1]["camera_position"]="相机位于木工右侧";self.assertEqual(validate_world_state(FACTS,rows),[]);self.assertEqual(rows[1]["operations"][0]["target_anchor_id"],"EDGE_A")
 def test_locked_target_rejects_edge_flip(self):
  rows=copy.deepcopy(BEATS);rows[1]["operations"][0]["target_anchor_id"]="EDGE_B";self.assertIn("world.locked_target_anchor",{x["rule_id"] for x in validate_world_state(FACTS,rows)})
 def test_frozen_side_fact_cannot_be_changed(self):
  changed=copy.deepcopy(FACTS);changed["anchors"][0]["side_in_frame"]="right"
  with self.assertRaisesRegex(WorldStateError,"canonical_fact_registry_mutated"): assert_fact_registry_unchanged(FACTS,changed)
 def test_unresolved_side_is_not_guessed(self):
  facts=copy.deepcopy(FACTS);facts["anchors"][0]["side_in_frame"]="unresolved";self.assertEqual(describe_anchor(facts,"EDGE_A"),"A短边")
 def test_resolved_side_requires_source(self):
  facts=copy.deepcopy(FACTS);facts["anchors"][0]["provenance"]={};self.assertIn("world.anchor_provenance",{x["rule_id"] for x in validate_fact_registry(facts)[1]})
 def test_shot_boundary_state_must_join(self):
  rows=copy.deepcopy(BEATS);rows[1]["state_before"]=copy.deepcopy(S0);self.assertIn("world.timeline_discontinuity",{x["rule_id"] for x in validate_world_state(FACTS,rows)})
 def test_one_object_can_be_held_by_two_hands(self):
  after=copy.deepcopy(S0);after["objects"]["PROP_BOARD"]["holders"]=[{"actor_id":"CHAR_001","hand":"left"},{"actor_id":"CHAR_001","hand":"right"}];after["actors"]["CHAR_001"]["hands"]={"left":"PROP_BOARD","right":"PROP_BOARD"}
  ops=[{"type":"grip","entity_id":"PROP_BOARD","actor_id":"CHAR_001","hand":h,"visible":True,"evidence":h+" hand grips the board"} for h in ("left","right")]
  beat={"id":"B_GRIP","order":1,"state_before":S0,"state_after":after,"operations":ops}
  facts=copy.deepcopy(FACTS);facts["action_constraints"]=[]
  self.assertEqual(validate_world_state(facts,[beat]),[])
 def test_transfer_operation_can_change_hands_without_false_release_error(self):
  before=copy.deepcopy(S1);after=copy.deepcopy(S1);after["objects"]["PROP_SANDPAPER"]["holders"]=[{"actor_id":"CHAR_001","hand":"left"}];after["actors"]["CHAR_001"]["hands"]={"left":"PROP_SANDPAPER","right":None}
  beat={"id":"B_TRANSFER","order":1,"state_before":before,"state_after":after,"operations":[{"type":"transfer","entity_id":"PROP_SANDPAPER","from_actor_id":"CHAR_001","from_hand":"right","to_actor_id":"CHAR_001","to_hand":"left","visible":True,"evidence":"Both hands visibly exchange the sandpaper"}]}
  facts=copy.deepcopy(FACTS);facts["action_constraints"]=[]
  self.assertEqual(validate_world_state(facts,[beat]),[])
 def test_pickup_requires_explicit_visible_operation(self):
  rows=copy.deepcopy(BEATS);rows[0]["operations"]=[];self.assertIn("world.grip_without_action",{x["rule_id"] for x in validate_world_state(FACTS,rows)})
 def test_actor_cannot_teleport(self):
  rows=copy.deepcopy(BEATS);rows[1]["state_after"]["actors"]["CHAR_001"]["location_id"]="LOC_TOOL_AREA";rows[2]["state_before"]=copy.deepcopy(rows[1]["state_after"]);self.assertIn("world.actor_teleport",{x["rule_id"] for x in validate_world_state(FACTS,rows)})
 def test_unheld_object_cannot_teleport(self):
  rows=copy.deepcopy(BEATS);rows[0]["state_after"]["objects"]["PROP_BOARD"]["location_id"]="LOC_TOOL_AREA";rows[1]["state_before"]=copy.deepcopy(rows[0]["state_after"]);self.assertIn("world.object_teleport",{x["rule_id"] for x in validate_world_state(FACTS,rows)})
 def test_holder_and_hand_must_match(self):
  rows=copy.deepcopy(BEATS);rows[0]["state_after"]["actors"]["CHAR_001"]["hands"]["right"]=None;self.assertIn("world.holder_hand_mismatch",{x["rule_id"] for x in validate_world_state(FACTS,rows)})
 def test_required_action_must_exist(self):
  rows=copy.deepcopy(BEATS);rows[1]["operations"]=[];self.assertIn("world.required_action_missing",{x["rule_id"] for x in validate_world_state(FACTS,rows)})

 def test_user_brief_claim_overrides_story_bible_claim(self):
  facts=copy.deepcopy(FACTS);facts["anchors"][0]["side_claims"]=[{"source":"user_brief","value":"left"},{"source":"story_bible","value":"right"}]
  self.assertEqual(validate_fact_registry(facts)[1],[])
  facts["anchors"][0]["side_in_frame"]="right"
  self.assertIn("world.fact_authority_violation",{x["rule_id"] for x in validate_fact_registry(facts)[1]})
 def test_equal_authority_conflict_is_not_guessed(self):
  facts=copy.deepcopy(FACTS);facts["anchors"][0]["side_claims"]=[{"source":"user_brief","value":"left"},{"source":"creative_brief","value":"right"}]
  self.assertIn("world.fact_source_conflict",{x["rule_id"] for x in validate_fact_registry(facts)[1]})
 def test_tool_must_be_in_named_hand_during_use(self):
  rows=copy.deepcopy(BEATS);rows[1]["state_before"]["actors"]["CHAR_001"]["hands"]["right"]=None
  rows[1]["state_before"]["objects"]["PROP_SANDPAPER"]["holders"]=[]
  rows[1]["state_before"]["objects"]["PROP_SANDPAPER"]["location_id"]="LOC_WORKBENCH"
  self.assertIn("world.use_without_possession",{x["rule_id"] for x in validate_world_state(FACTS,rows)})

 def test_shadow_rule_engine_adapter_passes_valid_extension(self):
  project={"extensions":{"ai_video_studio":{"canonical_world_state":{"schema_version":1,"canonical_facts":FACTS,"beats":BEATS}}}}
  self.assertEqual(canonical_world_state_rule(project,{}),[])
  engine=RuleEngine(validators={"world.canonical_world_state":canonical_world_state_rule},rule_sets_path=Path(__file__).resolve().parents[1]/"shadow_rule_sets.json")
  self.assertEqual(engine.evaluate(project,"canonical_world_state_shadow_v1")["status"],"pass")
 def test_shadow_rule_engine_blocks_semantic_target_flip(self):
  rows=copy.deepcopy(BEATS);rows[1]["operations"][0]["target_anchor_id"]="EDGE_B"
  project={"extensions":{"ai_video_studio":{"canonical_world_state":{"schema_version":1,"canonical_facts":FACTS,"beats":rows}}}}
  engine=RuleEngine(validators={"world.canonical_world_state":canonical_world_state_rule},rule_sets_path=Path(__file__).resolve().parents[1]/"shadow_rule_sets.json")
  result=engine.evaluate(project,"canonical_world_state_shadow_v1")
  self.assertEqual(result["status"],"blocked");self.assertIn("world.locked_target_anchor",{x["rule_id"] for x in result["issues"]})
 def test_legacy_project_without_extension_is_unchanged(self):
  self.assertEqual(canonical_world_state_rule({"title":"legacy"},{}),[])
 def test_shadow_rule_engine_blocks_unresolved_legacy_side(self):
  project={"extensions":{"ai_video_studio":{"canonical_world_state":{"schema_version":1,"canonical_facts":FACTS,"beats":BEATS,"mapping_diagnostics":[{"code":"legacy.target_side_unresolved"}]}}}}
  engine=RuleEngine(validators={"world.canonical_world_state":canonical_world_state_rule},rule_sets_path=Path(__file__).resolve().parents[1]/"shadow_rule_sets.json")
  result=engine.evaluate(project,"canonical_world_state_shadow_v1")
  self.assertEqual(result["status"],"blocked");self.assertIn("world.legacy_mapping_blocker",{x["rule_id"] for x in result["issues"]})

if __name__=="__main__": unittest.main(verbosity=2)
