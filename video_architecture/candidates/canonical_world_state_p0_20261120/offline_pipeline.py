"""P4 unified offline validation pipeline for P0-P3 and optional P2 patch replay."""
from __future__ import annotations
import copy
from pathlib import Path
from canonical_world_state import validate_fact_registry
from legacy_adapter import legacy_plan_to_canonical
from repair_transaction import RepairTransactionError, apply_repair_transaction, make_document
from rule_adapter import BLOCKING_MAPPING_CODES, canonical_world_state_rule
from video_architecture.rules.engine import RuleEngine

RULE_SET = "canonical_world_state_shadow_v1"
ROOT = Path(__file__).resolve().parent
_ENGINE = RuleEngine(validators={"world.canonical_world_state": canonical_world_state_rule}, rule_sets_path=ROOT / "shadow_rule_sets.json")


def _project(facts, beats, diagnostics, p3_policy=None, require_p3=False):
    payload = {"schema_version": 1, "canonical_facts": copy.deepcopy(facts), "beats": copy.deepcopy(beats), "mapping_diagnostics": copy.deepcopy(diagnostics or [])}
    if p3_policy is not None: payload["physical_feasibility"] = copy.deepcopy(p3_policy)
    if require_p3: payload["require_physical_feasibility"] = True
    return {"extensions": {"ai_video_studio": {"canonical_world_state": payload}}}


def _stage(status, count=0, details=None):
    row = {"status": status, "issue_count": count}
    if details is not None: row["details"] = details
    return row


def validate_canonical_payload(facts, beats, mapping_diagnostics=None, p3_policy=None, require_p3=False):
    """Run P0 facts/state, P1 mapping, and optional P3 via the shared RuleEngine."""
    facts_index, fact_errors = validate_fact_registry(facts)
    project = _project(facts, beats, mapping_diagnostics or [], p3_policy, require_p3)
    result = _ENGINE.evaluate(project, RULE_SET)
    issues = result.get("issues", [])
    codes = {x.get("rule_id") for x in issues if isinstance(x, dict)}
    p0_issues = [x for x in issues if isinstance(x, dict) and x.get("rule_id") != "world.legacy_mapping_blocker" and not str(x.get("rule_id", "")).startswith("physical.")]
    p1_issues = [x for x in issues if isinstance(x, dict) and x.get("rule_id") == "world.legacy_mapping_blocker"]
    p3_issues = [x for x in issues if isinstance(x, dict) and str(x.get("rule_id", "")).startswith("physical.")]
    blocking_diags = [x for x in (mapping_diagnostics or []) if isinstance(x, dict) and x.get("code") in BLOCKING_MAPPING_CODES]
    recoverable_diags = [x for x in (mapping_diagnostics or []) if isinstance(x, dict) and x.get("code") not in BLOCKING_MAPPING_CODES]
    p0_status = "blocked" if p0_issues else "pass"
    p1_status = "blocked" if blocking_diags else "pass"
    tool_use_count = sum(1 for beat in (beats if isinstance(beats, list) else []) if isinstance(beat, dict) for op in (beat.get("operations") if isinstance(beat.get("operations"), list) else []) if isinstance(op, dict) and op.get("type") == "use")
    if p3_policy is None and not require_p3:
        p3_status = "off"
    elif p3_issues:
        p3_status = "blocked"
    elif tool_use_count == 0 and isinstance(p3_policy, dict) and (p3_policy.get("require_reachability", True) or p3_policy.get("require_tool_path", True)):
        p3_status = "not_applicable_no_tool_use"
    else:
        p3_status = "pass"
    return {
        "schema_version": 1,
        "pipeline": "canonical_director_validation_p4",
        "status": "pass" if result.get("status") == "pass" else "blocked",
        "rule_engine": {"rule_set_id": result.get("rule_set_id"), "status": result.get("status"), "rules_executed": result.get("rules_executed", []), "issue_count": result.get("issue_count", len(issues)), "error_count": result.get("error_count", len(issues))},
        "stages": {
            "P0_facts_and_world_state": _stage(p0_status, len(p0_issues)),
            "P1_legacy_mapping": _stage(p1_status, len(blocking_diags), {"blocking_diagnostic_count": len(blocking_diags), "recoverable_diagnostic_count": len(recoverable_diags)}),
            "P2_atomic_repair": _stage("available_not_requested"),
            "P3_physical_feasibility": _stage(p3_status, len(p3_issues), {"tool_use_operation_count": tool_use_count}),
        },
        "canonical_summary": {"entity_count": len(facts_index.get("entities", {})), "location_count": len(facts_index.get("locations", {})), "anchor_count": len(facts_index.get("anchors", {})), "beat_count": len(beats) if isinstance(beats, list) else 0},
        "mapping_diagnostics": copy.deepcopy(mapping_diagnostics or []),
        "recoverable_diagnostic_count": len(recoverable_diags),
        "issues": issues,
        "issue_codes": sorted(str(x) for x in codes if x is not None),
        "fact_registry_precheck_issue_count": len(fact_errors),
    }


def run_legacy_plan(legacy_plan, prompt="", p3_policy=None, require_p3=False, repair_patch=None):
    """Convert a legacy plan, optionally apply a P2 patch to a private copy, then validate.

    The caller's plan is never mutated. Rejected/incomplete patches roll back and the
    original plan is validated. No task file, DB, provider or service is touched.
    """
    if not isinstance(legacy_plan, dict):
        return {"schema_version": 1, "pipeline": "canonical_director_validation_p4", "status": "blocked", "error": "legacy_plan_must_be_object", "stages": {}}
    original = copy.deepcopy(legacy_plan)
    patch_report = {"status": "not_requested", "committed": False}
    selected = copy.deepcopy(original)
    if repair_patch is not None:
        doc = make_document(original, prompt)
        try:
            transaction = apply_repair_transaction(doc, repair_patch)
            patch_report = {k: copy.deepcopy(v) for k, v in transaction.items() if k != "document"}
            patch_report["status"] = "committed" if transaction.get("committed") else "rolled_back"
            if transaction.get("committed"):
                selected = copy.deepcopy(transaction["document"]["legacy_plan"])
        except RepairTransactionError as exc:
            patch_report = {"status": "rejected", "committed": False, "reason": str(exc)}
    converted = legacy_plan_to_canonical(selected, prompt)
    report = validate_canonical_payload(converted["facts"], converted["beats"], converted["diagnostics"], p3_policy, require_p3)
    report["stages"]["P2_atomic_repair"] = _stage(patch_report["status"], len(patch_report.get("remaining_issue_codes", [])), {k: v for k, v in patch_report.items() if k not in ("document",)})
    report["status"] = "pass" if report["status"] == "pass" else "blocked"
    report["source_plan_unchanged"] = legacy_plan == original
    report["source_plan_sha256_before"] = __import__("repair_transaction").digest(original)
    report["source_plan_sha256_after"] = __import__("repair_transaction").digest(legacy_plan)
    report["canonical_conversion_summary"] = converted.get("summary", {})
    report["mapping_diagnostics"] = copy.deepcopy(converted.get("diagnostics", []))
    report["p2_patch_committed"] = bool(patch_report.get("committed"))
    return report
