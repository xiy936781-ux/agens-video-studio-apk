from __future__ import annotations
import copy, hashlib, json, math, re, threading, unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .errors import AIDirectorError
from .roles import CAMERA_MOVE_TYPES
from video_architecture.p7.ir import adapt_legacy_plan as _p7_adapt_plan
from video_architecture.p7.validate import validate_ir as _p7_validate_ir, _positive_camera_mentions as _p7_positive_camera_mentions

def _action_state_mismatches(plan: dict) -> list[dict]:
 try: issues=_p7_validate_ir(_p7_adapt_plan(plan),require_camera=False)
 except Exception as exc: return [{"rule_id":"p7.ir.adaptation","instruction":"P7 IR转换失败："+type(exc).__name__}]
 result=[]
 for issue in issues:
  path=str(issue.get("field_path") or "")
  match=re.search(r"shots\[(\d+)\]\.actions\[(\d+)\]",path)
  shot_number=int(match.group(1))+1 if match else 0
  beat_number=int(match.group(2))+1 if match else None
  result.append({"shot_number":shot_number,"previous_beat":max(1,(beat_number or 2)-1),"next_beat":beat_number,
   "part":issue.get("rule_id"),"required_before":issue.get("expected_before"),"actual_before":issue.get("actual_before"),
   "field_path":path,"instruction":issue.get("message")})
 return result

def _cross_shot_state_mismatches(plan: dict) -> list[dict]:
 """Compare actor state only for characters participating on both sides of a cut.

 Character entry/exit between shots is normal. New entrants and departing actors
 are handled through opening/closing state and visible route checks, not by
 demanding that every cast member appear in every shot.
 """
 mismatches=[]; shots=plan.get("shots") or []
 for index in range(1,len(shots)):
  previous=shots[index-1] if isinstance(shots[index-1],dict) else {}
  current=shots[index] if isinstance(shots[index],dict) else {}
  prev_beats=previous.get("action_beats") or []; next_beats=current.get("action_beats") or []
  if not prev_beats or not next_beats: continue
  prev=prev_beats[-1] if isinstance(prev_beats[-1],dict) else {}
  nxt=next_beats[0] if isinstance(next_beats[0],dict) else {}
  prev_ids=prev.get("participant_ids"); next_ids=nxt.get("participant_ids")
  if isinstance(prev_ids,list) and isinstance(next_ids,list):
   shared=set(x for x in prev_ids if isinstance(x,str)) & set(x for x in next_ids if isinstance(x,str))
   prev_map=(prev.get("hand_tool_state") or {}).get("participants",{})
   next_map=(nxt.get("hand_tool_state") or {}).get("participants",{})
   for actor_id in sorted(shared):
    for part in ("left_hand","right_hand","tools"):
     ps=(prev_map.get(actor_id) or {}).get(part,{}) if isinstance(prev_map,dict) else {}
     ns=(next_map.get(actor_id) or {}).get(part,{}) if isinstance(next_map,dict) else {}
     expected=ps.get("after") if isinstance(ps,dict) else None
     actual=ns.get("before") if isinstance(ns,dict) else None
     if expected!=actual:
      mismatches.append({"previous_shot":previous.get("shot_number",index),"shot_number":current.get("shot_number",index+1),
       "participant_id":actor_id,"part":part,"required_before":expected,"actual_before":actual,
       "instruction":"当前镜头第一拍before必须逐字等于上一镜头最后一拍同一角色同一部位的after"})
  else:
   prev_state=prev.get("hand_tool_state") or {}; next_state=nxt.get("hand_tool_state") or {}
   for part in ("left_hand","right_hand","tools"):
    ps=prev_state.get(part,{}) if isinstance(prev_state,dict) else {}
    ns=next_state.get(part,{}) if isinstance(next_state,dict) else {}
    expected=ps.get("after") if isinstance(ps,dict) else None
    actual=ns.get("before") if isinstance(ns,dict) else None
    if expected!=actual:
     mismatches.append({"previous_shot":previous.get("shot_number",index),"shot_number":current.get("shot_number",index+1),
      "part":part,"required_before":expected,"actual_before":actual,
      "instruction":"当前镜头第一拍before必须逐字等于上一镜头最后一拍after"})
 return mismatches

