from __future__ import annotations
import ast,copy,hashlib,importlib.util,json,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path
CANDIDATE=Path(__file__).resolve().parents[1]
ROOT=CANDIDATE.parents[2]
PATCH=CANDIDATE/'P6_2_PRODUCTION_SHADOW_INTEGRATION.patch'
sys.path.insert(0,str(CANDIDATE));sys.path.insert(0,str(ROOT))
from shadow_observer import observe_completed_plan
from offline_pipeline_p6 import run_legacy_plan_p6
from offline_pipeline_p6_1 import run_legacy_plan_p6_1
from offline_pipeline_p6_2 import run_legacy_plan_p6_2

def load_module(path,name):
 spec=importlib.util.spec_from_file_location(name,path)
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 return module

class P6_2ProductionWiringCandidateTests(unittest.TestCase):
 def _patched_tree(self,tmp):
  base=Path(tmp); (base/'video_architecture/candidates/canonical_world_state_p0_20261120').mkdir(parents=True)
  shutil.copy2(ROOT/'server.py',base/'server.py')
  shutil.copy2(CANDIDATE/'shadow_sink.py',base/'video_architecture/candidates/canonical_world_state_p0_20261120/shadow_sink.py')
  # Accept either an unpatched baseline or the already-deployed version.
  reverse_check=subprocess.run(['patch','--dry-run','--reverse','--batch','-p1','-i',str(PATCH)],cwd=base,text=True,capture_output=True)
  if reverse_check.returncode==0:
   reverse=subprocess.run(['patch','--batch','--reverse','-p1','-i',str(PATCH)],cwd=base,text=True,capture_output=True)
   self.assertEqual(reverse.returncode,0,reverse.stdout+'\n'+reverse.stderr)
  result=subprocess.run(['patch','--batch','-p1','-i',str(PATCH)],cwd=base,text=True,capture_output=True)
  self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
  return base

 def test_patch_applies_to_isolated_copy_and_server_parses(self):
  with tempfile.TemporaryDirectory() as tmp:
   base=self._patched_tree(tmp)
   server=(base/'server.py').read_text(encoding='utf-8')
   ast.parse(server)
   self.assertEqual(server.count('ai_director_p6_2_shadow_enabled'),11)
   self.assertIn('run_legacy_plan_p6_2',server)
   self.assertIn('validators.append(("p6_2", run_legacy_plan_p6_2))',server)
   self.assertIn('validator_profile + ":" + str(shadow_report.get("event_id") or "")',server)

 def test_p5_parent_switch_and_p6_1_control_semantics_are_preserved(self):
  with tempfile.TemporaryDirectory() as tmp:
   base=self._patched_tree(tmp); source=(base/'server.py').read_text(encoding='utf-8')
   start=source.index('def _process_ai_director_task('); end=source.index('def _ai_director_task_worker_loop',start)
   worker=source[start:end]
   p5=worker.index('if shadow_config.get("ai_director_p5_shadow_enabled") is True:')
   p62=worker.index('p6_2_enabled = shadow_config.get("ai_director_p6_2_shadow_enabled") is True')
   self.assertLess(p5,p62)
   self.assertIn('if p6_enabled or p6_1_enabled or p6_2_enabled:',worker)
   self.assertIn('if p6_1_enabled or p6_2_enabled:',worker)
   self.assertIn('if p6_2_enabled:',worker)
   self.assertLess(worker.index('run_legacy_plan_p6\n'),worker.index('run_legacy_plan_p6_1'))
   self.assertLess(worker.index('run_legacy_plan_p6_1\n'),worker.index('run_legacy_plan_p6_2'))
   self.assertEqual(worker.count('except Exception:'),6)

 def test_config_get_post_boolean_validation_and_persistence(self):
  with tempfile.TemporaryDirectory() as tmp:
   base=self._patched_tree(tmp); source=(base/'server.py').read_text(encoding='utf-8')
   self.assertIn('"ai_director_p6_2_shadow_enabled": c.get("ai_director_p6_2_shadow_enabled") is True',source)
   self.assertIn('"ai_director_p6_2_shadow_enabled" in d and not isinstance(d["ai_director_p6_2_shadow_enabled"], bool)',source)
   self.assertIn('current["ai_director_p6_2_shadow_enabled"] = d["ai_director_p6_2_shadow_enabled"]',source)

 def test_three_profiles_write_distinct_events_with_same_source_hash(self):
  task_id='dee895fe2ecb4c85b07a58f2bca5127f'
  task=json.loads((ROOT/'data/ai_director_tasks'/f'{task_id}.json').read_text(encoding='utf-8'))
  plan=copy.deepcopy(task['resume_state']['plan']); before=copy.deepcopy(plan)
  prompt=str((task.get('input') or {}).get('prompt') or '')
  reports=[]
  for profile,validator in (("p6",run_legacy_plan_p6),("p6_1",run_legacy_plan_p6_1),("p6_2",run_legacy_plan_p6_2)):
   report=observe_completed_plan(plan,prompt,enabled=True,validator=validator)
   report['validator_profile']=profile
   report['event_id']=hashlib.sha256((profile+':'+str(report.get('event_id') or '')).encode('utf-8')).hexdigest()
   reports.append(report)
  self.assertEqual(plan,before)
  self.assertTrue(all(x['source_plan_unchanged'] and x['delivery_gate_unchanged'] for x in reports))
  self.assertTrue(all(x['provider_calls']==x['vision_calls']==x['video_calls']==0 for x in reports))
  self.assertEqual(reports[1]['stage_statuses']['P1_legacy_mapping'],'blocked')
  self.assertEqual(reports[2]['stage_statuses']['P1_legacy_mapping'],'pass')
  with tempfile.TemporaryDirectory() as tmp:
   base=self._patched_tree(tmp)
   sink=load_module(base/'video_architecture/candidates/canonical_world_state_p0_20261120/shadow_sink.py','p6_2_shadow_sink_test')
   for report in reports:self.assertTrue(sink.append_shadow_report(tmp,report,production_outcome='blocked'))
   log=Path(tmp)/sink.LOG_NAME; records=[json.loads(x) for x in log.read_text(encoding='utf-8').splitlines()]
   self.assertEqual([x['validator_profile'] for x in records],['p6','p6_1','p6_2'])
   self.assertEqual(len({x['event_id'] for x in records}),3)
   self.assertEqual(len({x['source_plan_sha256'] for x in records}),1)
   self.assertEqual(log.stat().st_mode & 0o777,0o600)
   self.assertNotIn('prompt',records[2]); self.assertNotIn('plan',records[2])

if __name__=='__main__':unittest.main(verbosity=2)
