from __future__ import annotations
import copy, hashlib, json, math, re, threading, unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .errors import AIDirectorError, RepairCoverageError
from .roles import REPAIR_FIELDS, SHOT_FIELDS
from .provider import _call_role
from .normalization import _fingerprint, _sync_beat_schedule
from .validation import (_action_state_mismatches, _align_punctuation_only_cross_shot_state_edges,
    _cross_shot_state_mismatches, _validate_action_state)
from .planning import _run_shot_role
from .issue_protocol import IssueProtocolError, validate_patch_scope, verify_repair_coverage

def _preview_repair_candidate(plan: dict,raw: dict) -> tuple[dict,list]:
 updates=raw.get("shot_updates")
 if not isinstance(updates,list) or not updates:
  raise AIDirectorError("修复导演没有返回可应用的定点修改")
 result=copy.deepcopy(plan)
 by_number={int(x.get("shot_number",i+1)):x for i,x in enumerate(result["shots"])}
 applied=[]
 for item in updates:
  if not isinstance(item,dict): continue
  try: number=int(item.get("shot_number"))
  except (TypeError,ValueError): continue
  shot=by_number.get(number); values=item.get("updates")
  if shot is None or not isinstance(values,dict): continue
  fields=[]; provided_fields=set()
  for field,value in values.items():
   if field not in REPAIR_FIELDS: continue
   provided_fields.add(field)
   if field=="camera_movement" and not str(value or "").strip():
    # Fail-closed: an empty/whitespace/None update must never clobber a
    # valid existing camera_movement, and must never fabricate one when
    # the shot lacks the field; _validate_action_state rejects a missing
    # or empty value instead.
    continue
   if field in shot and shot.get(field)==value:
    continue
   shot[field]=copy.deepcopy(value); fields.append(field)
  if "action_beats" in provided_fields:
   beats=shot.get("action_beats")
   if (not isinstance(beats,list) or not beats or
       any(not isinstance(beat,dict) or not isinstance(beat.get("action"),str)
           or not beat["action"].strip() for beat in beats)):
    raise AIDirectorError("镜头 %d 的action_beats必须包含一个或多个非空原子动作"%number)
   canonical_steps=[beat["action"].strip() for beat in beats]
   if shot.get("action_steps")!=canonical_steps:
    shot["action_steps"]=canonical_steps
    if "action_steps" not in fields: fields.append("action_steps")
  if fields: applied.append({"shot_number":number,"fields":sorted(set(fields))})
 if not applied: raise AIDirectorError("修复结果没有产生实际字段变化（仅返回原值、空补丁或非白名单字段）")
 _sync_beat_schedule(result)
 return result,applied

def _apply_repair(plan: dict,raw: dict) -> tuple[dict,list]:
 result,applied=_preview_repair_candidate(plan,raw)
 by_number={row["shot_number"]:set(row["fields"]) for row in applied}
 supplied_by_number={}
 for item in raw.get("shot_updates") or []:
  if not isinstance(item,dict) or not isinstance(item.get("updates"),dict): continue
  try: number=int(item.get("shot_number"))
  except (TypeError,ValueError): continue
  supplied_by_number.setdefault(number,set()).update(
   field for field in item["updates"] if field in REPAIR_FIELDS)
 for number,fields in by_number.items():
  supplied=supplied_by_number.get(number,set())
  if "action_beats" in fields:
   required={"state_contract","world_state_before","world_state_after"}
   missing=required-supplied
   if missing:
    raise AIDirectorError("镜头 %d 修改动作但未同步状态字段：%s"%(number,",".join(sorted(missing))))
  if ({"opening_state","closing_state"} & fields):
   required={"state_contract","world_state_before","world_state_after"}
   missing=required-supplied
   if missing:
    raise AIDirectorError("镜头 %d 修改开/结束状态但未同步状态快照：%s"%(number,",".join(sorted(missing))))
 _validate_action_state(result)
 return result,applied

def _merge_applied_fields(accumulated: dict,rows: list) -> None:
 for row in rows:
  number=int(row["shot_number"])
  accumulated.setdefault(number,set()).update(row.get("fields") or [])