def _state_text_without_punctuation(value: str) -> str:
 """Return a comparison key that removes only whitespace and Unicode punctuation."""
 if not isinstance(value,str): return ""
 return "".join(ch for ch in value if not ch.isspace() and not unicodedata.category(ch).startswith("P"))

def _align_punctuation_only_cross_shot_state_edges(plan: dict) -> list[dict]:
 """Copy prior-shot after text into next-shot before only for punctuation/spacing drift.

 This does not relax the exact-string invariant: it repairs the receiving snapshot
 from the authoritative preceding after-value. Any wording/semantic difference
 remains untouched and is still rejected by _validate_cross_shot_contracts.
 """
 aligned=[]
 if not isinstance(plan,dict) or not isinstance(plan.get("shots"),list): return aligned
 shots=plan["shots"]
 for edge in _cross_shot_state_mismatches(plan):
  expected=edge.get("required_before"); actual=edge.get("actual_before")
  if not isinstance(expected,str) or not isinstance(actual,str) or expected==actual:
   continue
  signature=_state_text_without_punctuation(expected)
  if not signature or signature!=_state_text_without_punctuation(actual):
   continue
  shot_number=int(edge.get("shot_number",0) or 0)
  target=next((row for index,row in enumerate(shots,1)
               if isinstance(row,dict) and int(row.get("shot_number",index) or index)==shot_number),None)
  if not isinstance(target,dict): continue
  beats=target.get("action_beats") or []
  if not beats or not isinstance(beats[0],dict): continue
  state=beats[0].get("hand_tool_state") or {}
  actor_id=edge.get("participant_id"); part=edge.get("part")
  if actor_id:
   participants=state.get("participants") if isinstance(state,dict) else None
   actor=participants.get(actor_id) if isinstance(participants,dict) else None
   slot=actor.get(part) if isinstance(actor,dict) else None
  else:
   slot=state.get(part) if isinstance(state,dict) else None
  if not isinstance(slot,dict) or slot.get("before")!=actual: continue
  slot["before"]=expected
  aligned.append({"previous_shot":edge.get("previous_shot"),"shot_number":shot_number,
   "participant_id":actor_id,"part":part,"previous_after":expected,
   "replaced_before":actual,"reason":"punctuation_or_whitespace_only"})
 return aligned

def _has_positive_camera_motion(text: str) -> bool:
 return bool(_p7_positive_camera_mentions(text))

def _validate_cross_shot_contracts(plan: dict,same_physical_scene: bool=False) -> None:
 try: p7_issues=_p7_validate_ir(_p7_adapt_plan(plan),require_camera=True)
 except Exception as exc: raise AIDirectorError("P7跨镜头契约适配失败："+type(exc).__name__) from None
 p7_cross=[x for x in p7_issues if str(x.get("rule_id","")).startswith(("p7.hands.cross_shot", "p7.route."))]
 if p7_cross:
  first=p7_cross[0]
  raise AIDirectorError("P7跨镜头约束未通过："+str(first.get("rule_id"))+" "+str(first.get("message")))
 mismatches=_cross_shot_state_mismatches(plan)
 if mismatches:
  first=mismatches[0]
  raise AIDirectorError("跨镜头状态不连续：镜头%d到镜头%d %s %s required_before=%r actual_before=%r"%(
   first.get("previous_shot",0),first.get("shot_number",0),first.get("participant_id",""),
   first.get("part",first.get("part","")),first.get("required_before"),first.get("actual_before")))
 shots=plan.get("shots") or []
 for index,shot in enumerate(shots):
  if not isinstance(shot,dict): continue
  if index>0:
   route=str(shot.get("route_from_previous") or "").strip()
   if not route or "起始镜头" in route:
    raise AIDirectorError("镜头%d的route_from_previous不能标为起始镜头，必须说明与上一镜头的实体位置/道具交接"%(index+1))
 if same_physical_scene and shots:
  scene_ids=[str(x.get("scene_id") or "").strip() for x in shots if isinstance(x,dict)]
  known=[x for x in scene_ids if x]
  if len(known)==len(shots) and len(set(known))>1:
   raise AIDirectorError("所有镜头都位于同一物理场景，但scene_id不一致："+",".join(known))

