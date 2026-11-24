"""Read-only P2 transaction probes against two persisted failed tasks."""
from __future__ import annotations
import hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(Path(__file__).resolve().parent))
from repair_transaction import RepairTransactionError,make_document,make_patch,make_set_operation,apply_repair_transaction

TASKS=("972ea1d20ac74a768a22953fa123f9e7","3f29a353810c46379f00c9165c0e9f75")

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def run():
    results=[]
    for task_id in TASKS:
        path=ROOT/"data"/"ai_director_tasks"/(task_id+".json");before=sha(path)
        task=json.loads(path.read_text(encoding="utf-8"));resume=task.get("resume_state") or {};plan=resume.get("plan") or {}
        doc=make_document(plan,(task.get("input") or {}).get("prompt",""))
        blocker_codes={x.get("code") for x in doc.get("mapping_diagnostics") or []}
        target_code=("legacy.target_side_lower_priority_conflict" if "legacy.target_side_lower_priority_conflict" in blocker_codes else "legacy.target_side_unresolved" if "legacy.target_side_unresolved" in blocker_codes else None)
        if target_code is None:
            results.append({"task_id":task_id,"status":"not_applicable","source_sha256":before,"reason":"No target-side issue found"});continue
        shot=next((x for x in plan.get("shots") or [] if isinstance(x,dict) and isinstance(x.get("visual_prompt"),str)),None)
        if shot is None:
            results.append({"task_id":task_id,"status":"blocked_no_writable_text_slot","source_sha256":before});continue
        number=shot.get("shot_number")
        current=shot["visual_prompt"]
        append=("；尝试统一到故事事实指定的左侧短边" if target_code=="legacy.target_side_lower_priority_conflict" else "；仅描述木板短边，不指定左/右")
        op=make_set_operation(doc,number,"visual_prompt",(current+append)[:12000])
        patch=make_patch(doc,[op],[target_code])
        result=apply_repair_transaction(doc,patch)
        # A direct story-bible edit is always forbidden, even if a model asks for it.
        try:
            make_set_operation(doc,number,"story_bible/story_beats/0/action","尝试覆盖原始故事事实")
            story_fact_write="unexpectedly_allowed"
        except RepairTransactionError as exc: story_fact_write=str(exc)
        after=sha(path)
        results.append({"task_id":task_id,"source_sha256_before":before,"source_sha256_after":after,"source_unchanged":before==after,"target_issue_code":target_code,"transaction_accepted":result.get("accepted"),"transaction_committed":result.get("committed"),"transaction_reason":result.get("reason"),"remaining_issue_codes":result.get("remaining_issue_codes",result.get("remaining_blocking_codes",[])),"overall_shadow_status":result.get("overall_shadow_status","blocked"),"dependency_closure":result.get("dependency_closure"),"story_bible_direct_write":story_fact_write})
    payload={"schema_version":1,"mode":"offline_read_only_p2_transaction_probe","provider_calls":0,"vision_calls":0,"video_calls":0,"source_task_files_modified":False,"results":results}
    outdir=Path(__file__).resolve().parent/"replays";outdir.mkdir(parents=True,exist_ok=True)
    jp=outdir/"repair_transaction_replay_20261120.json";mp=outdir/"REPAIR_TRANSACTION_REPLAY_REPORT.md"
    jp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    lines=["# P2 repair transaction replay","","- Mode: offline / read-only; no provider, vision or video calls.","- Historical source task snapshots were not edited.",""]
    for row in results:
        lines += [f"## Task `{row['task_id']}`",f"- Target issue: `{row.get('target_issue_code')}`",f"- Transaction: accepted={row.get('transaction_accepted')}, committed={row.get('transaction_committed')}, reason=`{row.get('transaction_reason')}`",f"- Remaining issue codes: `{json.dumps(row.get('remaining_issue_codes',[]),ensure_ascii=False)}`",f"- Overall shadow status: `{row.get('overall_shadow_status')}`",f"- Story Bible write attempt: `{row.get('story_bible_direct_write')}`",f"- Source snapshot unchanged: `{row.get('source_unchanged')}` ({row.get('source_sha256_after') or row.get('source_sha256')})",""]
    lines += ["## Interpretation","","The probes intentionally make a single narrow presentation patch. They are expected to roll back because one edit cannot clear the full set of derived side claims, and because an unresolved canonical side cannot be invented by changing camera/shot prose. A successful commit requires all explicitly targeted semantic blockers to disappear while the immutable fact registry and full canonical timeline remain valid.",""]
    mp.write_text("\n".join(lines),encoding="utf-8")
    (outdir/"REPAIR_TRANSACTION_SHA256SUMS").write_text("\n".join(hashlib.sha256(x.read_bytes()).hexdigest()+"  "+x.name for x in (jp,mp))+"\n",encoding="utf-8")
    print(json.dumps({"json":str(jp.relative_to(ROOT)),"report":str(mp.relative_to(ROOT)),"results":results},ensure_ascii=False,indent=2))

if __name__=="__main__":run()