def _format_applied_fields(accumulated: dict) -> list:
 return [{"shot_number":number,"fields":sorted(fields)}
  for number,fields in sorted(accumulated.items()) if fields]

def _scope_repair_issues(issues: list,shot_number: int) -> list:
 """Re-index full-plan review paths for a one-shot repair request, preserving provenance."""
 result=[]
 for source in issues or []:
  if not isinstance(source,dict): continue
  try: issue_shot=int(source.get("shot") or shot_number)
  except (TypeError,ValueError): issue_shot=shot_number
  if issue_shot!=int(shot_number): continue
  row=copy.deepcopy(source)
  original=str(row.get("field_path") or "").strip()
  normalized=original[5:] if original.startswith("plan.") else original
  match=re.match(r"^shots\[\d+\](?:\.(.*))?$",normalized)
  if match:
   suffix=match.group(1) or ""
   row["target_field_path"]=suffix or "$shot"
   row["field_path"]="shots[0]"+("."+suffix if suffix else "")
  else:
   row["target_field_path"]=normalized
   row["field_path"]=normalized
  row["original_field_path"]=original
  row["target_shot_number"]=int(shot_number)
  result.append(row)
 return result

def _read_issue_path_value(plan: dict,shot_number: int,field_path: str) -> tuple[bool,Any]:
 """Resolve a reviewer path against the explicit shot number, not its stale array index."""
 try: number=int(shot_number)
 except (TypeError,ValueError): return False,None
 shot=next((x for i,x in enumerate(plan.get("shots") or [],1)
            if isinstance(x,dict) and int(x.get("shot_number",i))==number),None)
 if shot is None: return False,None
 path=str(field_path or "").strip()
 if path.startswith("plan."): path=path[5:]
 match=re.match(r"^shots\[\d+\](?:\.(.*))?$",path)
 if match: path=match.group(1) or "$shot"
 if path in ("","$shot"): return True,copy.deepcopy(shot)
 tokens=[]; position=0
 token_re=re.compile(r"([A-Za-z_][A-Za-z0-9_-]*)|\[(\d+)\]")
 for match in token_re.finditer(path):
  between=path[position:match.start()]
  if between not in ("", "."): return False,None
  tokens.append(match.group(1) if match.group(1) is not None else int(match.group(2)))
  position=match.end()
 if path[position:].strip(".") or not tokens: return False,None
 value=shot
 for token in tokens:
  if isinstance(token,int):
   if not isinstance(value,list) or token<0 or token>=len(value): return False,None
   value=value[token]
  else:
   if not isinstance(value,dict) or token not in value: return False,None
   value=value[token]
 return True,copy.deepcopy(value)

def _repair_issue_coverage(before_plan: dict,after_plan: dict,repair_data: dict) -> dict:
 """Require a real before/after difference at each reviewed field before re-review."""
 issues=repair_data.get("grouped_actionable_issues") or []
 scope=repair_data.get("_repair_scope_shot")
 unresolved=[]; checked=0
 for issue in issues:
  if not isinstance(issue,dict): continue
  try: number=int(issue.get("shot") or issue.get("shot_number") or scope or 0)
  except (TypeError,ValueError): number=0
  if scope is not None and number!=int(scope): continue
  raw_path=str(issue.get("field_path") or "").strip()
  if not raw_path:
   checked+=1
   unresolved.append({"issue_id":issue.get("issue_id"),"shot":number,
    "original_field_path":"","target_field_path":"",
    "repair_request":str(issue.get("repair_request") or "")[:500],
    "comparisons":[],"reason":"审核意见缺少field_path，无法验证目标字段是否被修复"})
   continue
  paths=[x.strip() for x in re.split(r"\s*/\s*",raw_path) if x.strip()]
  comparisons=[]
  for path in paths:
   old_exists,old_value=_read_issue_path_value(before_plan,number,path)
   new_exists,new_value=_read_issue_path_value(after_plan,number,path)
   comparisons.append({"path":path,"before_exists":old_exists,"after_exists":new_exists,
    "changed":old_exists!=new_exists or (old_exists and new_exists and old_value!=new_value),
    "before":json.dumps(old_value,ensure_ascii=False,default=str)[:360] if old_exists else "<missing>",
    "after":json.dumps(new_value,ensure_ascii=False,default=str)[:360] if new_exists else "<missing>"})
  checked+=1
  if not comparisons or not any(x["changed"] for x in comparisons):
   unresolved.append({"issue_id":issue.get("issue_id"),"shot":number,
    "original_field_path":issue.get("original_field_path") or issue.get("field_path"),
    "target_field_path":issue.get("target_field_path") or issue.get("field_path"),
    "repair_request":str(issue.get("repair_request") or "")[:500],
    "comparisons":comparisons,"reason":"目标字段无法解析或修复前后没有真实差异"})
 return {"checked_issue_count":checked,"unresolved":unresolved,
  "all_reviewed_fields_changed":not unresolved}

