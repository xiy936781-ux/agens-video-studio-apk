from __future__ import annotations
import copy,hashlib,json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from cross_shot_continuity_p6_4 import validate_cross_shot_continuity_p6_4
from offline_pipeline_p6_4 import run_legacy_plan_p6_4

def slot(before,after): return {"before":before,"during":before,"after":after}
def actor(left_b='空手',left_a='空手',right_b='空手',right_a='空手'):
 return {"left_hand":slot(left_b,left_a),"right_hand":slot(right_b,right_a),"tools":slot('无工具','无工具')}
def beat(subject,action,participants,states,**extra):
 return {"subject":subject,"action":action,"object":extra.pop('object','无'),"visible_result":extra.pop('visible_result',action),"world_state_delta":extra.pop('world_state_delta',action),"participant_ids":participants,"hand_tool_state":{"participants":states},**extra}

def base_plan():
 return {"characters":[{"id":"CHAR_001","name":"避雨客人"},{"id":"CHAR_002","name":"店员"}],
  "story_bible":{"characters":[{"id":"CHAR_001","name":"避雨客人"},{"id":"CHAR_002","name":"店员"}],"visual_bible":{"props":[{"id":"PROP_CUP","name":"白色陶瓷咖啡杯"}]},
   "scene_bible":[{"scene_id":"SCENE_001","zones":[{"zone_id":"ZONE_ENTRY","description":"入口区域"},{"zone_id":"ZONE_COUNTER","description":"吧台区域"}]}]},
  "entity_registry":[{"id":"PROP_CUP","type":"prop","name":"白色陶瓷咖啡杯"}],"target_seconds":20,"shots":[]}

