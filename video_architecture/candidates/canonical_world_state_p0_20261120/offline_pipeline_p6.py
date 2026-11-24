"""P6-only offline pipeline using the isolated P6 legacy adapter."""
from __future__ import annotations
import copy,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from legacy_adapter_p6 import legacy_plan_to_canonical
from offline_pipeline import validate_canonical_payload


def run_legacy_plan_p6(legacy_plan,prompt="",p3_policy=None,require_p3=False):
    """Convert with P6 rules, then reuse the deterministic P0/P1/P3 RuleEngine.

    This wrapper does not invoke P2 transactions or write to task/plan stores.
    The caller's plan is only read and remains byte-for-byte equivalent by value.
    """
    if not isinstance(legacy_plan,dict):
        return {"schema_version":1,"pipeline":"canonical_director_validation_p6_offline","status":"blocked","error":"legacy_plan_must_be_object","stages":{}}
    original=copy.deepcopy(legacy_plan)
    converted=legacy_plan_to_canonical(legacy_plan,str(prompt or ""))
    result=validate_canonical_payload(
        converted.get("facts",{}),converted.get("beats",[]),
        converted.get("diagnostics",[]),p3_policy=p3_policy,require_p3=require_p3)
    result["pipeline"]="canonical_director_validation_p6_offline"
    result["p2_repair"]={"status":"not_requested","reason":"P6 replay only tests deterministic mapping; no text-only repair patch is applied."}
    result["stages"]["P2_atomic_repair"]={"status":"not_requested","issue_count":0}
    result["adapter_summary"]=copy.deepcopy(converted.get("summary",{}))
    result["source_plan_unchanged"]=(legacy_plan==original)
    return result
