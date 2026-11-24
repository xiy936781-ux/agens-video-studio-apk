"""P5 read-only shadow observer replay over the two saved historical plans."""
from __future__ import annotations
import hashlib, json, sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(HERE)); sys.path.insert(0,str(ROOT))
from shadow_observer import observe_completed_plan
TASK_IDS=("972ea1d20ac74a768a22953fa123f9e7","3f29a353810c46379f00c9165c0e9f75")

def main():
    results=[]
    for task_id in TASK_IDS:
        path=ROOT/"data"/"ai_director_tasks"/(task_id+".json")
        before=hashlib.sha256(path.read_bytes()).hexdigest()
        raw=json.loads(path.read_text(encoding="utf-8"))
        plan=(raw.get("resume_state") or {}).get("plan") or {}
        prompt=(raw.get("input") or {}).get("prompt", "")
        observer=observe_completed_plan(plan,prompt,enabled=True)
        after=hashlib.sha256(path.read_bytes()).hexdigest()
        results.append({"task_id":task_id,"source_task_sha256_before":before,"source_task_sha256_after":after,"source_task_unchanged":before==after,"source_plan_unchanged":observer.get("source_plan_unchanged"),"observer_status":observer.get("status"),"shadow_status":observer.get("shadow_status"),"stage_statuses":observer.get("stage_statuses"),"stage_issue_counts":observer.get("stage_issue_counts"),"issue_codes":observer.get("issue_codes"),"event_id":observer.get("event_id"),"delivery_gate_unchanged":observer.get("delivery_gate_unchanged"),"persistent_writes":observer.get("persistent_writes"),"provider_calls":observer.get("provider_calls"),"vision_calls":observer.get("vision_calls"),"video_calls":observer.get("video_calls")})
    payload={"schema_version":1,"mode":"offline_read_only_p5_observer_replay","production_hook_installed":False,"live_production_events_observed":0,"provider_calls":0,"vision_calls":0,"video_calls":0,"source_task_files_modified":False,"results":results}
    out=HERE/"replays";out.mkdir(parents=True,exist_ok=True)
    jp=out/"shadow_observer_replay_20261120.json"
    rp=out/"SHADOW_OBSERVER_REPLAY_REPORT.md"
    jp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    lines=["# P5 fail-open shadow observer — historical replay","","- Mode: offline / read-only replay of saved plans; not a live production shadow run.","- Production hook installed: **no**. Live production events observed: **0**.","- Observer is advisory only; it cannot mutate the plan or AI quality gate.","- No report sink or persistent write is performed by the observer.",""]
    for row in results:
        lines += [f"## Task `{row['task_id']}`",f"- Observer: `{row['observer_status']}` / shadow result: `{row['shadow_status']}`",f"- Stages: `{json.dumps(row['stage_statuses'],ensure_ascii=False)}`",f"- Issue codes: `{json.dumps(row['issue_codes'],ensure_ascii=False)}`",f"- Original plan unchanged: `{row['source_plan_unchanged']}`; task file unchanged: `{row['source_task_unchanged']}`",f"- Delivery gate unchanged: `{row['delivery_gate_unchanged']}`",f"- Effects: persistent writes={row['persistent_writes']}, provider={row['provider_calls']}, vision={row['vision_calls']}, video={row['video_calls']}",f"- Observer event ID: `{row['event_id']}`",""]
    lines += ["## Interpretation","","- The observer executes the P4 pipeline on a deep copy and returns only a compact advisory report. It does not touch saved task data or the gate.","- These are historical contract replays, not evidence that P5 has been installed in the live server. Live observation requires a separately approved server hook and a separate privacy/retention-controlled report sink.",""]
    rp.write_text("\n".join(lines),encoding="utf-8")
    sums=[hashlib.sha256(f.read_bytes()).hexdigest()+"  "+f.name for f in (jp,rp)]
    (out/"SHADOW_OBSERVER_SHA256SUMS").write_text("\n".join(sums)+"\n",encoding="utf-8")
    print(json.dumps({"report":str(rp.relative_to(ROOT)),"json":str(jp.relative_to(ROOT)),"results":results},ensure_ascii=False,indent=2))

if __name__=="__main__": main()
