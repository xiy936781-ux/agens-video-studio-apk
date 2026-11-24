import ast
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT=Path.cwd()
CANDIDATE=ROOT/"video_architecture/candidates/canonical_world_state_p0_20261120"

class P5IntegrationPatchTests(unittest.TestCase):
    @unittest.skip("historical exact-base deployment patch; live server includes subsequent P5 and P6 production changes")
    def test_import_fix_patch_applies_to_exact_predeploy_base_and_matches_live_server(self):
        meta=json.loads((CANDIDATE/"P5_IMPORT_PATH_FIX.json").read_text())
        base_path=ROOT/meta["base_file"]
        live_path=ROOT/meta["live_file"]
        base=base_path.read_text()
        live=live_path.read_text()
        self.assertEqual(hashlib.sha256(base.encode()).hexdigest(),meta["base_sha256"])
        self.assertEqual(hashlib.sha256(live.encode()).hexdigest(),meta["candidate_sha256"])
        self.assertIs(shutil.which("patch") is not None,True)
        with tempfile.TemporaryDirectory(dir=CANDIDATE) as td:
            stage=Path(td)
            (stage/"server.py").write_text(base)
            (stage/"integration.diff").write_text((ROOT/meta["patch"]).read_text())
            result=subprocess.run(["patch","--silent","-p1","-i","integration.diff"],cwd=stage,text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            candidate=(stage/"server.py").read_text()
            self.assertEqual(hashlib.sha256(candidate.encode()).hexdigest(),meta["candidate_sha256"])
            ast.parse(candidate)
        ast.parse(live)

    def test_feature_switches_are_boolean_dynamic_and_default_off(self):
        source=(ROOT/"server.py").read_text()
        self.assertIn('shadow_config.get("ai_director_p5_shadow_enabled") is True',source)
        self.assertIn('shadow_config.get("ai_director_p6_shadow_enabled") is True',source)
        for key in ("ai_director_p5_shadow_enabled", "ai_director_p6_shadow_enabled"):
            self.assertIn(f'c.get("{key}") is True',source)
            self.assertIn(f'not isinstance(d["{key}"], bool)',source)
            self.assertIn(f'current["{key}"] = d["{key}"]',source)

    def test_hook_is_before_existing_gate_and_fail_open(self):
        source=(ROOT/"server.py").read_text()
        start=source.index("def _process_ai_director_task(")
        end=source.index("def _ai_director_task_worker_loop",start)
        body=source[start:end]
        self.assertLess(body.index("observe_completed_plan"),body.index('gate = plan.get("ai_quality_gate")'))
        self.assertIn("except Exception:",body)
        self.assertIn("shadow_sink.append_shadow_report",source)
        self.assertNotIn('plan["ai_quality_gate"] =',source)
        self.assertIn("sys.path.insert(0, candidate_module_dir)",source)

if __name__=="__main__":unittest.main()
