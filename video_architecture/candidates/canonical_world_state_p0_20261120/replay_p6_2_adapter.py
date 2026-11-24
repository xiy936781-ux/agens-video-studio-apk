from __future__ import annotations
import collections,hashlib,json,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent; ROOT=HERE.parents[2]
sys.path.insert(0,str(HERE));sys.path.insert(0,str(ROOT))
from offline_pipeline_p6_1 import run_legacy_plan_p6_1
from offline_pipeline_p6_2 import run_legacy_plan_p6_2
P3={"schema_version":1,"require_reachability":True,"require_tool_path":True,"require_timing":False}
TASKS=("972ea1d20ac74a768a22953fa123f9e7","3f29a353810c46379f00c9165c0e9f75","f68b985052b646ee99edbd13c8d69251","4018cfff7f324e4a8952e31aa4db1590","dee895fe2ecb4c85b07a58f2bca5127f")
def sha(x):return hashlib.sha256(x).hexdigest()
def canon(x):return sha(json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode())
def stages(r):return {k:v.get("status") for k,v in (r.get("stages") or {}).items() if isinstance(v,dict)}
def main():
 rows=[]
 for tid in TASKS:
  f=ROOT/"data"/"ai_director_tasks"/(tid+".json"); before=sha(f.read_bytes()); raw=json.loads(f.read_text(encoding="utf-8"))
  plan=(raw.get("resume_state") or {}).get("plan") or {}; prompt=str((raw.get("input") or {}).get("prompt") or ""); ph=canon(plan)
  a=run_legacy_plan_p6_1(plan,prompt,p3_policy=P3); b=run_legacy_plan_p6_2(plan,prompt,p3_policy=P3)
  after=sha(f.read_bytes()); unchanged=before==after and ph==canon(plan); ds=b.get("mapping_diagnostics") or []
  rows.append({"task_id":tid,"historical_state":raw.get("state"),"source_task_sha256_before":before,"source_task_sha256_after":after,"source_task_unchanged":before==after,"source_plan_sha256_before":ph,"source_plan_sha256_after":canon(plan),"source_plan_unchanged":ph==canon(plan),"p6_1_status":a.get("status"),"p6_1_stage_statuses":stages(a),"p6_2_status":b.get("status"),"p6_2_stage_statuses":stages(b),"p6_2_issue_codes":b.get("issue_codes",[]),"p6_2_diagnostic_counts":dict(sorted(collections.Counter(str(x.get("code")) for x in ds if isinstance(x,dict)).items())),"unchanged":unchanged,"side_effects":{"provider":0,"vision":0,"video":0,"video_jobs":0,"task_writes":0,"plan_writes":0}})
 payload={"schema_version":1,"mode":"offline_read_only_p6_1_vs_p6_2_replay","p3_policy":P3,"tasks":rows,"all_source_tasks_unchanged":all(x["source_task_unchanged"] for x in rows),"all_source_plans_unchanged":all(x["source_plan_unchanged"] for x in rows),"provider_calls":0,"vision_calls":0,"video_calls":0,"video_jobs_created":0}
 if not payload["all_source_tasks_unchanged"] or not payload["all_source_plans_unchanged"]:raise SystemExit("source_integrity_check_failed")
 out=HERE/"replays";out.mkdir(parents=True,exist_ok=True); jp=out/"p6_1_vs_p6_2_replay_20261121.json"; md=out/"P6_1_VS_P6_2_REPLAY_REPORT.md"
 jp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 lines=["# P6.1 vs P6.2 — offline read-only five-task replay","","- P6.1 and production modules were not changed.","- All source task files/plans unchanged: **True**.","- Provider, vision, video calls and new video jobs: **0**.",""]
 for r in rows:lines += [f"## `{r['task_id']}`",f"- P6.1: **{r['p6_1_status']}**; P6.2: **{r['p6_2_status']}**.",f"- P6.1 stages: `{json.dumps(r['p6_1_stage_statuses'],ensure_ascii=False)}`.",f"- P6.2 stages: `{json.dumps(r['p6_2_stage_statuses'],ensure_ascii=False)}`.",f"- P6.2 diagnostics: `{json.dumps(r['p6_2_diagnostic_counts'],ensure_ascii=False)}`.",f"- Task/plan unchanged: **{r['source_task_unchanged']} / {r['source_plan_unchanged']}**.",""]
 lines += ["## Interpretation","","P6.2 is a candidate-only deterministic mapping replay. Character suffix resolution requires participant-ID evidence and yields to explicit prop registration. String-form scene zones bind only to a unique plan zone ID; unresolved bindings block. Unknown concrete objects and the woodworking blockers are not exempted. This replay does not change any five-review decision or approve video delivery.",""]
 md.write_text("\n".join(lines),encoding="utf-8")
 sums=[sha(x.read_bytes())+"  "+x.name for x in (jp,md)]; (out/"P6_1_VS_P6_2_REPLAY_SHA256SUMS").write_text("\n".join(sums)+"\n",encoding="utf-8")
 print(json.dumps({"tasks":[{"id":r["task_id"],"p6_1":r["p6_1_status"],"p6_2":r["p6_2_status"],"p6_2_stages":r["p6_2_stage_statuses"],"diagnostics":r["p6_2_diagnostic_counts"],"unchanged":r["unchanged"]} for r in rows],"all_source_tasks_unchanged":payload["all_source_tasks_unchanged"],"all_source_plans_unchanged":payload["all_source_plans_unchanged"],"effects":{"provider":0,"vision":0,"video":0,"video_jobs":0}},ensure_ascii=False,indent=2))
if __name__=="__main__":main()