def _validate_camera_motion_semantics(plan: dict) -> None:
 try: issues=_p7_validate_ir(_p7_adapt_plan(plan),require_camera=True)
 except Exception as exc: raise AIDirectorError("P7摄影契约适配失败："+type(exc).__name__) from None
 for issue in issues:
  if str(issue.get("rule_id","")).startswith("p7.camera."):
   raise AIDirectorError("摄影契约验证失败："+str(issue.get("message") or issue.get("rule_id")))
 for index,shot in enumerate(plan.get("shots") or [],1):
  if isinstance(shot,dict) and _has_positive_camera_motion(shot.get("camera_position")):
   raise AIDirectorError("镜头%d的camera_position包含摄影机运动；该字段只能描述静态物理机位"%index)

def _delivery_structural_blockers(plan: dict,same_physical_scene: bool=False) -> list[dict]:
 """Return hard structural blockers that must be clear before a plan is deliverable.

 Independent reviewers are necessary but not sufficient: re-run deterministic
 invariants against the exact final plan so a missed/late cross-shot mismatch
 can never be marked Ready merely because all five reviewers said pass.
 """
 blockers=[]
 checks=[
  ("action_state",lambda: _validate_action_state(plan)),
  ("cross_shot_state",lambda: _validate_cross_shot_contracts(plan,same_physical_scene=same_physical_scene)),
  ("camera_motion",lambda: _validate_camera_motion_semantics(plan)),
 ]
 if isinstance(plan.get("screenplay"),dict) or isinstance(plan.get("story_bible"),dict):
  def validate_story_coverage():
   target=int(plan.get("target_seconds") or 0)
   catalog=_build_story_beat_catalog(plan.get("screenplay") or {},plan.get("story_bible") or {},target)
   _validate_story_beat_coverage(plan,catalog)
  checks.append(("story_beat_coverage",validate_story_coverage))
 for code,validator in checks:
  try:
   validator()
  except AIDirectorError as exc:
   blockers.append({"code":code,"message":str(exc)[:500]})
 return blockers

def _is_finite_second(value: Any) -> bool:
 if not isinstance(value,(int,float)) or isinstance(value,bool): return False
 try: return math.isfinite(float(value))
 except (OverflowError,ValueError): return False

def _validate_action_state(plan: dict,require_spatial: bool=True,require_hand_continuity: bool=True) -> None:
 target=plan.get("target_seconds"); shots=plan.get("shots")
 if not _is_finite_second(target) or int(target)!=target or target<=0 or target%10!=0:
  raise AIDirectorError("目标时长必须是正整数且为10秒的倍数")
 if not isinstance(shots,list) or len(shots)!=int(target)//10:
  raise AIDirectorError("镜头数量与目标时长不匹配")
 try: issues=_p7_validate_ir(_p7_adapt_plan(plan),require_camera=require_spatial,check_hand_continuity=require_hand_continuity)
 except Exception as exc: raise AIDirectorError("P7导演IR验证失败："+type(exc).__name__) from None
 if issues:
  preview="；".join("%s: %s"%(x.get("rule_id"),x.get("message")) for x in issues[:6])
  raise AIDirectorError("P7动作/连续性/摄影结构验证未通过（%d项）：%s"%(len(issues),preview))
 if require_spatial:
  for number,shot in enumerate(shots,1):
   if not isinstance(shot,dict): raise AIDirectorError("镜头 %d 结构无效"%number)
   for key in ("scene_id","zone_id","camera_position"):
    if not str(shot.get(key) or "").strip(): raise AIDirectorError("镜头 %d 缺少空间字段 %s"%(number,key))
   if number>1 and not str(shot.get("route_from_previous") or "").strip(): raise AIDirectorError("镜头 %d 缺少路线/剪辑交接说明"%number)
   for key in ("world_state_before","world_state_after","state_contract"):
    if not isinstance(shot.get(key),dict): raise AIDirectorError("镜头 %d 缺少结构化状态 %s"%(number,key))

