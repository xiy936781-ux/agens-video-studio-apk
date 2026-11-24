from __future__ import annotations
import copy, hashlib, json, math, re, threading, unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from datetime import datetime, timezone

from .errors import AIDirectorError
from .roles import REVIEWERS, ROLE_ORDER, TEXT_MODEL
from .provider import _call_role
from .normalization import _fingerprint, _sync_beat_schedule
from .validation import (_align_punctuation_only_cross_shot_state_edges, _build_story_beat_catalog,
    _delivery_structural_blockers, _validate_action_state, _validate_camera_motion_semantics,
    _validate_cross_shot_contracts, _validate_story_beat_coverage)
from .planning import (_draft_screenplay_with_correction, _draft_story_bible_with_correction,
    _draft_storyboard_with_correction, _run_action_director_per_shot,
    _run_continuity_supervisor_per_shot, _run_shot_role)
from .reviews import _group_issues, _review_vector, _run_reviewer
from .repairs import _run_repair_with_correction
from .issue_protocol import IssueProtocolError, build_repair_contract, canonicalize_reviews
from ..compat.legacy_plan import legacy_plan_to_project
from ..registry import RegistryError, get_model_capability, validate_submission
from ..rules import RuleEngineError, evaluate_project


def _canonical_rule_check(plan: dict, model: str, run_id: str, workflow: dict) -> tuple[dict, dict]:
 """Run the selected profile's deterministic rules over a canonical project."""
 project = legacy_plan_to_project(
  plan, project_id="project_" + str(run_id)[:20],
  created_at=datetime.now(timezone.utc).isoformat(),
  created_by="modular_ai_director")
 capability = get_model_capability(model)
 segment_durations = [shot["duration_seconds"]
  for sequence in project["sequences"]
  for scene in sequence["scenes"]
  for shot in scene["shots"]]
 report = evaluate_project(project, workflow["rule_set_id"], context={
  "model_id": model, "model_capability": capability,
  "segment_durations_seconds": segment_durations})
 if report["status"] != "pass":
  summaries = [f"{row.get('rule_id')}:{row.get('entity_id')}:{row.get('message')}"
   for row in report["issues"] if row.get("severity") in ("error", "critical")]
  raise AIDirectorError("通用规则引擎阻止继续：" + "；".join(summaries[:8]))
 return project, report