def _complete_missing_state_snapshots_with_ai(plan: dict,shot_number: int,missing_fields: list,
                                                repair_data: dict,previous_patch: dict,
                                                token: str,call_fn) -> tuple[dict,list]:
 """Ask the repair AI to author state snapshots omitted from an action patch."""
 allowed={"action_beats","state_contract","world_state_before","world_state_after"}
 required=sorted(set(missing_fields))
 if not required or not set(required).issubset(allowed):
  raise AIDirectorError("AI状态补齐请求包含非法或空字段集合")
 selected=next((x for x in plan.get("shots",[]) if int(x.get("shot_number",0))==int(shot_number)),None)
 if selected is None: raise AIDirectorError("状态补齐目标镜头不存在")
 mini={"target_seconds":10,"characters":copy.deepcopy(plan.get("characters") or []),
       "shots":[copy.deepcopy(selected)]}
 context=[{"shot_number":x.get("shot_number"),"opening_state":x.get("opening_state"),
  "closing_state":x.get("closing_state"),"scene_id":x.get("scene_id"),
  "zone_id":x.get("zone_id"),"world_state_before":x.get("world_state_before"),
  "world_state_after":x.get("world_state_after"),"route_from_previous":x.get("route_from_previous")}
  for x in plan.get("shots",[])]
 request={"plan":mini,"whole_story_shot_context":context,
  "required_state_sync":{"shot_number":int(shot_number),"missing_fields":required,
   "current_action_steps":copy.deepcopy(selected.get("action_steps")),
   "current_action_beats":copy.deepcopy(selected.get("action_beats")),
   "existing_state_contract":copy.deepcopy(selected.get("state_contract")),
   "existing_world_state_before":copy.deepcopy(selected.get("world_state_before")),
   "existing_world_state_after":copy.deepcopy(selected.get("world_state_after"))},
  "previous_patch_attempt":copy.deepcopy(previous_patch),
  "repair_policy":"本次是动作补丁后的强制状态快照补齐任务。只允许生成required_state_sync.missing_fields列出的字段。你必须根据当前plan中的action_steps和action_beats，独立编写与新动作完全一致的state_contract/world_state_before/world_state_after；不得照抄旧状态掩盖新动作，不得修改action_steps或其他镜头。若action_beats本身是必需缺失字段，则按真实动作复杂度输出任意数量原子事件并保持角色ID隔离、时间轴连续。shot_updates必须只包含目标镜头，updates键必须恰好等于missing_fields。"}
 raw=_call_role("repair_director",request,token,call_fn)
 rows=raw.get("shot_updates")
 if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
  raise AIDirectorError("AI状态补齐没有返回唯一目标镜头")
 if int(rows[0].get("shot_number",0))!=int(shot_number):
  raise AIDirectorError("AI状态补齐返回了错误镜头编号")
 updates=rows[0].get("updates")
 if not isinstance(updates,dict) or set(updates)!=set(required):
  raise AIDirectorError("AI状态补齐字段必须恰好为："+",".join(required))
 for field in required:
  if field in ("state_contract","world_state_before","world_state_after") and not isinstance(updates[field],dict):
   raise AIDirectorError("AI状态补齐字段%s必须是对象"%field)
 patch={"shot_updates":[{"shot_number":int(shot_number),"updates":copy.deepcopy(updates)}]}
 updated,applied=_apply_repair(plan,patch)
 return updated,applied