def _validate_story_bible_timeline(story_bible: dict,target_seconds: int) -> None:
 beats=story_bible.get("story_beats") if isinstance(story_bible,dict) else None
 required=target_seconds//10
 if not isinstance(beats,list) or len(beats)!=required:
  raise AIDirectorError("故事圣经必须输出恰好%d个story_beats，每个10秒"%required)
 seen=set()
 for index,row in enumerate(beats,1):
  if not isinstance(row,dict): raise AIDirectorError("故事圣经story_beat%d必须是结构化对象"%index)
  beat_id=str(row.get("beat_id") or "").strip()
  if beat_id!="SB_%02d"%index or beat_id in seen:
   raise AIDirectorError("故事圣经节拍ID必须从SB_01连续编号")
  seen.add(beat_id)
  duration=row.get("duration_sec")
  if not _is_finite_second(duration) or not math.isclose(float(duration),10.0,rel_tol=0.0,abs_tol=1e-4):
   raise AIDirectorError("故事圣经节拍%s时长必须恰好10秒"%beat_id)
  if not str(row.get("action") or "").strip():
   raise AIDirectorError("故事圣经节拍%s缺少可见事件"%beat_id)

def _validate_screenwriter_timeline(screenplay: dict,target_seconds: int,story_bible: dict|None=None) -> None:
 beats=screenplay.get("beats") if isinstance(screenplay,dict) else None
 required=target_seconds//10
 if not isinstance(beats,list) or len(beats)!=required:
  raise AIDirectorError("编剧必须输出恰好%d个故事节拍，每个10秒"%required)
 seen=set()
 for index,row in enumerate(beats,1):
  if not isinstance(row,dict): raise AIDirectorError("编剧故事节拍%d必须是结构化对象"%index)
  beat_id=str(row.get("beat_id") or "").strip()
  if not beat_id or beat_id in seen: raise AIDirectorError("编剧故事节拍ID为空或重复")
  seen.add(beat_id)
  source_beats=story_bible.get("story_beats") or [] if isinstance(story_bible,dict) else []
  if source_beats:
   expected_source=str(source_beats[index-1].get("beat_id") or "") if index<=len(source_beats) and isinstance(source_beats[index-1],dict) else ""
   actual_source=str(row.get("source_story_beat_id") or "")
   if not expected_source or actual_source!=expected_source:
    raise AIDirectorError("编剧节拍%s必须逐项映射来源故事节拍%s"%(beat_id,expected_source or "未知"))
  duration=row.get("duration_sec")
  if not _is_finite_second(duration) or not math.isclose(float(duration),10.0,rel_tol=0.0,abs_tol=1e-4):
   raise AIDirectorError("编剧故事节拍%s时长必须恰好10秒"%beat_id)
  if not str(row.get("action") or "").strip(): raise AIDirectorError("编剧故事节拍%s缺少事件描述"%beat_id)