class P6_4ContinuityTests(unittest.TestCase):
 def test_real_failure_sample_flags_only_missing_visible_walk(self):
  task=ROOT.parents[2]/'data/ai_director_tasks/c7b6d84f966344779098c9f205b71693.json'
  self.assertTrue(task.exists())
  before=hashlib.sha256(task.read_bytes()).hexdigest(); raw=json.loads(task.read_text(encoding='utf-8'))
  plan=raw['resume_state']['plan']; snapshot=copy.deepcopy(plan)
  result=run_legacy_plan_p6_4(plan,raw['input']['prompt'])
  after=hashlib.sha256(task.read_bytes()).hexdigest()
  self.assertEqual(plan,snapshot); self.assertEqual(before,after)
  self.assertEqual(result['stages']['P0_facts_and_world_state']['status'],'pass')
  self.assertEqual(result['stages']['P1_legacy_mapping']['status'],'pass')
  self.assertEqual(result['stages']['P4_cross_shot_continuity']['status'],'blocked')
  self.assertEqual([x['code'] for x in result['continuity_diagnostics']],['continuity.cross_zone_move_not_visible'])

 def test_visible_walk_before_handover_passes(self):
  p=base_plan(); p['shots']=[
   {"shot_number":1,"zone_id":"ZONE_ENTRY","action_beats":[beat('避雨客人','站在入口等待',['CHAR_001'],{'CHAR_001':actor()})]},
   {"shot_number":2,"zone_id":"ZONE_COUNTER","route_from_previous":"CHAR_001从入口区域（ZONE_ENTRY）走近吧台（ZONE_COUNTER），到达交接区。","action_beats":[
    beat('避雨客人','从入口走到吧台交接区并停步',['CHAR_001'],{'CHAR_001':actor()},start_seconds=0,end_seconds=3),
    beat('避雨客人','接过店员递来的咖啡杯',['CHAR_001'],{'CHAR_001':actor('空手','托住咖啡杯左侧杯底')},start_seconds=3,end_seconds=7)
   ]}
  ]
  out=validate_cross_shot_continuity_p6_4(p)
  self.assertNotIn('continuity.cross_zone_move_not_visible',{x['code'] for x in out['issues']})

 def test_opening_claim_without_timed_walk_is_blocking(self):
  p=base_plan(); p['shots']=[{"shot_number":1,"zone_id":"ZONE_ENTRY","action_beats":[beat('避雨客人','站在入口',['CHAR_001'],{'CHAR_001':actor()})]},
   {"shot_number":2,"zone_id":"ZONE_COUNTER","route_from_previous":"CHAR_001从入口区域（ZONE_ENTRY）走近吧台（ZONE_COUNTER），在镜头开始前到达。","opening_state":"CHAR_001已到达吧台","action_beats":[beat('避雨客人','伸手接过咖啡杯',['CHAR_001'],{'CHAR_001':actor()})]}]
  codes={x['code'] for x in validate_cross_shot_continuity_p6_4(p)['issues']}
  self.assertIn('continuity.cross_zone_move_not_visible',codes)

 def test_destination_opening_state_conflicts_with_later_visible_walk(self):
  p=base_plan(); p['shots']=[
   {"shot_number":1,"zone_id":"ZONE_ENTRY","world_state_after":{"CHAR_001":"位于入口区域（ZONE_ENTRY）"},"action_beats":[beat('避雨客人','站在入口',['CHAR_001'],{'CHAR_001':actor()})]},
   {"shot_number":2,"zone_id":"ZONE_COUNTER","location":"吧台区域","route_from_previous":"CHAR_001从入口区域（ZONE_ENTRY）走近吧台（ZONE_COUNTER），到达交接区。","world_state_before":{"CHAR_001":"已经位于吧台交接区（ZONE_COUNTER）"},"action_beats":[
    beat('避雨客人','从入口走到吧台交接区并停步',['CHAR_001'],{'CHAR_001':actor()},start_seconds=0,end_seconds=3),
    beat('避雨客人','接过店员递来的咖啡杯',['CHAR_001'],{'CHAR_001':actor()},start_seconds=3,end_seconds=7)
   ]}
  ]
  codes={x['code'] for x in validate_cross_shot_continuity_p6_4(p)['issues']}
  self.assertIn('continuity.opening_state_preempts_movement',codes)

 def test_same_beat_handover_requires_both_holders_and_action(self):
  p=base_plan(); p['shots']=[{"shot_number":1,"zone_id":"ZONE_COUNTER","action_beats":[
   beat('店员','双手端着咖啡杯',['CHAR_002'],{'CHAR_002':actor('空手','托住杯底左侧','空手','扶住杯身右侧')},object='PROP_CUP'),
   beat('避雨客人','客人接过咖啡杯，店员释放双手',['CHAR_001','CHAR_002'],{
    'CHAR_001':actor('空手','托住杯底','空手','扶住杯身'),
    'CHAR_002':actor('托住杯底','空手','扶住杯身','空手')},object='PROP_CUP')
  ]}]
  out=validate_cross_shot_continuity_p6_4(p)
  self.assertNotIn('continuity.prop_handover_not_explicit',{x['code'] for x in out['issues']})
  p['shots'][0]['action_beats'][1]['participant_ids']=['CHAR_001']
  out=validate_cross_shot_continuity_p6_4(p)
  self.assertIn('continuity.prop_handover_not_explicit',{x['code'] for x in out['issues']})

 def test_holder_cannot_change_silently_across_cut(self):
  p=base_plan(); p['shots']=[
   {"shot_number":1,"action_beats":[beat('店员','端着咖啡杯',['CHAR_002'],{'CHAR_002':actor('空手','托住咖啡杯','空手','扶住咖啡杯')},object='PROP_CUP')]},
   {"shot_number":2,"action_beats":[beat('店员','微笑注视客人',['CHAR_002'],{'CHAR_002':actor('空手','空手','空手','空手')},object='PROP_CUP')]}
  ]
  codes={x['code'] for x in validate_cross_shot_continuity_p6_4(p)['issues']}
  self.assertIn('continuity.prop_holder_discontinuity_across_cut',codes)

 def test_semantically_equal_boundary_text_creates_copy_proposal_not_mutation(self):
  p=base_plan(); p['shots']=[
   {"shot_number":1,"action_beats":[beat('避雨客人','保持托杯',['CHAR_001'],{'CHAR_001':actor('左手托住白色陶瓷咖啡杯左侧杯底，位于吧台边缘','左手托住白色陶瓷咖啡杯左侧杯底，位于吧台边缘')})]},
   {"shot_number":2,"action_beats":[beat('避雨客人','继续托杯',['CHAR_001'],{'CHAR_001':actor('左手托住杯底左侧','左手托住杯底左侧')})]}
  ]
  before=copy.deepcopy(p); out=validate_cross_shot_continuity_p6_4(p)
  self.assertEqual(p,before); self.assertEqual(out['issues'],[])
  self.assertTrue(any(x['code']=='continuity.safe_exact_state_copy_candidate' for x in out['proposals']))

 def test_conflicting_boundary_state_is_blocking(self):
  p=base_plan(); p['shots']=[
   {"shot_number":1,"action_beats":[beat('避雨客人','托杯',['CHAR_001'],{'CHAR_001':actor('空手','左手托住白色陶瓷咖啡杯左侧杯底')})]},
   {"shot_number":2,"action_beats":[beat('避雨客人','空手',['CHAR_001'],{'CHAR_001':actor('空手','空手')})]}
  ]
  codes={x['code'] for x in validate_cross_shot_continuity_p6_4(p)['issues']}
  self.assertIn('continuity.cross_shot_hand_state_conflict',codes)

 def test_hand_motion_word_is_not_mistaken_for_character_walk(self):
  p=base_plan(); p['shots']=[{"shot_number":1,"zone_id":"ZONE_ENTRY","action_beats":[beat('避雨客人','站在入口',['CHAR_001'],{'CHAR_001':actor()})]},
   {"shot_number":2,"zone_id":"ZONE_COUNTER","route_from_previous":"CHAR_001从入口区域（ZONE_ENTRY）走近吧台（ZONE_COUNTER），到达吧台。","action_beats":[beat('避雨客人','接住杯子，店员移开双手',['CHAR_001'],{'CHAR_001':actor()})]}]
  codes={x['code'] for x in validate_cross_shot_continuity_p6_4(p)['issues']}
  self.assertIn('continuity.cross_zone_move_not_visible',codes)
  self.assertNotIn('continuity.movement_after_interaction',codes)

if __name__=='__main__': unittest.main(verbosity=2)
