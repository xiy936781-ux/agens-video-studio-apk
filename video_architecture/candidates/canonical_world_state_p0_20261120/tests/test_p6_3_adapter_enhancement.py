from __future__ import annotations
import copy, hashlib, json, sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from legacy_adapter_p6_3 import legacy_plan_to_canonical
from offline_pipeline_p6_3 import run_legacy_plan_p6_3

def hands(*ids):
 return {"participants":{x:{"left_hand":{"before":"自然放松","during":"自然放松","after":"自然放松"},"right_hand":{"before":"自然放松","during":"自然放松","after":"自然放松"},"tools":{"before":"无","during":"无","after":"无"}} for x in ids}}

STORY={"characters":[{"id":"CHAR_001","name":"避雨客人"},{"id":"CHAR_002","name":"店员"}],
 "scene_bible":[{"scene_id":"SCENE_001","location":"咖啡店内部及入口","zones":[
  {"zone_id":"ZONE_ENTRY","description":"入口区域，磨砂玻璃门及进门通道"},
  {"zone_id":"ZONE_COUNTER","description":"吧台区域，木质台面和交接区"}]}],
 "visual_bible":{"props":[{"id":"PROP_CUP","description":"白色陶瓷咖啡杯"}]}}

def fixture():
 return {"story_bible":copy.deepcopy(STORY),"characters":copy.deepcopy(STORY["characters"]),
  "entity_registry":[{"id":"CHAR_001","type":"character","name":"避雨客人"},{"id":"CHAR_002","type":"character","name":"店员"},{"id":"PROP_CUP","type":"prop","name":"白色陶瓷咖啡杯","invariants":["冒热气"]}],
  "shots":[
   {"shot_number":1,"zone_id":"ZONE_ENTRY","location":"入口区域","action_beats":[{"subject":"避雨客人","action":"侧身步入店内，站定","object":"店内空间","participant_ids":["CHAR_001"],"visible_result":"客人进入店内","hand_tool_state":hands("CHAR_001")}]},
   {"shot_number":2,"zone_id":"ZONE_BAR","location":"吧台区域","action_beats":[{"subject":"店员","action":"双手端起咖啡杯","object":"PROP_CUP","participant_ids":["CHAR_002"],"visible_result":"店员端着咖啡杯","hand_tool_state":hands("CHAR_002")}]},
   {"shot_number":3,"zone_id":"ZONE_BAR","location":"吧台区域","action_beats":[{"subject":"避雨客人","action":"接过并捧住咖啡杯","object":"白色陶瓷咖啡杯","participant_ids":["CHAR_001","CHAR_002"],"visible_result":"咖啡杯由店员转交给客人","hand_tool_state":hands("CHAR_001","CHAR_002")},{"subject":"避雨客人","action":"抬头看向店员并点头致谢","object":"店员面部","participant_ids":["CHAR_001","CHAR_002"],"visible_result":"两人目光相接","hand_tool_state":hands("CHAR_001","CHAR_002")}]}]}