def _build_story_beat_catalog(screenplay: dict,story_bible: dict,target_seconds: int) -> list[dict]:
 beats=screenplay.get("beats") if isinstance(screenplay,dict) else None
 if not isinstance(beats,list) or not beats:
  beats=story_bible.get("story_beats") if isinstance(story_bible,dict) else None
 if not isinstance(beats,list) or not beats:
  raise AIDirectorError("剧本/故事圣经没有可映射的story beats，分镜导演不能开始")
 catalog=[]; seen=set(); equal_duration=target_seconds/len(beats)
 for index,row in enumerate(beats,1):
  if isinstance(row,dict):
   beat_id=str(row.get("beat_id") or row.get("id") or ("SCREENPLAY_BEAT_%02d"%index)).strip()
   raw_duration=row.get("duration_sec",row.get("duration_seconds"))
   action=str(row.get("action") or row.get("description") or "").strip()
   camera_move=str(row.get("camera_move") or "").strip()
   continuity=str(row.get("continuity_notes") or "").strip()
  else:
   beat_id="SCREENPLAY_BEAT_%02d"%index; raw_duration=None
   action=str(row or "").strip(); camera_move=""; continuity=""
  if not beat_id or beat_id in seen: raise AIDirectorError("剧本story beat ID为空或重复："+beat_id)
  seen.add(beat_id)
  duration=equal_duration if raw_duration is None else raw_duration
  if isinstance(duration,bool): raise AIDirectorError("story beat %s duration_sec无效"%beat_id)
  try: duration=float(duration)
  except (TypeError,ValueError): raise AIDirectorError("story beat %s duration_sec无效"%beat_id) from None
  if not math.isfinite(duration) or duration<=0: raise AIDirectorError("story beat %s duration_sec必须为正有限数值"%beat_id)
  catalog.append({"beat_id":beat_id,"duration_sec":duration,"action":action,"camera_move":camera_move,"continuity_notes":continuity})
 total=sum(x["duration_sec"] for x in catalog)
 if not math.isclose(total,float(target_seconds),rel_tol=0.0,abs_tol=1e-4):
  raise AIDirectorError("剧本story beat总时长%.3f秒与目标时长%d秒不一致"%(total,target_seconds))
 return catalog

def _validate_story_beat_coverage(plan: dict,catalog: list[dict],attach_from_raw: dict|None=None) -> None:
 shots=plan.get("shots") or []
 raw_shots=(attach_from_raw or {}).get("shots") if isinstance(attach_from_raw,dict) else None
 if raw_shots is not None and (not isinstance(raw_shots,list) or len(raw_shots)!=len(shots)):
  raise AIDirectorError("story_beat_ids无法与分镜镜头逐一对应")
 duration_by_id={x["beat_id"]:float(x["duration_sec"]) for x in catalog}
 expected=[x["beat_id"] for x in catalog]; actual=[]; shot_groups=[]
 for index,shot in enumerate(shots):
  if raw_shots is not None:
   shot["story_beat_ids"]=copy.deepcopy(raw_shots[index].get("story_beat_ids")) if isinstance(raw_shots[index],dict) else None
  ids=shot.get("story_beat_ids")
  if not isinstance(ids,list) or not ids or any(not isinstance(x,str) or not x.strip() for x in ids):
   raise AIDirectorError("镜头%d缺少非空story_beat_ids；必须明确声明覆盖的原剧本节拍"%(index+1))
  if len(set(ids))!=len(ids): raise AIDirectorError("镜头%d的story_beat_ids存在重复"%(index+1))
  unknown=[x for x in ids if x not in duration_by_id]
  if unknown: raise AIDirectorError("镜头%d引用了不存在的story beat ID：%s"%(index+1,",".join(unknown)))
  shot_groups.append(list(ids)); actual.extend(ids)
 if actual!=expected:
  missing=[x for x in expected if x not in actual]
  duplicates=sorted({x for x in actual if actual.count(x)>1})
  unexpected=[x for x in actual if x not in duration_by_id]
  raise AIDirectorError("故事节拍覆盖不完整/顺序错误：expected=%s actual=%s missing=%s duplicates=%s unexpected=%s"%(expected,actual,missing,duplicates,unexpected))
 for index,ids in enumerate(shot_groups,1):
  shot_duration=sum(duration_by_id[x] for x in ids)
  if not math.isclose(shot_duration,10.0,rel_tol=0.0,abs_tol=1e-4):
   raise AIDirectorError("镜头%d覆盖的故事节拍合计%.3f秒，不是10秒"%(index,shot_duration))
