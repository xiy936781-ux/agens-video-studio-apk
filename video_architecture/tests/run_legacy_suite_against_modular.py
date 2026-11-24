"""Run the existing 106-case AI Director suite against the modular shadow package.

Two historical tests monkeypatch a private helper on the monolith module. After
extraction, that helper is owned by planning.py, so the harness redirects only
those patch targets to the owning module. Test cases and test data are unchanged.
"""
from __future__ import annotations
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import video_architecture.director as modular
import video_architecture.director.planning as planning
sys.modules["ai_director_team"] = modular

source_path = ROOT / "director_ai2_candidate" / "tests" / "test_ai_director_team.py"
source = source_path.read_text(encoding="utf-8")
old_patch = 'patch.object(team,"_normalize_initial_plan"'
new_patch = 'patch.object(planning,"_normalize_initial_plan"'
if source.count(old_patch) != 2:
    raise SystemExit("unexpected_legacy_test_private_patch_count")
source = source.replace(old_patch, new_patch)
module = types.ModuleType("test_ai_director_team_against_modular")
module.__file__ = str(source_path)
module.__dict__["planning"] = planning
exec(compile(source, str(source_path), "exec"), module.__dict__)
result = unittest.TextTestRunner(verbosity=2).run(
    unittest.defaultTestLoader.loadTestsFromModule(module)
)
print("MODULAR_SHADOW_SUITE:", "PASS" if result.wasSuccessful() else "FAIL",
      "tests=", result.testsRun)
raise SystemExit(0 if result.wasSuccessful() else 1)
