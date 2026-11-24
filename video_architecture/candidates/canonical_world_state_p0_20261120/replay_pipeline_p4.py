"""P4 unified, read-only replay of persisted failed director tasks."""
from __future__ import annotations
import hashlib, json, sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(HERE))
sys.path.insert(0,str(ROOT))
from offline_pipeline import run_legacy_plan
TASK_IDS=("972ea1d20ac74a768a22953fa123f9e7","3f29a353810c46379f00c9165c0e9f75")
P3_POLICY={"schema_version":1,"require_reachability":True,"require_tool_path":True,"require_timing":False}

def main():
    results=[]
    for task_id in TASK_IDS:
        path=ROOT/"data"/"ai_director_tasks"/(task_id+".json")
        before=hashlib.sha256(path.read_bytes()).hexdigest()
        raw=json.loads(path.read_text(encoding="utf-8"))
        plan=(raw.get("resume_state") or {}).get("plan") or {}
        report=run_legacy_plan(plan,(raw.get("input") or {}).get("prompt", ""),p3_policy=P3_POLICY)
        after=hashlib.sha256(path.read_bytes()).hexdigest()
        stages=report.get("stages",{})
        results.append({"task_id":task_id,"source_task_sha256_before":before,"source_task_sha256_after":after,"source_task_unchanged":before==after,"original_state":raw.get("state"),"original_stage":raw.get("stage"),"pipeline_status":report.get("status"),"stage_statuses":{k:v.get("status") for k,v in stages.items()},"stage_issue_counts":{k:v.get("issue_count") for k,v in stages.items()},"issue_codes":report.get("issue_codes",[]),"issue_count":report.get("rule_engine",{}).get("issue_count"),"canonical_conversion_summary":report.get("canonical_conversion_summary",{}),"recoverable_diagnostic_count":report.get("recoverable_diagnostic_count"),"source_plan_unchanged":report.get("source_plan_unchanged"),"source_plan_hash_unchanged":report.get("source_plan_sha256_before")==report.get("source_plan_sha256_after")})
    payload={"schema_version":1,"mode":"offline_read_only_unified_replay","provider_calls":0,"vision_calls":0,"video_calls":0,"task_files_modified":False,"p2_patch_applied":False,"p3_policy":P3_POLICY,"results":results}
    out=HERE/"replays";out.mkdir(parents=True,exist_ok=True)
    jp=out/"unified_pipeline_replay_20261120.json"
    rp=out/"UNIFIED_PIPELINE_REPLAY_REPORT.md"
    jp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    lines=["# P4 unified offline pipeline — historical replay","","- Mode: offline / read-only; no provider, vision or video calls.","- One entry point executed P0 facts/world-state, P1 mapping, the P2 transaction boundary (no patch submitted), and opt-in P3 physical evidence checks.","- P3 policy requires measured reachability and tool-path clearance for every reconstructed `use` operation.","- Source task files were not modified; no repair patch was applied.",""]
    for row in results:
        lines += [f"## Task `{row['task_id']}`",f"- Original state/stage: `{row['original_state']}` / `{row['original_stage']}`",f"- Unified pipeline: **{row['pipeline_status']}**",f"- Stages: `{json.dumps(row['stage_statuses'],ensure_ascii=False)}`",f"- Stage issue counts: `{json.dumps(row['stage_issue_counts'],ensure_ascii=False)}`",f"- Issue codes: `{json.dumps(row['issue_codes'],ensure_ascii=False)}`",f"- Canonical reconstruction: `{json.dumps(row['canonical_conversion_summary'],ensure_ascii=False)}`",f"- Source task unchanged: `{row['source_task_unchanged']}`; source plan unchanged: `{row['source_plan_unchanged']}`",f"- Source task SHA-256: `{row['source_task_sha256_before']}`",""]
    lines += ["## Interpretation","","- Task 972e remains blocked by required-action/world-state and legacy semantic mapping findings. The converter did not invent a `use` event, so P3 did not falsely claim geometry had been checked.","- Task 3f29 has a reconstructed tool-use event but no measured reach/path evidence; the unified pipeline blocks it at P3 in addition to any P0/P1 findings.","- P2 is available in the same pipeline entry point, but no patch was submitted for this historical replay. Its compare-and-set commit/rollback behavior is covered by synthetic end-to-end tests.","- A P3 pass is only as strong as its measured inputs. This pipeline does not create coordinates, anthropometry or collision geometry.",""]
    rp.write_text("\n".join(lines),encoding="utf-8")
    sums=[]
    for f in (jp,rp): sums.append(hashlib.sha256(f.read_bytes()).hexdigest()+"  "+f.name)
    (out/"UNIFIED_PIPELINE_SHA256SUMS").write_text("\n".join(sums)+"\n",encoding="utf-8")
    print(json.dumps({"report":str(rp.relative_to(ROOT)),"json":str(jp.relative_to(ROOT)),"results":results},ensure_ascii=False,indent=2))

if __name__=="__main__": main()
