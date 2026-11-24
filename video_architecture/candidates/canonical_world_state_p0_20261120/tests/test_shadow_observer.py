from __future__ import annotations
import copy, sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'tests'))
from shadow_observer import observe_completed_plan
from test_offline_pipeline import legacy_conflict_plan

class ShadowObserverTests(unittest.TestCase):
    def plan(self):
        p=legacy_conflict_plan(); p['ai_quality_gate']={'status':'pass','delivery_allowed':True,'issue_count':0}
        p['fingerprint']='original-director-fingerprint'
        return p
    def test_disabled_observer_does_not_call_validator_or_inspect_plan(self):
        called=[]
        def forbidden(*a,**k): called.append(True); raise AssertionError()
        r=observe_completed_plan(None,enabled=False,validator=forbidden)
        self.assertEqual(r['status'],'skipped'); self.assertEqual(called,[])
        self.assertFalse(r['may_change_delivery']); self.assertEqual(r['persistent_writes'],0)
    def test_enabled_observer_is_advisory_and_plan_gate_are_unchanged(self):
        p=self.plan(); before=copy.deepcopy(p)
        r=observe_completed_plan(p,'creative brief',enabled=True)
        self.assertEqual(r['status'],'observed'); self.assertEqual(r['shadow_status'],'blocked')
        self.assertEqual(r['stage_statuses']['P3_physical_feasibility'],'blocked')
        self.assertEqual(p,before); self.assertTrue(r['source_plan_unchanged'])
        self.assertEqual(r['delivery_gate_before'],before['ai_quality_gate'])
        self.assertEqual(r['delivery_gate_after'],before['ai_quality_gate'])
        self.assertTrue(r['delivery_gate_unchanged']); self.assertFalse(r['may_change_delivery'])
        self.assertFalse(r['plan_mutated']); self.assertEqual(r['persistent_writes'],0)
        self.assertEqual(r['provider_calls'],0); self.assertEqual(r['vision_calls'],0); self.assertEqual(r['video_calls'],0)
    def test_validator_receives_a_copy_not_the_caller_plan(self):
        p=self.plan(); before=copy.deepcopy(p)
        def mutating(candidate,prompt,**kwargs):
            candidate['ai_quality_gate']['status']='blocked'; candidate['shots'].clear()
            return {'status':'pass','stages':{},'issue_codes':[]}
        r=observe_completed_plan(p,enabled=True,validator=mutating)
        self.assertEqual(p,before); self.assertEqual(r['status'],'observed'); self.assertTrue(r['source_plan_unchanged'])
        self.assertEqual(r['delivery_gate_after'],before['ai_quality_gate'])
    def test_validator_exception_is_fail_open(self):
        p=self.plan(); before=copy.deepcopy(p)
        def broken(*a,**k): raise RuntimeError('sensitive detail should not escape')
        r=observe_completed_plan(p,enabled=True,validator=broken)
        self.assertEqual(r['status'],'observer_error'); self.assertEqual(r['exception_type'],'RuntimeError')
        self.assertNotIn('sensitive detail',str(r)); self.assertEqual(p,before)
        self.assertFalse(r['may_change_delivery']); self.assertTrue(r['delivery_gate_unchanged'])
    def test_event_identity_is_deterministic_for_same_plan_and_prompt(self):
        p=self.plan(); a=observe_completed_plan(p,'same',enabled=True); b=observe_completed_plan(p,'same',enabled=True)
        c=observe_completed_plan(p,'different',enabled=True)
        self.assertEqual(a['event_id'],b['event_id']); self.assertNotEqual(a['event_id'],c['event_id'])
    def test_prompt_is_hashed_not_returned(self):
        secret='private prompt text do not echo'
        r=observe_completed_plan(self.plan(),secret,enabled=True)
        self.assertNotIn(secret,str(r)); self.assertEqual(len(r['prompt_sha256']),64)
    def test_missing_plan_returns_fail_open_error(self):
        r=observe_completed_plan([],enabled=True)
        self.assertEqual(r['status'],'observer_error'); self.assertFalse(r['may_change_delivery'])
    def test_non_json_plan_fails_open_before_validation(self):
        r=observe_completed_plan({'bad':object()},enabled=True)
        self.assertEqual(r['status'],'observer_error'); self.assertEqual(r['reason'],'plan_not_canonical_json')
        self.assertFalse(r['may_change_delivery'])

if __name__=='__main__': unittest.main(verbosity=2)
