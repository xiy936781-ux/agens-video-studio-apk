"""Isolated P6.1 offline validator; never imported by the production P5/P6 worker."""
from __future__ import annotations
import copy,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from legacy_adapter_p6_2 import legacy_plan_to_canonical
from offline_pipeline import validate_canonical_payload

def run_legacy_plan_p6_2(legacy_plan,prompt="",p3_policy=None,require_p3=False):
    """Run P6.1 mapping plus existing canonical validators on private data only.

    The specific empty-object/physical-action conflict maps to the existing
    unregistered-object blocker for RuleEngine evaluation. Original P6.1
    diagnostics remain visible in the returned report.
    """
    if not isinstance(legacy_plan,dict):
        return {"schema_version":1,"pipeline":"canonical_director_validation_p6_2_offline","status":"blocked","error":"legacy_plan_must_be_object","stages":{}}
    original=copy.deepcopy(legacy_plan)
    converted=legacy_plan_to_canonical(legacy_plan,str(prompt or ""))
    validation_diags=copy.deepcopy(converted.get("diagnostics",[]))
    for row in validation_diags:
        if not isinstance(row,dict):continue
        if row.get("code")=="legacy.empty_object_with_physical_action":
            row["p6_2_reason_code"]=row["code"]
            row["code"]="legacy.unregistered_object_reference"
        elif row.get("code")=="legacy.zone_binding_ambiguous":
            row["p6_2_reason_code"]=row["code"]
            row["code"]="legacy.zone_missing"
    result=validate_canonical_payload(
        converted.get("facts",{}),converted.get("beats",[]),validation_diags,
        p3_policy=p3_policy,require_p3=require_p3)
    result["pipeline"]="canonical_director_validation_p6_2_offline"
    result["mapping_diagnostics"]=copy.deepcopy(converted.get("diagnostics",[]))
    result["p2_repair"]={"status":"not_requested","reason":"P6.1 is an offline mapping precision replay; no text repair is applied."}
    result["stages"]["P2_atomic_repair"]={"status":"not_requested","issue_count":0}
    result["adapter_summary"]=copy.deepcopy(converted.get("summary",{}))
    result["source_plan_unchanged"]=(legacy_plan==original)
    return result
