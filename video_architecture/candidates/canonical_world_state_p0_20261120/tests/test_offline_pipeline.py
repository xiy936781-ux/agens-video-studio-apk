from __future__ import annotations
import copy, json, unittest
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'tests'))
from offline_pipeline import run_legacy_plan, validate_canonical_payload
from repair_transaction import make_document, make_patch, make_set_operation
from test_legacy_adapter import STORY, beat

FIXTURE=json.loads((ROOT/'fixtures/carpenter_sandpaper_world_state.json').read_text())
FACTS, BASE=FIXTURE['canonical_facts'], FIXTURE['beats']
P3={"schema_version":1,"require_reachability":True,"require_tool_path":True}

def legacy_conflict_plan():
    return {"story_bible":copy.deepcopy(STORY),"characters":copy.deepcopy(STORY['characters']),"shots":[{"shot_number":1,"action_beats":[
      beat("右手拿起砂纸","砂纸",("手掌扶住木板","手掌扶住木板"),("空手","持砂纸置于右手掌中")),
      beat("右手沿木板右侧短边打磨","木板短边",("手掌扶住木板","手掌扶住木板"),("持砂纸置于右手掌中","持砂纸置于右手掌中"))]}]}

def p3_valid_beats():
    b=copy.deepcopy(BASE)
    b[1]['physical']={
      'reach_checks':[{'operation_index':0,'actor_id':'CHAR_001','hand':'right','target_anchor_id':'EDGE_A','status':'reachable','basis':'measured','coordinate_frame_id':'FRAME_CARPENTER','target_distance_mm':280,'max_reach_mm':550,'evidence':'Calibrated reach measurement'}],
      'tool_paths':[{'operation_index':0,'tool_id':'PROP_SANDPAPER','actor_id':'CHAR_001','hand':'right','target_anchor_id':'EDGE_A','nodes':['LOC_WORKBENCH','EDGE_A'],'clearance_status':'clear','basis':'measured','coordinate_frame_id':'FRAME_CARPENTER','minimum_clearance_mm':12,'required_clearance_mm':5,'evidence':'Measured swept-volume clearance'}]}
    return b

class OfflinePipelineTests(unittest.TestCase):
    def test_p0_p1_baseline_pass_and_p3_is_off_by_default(self):
        r=validate_canonical_payload(FACTS,BASE)
        self.assertEqual(r['status'],'pass')
        self.assertEqual(r['stages']['P0_facts_and_world_state']['status'],'pass')
        self.assertEqual(r['stages']['P1_legacy_mapping']['status'],'pass')
        self.assertEqual(r['stages']['P3_physical_feasibility']['status'],'off')
    def test_p0_locked_target_flip_blocks(self):
        b=copy.deepcopy(BASE); b[1]['operations'][0]['target_anchor_id']='EDGE_B'
        r=validate_canonical_payload(FACTS,b)
        self.assertEqual(r['status'],'blocked'); self.assertIn('world.locked_target_anchor',r['issue_codes'])
        self.assertEqual(r['stages']['P0_facts_and_world_state']['status'],'blocked')
    def test_p1_mapping_conflict_blocks_legacy_plan(self):
        r=run_legacy_plan(legacy_conflict_plan(),'用砂纸沿木板左侧短边打磨')
        self.assertEqual(r['status'],'blocked'); self.assertEqual(r['stages']['P1_legacy_mapping']['status'],'blocked')
        self.assertIn('world.legacy_mapping_blocker',r['issue_codes'])
    def test_p3_without_any_tool_use_is_not_reported_as_a_pass(self):
        b=copy.deepcopy(BASE); b[1]["operations"]=[]
        # Remove the fixture's required action so P0 reports the missing operation.
        facts=copy.deepcopy(FACTS); facts["action_constraints"]=[]
        r=validate_canonical_payload(facts,b,p3_policy=P3)
        self.assertEqual(r['stages']['P3_physical_feasibility']['status'],'not_applicable_no_tool_use')
        self.assertEqual(r['stages']['P3_physical_feasibility']['details']['tool_use_operation_count'],0)
    def test_p3_missing_reach_and_path_blocks(self):
        r=validate_canonical_payload(FACTS,BASE,p3_policy=P3)
        self.assertEqual(r['status'],'blocked'); self.assertEqual(r['stages']['P3_physical_feasibility']['status'],'blocked')
        self.assertIn('physical.reach_check_missing',r['issue_codes']); self.assertIn('physical.tool_path_missing',r['issue_codes'])
    def test_p3_measured_evidence_passes_end_to_end(self):
        r=validate_canonical_payload(FACTS,p3_valid_beats(),p3_policy=P3)
        self.assertEqual(r['status'],'pass'); self.assertEqual(r['stages']['P3_physical_feasibility']['status'],'pass')
    def test_p2_atomic_patch_commits_then_pipeline_revalidates(self):
        plan=legacy_conflict_plan(); original=copy.deepcopy(plan); prompt='用砂纸沿木板左侧短边打磨'
        doc=make_document(plan,prompt); ops=[]
        for field in ('action','world_state_delta','visible_result'):
            old=doc['legacy_plan']['shots'][0]['action_beats'][1][field]
            ops.append(make_set_operation(doc,1,f'action_beats/1/{field}',old.replace('右侧短边','左侧短边')))
        patch=make_patch(doc,ops,['legacy.target_side_lower_priority_conflict'])
        r=run_legacy_plan(plan,prompt,repair_patch=patch)
        self.assertTrue(r['p2_patch_committed']); self.assertEqual(r['stages']['P2_atomic_repair']['status'],'committed')
        self.assertEqual(r['status'],'pass'); self.assertEqual(r['issue_codes'],[])
        self.assertEqual(plan,original); self.assertTrue(r['source_plan_unchanged'])
        self.assertEqual(r['source_plan_sha256_before'],r['source_plan_sha256_after'])
    def test_p2_incomplete_patch_rolls_back_and_original_stays_blocked(self):
        plan=legacy_conflict_plan(); original=copy.deepcopy(plan); prompt='用砂纸沿木板左侧短边打磨'
        doc=make_document(plan,prompt)
        op=make_set_operation(doc,1,'action_beats/1/action',doc['legacy_plan']['shots'][0]['action_beats'][1]['action'].replace('右侧短边','左侧短边'))
        patch=make_patch(doc,[op],['legacy.target_side_lower_priority_conflict'])
        r=run_legacy_plan(plan,prompt,repair_patch=patch)
        self.assertFalse(r['p2_patch_committed']); self.assertEqual(r['stages']['P2_atomic_repair']['status'],'rolled_back')
        self.assertEqual(r['status'],'blocked'); self.assertEqual(plan,original)
    def test_p2_malformed_patch_is_rejected_without_mutation(self):
        plan=legacy_conflict_plan(); original=copy.deepcopy(plan)
        r=run_legacy_plan(plan,'用砂纸沿木板左侧短边打磨',repair_patch={'not':'a patch'})
        self.assertEqual(r['stages']['P2_atomic_repair']['status'],'rejected'); self.assertEqual(plan,original)
    def test_legacy_input_is_never_mutated(self):
        plan=legacy_conflict_plan(); original=copy.deepcopy(plan)
        run_legacy_plan(plan,'用砂纸沿木板左侧短边打磨',p3_policy=P3)
        self.assertEqual(plan,original)

if __name__=='__main__': unittest.main(verbosity=2)