class P6_3AdapterEnhancementTests(unittest.TestCase):
 def test_registry_name_enriches_prose_prop_id(self):
  out=legacy_plan_to_canonical(fixture()); cup=next(x for x in out['facts']['entities'] if x['id']=='PROP_CUP')
  self.assertEqual((cup['name'],cup['source']),('白色陶瓷咖啡杯','entity_registry'))
  self.assertNotIn('legacy.unregistered_object_reference',{x.get('code') for x in out['diagnostics']})

 def test_bare_scene_space_is_context_not_prop(self):
  out=legacy_plan_to_canonical(fixture()); rows=[x for x in out['diagnostics'] if x.get('object')=='店内空间']
  self.assertEqual(len(rows),1); self.assertEqual(rows[0]['code'],'legacy.scene_context_reference')

 def test_character_body_part_requires_participant_evidence(self):
  p=fixture(); out=legacy_plan_to_canonical(p); rows=[x for x in out['diagnostics'] if x.get('object')=='店员面部']
  self.assertEqual(rows[0]['code'],'legacy.character_reference_resolved')
  p['shots'][2]['action_beats'][1]['participant_ids']=['CHAR_001']; p['shots'][2]['action_beats'][1]['hand_tool_state']=hands('CHAR_001')
  self.assertIn('legacy.unregistered_object_reference',{x.get('code') for x in legacy_plan_to_canonical(p)['diagnostics']})

 def test_dictionary_zone_alias_maps_only_from_unique_location(self):
  out=legacy_plan_to_canonical(fixture())
  self.assertEqual([b['legacy_source']['location_id'] for b in out['beats']],[ 'LOC_SCENE_001_ZONE_ENTRY','LOC_SCENE_001_ZONE_COUNTER','LOC_SCENE_001_ZONE_COUNTER','LOC_SCENE_001_ZONE_COUNTER'])
  self.assertEqual(sum(x['code']=='legacy.zone_alias_resolved' for x in out['diagnostics']),2)

 def test_unmatched_dictionary_zone_stays_unresolved_without_new_blocker(self):
  p=fixture(); p['shots'][1].update(zone_id='ZONE_UNKNOWN',location='未知区域')
  out=run_legacy_plan_p6_3(p)
  self.assertEqual(out['stages']['P1_legacy_mapping']['status'],'pass')
  self.assertTrue(any(x.get('code')=='legacy.zone_binding_unresolved' for x in out['mapping_diagnostics']))

 def test_ambiguous_dictionary_zone_fails_closed(self):
  p=fixture(); p['story_bible']['scene_bible'][0]['zones'].append({'zone_id':'ZONE_COUNTER_2','description':'吧台区域，木质台面和交接区'})
  p['shots'][1].update(zone_id='ZONE_UNKNOWN',location='吧台区域')
  out=run_legacy_plan_p6_3(p)
  self.assertEqual(out['stages']['P1_legacy_mapping']['status'],'blocked')
  self.assertTrue(any(x.get('code')=='legacy.zone_binding_ambiguous' for x in out['mapping_diagnostics']))

 def test_unknown_concrete_object_remains_blocking(self):
  p=fixture(); p['shots'][2]['action_beats'].append({'subject':'店员','action':'拿起陌生摆件','object':'陌生摆件','participant_ids':['CHAR_002'],'visible_result':'摆件被拿起','hand_tool_state':hands('CHAR_002')})
  out=run_legacy_plan_p6_3(p)
  self.assertEqual(out['stages']['P1_legacy_mapping']['status'],'blocked')
  self.assertIn('legacy.unregistered_object_reference',{x.get('code') for x in out['mapping_diagnostics']})

 def test_physical_interaction_prevents_scene_context_exemption(self):
  p=fixture(); p['shots'][0]['action_beats'][0].update(action='推开一个未知区域道具',object='未知空间区域')
  codes={x.get('code') for x in legacy_plan_to_canonical(p)['diagnostics']}
  self.assertIn('legacy.unregistered_object_reference',codes); self.assertNotIn('legacy.scene_context_reference',codes)

 def test_actual_live_failure_sample_has_no_p1_mapping_blockers(self):
  task=ROOT.parents[2]/'data/ai_director_tasks/c7b6d84f966344779098c9f205b71693.json'
  if not task.exists(): self.skipTest('production fixture missing')
  before=hashlib.sha256(task.read_bytes()).hexdigest(); raw=json.loads(task.read_text(encoding='utf-8'))
  plan=raw['resume_state']['plan']; snapshot=copy.deepcopy(plan)
  out=run_legacy_plan_p6_3(plan,raw['input']['prompt']); after=hashlib.sha256(task.read_bytes()).hexdigest()
  self.assertEqual(plan,snapshot); self.assertEqual(before,after)
  self.assertEqual(out['stages']['P1_legacy_mapping']['status'],'pass')
  self.assertEqual(out['stages']['P1_legacy_mapping']['issue_count'],0)
  self.assertEqual(out['stages']['P0_facts_and_world_state']['status'],'pass')

if __name__=='__main__': unittest.main(verbosity=2)
