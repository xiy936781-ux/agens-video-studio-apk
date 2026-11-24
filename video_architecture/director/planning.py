from __future__ import annotations
import copy, hashlib, json, math, re, threading, unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .errors import AIDirectorError
from .provider import _call_role
from .normalization import _apply_role_shots, _normalize_initial_plan, _normalize_shot_role_result, _sync_beat_schedule
from .validation import (_action_state_mismatches, _align_punctuation_only_cross_shot_state_edges,
    _build_story_beat_catalog, _cross_shot_state_mismatches, _validate_action_state,
    _validate_cross_shot_contracts, _validate_screenwriter_timeline,
    _validate_story_bible_timeline, _validate_story_beat_coverage)

def _run_shot_role(role: str,data: dict,token: str,call_fn,plan: dict) -> tuple[dict,dict]:
 expected=[int(x.get("shot_number",i+1)) for i,x in enumerate(plan.get("shots") or [])]
 last_error=""; previous_output=None; validation_feedback={}
 initial_edges=_action_state_mismatches(plan) if role=="continuity_supervisor" else []
 for correction in range(3):
  request=({**data,"required_state_edges":copy.deepcopy(initial_edges)} if correction==0 and role=="continuity_supervisor" else data) if correction==0 else {**data,
   "previous_output":copy.deepcopy(previous_output),
   "validation_feedback":copy.deepcopy(validation_feedback),
   "format_correction":{"required_shot_numbers":expected,"required_shot_count":len(expected),
    "previous_error":last_error,
    "instruction":"上次输出未通过本地结构校验。previous_output就是需要修复的原始结果，validation_feedback给出了逐项校验结果。必须按required_before修复actual_before，尤其每个participant_id自己的左右手及工具状态必须逐字衔接，绝不可跨角色混用；不要丢弃正确镜头或重写无关内容。保持AI自主分配的有效时间窗，三个时间段连续覆盖0-10秒。全部镜头数量和编号必须正确，不得增删拆分；输出完整JSON。"}}
  result=None; candidate=None
  try:
   result=_call_role(role,request,token,call_fn)
   result=_normalize_shot_role_result(role,result,expected)
   candidate=_apply_role_shots(plan,result,role)
   if role in ("action_director","continuity_supervisor"):
    _validate_action_state(candidate,require_spatial=False,require_hand_continuity=(role!="action_director"))
   return candidate,result
  except AIDirectorError as exc:
   last_error=str(exc)
   if isinstance(result,dict): previous_output=copy.deepcopy(result)
   if isinstance(candidate,dict) and role in ("action_director","continuity_supervisor"):
    validation_feedback={"error":last_error,"state_mismatches":_action_state_mismatches(candidate)}
   else:
    validation_feedback={"error":last_error,"state_mismatches":[]}
 raise AIDirectorError(role+" 在两次定点纠错后仍失败："+last_error)

