from __future__ import annotations
import copy, hashlib, json, math, re, threading, unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .errors import AIDirectorError
from .roles import SEVERITIES, STATUSES
from .provider import _call_role

def _normalize_review(role: str,raw: dict) -> dict:
 verdict=raw.get("verdict") if isinstance(raw.get("verdict"),str) and raw.get("verdict") in STATUSES else "revise"
 try: score=max(0,min(100,int(raw.get("score",0))))
 except (TypeError,ValueError): score=0; verdict="revise"
 issues=[]
 raw_issues=raw.get("issues")
 if not isinstance(raw_issues,list) or score<=0:
  verdict="revise"; raw_issues=[]
 for row in raw_issues[:40]:
  if not isinstance(row,dict):
   verdict="revise"; continue
  try: shot=int(row.get("shot",0))
  except (TypeError,ValueError): shot=0
  if shot==0: shot=1
  severity=row.get("severity") if isinstance(row.get("severity"),str) and row.get("severity") in SEVERITIES else "major"
  field_path=str(row.get("field_path") or "")[:160]
  if not field_path: verdict="revise"
  issues.append({
   "issue_id":str(row.get("issue_id") or (role+"-"+str(len(issues)+1)))[:80],
   "severity":severity,"shot":shot,"field_path":field_path,
   "evidence":str(row.get("evidence") or "")[:600],
   "diagnosis":str(row.get("diagnosis") or "")[:500],
   "repair_request":str(row.get("repair_request") or "")[:500],
   "repairability":row.get("repairability") if row.get("repairability") in ("repairable","not_repairable","uncertain") else "uncertain"})
 if issues: verdict="revise"
 return {"reviewer":role,"verdict":verdict,"score":score,
         "summary":str(raw.get("summary") or "")[:800],"issues":issues}

def _run_reviewer(role: str,review_data: dict,token: str,call_fn) -> dict:
 last_error=""
 for _ in range(2):
  try: return _normalize_review(role,_call_role(role,review_data,token,call_fn))
  except AIDirectorError as exc: last_error=str(exc)
 raise AIDirectorError(role+" 在一次重试后仍无法完成审核："+last_error)

def _group_issues(reviews: list) -> list:
 grouped={}
 rank={"minor":1,"major":2,"critical":3}
 for review in reviews:
  for issue in review["issues"]:
   path=str(issue.get("field_path") or "").strip()
   if path.startswith("plan."): path=path[5:]
   key=(int(issue.get("shot") or 0),path)
   row=grouped.setdefault(key,{"shot":key[0],"field_path":path,"severity":"minor",
      "reviewers":[],"evidence":[],"diagnoses":[],"repair_requests":[]})
   if rank[issue["severity"]]>rank[row["severity"]]: row["severity"]=issue["severity"]
   if review["reviewer"] not in row["reviewers"]: row["reviewers"].append(review["reviewer"])
   for field,target in (("evidence","evidence"),("diagnosis","diagnoses"),("repair_request","repair_requests")):
    value=str(issue.get(field) or "").strip()
    if value and value not in row[target]: row[target].append(value)
 return [{"issue_id":"GROUP_%03d"%n,**row} for n,row in enumerate(grouped.values(),1)]

def _review_vector(reviews: list) -> tuple:
 groups=_group_issues(reviews)
 counts=tuple(sum(1 for x in groups if x["severity"]==level) for level in ("critical","major","minor"))
 passed=sum(1 for x in reviews if x.get("verdict")=="pass" and not x.get("issues"))
 lowest=min((x["score"] for x in reviews),default=0)
 weighted=counts[0]*10+counts[1]*2+counts[2]
 return (weighted,counts[0],counts[1],counts[2],-passed,-lowest)
