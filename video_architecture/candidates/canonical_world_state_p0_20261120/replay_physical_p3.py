"""Read-only P3 physical evidence replay against the two persisted failed tasks."""
from __future__ import annotations
import collections, hashlib, json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))
from legacy_adapter import legacy_plan_to_canonical
from physical_feasibility import validate_physical_feasibility
TASK_IDS = ("972ea1d20ac74a768a22953fa123f9e7", "3f29a353810c46379f00c9165c0e9f75")
POLICY = {"schema_version": 1, "require_reachability": True, "require_tool_path": True, "require_timing": False}

def main():
    rows=[]
    for task_id in TASK_IDS:
        path=ROOT/"data"/"ai_director_tasks"/(task_id+".json")
        before=hashlib.sha256(path.read_bytes()).hexdigest()
        raw=json.loads(path.read_text(encoding="utf-8")); plan=(raw.get("resume_state") or {}).get("plan") or {}
        converted=legacy_plan_to_canonical(plan,(raw.get("input") or {}).get("prompt", ""))
        issues=validate_physical_feasibility(converted["facts"],converted["beats"],POLICY)
        uses=sum(1 for beat in converted["beats"] for op in beat.get("operations",[]) if isinstance(op,dict) and op.get("type")=="use")
        after=hashlib.sha256(path.read_bytes()).hexdigest()
        rows.append({"task_id":task_id,"source_sha256_before":before,"source_sha256_after":after,"source_unchanged":before==after,"canonical_beats":len(converted["beats"]),"tool_use_operations":uses,"physical_issue_count":len(issues),"physical_issue_codes":dict(collections.Counter(x["rule_id"] for x in issues)),"issues":issues})
    payload={"schema_version":1,"mode":"offline_read_only_replay","provider_calls":0,"vision_calls":0,"video_calls":0,"source_task_files_modified":False,"policy":POLICY,"results":rows}
    out=HERE/"replays"; out.mkdir(parents=True,exist_ok=True)
    jp=out/"physical_feasibility_replay_20261120.json"
    rp=out/"PHYSICAL_FEASIBILITY_REPLAY_REPORT.md"
    jp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    lines=["# P3 physical feasibility — historical read-only replay","","- Mode: offline / read-only; provider, vision and video calls: 0.","- Policy requires measured reach checks and measured tool-path clearance for each `use` operation.","- The P3 replay does not repair the source tasks; it only reports missing or contradictory evidence.",""]
    for row in rows:
        lines += [f"## Task `{row['task_id']}`",f"- Source hash unchanged: `{row['source_unchanged']}` (`{row['source_sha256_before']}`)",f"- Canonical beats: {row['canonical_beats']}; tool-use operations: {row['tool_use_operations']}",f"- P3 issues: {row['physical_issue_count']}",f"- Issue codes: `{json.dumps(row['physical_issue_codes'],ensure_ascii=False)}`",""]
    lines += ["## Interpretation","","- Missing reach or tool-path data is deliberately reported as unknown/missing, never treated as a successful physical feasibility check.","- This pass validates the evidence contract, not real-world collision geometry. Metric reach and swept-volume clearance require a calibrated coordinate frame and measured inputs; the P3 validator does not synthesize those measurements.",""]
    rp.write_text("\n".join(lines),encoding="utf-8")
    checks=[]
    for f in [HERE/"physical_feasibility.py",HERE/"physical_feasibility.schema.json",HERE/"physical_evidence.schema.json",HERE/"rule_adapter.py",HERE/"tests"/"test_physical_feasibility.py",jp,rp]:
        checks.append(hashlib.sha256(f.read_bytes()).hexdigest()+"  "+f.name)
    (out/"PHYSICAL_FEASIBILITY_SHA256SUMS").write_text("\n".join(checks)+"\n",encoding="utf-8")
    print(json.dumps({"report":str(rp.relative_to(ROOT)),"json":str(jp.relative_to(ROOT)),"results":rows},ensure_ascii=False,indent=2))

if __name__ == "__main__": main()