def _run_continuity_supervisor_per_shot(shared: dict,plan: dict,token: str,call_fn) -> tuple[dict,list,dict]:
 """Use AI to reconcile intra-shot and cross-shot continuity with exact edge feedback."""
 updated=copy.deepcopy(plan); reports=[]; ledger=[]; registry=[]
 brief=str(shared.get("creative_brief") or "")
 same_scene=any(x in brief for x in ("场景始终在同一间","始终在同一间","同一间后厨"))
 canonical_scene=next((str(x.get("scene_id")) for x in (updated.get("shots") or [])
  if isinstance(x,dict) and str(x.get("scene_id") or "").strip()),"")
 if not canonical_scene:
  story_bible=updated.get("story_bible") or {}
  scene_rows=story_bible.get("scene_bible") or []
  canonical_scene=next((str(x.get("id")) for x in scene_rows
   if isinstance(x,dict) and str(x.get("id") or "").strip()),"")
 def shot_context():
  rows=[]
  for i,x in enumerate(updated.get("shots") or []):
   if not isinstance(x,dict): continue
   beats=x.get("action_beats") or []
   rows.append({"shot_number":x.get("shot_number",i+1),"location":x.get("location"),
    "opening_state":x.get("opening_state"),"closing_state":x.get("closing_state"),
    "world_state_before":x.get("world_state_before"),"world_state_after":x.get("world_state_after"),
    "scene_id":x.get("scene_id"),"zone_id":x.get("zone_id"),
    "route_from_previous":x.get("route_from_previous"),"action_steps":x.get("action_steps"),
    "first_beat":copy.deepcopy(beats[0]) if beats else None,
    "last_beat":copy.deepcopy(beats[-1]) if beats else None})
  return rows
 for index in range(len(updated.get("shots") or [])):
  shot=updated["shots"][index]; number=int(shot.get("shot_number",index+1))
  mini={"target_seconds":10,"characters":copy.deepcopy(updated.get("characters") or []),"shots":[copy.deepcopy(shot)]}
  cross_edges=[x for x in _cross_shot_state_mismatches(updated) if int(x.get("shot_number",-1))==number]
  def spatial_edges():
   current=updated["shots"][index]; errors=[]
   if same_scene and canonical_scene and str(current.get("scene_id") or "").strip()!=canonical_scene:
    errors.append({"shot_number":number,"field":"scene_id","required_value":canonical_scene,"actual_value":current.get("scene_id"),
     "instruction":"创意限定同一物理房间，必须沿用canonical_scene_id；不同区域只改变zone_id"})
   route=str(current.get("route_from_previous") or "").strip()
   if number>1 and (not route or "起始镜头" in route):
    previous=updated["shots"][index-1] if index>0 else None
    same_physical_position=bool(
     isinstance(previous,dict)
     and str(previous.get("scene_id") or "").strip()
     and str(previous.get("scene_id") or "").strip()==str(current.get("scene_id") or "").strip()
     and str(previous.get("zone_id") or "").strip()
     and str(previous.get("zone_id") or "").strip()==str(current.get("zone_id") or "").strip()
     and str(previous.get("location") or "").strip()
     and str(previous.get("location") or "").strip()==str(current.get("location") or "").strip()
     and str(previous.get("closing_state") or "").strip()
     and str(current.get("opening_state") or "").strip())
    if same_physical_position:
     current["route_from_previous"]=(
      "承接上一镜头结束状态："+str(previous.get("closing_state"))[:240]+
      "；当前镜头从开场状态继续："+str(current.get("opening_state"))[:240]+
      "；前后镜头处于同一物理地点和同一区域，人物与道具不跨区移动，动作按当前镜头节拍连续展开；此处仅为摄影机剪辑切换（camera-only cut）。")
    else:
     errors.append({"shot_number":number,"field":"route_from_previous","required_value":"明确上一镜头到当前镜头的状态承接；若跨地点/区域则说明可见路径","actual_value":current.get("route_from_previous"),
      "instruction":"后续镜头绝不能写起始镜头。必须依据上一镜头closing_state和当前opening_state说明衔接；只有scene_id、zone_id、location三者均相同才可声明原位承接且仅切换机位，否则必须由AI写清实际人物/道具移动路径，不得臆造。"})
   return errors
  spatial_before=spatial_edges()
  presence_changes=[]
  if index>0:
   prior_beats=updated["shots"][index-1].get("action_beats") or []
   prev_ids=(prior_beats[-1].get("participant_ids") or []) if prior_beats and isinstance(prior_beats[-1],dict) else []
   next_ids=(shot.get("action_beats") or [{}])[0].get("participant_ids") or []
   if isinstance(prev_ids,list) and isinstance(next_ids,list):
    prev_set=set(x for x in prev_ids if isinstance(x,str)); next_set=set(x for x in next_ids if isinstance(x,str))
    presence_changes=[{"previous_shot":int(updated["shots"][index-1].get("shot_number",index)),
      "shot_number":number,"entering_shot":[{"character_id":x,"opening_state":shot.get("opening_state")} for x in sorted(next_set-prev_set)],
      "leaving_shot":sorted(prev_set-next_set),
      "instruction":"角色可以在剪辑点正常入画或离画；不得为了统一participant_ids把不在画面/不参与动作的角色硬塞入本镜头。新入画角色必须在opening_state/route_from_previous中说明位置与可见进入路径；离画角色必须由前镜closing_state/route_from_previous说明去向。"}]
  data={**shared,"plan":mini,"whole_story_shot_context":shot_context(),
   "canonical_scene_id":canonical_scene if same_scene else None,
   "same_physical_scene":same_scene,"participant_presence_changes":presence_changes,
   "required_cross_shot_state_edges":copy.deepcopy(cross_edges),
   "required_spatial_edge_errors":copy.deepcopy(spatial_before),
   "repair_policy":"只修复当前镜头。必须逐项处理required_cross_shot_state_edges和required_spatial_edge_errors；当前镜头第一拍before各角色左右手及tools必须逐字等于前一镜头最后一拍同一角色同一部位的after。后续镜头route_from_previous不得写起始镜头，必须明确上一镜头结束状态如何进入当前镜头；人物跨zone必须写清可见移动路径。若创意明确要求所有镜头在同一物理房间，所有镜头scene_id必须统一使用canonical_scene_id，区域只用zone_id区分。不要把摄影机移动写成camera_position，不得增删镜头。"}
  fixed,result=_run_shot_role("continuity_supervisor",data,token,call_fn,mini)
  updated["shots"][index]=fixed["shots"][0]
  boundary_alignments=_align_punctuation_only_cross_shot_state_edges(updated)
  remaining=[x for x in _cross_shot_state_mismatches(updated) if int(x.get("shot_number",-1))==number]
  spatial_remaining=spatial_edges()
  if remaining or spatial_remaining:
   data["required_cross_shot_state_edges"]=copy.deepcopy(remaining)
   data["required_spatial_edge_errors"]=copy.deepcopy(spatial_remaining)
   data["previous_output"]=copy.deepcopy(result)
   data["validation_feedback"]={"cross_shot_state_mismatches":copy.deepcopy(remaining),"spatial_edge_errors":copy.deepcopy(spatial_remaining)}
   fixed,result=_run_shot_role("continuity_supervisor",data,token,call_fn,mini)
   updated["shots"][index]=fixed["shots"][0]
   boundary_alignments.extend(_align_punctuation_only_cross_shot_state_edges(updated))
  remaining=[x for x in _cross_shot_state_mismatches(updated) if int(x.get("shot_number",-1))==number]
  spatial_remaining=spatial_edges()
  if remaining or spatial_remaining:
   raise AIDirectorError("连续性导演未修复镜头%d的跨镜头契约：%s"%(number,json.dumps(remaining+spatial_remaining,ensure_ascii=False)))
  reports.append({"shot_number":number,"result":result,"cross_shot_edges_before":cross_edges,
   "punctuation_only_boundary_alignments":boundary_alignments})
  if isinstance(result.get("world_state_ledger"),list): ledger.extend(result["world_state_ledger"])
  if isinstance(result.get("entity_registry"),list): registry.extend(result["entity_registry"])
 _validate_action_state(updated,require_spatial=False,require_hand_continuity=True)
 _validate_cross_shot_contracts(updated,same_physical_scene=same_scene)
 return updated,reports,{"world_state_ledger":ledger,"entity_registry":registry}

