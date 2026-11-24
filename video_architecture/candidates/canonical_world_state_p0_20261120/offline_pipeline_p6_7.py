"""P6.7 deterministic reviewer-finding refinement validation; offline only."""
from __future__ import annotations
import copy
from refinements_p6_7 import BUILDERS
from offline_pipeline_p6_5 import run_legacy_plan_p6_5
from scenario_variants_p6_6 import P3_POLICY

def run_refinement_p6_7(source_plan, prompt, variant, *, task_id=None, source_file_sha256=None):
    if variant not in BUILDERS:
        raise ValueError(f"unknown P6.7 refinement: {variant}")
    source_snapshot = copy.deepcopy(source_plan)
    candidate = BUILDERS[variant](source_plan)
    validation = run_legacy_plan_p6_5(candidate, prompt, task_id=task_id,
      source_file_sha256=source_file_sha256, p3_policy=copy.deepcopy(P3_POLICY), require_p3=True)
    return {"candidate":"P6.7", "variant":variant, "plan":candidate,
      "validation":validation, "status":validation.get("status"),
      "stages":copy.deepcopy(validation.get("stages",{})),
      "p6_5_package_status":validation.get("repair_plan_package",{}).get("status"),
      "p6_5_package_validation":validation.get("repair_plan_validation",{}),
      "source_plan_unchanged":source_plan == source_snapshot,
      "auto_apply":False, "production_write":False, "five_review_rerun":False}