def _reconcile_repair_cross_shot_edges(plan: dict,modified_shot_numbers: list[int],token: str,call_fn) -> tuple[dict,list,int]:
 """Delegate repair-induced boundary changes to the AI continuity supervisor, retrying exact remaining edges."""
 changed=set(int(x) for x in modified_shot_numbers)
 all_edges=_cross_shot_state_mismatches(plan)
 relevant=[x for x in all_edges if int(x.get("previous_shot",-1)) in changed or int(x.get("shot_number",-1)) in changed]
 if not relevant: return plan,[],0
 by_number={int(x.get("shot_number",i+1)):i for i,x in enumerate(plan.get("shots") or [])}
 indexes=set()
 for edge in relevant:
  prev=by_number.get(int(edge.get("previous_shot",0))); curr=by_number.get(int(edge.get("shot_number",0)))
  if prev is None or curr is None: raise AIDirectorError("修复后的跨镜头状态边界引用了未知镜头")
  indexes.update(range(min(prev,curr),max(prev,curr)+1))
 ordered=sorted(indexes)
 working=copy.deepcopy(plan)
 before_by_number={int(working["shots"][i].get("shot_number",i+1)):copy.deepcopy(working["shots"][i]) for i in ordered}
 previous_output=None; remaining=relevant; attempts=0
 for correction in range(3):
  remaining=[x for x in _cross_shot_state_mismatches(working)
   if int(x.get("previous_shot",-1)) in changed or int(x.get("shot_number",-1)) in changed]
  if not remaining: break
  mini={"target_seconds":10*len(ordered),"characters":copy.deepcopy(working.get("characters") or []),
        "shots":[copy.deepcopy(working["shots"][i]) for i in ordered]}
  request={"plan":mini,"required_cross_shot_state_edges":copy.deepcopy(remaining),
   "whole_story_shot_context":[{"shot_number":x.get("shot_number"),"scene_id":x.get("scene_id"),
    "zone_id":x.get("zone_id"),"opening_state":x.get("opening_state"),"closing_state":x.get("closing_state"),
    "route_from_previous":x.get("route_from_previous"),"world_state_before":x.get("world_state_before"),
    "world_state_after":x.get("world_state_after")} for x in (working.get("shots") or [])],
   "repair_policy":"修复导演刚修改了镜头边界状态，造成required_cross_shot_state_edges中列出的跨镜头断点。必须一次输出mini plan中的全部镜头，保持镜头编号和动作因果。逐个角色、逐个部位，使后一镜头第一拍before逐字等于前一镜头最后一拍after。若动作事实不允许直接对齐，必须重构相邻镜头可见的动作交接并同步状态快照；不能只改同义文字。不得修改未列出的镜头，不得增加道具或改变故事主线。"}
  if previous_output is not None:
   request["previous_output"]=copy.deepcopy(previous_output)
   request["validation_feedback"]={"remaining_cross_shot_state_edges":copy.deepcopy(remaining),
    "instruction":"上次连续性修复仍未解决以下边界断点。必须逐个对齐required_before与actual_before：优先在不改变动作事实的前提下，将后一镜头第一拍before精确设为上一镜头最后一拍after；如果两者代表不同物理位置，必须补出可见的手部移动/物品交接动作并同步action_steps、action_beats和状态快照。禁止忽略这些差异或仅调整文字标签。"}
   request["format_correction"]={"required_shot_numbers":[int(working["shots"][i].get("shot_number",i+1)) for i in ordered],
    "required_shot_count":len(ordered),"previous_error":"cross_shot_state_mismatch",
    "instruction":"只处理validation_feedback.remaining_cross_shot_state_edges列出的精确边界。保留已经正确的状态和动作；输出完整JSON及全部指定镜头。"}
  fixed,result=_run_shot_role("continuity_supervisor",request,token,call_fn,mini)
  attempts+=1; previous_output=copy.deepcopy(result)
  for row in fixed.get("shots") or []:
   number=int(row.get("shot_number",0)); target=by_number.get(number)
   if target is None: raise AIDirectorError("连续性AI返回了未知镜头编号")
   working["shots"][target]=copy.deepcopy(row)
  _align_punctuation_only_cross_shot_state_edges(working)
 remaining=[x for x in _cross_shot_state_mismatches(working)
  if int(x.get("previous_shot",-1)) in changed or int(x.get("shot_number",-1)) in changed]
 if remaining:
  raise AIDirectorError("连续性AI在三次定点修复后仍存在跨镜头状态断点："+json.dumps(remaining,ensure_ascii=False)[:900])
 applied=[]
 for number,old in sorted(before_by_number.items()):
  target=by_number[number]; row=working["shots"][target]
  changed_fields=sorted(field for field in SHOT_FIELDS["continuity_supervisor"] if old.get(field)!=row.get(field))
  if changed_fields: applied.append({"shot_number":number,"fields":changed_fields})
 _validate_action_state(working)
 return working,applied,attempts