def _run_action_director_per_shot(shared: dict,plan: dict,token: str,call_fn) -> tuple[dict,list]:
 """Ask the AI action director for one 10-second shot at a time."""
 updated=copy.deepcopy(plan); source_shots=copy.deepcopy(plan.get("shots") or [])
 contexts=[{"shot_number":x.get("shot_number",i+1),"opening_state":x.get("opening_state"),
  "closing_state":x.get("closing_state"),"state_contract":x.get("state_contract"),
  "scene_id":x.get("scene_id"),"zone_id":x.get("zone_id"),
  "route_from_previous":x.get("route_from_previous")} for i,x in enumerate(source_shots)]
 reports=[]
 for index,shot in enumerate(source_shots):
  shot_number=int(shot.get("shot_number",index+1))
  single_plan=copy.deepcopy(plan); single_plan["target_seconds"]=10
  single_plan["shots"]=[copy.deepcopy(shot)]
  single_plan["shots"][0]["shot_number"]=shot_number
  request={**shared,"plan":single_plan,"whole_story_shot_context":contexts,
   "instruction":"只设计当前plan中的这一个10秒镜头。whole_story_shot_context仅用于理解前后镜头的故事与状态衔接；输出必须且只能包含当前镜头，不得返回其他镜头。动作节拍由你按动作复杂度自主分配。"}
  updated_single,result=_run_shot_role("action_director",request,token,call_fn,single_plan)
  selected=updated_single["shots"][0]
  number=int(selected.get("shot_number",shot_number))
  destination=next((i for i,x in enumerate(updated["shots"]) if int(x.get("shot_number",i+1))==number),None)
  if destination is None: raise AIDirectorError("逐镜动作导演返回了未知镜头编号")
  updated["shots"][destination]=copy.deepcopy(selected)
  reports.append({"shot_number":number,"result_keys":sorted(k for k in result.keys() if not k.startswith("_")),
   "state_reconciliations":copy.deepcopy(result.get("_state_reconciliations") or [])})
 _sync_beat_schedule(updated)
 updated["ai_director_diagnostics"]={"action_state_reconciliations":[
  {"shot_number":row["shot_number"],**change}
  for row in reports for change in row.get("state_reconciliations",[])]}
 _validate_action_state(updated,require_spatial=False,require_hand_continuity=False)
 return updated,reports

