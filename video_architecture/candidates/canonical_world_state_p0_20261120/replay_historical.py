"""Offline replay of two persisted failed AI Director tasks; never writes task files."""
from __future__ import annotations
import collections,hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from legacy_adapter import legacy_plan_to_canonical
from rule_adapter import canonical_world_state_rule
from video_architecture.rules.engine import RuleEngine

ENGINE=RuleEngine(validators={"world.canonical_world_state":canonical_world_state_rule},rule_sets_path=Path(__file__).resolve().parent/"shadow_rule_sets.json")
TASK_IDS=("972ea1d20ac74a768a22953fa123f9e7","3f29a353810c46379f00c9165c0e9f75")
BLOCKERS={"legacy.target_side_conflict","legacy.target_side_lower_priority_conflict","legacy.target_side_unresolved","legacy.tool_holder_unresolved","legacy.hand_state_unmapped","legacy.zone_missing","legacy.target_anchor_missing","legacy.unregistered_object_reference"}

def run():
    rows=[]
    for task_id in TASK_IDS:
        path=ROOT/"data"/"ai_director_tasks"/(task_id+".json")
        raw=json.loads(path.read_text(encoding="utf-8"));resume=raw.get("resume_state") or {};plan=resume.get("plan") or {}
        result=legacy_plan_to_canonical(plan,(raw.get("input") or {}).get("prompt", ""))
        shadow_project={"extensions":{"ai_video_studio":{"canonical_world_state":{"schema_version":1,"canonical_facts":result["facts"],"beats":result["beats"],"mapping_diagnostics":result["diagnostics"]}}}}
        engine_result=ENGINE.evaluate(shadow_project,"canonical_world_state_shadow_v1")
        diagnostic_counts=dict(collections.Counter(x["code"] for x in result["diagnostics"]))
        validation_counts=dict(collections.Counter(x["rule_id"] for x in result["validation"]))
        blocking=[x for x in result["diagnostics"] if x.get("code") in BLOCKERS]
        status="blocked" if result["validation"] or blocking else "shadow_pass"
        story=plan.get("story_bible") or {}
        history=[]
        for item in resume.get("history") or []:
            if not isinstance(item,dict):continue
            reviews=item.get("reviews") or []
            history.append({"cycle":item.get("cycle"),"verdict":item.get("verdict"),"grouped_issue_count":len(item.get("grouped_issues") or []),"reviewers":[{"role":x.get("reviewer"),"verdict":x.get("verdict"),"score":x.get("score")} for x in reviews if isinstance(x,dict)],"repair_status":(item.get("repair") or {}).get("status") if isinstance(item.get("repair"),dict) else None,"repair_correction_attempts":(item.get("repair") or {}).get("correction_attempts") if isinstance(item.get("repair"),dict) else None})
        rows.append({"task_id":task_id,"source_task_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"task_state":raw.get("state"),"task_stage":raw.get("stage"),"shadow_status":status,"rule_engine_status":engine_result["status"],"rule_engine_issue_count":engine_result["issue_count"],"rule_engine_issue_codes":dict(collections.Counter(x["rule_id"] for x in engine_result["issues"])),"legacy_shot_count":len(plan.get("shots") or []),"legacy_beat_count":sum(len(x.get("action_beats") or []) for x in plan.get("shots") or [] if isinstance(x,dict)),"legacy_entity_registry_count":len(plan.get("entity_registry") or []),"legacy_world_state_ledger_count":len(plan.get("world_state_ledger") or []),"story_character_count":len(story.get("characters") or []),"canonical_summary":result["summary"],"canonical_props":[{"id":x["id"],"name":x["name"],"kind":x["kind"]} for x in result["facts"].get("entities",[]) if x.get("kind")!="character"],"canonical_anchors":[{"id":x["id"],"semantic_identity":x["semantic_identity"],"side_in_frame":x["side_in_frame"]} for x in result["facts"].get("anchors",[])],"diagnostic_counts":diagnostic_counts,"diagnostics":result["diagnostics"],"validation_counts":validation_counts,"validation_issue_count":len(result["validation"]),"history":history})
    payload={"schema_version":1,"mode":"offline_read_only_replay","provider_calls":0,"vision_calls":0,"video_calls":0,"task_files_modified":False,"results":rows}
    outdir=Path(__file__).resolve().parent/"replays";outdir.mkdir(parents=True,exist_ok=True)
    json_path=outdir/"historical_replay_20261120.json";md_path=outdir/"HISTORICAL_REPLAY_REPORT.md"
    json_path.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    lines=["# Historical failed-task replay — canonical world state","","- Mode: offline / read-only","- Provider calls: 0; vision calls: 0; video calls: 0","- Source task files were read only and not modified.",""]
    for row in rows:
        lines += [f"## Task `{row['task_id']}`",f"- Source snapshot SHA-256: `{row['source_task_sha256']}`",f"- Original state: `{row['task_state']}` / `{row['task_stage']}`",f"- Shadow result: **{row['shadow_status']}** (RuleEngine: `{row['rule_engine_status']}`, issues={row['rule_engine_issue_count']})",f"- Legacy: {row['legacy_shot_count']} shots, {row['legacy_beat_count']} action beats, entity_registry={row['legacy_entity_registry_count']}, world_state_ledger={row['legacy_world_state_ledger_count']}",f"- Canonical reconstruction: {row['canonical_summary']['entities']} entities ({row['canonical_summary']['characters']} characters, {row['canonical_summary']['props']} props), {row['canonical_summary']['locations']} locations, {row['canonical_summary']['anchors']} anchors, {row['canonical_summary']['beats']} beats",f"- Diagnostics: `{json.dumps(row['diagnostic_counts'],ensure_ascii=False)}`",f"- Deterministic validation: `{json.dumps(row['validation_counts'],ensure_ascii=False)}`"]
        if row["canonical_anchors"]: lines.append("- Target anchors: `"+json.dumps(row["canonical_anchors"],ensure_ascii=False)+"`")
        for h in row["history"]: lines.append(f"- Review cycle {h['cycle']}: {h['verdict']}, grouped issues={h['grouped_issue_count']}, correction attempts={h['repair_correction_attempts']}")
        lines.append("")
    lines += ["## Interpretation","","- Task 972e: Story Bible establishes the left short edge, while lower-priority shot text switches to the right short edge. The adapter keeps the higher-authority canonical side and reports the conflicting shot proposal. A sanding beat ends with an ambiguous right-hand/tool state, so it refuses to invent a verified use operation; the required-action invariant consequently blocks delivery.","- Task 3f29: The Story Bible is missing the sandpaper entity and provides no uniquely resolved short-edge side. The adapter recovers only the known `砂纸` tool reference from action beats, leaves the target side unresolved, and blocks delivery pending explicit resolution.","- The canonical converter is conservative: unresolved facts remain unresolved. The report does not claim these plans are repaired or ready.",""]
    md_path.write_text("\n".join(lines),encoding="utf-8")
    sums=[]
    for p in (json_path,md_path): sums.append(hashlib.sha256(p.read_bytes()).hexdigest()+"  "+p.name)
    (outdir/"SHA256SUMS").write_text("\n".join(sums)+"\n",encoding="utf-8")
    print(json.dumps({"report":str(md_path.relative_to(ROOT)),"json":str(json_path.relative_to(ROOT)),"results":[{"task_id":x["task_id"],"status":x["shadow_status"],"rule_engine":x["rule_engine_status"],"canonical_summary":x["canonical_summary"],"diagnostics":x["diagnostic_counts"],"validation":x["validation_counts"]} for x in rows]},ensure_ascii=False,indent=2))

if __name__=="__main__":run()
