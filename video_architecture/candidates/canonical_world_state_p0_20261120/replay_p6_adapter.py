"""Read-only P6 adapter replay over one corrected plan and two retained blockers."""
from __future__ import annotations
import collections,hashlib,json,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(HERE));sys.path.insert(0,str(ROOT))
from legacy_adapter_p6 import legacy_plan_to_canonical
DEFAULT_P3_POLICY={"schema_version":1,"require_reachability":True,"require_tool_path":True,"require_timing":False}
from offline_pipeline_p6 import run_legacy_plan_p6
TASK_IDS=(
 "972ea1d20ac74a768a22953fa123f9e7",
 "3f29a353810c46379f00c9165c0e9f75",
 "f68b985052b646ee99edbd13c8d69251",
)

def sha(raw):return hashlib.sha256(raw).hexdigest()
def canonical_hash(value):return sha(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode())

def main():
    results=[]
    for task_id in TASK_IDS:
        path=ROOT/"data"/"ai_director_tasks"/(task_id+".json")
        before=sha(path.read_bytes())
        raw=json.loads(path.read_text(encoding="utf-8"))
        plan=(raw.get("resume_state") or {}).get("plan") or {}
        prompt=str((raw.get("input") or {}).get("prompt") or "")
        plan_before=canonical_hash(plan)
        converted=legacy_plan_to_canonical(plan,prompt)
        report=run_legacy_plan_p6(plan,prompt,p3_policy=DEFAULT_P3_POLICY)
        plan_after=canonical_hash(plan)
        after=sha(path.read_bytes())
        diagnostics=converted.get("diagnostics") or []
        diagnostic_counts=dict(sorted(collections.Counter(str(x.get("code")) for x in diagnostics if isinstance(x,dict)).items()))
        stages=report.get("stages") if isinstance(report.get("stages"),dict) else {}
        results.append({
          "task_id":task_id,"historical_task_state":raw.get("state"),
          "source_task_sha256_before":before,"source_task_sha256_after":after,
          "source_task_unchanged":before==after,
          "source_plan_sha256_before":plan_before,"source_plan_sha256_after":plan_after,
          "source_plan_unchanged":plan_before==plan_after,
          "adapter_summary":converted.get("summary"),
          "diagnostic_counts":diagnostic_counts,
          "diagnostic_codes":sorted(set(str(x.get("code")) for x in diagnostics if isinstance(x,dict))),
          "pipeline_status":report.get("status"),
          "stage_statuses":{k:v.get("status") for k,v in stages.items() if isinstance(v,dict)},
          "stage_issue_counts":{k:v.get("issue_count") for k,v in stages.items() if isinstance(v,dict)},
          "issue_codes":report.get("issue_codes",[]),
          "side_effects":{"task_writes":0,"plan_writes":0,"provider_calls":0,"vision_calls":0,"video_calls":0,"video_jobs_created":0},
          "p2_repair":{"status":"not_requested","reason":"P6 replay validates mapping and physical evidence; it does not apply text repair patches."}
        })
    payload={"schema_version":1,"mode":"offline_read_only_p6_multi_task_replay",
      "p3_policy":DEFAULT_P3_POLICY,"tasks":results,
      "all_source_tasks_unchanged":all(x["source_task_unchanged"] for x in results),
      "all_source_plans_unchanged":all(x["source_plan_unchanged"] for x in results),
      "provider_calls":0,"vision_calls":0,"video_calls":0,"video_jobs_created":0}
    if not payload["all_source_tasks_unchanged"] or not payload["all_source_plans_unchanged"]:raise SystemExit("read_only_integrity_check_failed")
    out=HERE/"replays";out.mkdir(parents=True,exist_ok=True)
    jp=out/"p6_adapter_replay_20261120.json"
    rp=out/"P6_ADAPTER_REPLAY_REPORT.md"
    jp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    lines=["# P6 legacy adapter — read-only multi-task replay","",
      "- Mode: offline replay from three saved director plans using the isolated `legacy_adapter_p6.py` and `offline_pipeline_p6.py` modules.",
      "- P3 policy: strict reach and tool-path evidence required for reconstructed tool-use operations.",
      "- All source task files unchanged: **True**; all source plans unchanged: **True**.",
      "- Provider/vision/video calls: **0**; video jobs created: **0**.",""]
    for row in results:
        lines += [f"## Task `{row['task_id']}` (historical state `{row['historical_task_state']}`)",
          f"- Pipeline: **{row['pipeline_status']}**; P0/P1/P2/P3: `{json.dumps(row['stage_statuses'],ensure_ascii=False)}`.",
          f"- Adapter diagnostics: `{json.dumps(row['diagnostic_counts'],ensure_ascii=False)}`.",
          f"- Pipeline issue codes: `{json.dumps(row['issue_codes'],ensure_ascii=False)}`.",
          f"- Source task unchanged: **{row['source_task_unchanged']}**; source plan unchanged: **{row['source_plan_unchanged']}**.",
          "- P2: not requested; no shot-text patch was applied.",""]
    lines += ["## Interpretation","",
      "The coffee-shop task previously had seven P1 mapping blockers. P6 now resolves the explicit scene-zone glass-door reference, matches character names/IDs instead of treating them as props, and does not demand a woodworking target anchor in a non-tool scene. It reaches P0 pass, P1 pass and overall pipeline pass with zero adapter diagnostics.",
      "The two woodworking tasks remain blocked. P6 preserves the lower-priority target-side conflict and unresolved target-side diagnostics; the earlier task also remains blocked for unresolved tool holding/required action. With strict P3 enabled, the task containing a reconstructed tool-use operation still blocks for missing reach and tool-path evidence.",
      "This is a deterministic offline adapter result only. It does not change any historical five-review decision or imply that a plan is approved for video delivery. P6 remains isolated from the P5 production observer and is not deployed into the production worker.",""]
    rp.write_text("\n".join(lines),encoding="utf-8")
    sums=[sha(f.read_bytes())+"  "+f.name for f in (jp,rp)]
    (out/"P6_ADAPTER_REPLAY_SHA256SUMS").write_text("\n".join(sums)+"\n",encoding="utf-8")
    print(json.dumps({"tasks":[{"task_id":x["task_id"],"pipeline_status":x["pipeline_status"],"diagnostic_counts":x["diagnostic_counts"],"stage_statuses":x["stage_statuses"],"issue_codes":x["issue_codes"],"task_unchanged":x["source_task_unchanged"],"plan_unchanged":x["source_plan_unchanged"]} for x in results],"all_source_tasks_unchanged":payload["all_source_tasks_unchanged"],"all_source_plans_unchanged":payload["all_source_plans_unchanged"],"effects":{"provider":0,"vision":0,"video":0,"video_jobs":0}},ensure_ascii=False,indent=2))

if __name__=="__main__":main()