def _draft_story_bible_with_correction(shared: dict,token: str,call_fn) -> dict:
 request=dict(shared); previous=None; last_error=""
 for correction in range(2):
  if correction:
   request={**shared,"previous_output":copy.deepcopy(previous),
    "format_correction":{"previous_error":last_error,
     "instruction":"上次故事圣经未通过节拍契约。必须完整重写story_bible.story_beats，数量严格为target_seconds/10，每个duration_sec为数字10，beat_id为SB_01起连续编号；最后一拍必须完整呈现ending。逐项检查人物连续性规则、道具生命周期、场景区域与所有节拍，消除矛盾。只输出完整JSON。"}}
  result=_call_role("story_architect",request,token,call_fn)
  previous=result.get("story_bible") if isinstance(result,dict) else None
  try:
   if not isinstance(previous,dict): raise AIDirectorError("总导演未返回story_bible对象")
   _validate_story_bible_timeline(previous,int(shared.get("target_seconds") or 0))
   return previous
  except AIDirectorError as exc:
   last_error=str(exc)
 raise AIDirectorError("故事架构师在一次纠错后仍未提供完整故事节拍："+last_error)

def _draft_screenplay_with_correction(shared: dict,story_bible: dict,token: str,call_fn) -> dict:
 request={**shared,"story_bible":story_bible,
  "story_beat_mapping_contract":[{"screenplay_beat_id":"B_%02d"%i,
   "source_story_beat_id":row.get("beat_id"),"duration_sec":10,"required_source_action":row.get("action")}
   for i,row in enumerate(story_bible.get("story_beats") or [],1)]}; previous=None; last_error=""
 for correction in range(2):
  if correction:
   request={**request,"previous_output":copy.deepcopy(previous),
    "format_correction":{"previous_error":last_error,
     "instruction":"上次编剧输出未通过时间结构或来源映射校验。请完整重写screenplay.beats：数量必须与story_beat_mapping_contract完全一致，按顺序一一映射；beat_id按B_01起连续编号，source_story_beat_id必须逐项匹配来源beat_id，每个duration_sec为数字10。每个action必须保留来源事件关键动作及结果，最后一拍必须包含来源结局。禁止遗漏、合并、改序或另造冲突的道具状态。只输出完整JSON。"}}
  result=_call_role("screenwriter",request,token,call_fn)
  previous=result.get("screenplay") if isinstance(result,dict) else None
  try:
   if not isinstance(previous,dict): raise AIDirectorError("编剧未返回screenplay对象")
   _validate_screenwriter_timeline(previous,int(shared.get("target_seconds") or 0),story_bible)
   return previous
  except AIDirectorError as exc:
   last_error=str(exc)
 raise AIDirectorError("编剧在一次格式纠错后仍未提供正确的10秒故事节拍："+last_error)

def _draft_storyboard_with_correction(shared: dict,story_bible: dict,screenplay: dict,
                                      prompt: str,target_seconds: int,supplied: list,
                                      token: str,call_fn) -> tuple[dict,dict]:
 catalog=_build_story_beat_catalog(screenplay,story_bible,target_seconds)
 request={**shared,"story_bible":story_bible,"screenplay":screenplay,"story_beat_catalog":catalog}; last_error=""; raw_plan=None
 for correction in range(2):
  if correction:
   request={**request,"previous_output":copy.deepcopy(raw_plan),
    "format_correction":{"required_shot_count":target_seconds//10,"required_duration_seconds":target_seconds,"required_segment_seconds":10,"previous_error":last_error,"instruction":"上次输出结构不合格。previous_output是上一次分镜草稿，请保留合理内容。story_bible.characters是唯一角色资料来源；plan.characters必须完整保留全部角色的id/name/appearance/wardrobe/continuity_rules。角色的description可作为appearance来源，但最终必须输出appearance字段；不得遗漏角色外观。story_beat_catalog列出了原剧本全部beat_id和各自时长。每镜story_beat_ids可以包含一个或多个连续故事节拍，但所覆盖节拍的duration_sec之和必须恰好10秒；所有beat_id按原顺序完整覆盖且每个恰好一次，不得漏掉、重复、改名或跨镜头拆分单个beat。按确切镜头数量返回完整plan；shot_number连续编号，每镜10秒、3个动作步骤。"}}
  try: result=_call_role("storyboard_director",request,token,call_fn)
  except AIDirectorError as exc: last_error=str(exc); continue
  raw_plan=result.get("plan") if isinstance(result,dict) else None
  if not isinstance(raw_plan,dict): last_error="分镜导演未返回plan对象"
  else:
   try:
    normalized,diagnostics=_normalize_initial_plan(raw_plan,prompt,target_seconds,supplied,story_bible)
    _validate_story_beat_coverage(normalized,catalog,attach_from_raw=raw_plan)
    return normalized,diagnostics
   except AIDirectorError as exc: last_error=str(exc)
 raise AIDirectorError("分镜导演在一次纠错后仍失败："+last_error)
