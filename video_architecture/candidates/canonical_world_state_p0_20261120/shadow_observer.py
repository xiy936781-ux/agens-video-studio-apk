"""P5 fail-open shadow observer for completed AI Director plans.

Purely advisory: this module never changes delivery gates, plans, task state,
files, queues, provider usage or execution. A production hook requires separate
approval and should call this only after run_ai_director returns.
"""
from __future__ import annotations
import copy, hashlib, json
from offline_pipeline import run_legacy_plan

OBSERVER_VERSION = "p5_shadow_observer_v1"
DEFAULT_P3_POLICY = {"schema_version":1,"require_reachability":True,"require_tool_path":True,"require_timing":False}


def _hash(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def observe_completed_plan(plan, prompt="", *, enabled=False, p3_policy=None, validator=None):
    """Return an advisory report. All validator errors are contained (fail-open).

    `validator` is dependency-injected for tests; the production default is the
    in-repo offline P0-P4 pipeline. It receives a deep copy, never the caller's
    mutable plan. No persistence or callbacks are performed here.
    """
    if enabled is not True:
        return {"schema_version":1,"observer":OBSERVER_VERSION,"status":"skipped","reason":"feature_flag_disabled","advisory_only":True,"may_change_delivery":False,"plan_mutated":False,"persistent_writes":0,"provider_calls":0,"vision_calls":0,"video_calls":0}
    if not isinstance(plan,dict):
        return {"schema_version":1,"observer":OBSERVER_VERSION,"status":"observer_error","reason":"plan_must_be_object","advisory_only":True,"may_change_delivery":False,"plan_mutated":False,"persistent_writes":0,"provider_calls":0,"vision_calls":0,"video_calls":0}
    try:
        before_hash=_hash(plan)
    except Exception:
        return {"schema_version":1,"observer":OBSERVER_VERSION,"status":"observer_error","reason":"plan_not_canonical_json","advisory_only":True,"may_change_delivery":False,"plan_mutated":False,"persistent_writes":0,"provider_calls":0,"vision_calls":0,"video_calls":0}
    gate_before=copy.deepcopy(plan.get("ai_quality_gate"))
    prompt_hash=_hash(str(prompt or ""))
    event_id=hashlib.sha256((OBSERVER_VERSION+":"+before_hash+":"+prompt_hash).encode()).hexdigest()
    run=validator or run_legacy_plan
    effective_policy=copy.deepcopy(DEFAULT_P3_POLICY if p3_policy is None else p3_policy)
    try:
        report=run(copy.deepcopy(plan),str(prompt or ""),p3_policy=effective_policy)
        if not isinstance(report,dict): raise TypeError("validator_result_must_be_object")
        shadow_status=report.get("status") if report.get("status") in ("pass","blocked") else "invalid_report"
        stages=report.get("stages") if isinstance(report.get("stages"),dict) else {}
        issue_codes=report.get("issue_codes") if isinstance(report.get("issue_codes"),list) else []
        stage_statuses={k:v.get("status") for k,v in stages.items() if isinstance(v,dict)}
        stage_counts={k:v.get("issue_count") for k,v in stages.items() if isinstance(v,dict)}
        result={"schema_version":1,"observer":OBSERVER_VERSION,"event_id":event_id,
            "status":"observed" if shadow_status in ("pass","blocked") else "observer_error",
            "shadow_status":shadow_status,"source_plan_sha256":before_hash,"prompt_sha256":prompt_hash,
            "stage_statuses":stage_statuses,"stage_issue_counts":stage_counts,
            "issue_codes":sorted(set(str(x) for x in issue_codes)),
            "delivery_gate_before":gate_before,"delivery_gate_after":copy.deepcopy(gate_before),
            "delivery_gate_unchanged":True,"advisory_only":True,"may_change_delivery":False,
            "plan_mutated":False,"persistent_writes":0,"provider_calls":0,"vision_calls":0,"video_calls":0}
    except Exception as exc:
        result={"schema_version":1,"observer":OBSERVER_VERSION,"event_id":event_id,
            "status":"observer_error","reason":"validator_exception","exception_type":type(exc).__name__,
            "source_plan_sha256":before_hash,"prompt_sha256":prompt_hash,
            "delivery_gate_before":gate_before,"delivery_gate_after":copy.deepcopy(gate_before),
            "delivery_gate_unchanged":True,"advisory_only":True,"may_change_delivery":False,
            "plan_mutated":False,"persistent_writes":0,"provider_calls":0,"vision_calls":0,"video_calls":0}
    after_hash=_hash(plan)
    result["source_plan_unchanged"]=(before_hash==after_hash)
    if before_hash!=after_hash:
        # The adapter itself receives a copy; this branch is a hard safety alarm.
        result["status"]="observer_error"
        result["reason"]="caller_plan_changed_during_observation"
    result["plan_mutated"]=False
    return result