def _run_repair_with_correction(plan: dict,repair_data: dict,token: str,call_fn,
                                checkpoint_fn=None,resume_progress: dict|None=None) -> tuple[dict,list,int]:
 base_fingerprint=_fingerprint(plan)
 progress=copy.deepcopy(resume_progress or {})
 if progress and progress.get("base_fingerprint")!=base_fingerprint:
  progress={}
 if progress.get("status")=="applied" and isinstance(progress.get("final_plan"),dict):
  return copy.deepcopy(progress["final_plan"]),copy.deepcopy(progress.get("applied") or []),int(progress.get("attempts") or 1)
 working_plan=copy.deepcopy(progress.get("working_plan") or plan)
 accumulated={int(k):set(v) for k,v in (progress.get("accumulated") or {}).items()}
 last_error=str(progress.get("last_error") or "")
 previous_patch=copy.deepcopy(progress.get("previous_patch"))
 validation_feedback=copy.deepcopy(progress.get("validation_feedback") or {})
 start_attempt=int(progress.get("next_attempt") or 0)
 pending_patch=copy.deepcopy(progress.get("pending_patch"))
 def save(status,attempt_index,**extra):
  snapshot={"base_fingerprint":base_fingerprint,"status":status,"next_attempt":attempt_index,
   "working_plan":copy.deepcopy(working_plan),"accumulated":{str(k):sorted(v) for k,v in accumulated.items()},
   "last_error":last_error,"previous_patch":copy.deepcopy(previous_patch),
   "validation_feedback":copy.deepcopy(validation_feedback),"pending_patch":copy.deepcopy(pending_patch)}
  snapshot.update(copy.deepcopy(extra))
  if checkpoint_fn: checkpoint_fn(snapshot)
 for attempt in range(start_attempt,3):
  if pending_patch is not None:
   repaired=copy.deepcopy(pending_patch)
   pending_patch=None
  else:
   request={k:copy.deepcopy(v) for k,v in repair_data.items() if not str(k).startswith("_")}
   scope_number=repair_data.get("_repair_scope_shot")
   if scope_number is not None:
    selected=next((x for x in working_plan.get("shots",[]) if int(x.get("shot_number",0))==int(scope_number)),None)
    if selected is None: raise AIDirectorError("定点修复目标镜头不存在")
    request["plan"]={"target_seconds":10,"characters":copy.deepcopy(working_plan.get("characters") or []),
     "shots":[copy.deepcopy(selected)]}
    request["whole_story_shot_context"]=[{"shot_number":x.get("shot_number"),
     "opening_state":x.get("opening_state"),"closing_state":x.get("closing_state"),
     "scene_id":x.get("scene_id"),"zone_id":x.get("zone_id"),
     "world_state_before":x.get("world_state_before"),"world_state_after":x.get("world_state_after"),
     "route_from_previous":x.get("route_from_previous")} for x in working_plan.get("shots",[])]
   else:
    request["plan"]=copy.deepcopy(working_plan)
   if scope_number is not None:
    request["grouped_actionable_issues"]=_scope_repair_issues(
     repair_data.get("grouped_actionable_issues") or [],int(scope_number))
    request["field_path_scope"]={"original_shot_number":int(scope_number),
     "repair_plan_shot_index":0,"instruction":"所有shots[n]路径均已重映射到当前单镜头plan的shots[0]；以target_field_path定位字段。"}
   if isinstance(repair_data.get("canonical_repair_contract"),dict):
    request["canonical_repair_contract"]=copy.deepcopy(repair_data["canonical_repair_contract"])
   if attempt or previous_patch is not None:
    request.update({
     "patch_validation_correction":{"previous_validation_error":last_error,
      "validation_feedback":copy.deepcopy(validation_feedback),
      "instruction":"上一次补丁未通过本地同步校验。plan已经包含此前成功合并的修复，不要回退。previous_patch_attempt是上一版补丁；validation_feedback列出剩余冲突的具体前后值。只修复剩余问题，required_before必须逐字匹配。只要updates包含action_steps，就必须同时提供action_beats、state_contract、world_state_before、world_state_after四个字段。camera_move_type只能是static、push_in、pull_out、pan_left、pan_right、truck_left、truck_right、tilt_up、tilt_down、follow；handheld不是合法值。修改action_beats时间时必须保持三拍连续覆盖0-10秒。多角色状态按participant_id隔离，绝不可跨角色混用。不得扩大修改范围。"},
     "previous_patch_attempt":copy.deepcopy(previous_patch)})
   try:
    repaired=_call_role("repair_director",request,token,call_fn)
   except AIDirectorError as exc:
    last_error=str(exc)
    validation_feedback={"error":last_error,"response_error":True,
     "instruction":"上一次修复导演回复未能解析为完整JSON，可能达到输出长度上限。请缩小补丁范围，只返回受影响镜头的必要字段；不要输出整份plan，不要省略必需的action_beats和状态联动字段。保持角色状态按participant_id隔离。"}
    save("retrying",attempt+1)
    continue
   pending_patch=copy.deepcopy(repaired)
   save("response_received",attempt)
  try:
   patch_contract=repair_data.get("canonical_repair_contract")
   if isinstance(patch_contract,dict):
    supplied_rows=repaired.get("shot_updates") if isinstance(repaired,dict) else None
    try: validate_patch_scope(patch_contract,supplied_rows)
    except IssueProtocolError as exc: raise AIDirectorError(str(exc)) from None
   new_plan,applied=_apply_repair(working_plan,repaired)
   if isinstance(patch_contract,dict):
    stable_coverage=verify_repair_coverage(working_plan,new_plan,patch_contract)
    if stable_coverage.get("unresolved"):
     raise RepairCoverageError("稳定实体问题没有全部得到可验证的修复",stable_coverage)
   else:
    stable_coverage=None
   repair_data["canonical_repair_coverage"]=copy.deepcopy(stable_coverage)
   coverage=_repair_issue_coverage(working_plan,new_plan,repair_data)
   if coverage.get("unresolved"):
    raise RepairCoverageError("审核问题对应字段未全部产生可验证的实际变化",coverage)
   changed_numbers=[int(x["shot_number"]) for x in applied]
   new_plan,cross_applied,cross_attempts=_reconcile_repair_cross_shot_edges(new_plan,changed_numbers,token,call_fn)
   applied.extend(cross_applied)
   _merge_applied_fields(accumulated,applied)
   pending_patch=None
   save("applied",attempt+1,final_plan=copy.deepcopy(new_plan),
        applied=_format_applied_fields(accumulated),attempts=attempt+1+cross_attempts,
        canonical_repair_coverage=stable_coverage)
   return new_plan,_format_applied_fields(accumulated),attempt+1+cross_attempts
  except RepairCoverageError as exc:
   last_error=str(exc)
   previous_patch=copy.deepcopy(repaired)
   pending_patch=None
   validation_feedback=copy.deepcopy(exc.feedback)
   save("retrying",attempt+1)
   continue
  except AIDirectorError as exc:
   last_error=str(exc)
   previous_patch=copy.deepcopy(repaired)
   pending_patch=None
   try:
    preview,preview_applied=_preview_repair_candidate(working_plan,repaired)
    _merge_applied_fields(accumulated,preview_applied)
    working_plan=preview
    state_mismatches=_action_state_mismatches(working_plan)
    if state_mismatches and "不连续" in last_error:
     scope_number=repair_data.get("_repair_scope_shot")
     if scope_number is not None:
      selected=next((x for x in working_plan.get("shots",[]) if int(x.get("shot_number",0))==int(scope_number)),None)
      if selected is None: raise AIDirectorError("连续性AI纠错目标镜头不存在")
      mini={"target_seconds":10,"characters":copy.deepcopy(working_plan.get("characters") or []),"shots":[copy.deepcopy(selected)]}
      continuity_data={"plan":mini,"required_state_edges":copy.deepcopy(state_mismatches),
       "repair_policy":"修复导演刚提交的补丁造成了状态边界断点。你是连续性导演，请只修复required_state_edges中列出的精确状态差异。必须输出完整action_beats；默认将下一拍before逐字设为上一拍after。如果动作事实不允许这样做，重构相邻beat并同步动作，禁止只改文字掩盖物理错误。不得改变其他镜头。"}
      fixed,_=_run_shot_role("continuity_supervisor",continuity_data,token,call_fn,mini)
      fixed_number=int(fixed["shots"][0].get("shot_number",scope_number))
      target_index=next(i for i,x in enumerate(working_plan["shots"]) if int(x.get("shot_number",i+1))==fixed_number)
      working_plan["shots"][target_index]=copy.deepcopy(fixed["shots"][0])
      _validate_action_state(working_plan)
      _merge_applied_fields(accumulated,[{"shot_number":fixed_number,"fields":["action_beats"]}])
      save("applied",attempt+1,final_plan=copy.deepcopy(working_plan),
       applied=_format_applied_fields(accumulated),attempts=attempt+1,
       continuity_reconciled_shots=[fixed_number])
      return working_plan,_format_applied_fields(accumulated),attempt+1
    changed_steps=[]
    applied_by_shot={int(x["shot_number"]):set(x.get("fields") or []) for x in preview_applied}
    for patch_row in (repaired.get("shot_updates") or []) if isinstance(repaired,dict) else []:
     if isinstance(patch_row,dict) and isinstance(patch_row.get("updates"),dict) and "action_beats" in patch_row["updates"]:
      number=int(patch_row.get("shot_number",0))
      required={"state_contract","world_state_before","world_state_after"}
      missing=sorted(required-applied_by_shot.get(number,set()))
      if missing: changed_steps.append({"shot_number":number,"required_sync_fields":sorted(required),"missing_fields":missing})
    if "未同步状态字段" in last_error and changed_steps:
     sync_applied=[]
     for row in changed_steps:
      working_plan,rows=_complete_missing_state_snapshots_with_ai(
       working_plan,int(row["shot_number"]),row["missing_fields"],repair_data,repaired,token,call_fn)
      sync_applied.extend(rows)
     sync_numbers=[int(x["shot_number"]) for x in sync_applied]
     working_plan,cross_applied,cross_attempts=_reconcile_repair_cross_shot_edges(working_plan,sync_numbers,token,call_fn)
     sync_applied.extend(cross_applied)
     _merge_applied_fields(accumulated,sync_applied)
     _validate_action_state(working_plan)
     save("applied",attempt+2,final_plan=copy.deepcopy(working_plan),
      applied=_format_applied_fields(accumulated),attempts=attempt+2+cross_attempts,
      state_snapshot_completed_by_ai=[{"shot_number":x["shot_number"],"fields":x["fields"]} for x in sync_applied])
     return working_plan,_format_applied_fields(accumulated),attempt+2+cross_attempts
    validation_feedback={"error":last_error,"state_mismatches":_action_state_mismatches(working_plan),
     "required_sync_fields":changed_steps}
   except AIDirectorError:
    validation_feedback={"error":last_error,"state_mismatches":[]}
   save("retrying",attempt+1)
 raise AIDirectorError("修复补丁经过两次累积式定点纠错仍未通过校验："+last_error)