def run_ai_director(prompt: str,target_seconds: int,model: str,token: str,call_fn,
                    characters: list|None=None,review_workers: int=1,
                    checkpoint_fn=None,resume_state: dict|None=None) -> dict:
 """Run the AI director with durable stage/reviewer/repair checkpoints.

 Checkpoint callbacks receive (stage_name, complete_state_snapshot). Resume is
 allowed only for the same creative brief, duration, target video model and cast.
 A completed checkpoint returns its saved result without additional model calls.
 """
 prompt=str(prompt or "").strip()
 if not prompt: raise AIDirectorError("创意内容不能为空")
 try:
  workflow=validate_submission("agnes_long_video_legacy_v1",model,target_seconds)
 except RegistryError as exc:
  raise AIDirectorError("当前长视频工作流不支持该模型或时长：" + str(exc)) from None
 supplied=[x for x in (characters or []) if isinstance(x,dict)][:8]
 input_identity={"prompt":prompt,"target_seconds":target_seconds,"model":model,"characters":supplied,
                 "director_model":TEXT_MODEL,"workflow_version":5}
 run_fingerprint=hashlib.sha256(json.dumps(input_identity,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
 state=copy.deepcopy(resume_state or {})
 if state and state.get("run_fingerprint")!=run_fingerprint:
  raise AIDirectorError("检查点与当前创意/时长/角色/模型不匹配，拒绝错误续跑")
 if state.get("complete") and isinstance(state.get("result"),dict):
  return copy.deepcopy(state["result"])
 state.setdefault("run_fingerprint",run_fingerprint)
 state.setdefault("completed_stages",[])
 completed=set(state["completed_stages"])
 checkpoint_lock=threading.RLock()
 def commit(stage: str,**updates):
  with checkpoint_lock:
   state.update(copy.deepcopy(updates))
   completed.add(stage); state["completed_stages"]=sorted(completed)
   state["last_stage"]=stage; state["complete"]=False
   if checkpoint_fn: checkpoint_fn(stage,copy.deepcopy(state))
 def has(stage: str) -> bool:
  return stage in completed
 shared={"creative_brief":prompt,"target_seconds":target_seconds,
         "video_model":model,"user_locked_characters":supplied,"director_model":TEXT_MODEL}

 if not has("story_architect"):
  story_bible_draft=_draft_story_bible_with_correction(shared,token,call_fn)
  commit("story_architect",story_bible=story_bible_draft)
 story_bible=copy.deepcopy(state.get("story_bible") or {})
 if not has("screenwriter"):
  screenplay_data=_draft_screenplay_with_correction(shared,story_bible,token,call_fn)
  commit("screenwriter",screenplay=screenplay_data)
 screenplay_data=copy.deepcopy(state.get("screenplay") or {})

 if not has("storyboard"):
  plan,legacy_diagnostics=_draft_storyboard_with_correction(
   shared,story_bible,screenplay_data,prompt,target_seconds,supplied,token,call_fn)
  plan["story_bible"]=story_bible; plan["screenplay"]=screenplay_data
  commit("storyboard",plan=plan,legacy_diagnostics=legacy_diagnostics)
 plan=copy.deepcopy(state.get("plan") or {})

 if not has("action_director"):
  plan,action_report=_run_action_director_per_shot(shared,plan,token,call_fn)
  commit("action_director",plan=plan,action_report=action_report)
 if not has("continuity_supervisor"):
  plan,continuity_report,continuity_assets=_run_continuity_supervisor_per_shot(shared,plan,token,call_fn)
  plan["world_state_ledger"]=continuity_assets.get("world_state_ledger") or []
  plan["entity_registry"]=continuity_assets.get("entity_registry") or []
  commit("continuity_supervisor",plan=plan,continuity_report=continuity_report)
 if not has("cinematographer"):
  plan,cinematography_report=_run_shot_role("cinematographer",{**shared,"plan":plan},token,call_fn,plan)
  commit("cinematographer",plan=plan,cinematography_report=cinematography_report)
 if not has("prompt_engineer"):
  plan,prompt_report=_run_shot_role("prompt_engineer",{**shared,"plan":plan},token,call_fn,plan)
  commit("prompt_engineer",plan=plan,prompt_report=prompt_report)
 plan=copy.deepcopy(state.get("plan") or plan)
 _sync_beat_schedule(plan)
 _validate_action_state(plan)
 same_scene=any(x in prompt for x in ("场景始终在同一间","始终在同一间","同一间后厨"))
 _validate_cross_shot_contracts(plan,same_physical_scene=same_scene)
 _validate_camera_motion_semantics(plan)
 _validate_story_beat_coverage(plan,_build_story_beat_catalog(plan.get("screenplay") or {},plan.get("story_bible") or {},target_seconds))
 canonical_project,rule_engine_report=_canonical_rule_check(plan,model,run_fingerprint,workflow)
 commit("pre_review_validation",plan=plan,canonical_project=canonical_project,rule_engine_report=rule_engine_report)

 history=copy.deepcopy(state.get("history") or [])
 seen=set(state.get("seen_fingerprints") or [])
 previous_vector=tuple(state["previous_vector"]) if state.get("previous_vector") is not None else None
 cycle=int(state.get("cycle") or 0)
 stop_reason="unresolved"
 while True:
  fingerprint=_fingerprint(plan)
  saved_terminal_review=bool(history) and history[-1].get("fingerprint")==fingerprint and history[-1].get("repair") is None and history[-1].get("verdict")=="pass"
  resume_pending=(bool(state.get("pending_repair")) or saved_terminal_review) and bool(history) and history[-1].get("fingerprint")==fingerprint and history[-1].get("repair") is None
  if resume_pending:
   # The five reviews were durably saved; resume at repair or finalization without asking them again.
   reviews=copy.deepcopy(history[-1]["reviews"])
   canonical_findings=copy.deepcopy(history[-1].get("canonical_findings") or canonicalize_reviews(
    reviews,plan,state.get("canonical_project") or canonical_project))
   vector=tuple(history[-1]["quality_vector"])
   all_pass=all(x["verdict"]=="pass" and not x["issues"] for x in reviews)
   cycle=max(cycle,int(history[-1].get("cycle") or cycle))
  else:
   if fingerprint in seen:
    stop_reason="repeated_plan_fingerprint"; break
   active=copy.deepcopy(state.get("active_review") or {})
   if active.get("fingerprint")!=fingerprint:
    active={"fingerprint":fingerprint,"cycle":cycle+1,"reviews":{}}
    commit("review_started",active_review=active,plan=plan,history=history,
           seen_fingerprints=sorted(seen),previous_vector=list(previous_vector) if previous_vector is not None else None,cycle=cycle)
   review_map=active.get("reviews") or {}
   missing=[role for role in REVIEWERS if role not in review_map]
   review_data={**shared,"original_creative_brief":prompt,"story_bible":plan.get("story_bible"),
    "screenplay":plan.get("screenplay"),"plan":plan,
    "independent_review_instruction":"每位审核员独立判断，不引用其他审核员的结论。shot 编号必须从 1 开始；issues 必须是数组。",
    "canonical_issue_requirements":{"protocol_version":1,"required_fields":["issue_id","severity","shot","field_path","evidence","diagnosis","repair_request","repairability"],
     "field_path_rule":"指出最具体的字段路径；服务端会转换成稳定 shot/entity ID，不要依赖数组索引作为问题身份。",
     "repairability_values":["repairable","not_repairable","uncertain"],
     "missing_field_path":"若无法确定具体字段，明确标记uncertain并说明原因；不得伪造路径。"}}
   def run_and_checkpoint(role):
    result=_run_reviewer(role,review_data,token,call_fn)
    with checkpoint_lock:
     current=copy.deepcopy(state.get("active_review") or active)
     if current.get("fingerprint")==fingerprint:
      current.setdefault("reviews",{})[role]=result
      state["active_review"]=current
      state["plan"]=copy.deepcopy(plan)
      state["last_stage"]="reviewer_completed:"+role
      if checkpoint_fn: checkpoint_fn("reviewer_completed:"+role,copy.deepcopy(state))
    return role,result
   workers=max(1,min(5,int(review_workers)))
   if missing and workers==1:
    for role in missing: run_and_checkpoint(role)
   elif missing:
    with ThreadPoolExecutor(max_workers=workers,thread_name_prefix="ai-director-review") as pool:
     list(pool.map(run_and_checkpoint,missing))
   active=copy.deepcopy(state.get("active_review") or active)
   reviews=[active.get("reviews",{}).get(role) for role in REVIEWERS]
   if any(not isinstance(x,dict) for x in reviews):
    raise AIDirectorError("检查点审核结果不完整，已保存已完成审核员，可从检查点续跑")
   cycle+=1; vector=_review_vector(reviews)
   all_pass=all(x["verdict"]=="pass" and not x["issues"] for x in reviews)
   try:
    canonical_findings=canonicalize_reviews(reviews,plan,state.get("canonical_project") or canonical_project)
   except IssueProtocolError as exc:
    raise AIDirectorError("审核意见无法转换为稳定实体协议："+str(exc)) from None
   history.append({"cycle":cycle,"fingerprint":fingerprint,
     "verdict":"pass" if all_pass else "revise","quality_vector":list(vector),
     "reviews":reviews,"grouped_issues":_group_issues(reviews),
     "canonical_findings":canonical_findings,"repair":None})
   seen.add(fingerprint)
   commit("review_cycle_completed",plan=plan,history=history,cycle=cycle,
          seen_fingerprints=sorted(seen),previous_vector=list(previous_vector) if previous_vector is not None else None,
          active_review=None,pending_repair=not all_pass)
  if all_pass:
   stop_reason="all_independent_reviewers_passed"; break
  if not resume_pending and previous_vector is not None and vector>=previous_vector:
   stop_reason="no_measurable_quality_improvement"; break
  previous_vector=vector
  combined=_group_issues(reviews)
  if not combined:
   stop_reason="reviewer_revision_without_actionable_issue"; break
  if any(x.get("repairability")=="not_repairable" for x in canonical_findings):
   stop_reason="review_issue_marked_not_repairable"
   break
  # Repair every affected shot sequentially, one model call per shot.
  # This avoids output truncation while allowing the whole review batch to be addressed.
  severity_rank={"critical":3,"major":2,"minor":1}
  shot_scores={}
  for issue in combined:
   number=issue.get("shot")
   if isinstance(number,int) and 1<=number<=len(plan.get("shots") or []):
    score=severity_rank.get(issue.get("severity"),0)
    row=shot_scores.setdefault(number,[0,0,0])
    row[0]+=score; row[1]+=1; row[2]=max(row[2],score)
  repair_scopes=sorted(shot_scores,key=lambda n:(shot_scores[n][2],shot_scores[n][0],shot_scores[n][1],-n),reverse=True)
  if not repair_scopes: repair_scopes=[None]
  working_plan=copy.deepcopy(plan); all_applied=[]; repair_attempts=0; repair_error=""; canonical_coverages=[]
  for scope_index,repair_scope in enumerate(repair_scopes):
   scoped_issues=[x for x in combined if repair_scope is None or x.get("shot")==repair_scope or (x.get("shot")==0 and scope_index==0)]
   scoped_reviews=[]
   for review in reviews:
    selected_issues=[x for x in review.get("issues",[]) if repair_scope is None or x.get("shot")==repair_scope or (x.get("shot")==0 and scope_index==0)]
    if selected_issues:
     scoped_reviews.append({"reviewer":review.get("reviewer"),"verdict":"revise",
      "score":review.get("score"),"issues":copy.deepcopy(selected_issues)})
   scoped_canonical=[x for x in canonical_findings
    if repair_scope is None or int((x.get("legacy_locator") or {}).get("shot_number") or 0)==int(repair_scope)]
   canonical_contract=build_repair_contract(scoped_canonical,repair_scope) if scoped_canonical else None
   repair_data={**shared,"plan":working_plan,"independent_review_results":scoped_reviews,
    "grouped_actionable_issues":scoped_issues,
    "canonical_repair_contract":canonical_contract,
    "repair_policy":"本次只修复指定的一个镜头及其必要的动作节拍/状态联动字段；稳定实体 ID 与 canonical_repair_contract 是问题身份和修复范围的唯一权威。shot_number仅为旧接口兼容定位；不得修改授权范围外的镜头或字段，不得整份重写。",
    "_repair_scope_shot":repair_scope}
   try:
    working_plan,applied_rows,attempt_count=_run_repair_with_correction(
     working_plan,repair_data,token,call_fn)
    if isinstance(repair_data.get("canonical_repair_coverage"),dict):
     canonical_coverages.append(copy.deepcopy(repair_data["canonical_repair_coverage"]))
    repair_attempts+=attempt_count
    boundary_alignments=_align_punctuation_only_cross_shot_state_edges(working_plan)
    if boundary_alignments:
     by_shot={}
     for item in boundary_alignments: by_shot.setdefault(int(item["shot_number"]),[]).append(item)
     for number,items in sorted(by_shot.items()):
      applied_rows.append({"shot_number":number,"fields":["action_beats"],
       "cross_shot_state_alignments":items})
    all_applied.extend(applied_rows)
    # Persist each completed shot. If a later call is interrupted, the next run
    # reviews this partial plan instead of losing or repeating prior repairs.
    history[-1]["repair"]={"status":"partial","applied":copy.deepcopy(all_applied),
     "correction_attempts":repair_attempts,"next_shot":repair_scopes[scope_index+1] if scope_index+1<len(repair_scopes) else None}
    commit("repair_shot_applied",plan=working_plan,history=history,repair_progress=None,
     cycle=cycle,seen_fingerprints=sorted(seen),previous_vector=None,pending_repair=False)
   except AIDirectorError as exc:
    repair_error=str(exc)
    break
  if repair_error:
   history[-1]["repair"]={"status":"partial_rejected" if all_applied else "rejected_or_empty",
    "applied":copy.deepcopy(all_applied),"correction_attempts":repair_attempts,
    "reason":repair_error[:240]}
   commit("repair_rejected",plan=working_plan,history=history,repair_progress=None,
    previous_vector=None,pending_repair=False)
   stop_reason="repair_patch_invalid_or_state_unsynchronized"; break
  new_plan=working_plan; applied=all_applied
  new_fingerprint=_fingerprint(new_plan)
  history[-1]["repair"]={"status":"applied","applied":applied,"correction_attempts":repair_attempts,
   "before":fingerprint,"after":new_fingerprint,"canonical_coverage":canonical_coverages}
  state.pop("repair_progress",None)
  if new_fingerprint==fingerprint or new_fingerprint in seen:
   commit("repair_no_progress",plan=plan,history=history,repair_progress=None,pending_repair=False)
   stop_reason="unchanged_or_repeated_repair"; break
  plan=new_plan
  repair_blockers=_delivery_structural_blockers(plan,same_physical_scene=same_scene)
  if repair_blockers:
   history[-1]["repair"]={"status":"structural_blocked","applied":copy.deepcopy(applied),
    "correction_attempts":repair_attempts,"structural_blockers":copy.deepcopy(repair_blockers)}
   stop_reason="structural_validation_blocked"
   commit("repair_structural_blocked",plan=plan,history=history,cycle=cycle,
          seen_fingerprints=sorted(seen),previous_vector=list(previous_vector),repair_progress=None,pending_repair=False)
   break
  commit("repair_applied",plan=plan,history=history,cycle=cycle,
         canonical_project=canonical_project,rule_engine_report=rule_engine_report,
         seen_fingerprints=sorted(seen),previous_vector=list(previous_vector),repair_progress=None,pending_repair=False)

 final_reviews=history[-1]["reviews"] if history else []
 passed=bool(final_reviews) and all(x["verdict"]=="pass" and not x["issues"] for x in final_reviews)
 structural_blockers=_delivery_structural_blockers(plan,same_physical_scene=same_scene)
 delivery_allowed=passed and not structural_blockers
 if structural_blockers:
  stop_reason="structural_validation_blocked"
 plan["director_model"]=TEXT_MODEL
 plan["canonical_project"]=copy.deepcopy(state.get("canonical_project") or canonical_project)
 plan["canonical_review_findings"]=copy.deepcopy(history[-1].get("canonical_findings") or []) if history else []
 plan["rule_engine_report"]=copy.deepcopy(state.get("rule_engine_report") or rule_engine_report)
 plan["legacy_rule_diagnostics"]=(copy.deepcopy(state.get("legacy_diagnostics") or {}) | {"authority":"diagnostic_only_not_an_ai_quality_verdict"})
 plan["ai_director_team"]={"version":2,"roles":list(ROLE_ORDER),
  "independent_reviewers":list(REVIEWERS),"review_cycles":cycle,
  "stop_reason":stop_reason,"quality_priority":True,"fixed_repair_round_limit":None,
  "history":history}
 plan["ai_quality_gate"]={"status":"pass" if delivery_allowed else "blocked",
  "reviewers_passed":sum(1 for x in final_reviews if x["verdict"]=="pass" and not x["issues"]),
  "reviewers_total":len(REVIEWERS),"issue_count":len(_group_issues(final_reviews)),
  "raw_finding_count":sum(len(x["issues"]) for x in final_reviews),
  "structural_blockers":structural_blockers,
  "delivery_allowed":delivery_allowed,"stop_reason":stop_reason}
 plan["fingerprint"]=_fingerprint(plan)
 state["complete"]=True; state["result"]=copy.deepcopy(plan); state["plan"]=copy.deepcopy(plan)
 state["last_stage"]="completed"; state["completed_stages"]=sorted(completed|{"completed"})
 if checkpoint_fn: checkpoint_fn("completed",copy.deepcopy(state))
 return plan
