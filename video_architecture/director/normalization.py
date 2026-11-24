from __future__ import annotations
import copy, hashlib, json, math, re, threading, unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .errors import AIDirectorError
from .roles import SHOT_FIELDS
from video_architecture.p7.ir import canonicalize_entity_registry as _p7_canonicalize_entity_registry

def _fingerprint(value: dict) -> str:
 stable={"title":value.get("title"),"story_summary":value.get("story_summary"),"shots":value.get("shots"),"visual_bible":value.get("visual_bible")}
 return hashlib.sha256(json.dumps(stable,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def _apply_role_shots(plan: dict, result: dict, role: str) -> dict:
 rows=result.get("shots"); shots=plan.get("shots"); allowed=SHOT_FIELDS[role]
 if not isinstance(rows,list) or len(rows)!=len(shots): raise AIDirectorError(role+" 返回的镜头数量不匹配")
 updated=copy.deepcopy(plan); by_number={int(x.get("shot_number",i+1)):x for i,x in enumerate(updated["shots"])}; seen=set()
 for i,row in enumerate(rows,1):
  if not isinstance(row,dict): raise AIDirectorError(role+" 返回了无效镜头")
  number=int(row.get("shot_number",i))
  if number not in by_number or number in seen: raise AIDirectorError(role+" 返回了未知或重复镜头编号")
  seen.add(number)
  for field in allowed:
   if field in row: by_number[number][field]=copy.deepcopy(row[field])
 if role in ("action_director","continuity_supervisor"):
  _sync_beat_schedule(updated)
 return updated

def _normalize_shot_role_result(role: str,result: dict,expected_numbers: list[int]) -> dict:
 """Normalize action-director envelopes while preserving the requested shot identity."""
 if role!="action_director": return result
 rows=result.get("shots")
 if isinstance(rows,list):
  if len(rows)==len(expected_numbers): return result
  # Some model responses ignore the one-shot input and echo the full storyboard.
  # In the per-shot pipeline, accept only the uniquely numbered requested row;
  # never merge content from unrelated shots into the current shot.
  if len(expected_numbers)==1 and rows:
   target=expected_numbers[0]; matches=[]; seen=set(); valid=True
   for item in rows:
    if not isinstance(item,dict):
     valid=False; break
    try: number=int(item.get("shot_number"))
    except (TypeError,ValueError):
     valid=False; break
    if number in seen:
     valid=False; break
    seen.add(number)
    if number==target: matches.append(item)
   if valid and len(matches)==1:
    normalized=copy.deepcopy(result); normalized["shots"]=[copy.deepcopy(matches[0])]
    normalized["_normalized_from_multi_shot_response"]={"requested_shot_number":target,"discarded_non_target_shots":len(rows)-1}
    return normalized
  return result
 row=result.get("shot")
 if isinstance(row,dict):
  normalized=dict(result); normalized.pop("shot",None); normalized["shots"]=[row]
  return normalized
 if "action_steps" in result or "action_beats" in result:
  row={k:copy.deepcopy(v) for k,v in result.items()
       if k in ("shot_number","action_steps","action_beats","opening_state","closing_state","state_contract")}
  normalized={k:copy.deepcopy(v) for k,v in result.items() if k not in row}
  normalized["shots"]=[row]
  return normalized
 return result

def _sync_beat_schedule(plan: dict) -> dict:
 """Compile projections and canonicalize repeated entity snapshots from IR."""
 if isinstance(plan.get("entity_registry"),list):
  plan["entity_registry"]=_p7_canonicalize_entity_registry(plan["entity_registry"])
 for shot in plan.get("shots") or []:
  if not isinstance(shot,dict): continue
  beats=shot.get("action_beats")
  if not isinstance(beats,list) or not beats:
   shot["beat_schedule"]=[]; continue
  steps=[]; schedule=[]; number=int(shot.get("shot_number",1) or 1)
  for index,beat in enumerate(beats,1):
   if not isinstance(beat,dict): steps.append(""); continue
   beat_id=beat.get("beat_id") or ("SHOT_%02d_BEAT_%03d"%(number,index)); beat["beat_id"]=str(beat_id)
   action=str(beat.get("action") or "").strip(); steps.append(action)
   schedule.append({"beat_id":str(beat_id),"start_seconds":beat.get("start_seconds"),
    "end_seconds":beat.get("end_seconds"),"action":action})
  shot["action_steps"]=steps; shot["beat_schedule"]=schedule
 return plan

def _normalize_initial_plan(raw_plan: dict,prompt: str,seconds: int,characters: list,
                            story_bible: dict|None=None) -> tuple[dict,dict]:
 try:
  import storyboard_director
  safe_raw=copy.deepcopy(raw_plan)
  # The story architect may store visual identity as `description`; the
  # storyboard validator consumes `appearance`. Bridge that contract locally
  # so a lossy handoff does not force another model call. User-supplied cast
  # remains authoritative because validate_plan merges it after this fallback.
  canonical=(story_bible or {}).get("characters") if isinstance(story_bible,dict) else None
  if isinstance(canonical,list) and canonical:
   drafted=safe_raw.get("characters") if isinstance(safe_raw.get("characters"),list) else []
   merged=[]; used=set()
   for source in canonical:
    if not isinstance(source,dict): continue
    base=copy.deepcopy(source)
    if not str(base.get("appearance") or "").strip():
     base["appearance"]=str(base.get("description") or base.get("visual_description") or base.get("look") or "").strip()
    if not str(base.get("wardrobe") or "").strip():
     base["wardrobe"]=str(base.get("clothing") or base.get("costume") or "").strip()
    source_id=str(base.get("id") or "").strip()
    source_name=str(base.get("name") or "").strip()
    match=None
    if source_id:
     match=next((i for i,row in enumerate(drafted) if i not in used and isinstance(row,dict) and str(row.get("id") or "").strip()==source_id),None)
    if match is None and source_name:
     match=next((i for i,row in enumerate(drafted) if i not in used and isinstance(row,dict) and str(row.get("name") or "").strip()==source_name),None)
    if match is not None:
     used.add(match)
     for key,value in drafted[match].items():
      if value is None or (isinstance(value,str) and not value.strip()): continue
      base[key]=copy.deepcopy(value)
     if not str(base.get("appearance") or "").strip():
      base["appearance"]=str(source.get("description") or source.get("visual_description") or source.get("look") or "").strip()
    merged.append(base)
   # Preserve any storyboard-only supporting cast after the canonical cast.
   merged.extend(copy.deepcopy(row) for i,row in enumerate(drafted)
                 if i not in used and isinstance(row,dict))
   safe_raw["characters"]=merged
  # Continuity rules are normalized locally when the model emits malformed
  # optional metadata; supplied identity/appearance/wardrobe remain authoritative.
  rows=safe_raw.get("characters") if isinstance(safe_raw,dict) else None
  if isinstance(rows,list):
   for row in rows:
    if not isinstance(row,dict): continue
    rules=row.get("continuity_rules")
    if rules is not None and (not isinstance(rules,list) or not 1<=len(rules)<=5 or
       any(not isinstance(x,str) or not x.strip() or len(x)>180 for x in rules)):
     row.pop("continuity_rules",None)
  normalized=storyboard_director.validate_plan(safe_raw,seconds,characters,prompt)
 except Exception as exc:
  raise AIDirectorError("分镜结构校验失败："+str(exc)[:180]) from None
 legacy=copy.deepcopy(normalized.get("preflight") or {})
 normalized.pop("preflight",None)
 normalized["legacy_rule_diagnostics"]={
  "status":legacy.get("status"),"blocking_count":legacy.get("blocking_count"),
  "warning_count":legacy.get("warning_count"),
  "issue_codes":[x.get("code") for x in legacy.get("issues",[]) if isinstance(x,dict)],
  "authority":"diagnostic_only_not_an_ai_quality_verdict"}
 return normalized,legacy
