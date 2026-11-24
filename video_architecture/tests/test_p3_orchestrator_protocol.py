from __future__ import annotations
import sys, types, unittest
from pathlib import Path
import video_architecture.director as modular
import video_architecture.director.planning as planning

ROOT=Path(__file__).resolve().parents[2]
sys.modules["ai_director_team"]=modular
_source=(ROOT/"director_ai2_candidate/tests/test_ai_director_team.py").read_text(encoding="utf-8")
_source=_source.replace('patch.object(team,"_normalize_initial_plan"','patch.object(planning,"_normalize_initial_plan"')
_fixture=types.ModuleType("p3_fixture_team")
_fixture.__file__=str(ROOT/"director_ai2_candidate/tests/test_ai_director_team.py")
_fixture.__dict__["planning"]=planning
exec(compile(_source,_fixture.__file__,"exec"),_fixture.__dict__)

class P3OrchestratorProtocolTests(unittest.TestCase):
    def test_real_shadow_flow_persists_stable_issue_identity_and_verified_repair_coverage(self):
        fake=_fixture.FakeModel("pass_after_repair")
        plan=modular.run_ai_director("厨师完成备餐",30,"agnes-video-2.5-flash","fake-token",fake)
        history=plan["ai_director_team"]["history"]
        first=history[0]
        findings=first["canonical_findings"]
        self.assertEqual(len(findings),1)
        self.assertEqual(findings[0]["entity_ref"],{"kind":"shot","id":"shot_0001"})
        self.assertEqual(findings[0]["field_path"],"shot:shot_0001.visual_prompt")
        self.assertEqual(findings[0]["reviewers"],["action_reviewer"])
        repair=first["repair"]
        self.assertEqual(repair["status"],"applied")
        self.assertEqual(len(repair["canonical_coverage"]),1)
        coverage=repair["canonical_coverage"][0]
        self.assertTrue(coverage["all_issues_covered"],coverage)
        self.assertEqual(coverage["changed_issue_count"],1)
        self.assertEqual(fake.repair_calls,1)
        self.assertEqual(plan["ai_quality_gate"]["status"],"pass")

    def test_final_plan_contains_only_current_cycle_canonical_issues(self):
        fake=_fixture.FakeModel("pass_after_repair")
        plan=modular.run_ai_director("厨师完成备餐",30,"agnes-video-2.5-flash","fake-token",fake)
        self.assertEqual(plan["canonical_review_findings"],[])

if __name__ == "__main__": unittest.main()
