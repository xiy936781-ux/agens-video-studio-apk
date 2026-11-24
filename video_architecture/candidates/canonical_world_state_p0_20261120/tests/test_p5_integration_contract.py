from __future__ import annotations
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
REPO=ROOT.parents[2]

class P5IntegrationContractTests(unittest.TestCase):
    def test_production_insertion_seam_is_after_director_and_before_gate(self):
        source=(REPO/"server.py").read_text(encoding="utf-8")
        start=source.index("def _process_ai_director_task(")
        end=source.index("def _ai_director_task_worker_loop",start)
        body=source[start:end]
        director=body.index("plan = ai_director_team.run_ai_director(")
        observer=body.index("observe_completed_plan")
        gate=body.index("gate = plan.get(\"ai_quality_gate\")")
        self.assertLess(director,observer)
        self.assertLess(observer,gate)
        self.assertIn("director_ai2_candidate import ai_director_team",source)

    def test_live_hook_is_installed_behind_dynamic_flag_and_fail_open(self):
        source=(REPO/"server.py").read_text(encoding="utf-8")
        self.assertIn('shadow_config.get("ai_director_p5_shadow_enabled") is True',source)
        self.assertIn("candidate_module_dir",source)
        self.assertIn("sys.path.insert(0, candidate_module_dir)",source)
        self.assertIn("shadow_sink.append_shadow_report",source)
        self.assertIn("except Exception:",source)

    def test_candidate_contract_records_live_hook_and_one_real_event(self):
        doc=(ROOT/"P5_INTEGRATION_CONTRACT.md").read_text(encoding="utf-8")
        self.assertIn("live hook installed",doc)
        self.assertIn("Live production events observed: **1**",doc)
        self.assertIn("P5_IMPORT_PATH_FIX.patch",doc)

    def test_candidate_observer_isolated_from_production_director(self):
        source=(ROOT/"shadow_observer.py").read_text(encoding="utf-8")
        self.assertNotIn("director_ai2_candidate",source)
        self.assertNotIn("requests.",source)
        self.assertNotIn("urllib.",source)

if __name__=="__main__":unittest.main(verbosity=2)
