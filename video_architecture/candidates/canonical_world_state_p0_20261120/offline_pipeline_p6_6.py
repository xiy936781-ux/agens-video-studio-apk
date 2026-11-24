"""P6.6: deterministic comparison of isolated P6.5-authored scenarios."""
from __future__ import annotations
import copy
from scenario_variants_p6_6 import VARIANTS, P3_POLICY
from offline_pipeline_p6_5 import run_legacy_plan_p6_5

def run_scenario_p6_6(source_plan, prompt, variant_name, *, task_id=None, source_file_sha256=None):
    if variant_name not in VARIANTS:
        raise ValueError(f"unknown P6.6 scenario: {variant_name}")
    candidate = VARIANTS[variant_name](source_plan)
    validation = run_legacy_plan_p6_5(candidate, prompt, task_id=task_id,
        source_file_sha256=source_file_sha256, p3_policy=copy.deepcopy(P3_POLICY), require_p3=True)
    return {"variant": variant_name, "plan": candidate, "validation": validation,
      "status": validation.get("status"), "stages": copy.deepcopy(validation.get("stages", {})),
      "repair_plan_package": copy.deepcopy(validation.get("repair_plan_package", {})),
      "repair_plan_validation": copy.deepcopy(validation.get("repair_plan_validation", {})),
      "model_review_status": "not_rerun_no_provider_calls",
      "auto_apply": False, "production_write": False}

def compare_scenarios_p6_6(source_plan, prompt, variants, *, task_id=None, source_file_sha256=None):
    before = copy.deepcopy(source_plan); results = []
    for name in variants:
        row = run_scenario_p6_6(source_plan, prompt, name, task_id=task_id, source_file_sha256=source_file_sha256)
        row["plan_changed_from_source"] = row["plan"] != before
        row.pop("plan")
        results.append(row)
    return {"candidate": "P6.6", "mode": "offline_isolated_scenario_comparison",
      "task_id": task_id, "source_plan_unchanged": source_plan == before,
      "model_calls": 0, "video_calls": 0, "task_writes": 0, "plan_writes": 0,
      "scenarios": results}
