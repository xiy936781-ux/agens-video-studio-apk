"""Pure deterministic rules for canonical video projects."""
from __future__ import annotations
import hashlib, math


def issue(rule_id, entity_id, field_path, message, expected=None, actual=None, remediation=""):
    key = "|".join((rule_id, str(entity_id), field_path, message))
    return {"issue_id": hashlib.sha256(key.encode()).hexdigest()[:20], "rule_id": rule_id,
            "entity_id": str(entity_id), "field_path": field_path, "message": message,
            "expected": expected, "actual": actual, "remediation": remediation}

def rows(x): return x if isinstance(x, list) else []
def number(x): return not isinstance(x, bool) and isinstance(x, (int,float)) and math.isfinite(x)

def walk_shots(project):
    for seq in rows(project.get("sequences")):
        if not isinstance(seq, dict): continue
        for scene in rows(seq.get("scenes")):
            if not isinstance(scene, dict): continue
            for shot in rows(scene.get("shots")):
                if isinstance(shot, dict): yield seq, scene, shot

def required_fields(project, cfg):
    req=cfg.get("required_fields", ["schema_version","project_id","title","duration_seconds","sequences","entities","assets","provenance"])
    out=[issue("project.required_fields","project",k,"Required field is missing","present","missing","Supply this field.") for k in req if k not in project]
    if project.get("schema_version") != cfg.get("schema_version",1):
        out.append(issue("project.required_fields","project","project.schema_version","Unsupported schema version",cfg.get("schema_version",1),project.get("schema_version"),"Migrate to the registered project schema."))
    return out

def unique_ids(project, cfg):
    out=[]; seen={}
    def add(kind,row,parent):
        if not isinstance(row,dict): return
        value=row.get("id")
        if not isinstance(value,str) or not value.strip():
            out.append(issue("identity.unique_ids",parent,f"{parent}.id",f"{kind} has no stable ID","non-empty ID",value,"Assign an explicit stable ID.")); return
        bucket=seen.setdefault(kind,set())
        if value in bucket: out.append(issue("identity.unique_ids",value,f"{kind}:{value}.id",f"Duplicate {kind} ID","unique",value,"Assign a unique ID and update references."))
        bucket.add(value)
    add("project",{"id":project.get("project_id")},"project")
    for seq in rows(project.get("sequences")):
        if not isinstance(seq,dict): continue
        add("sequence",seq,"project")
        for scene in rows(seq.get("scenes")):
            if not isinstance(scene,dict): continue
            add("scene",scene,str(seq.get("id") or "sequence"))
            for shot in rows(scene.get("shots")):
                if not isinstance(shot,dict): continue
                add("shot",shot,str(scene.get("id") or "scene"))
                for beat in rows(shot.get("beats")): add("beat",beat,str(shot.get("id") or "shot"))
    for item in rows(project.get("entities")): add("entity",item,"project.entities")
    for item in rows(project.get("assets")): add("asset",item,"project.assets")
    return out

def duration_consistency(project,cfg):
    tol=float(cfg.get("tolerance_seconds",0.001)); total=project.get("duration_seconds"); out=[]
    if not number(total) or total<=0: return [issue("timeline.duration_consistency","project","project.duration_seconds","Project duration must be positive and finite","> 0",total,"Set the actual project duration.")]
    seq_total=0.0
    for seq in rows(project.get("sequences")):
        if not isinstance(seq,dict): continue
        sid=str(seq.get("id") or "sequence"); sd=seq.get("duration_seconds")
        if not number(sd) or sd<=0:
            out.append(issue("timeline.duration_consistency",sid,f"sequence:{sid}.duration_seconds","Sequence duration must be positive","> 0",sd,"Set the sequence duration.")); continue
        seq_total+=sd; shot_total=0.0
        for _,_,shot in walk_shots({"sequences":[seq]}):
            shid=str(shot.get("id") or "shot"); d=shot.get("duration_seconds")
            if not number(d) or d<=0: out.append(issue("timeline.duration_consistency",shid,f"shot:{shid}.duration_seconds","Shot duration must be positive","> 0",d,"Set the shot duration."))
            else: shot_total+=d
        if abs(shot_total-sd)>tol: out.append(issue("timeline.duration_consistency",sid,f"sequence:{sid}.duration_seconds","Sequence duration differs from sum of its shots",shot_total,sd,"Reconcile sequence and shot durations."))
    if abs(seq_total-total)>tol: out.append(issue("timeline.duration_consistency","project","project.duration_seconds","Project duration differs from sum of sequences",seq_total,total,"Reconcile project and sequence durations."))
    return out

def beat_timing_bounds(project,cfg):
    out=[]; tol=float(cfg.get("tolerance_seconds",0.001))
    for _,_,shot in walk_shots(project):
        sid=str(shot.get("id") or "shot"); dur=shot.get("duration_seconds")
        for beat in rows(shot.get("beats")):
            if not isinstance(beat,dict): continue
            bid=str(beat.get("id") or "beat"); start,end=beat.get("start_seconds"),beat.get("end_seconds")
            if start is None and end is None: continue
            if not number(start) or not number(end) or start<0 or end<=start:
                out.append(issue("timeline.beat_timing_bounds",bid,f"beat:{bid}.start_seconds/end_seconds","Beat timing is invalid","0 <= start < end",[start,end],"Provide both valid boundaries or leave both unspecified."))
            elif number(dur) and end>dur+tol:
                out.append(issue("timeline.beat_timing_bounds",bid,f"beat:{bid}.end_seconds","Beat ends beyond its shot",f"<= {dur}",end,"Adjust the beat or shot duration."))
    return out

def beat_coverage(project,cfg):
    out=[]; tol=float(cfg.get("tolerance_seconds",0.001)); all_timed=bool(cfg.get("require_all_timed",True)); contiguous=bool(cfg.get("require_contiguous",True)); full=bool(cfg.get("require_full_coverage",True))
    for _,_,shot in walk_shots(project):
        beats=[b for b in rows(shot.get("beats")) if isinstance(b,dict)]
        if not beats: continue
        flags=[b.get("start_seconds") is not None or b.get("end_seconds") is not None for b in beats]
        sid=str(shot.get("id") or "shot")
        if all_timed and not all(flags):
            out.append(issue("timeline.beat_coverage",sid,f"shot:{sid}.beats","Some beats have no timing","all timed",sum(flags),"Supply timing or disable this rule.")); continue
        if not any(flags) or not all(flags): continue
        ordered=sorted(beats,key=lambda b:b["start_seconds"])
        if full and abs(float(ordered[0]["start_seconds"]))>tol: out.append(issue("timeline.beat_coverage",sid,f"shot:{sid}.beats","Beat timeline does not start at shot start",0,ordered[0]["start_seconds"],"Cover the beginning of the shot."))
        prev=None
        for b in ordered:
            start,end=float(b["start_seconds"]),float(b["end_seconds"]); bid=str(b.get("id") or "beat")
            if prev is not None and contiguous and abs(start-prev)>tol: out.append(issue("timeline.beat_coverage",bid,f"beat:{bid}.start_seconds","Beat intervals overlap or have a gap",prev,start,"Reconcile adjacent beat boundaries."))
            prev=end
        dur=shot.get("duration_seconds")
        if full and number(dur) and prev is not None and abs(prev-dur)>tol: out.append(issue("timeline.beat_coverage",sid,f"shot:{sid}.beats","Beat timeline does not end with shot",dur,prev,"Align the final beat with shot end."))
    return out

def references_resolve(project,cfg):
    entities={x.get("id") for x in rows(project.get("entities")) if isinstance(x,dict) and x.get("id")}; assets={x.get("id") for x in rows(project.get("assets")) if isinstance(x,dict) and x.get("id")}; out=[]
    for _,_,shot in walk_shots(project):
        sid=str(shot.get("id") or "shot")
        for field,valid in (("entity_refs",entities),("asset_refs",assets)):
            refs=shot.get(field,[])
            if not isinstance(refs,list): out.append(issue("references.resolve",sid,f"shot:{sid}.{field}","Reference list has invalid type","array",type(refs).__name__,"Use a list of stable IDs.")); continue
            for ref in refs:
                if ref not in valid: out.append(issue("references.resolve",sid,f"shot:{sid}.{field}","Reference is unresolved","registered ID",ref,"Register the referenced item or remove the stale reference."))
    return out

def fixed_duration(project,cfg):
    expected=cfg.get("shot_duration_seconds"); tol=float(cfg.get("tolerance_seconds",0.001)); out=[]
    if not number(expected) or expected<=0: return [issue("workflow.fixed_shot_duration","workflow","workflow.shot_duration_seconds","Invalid rule config","> 0",expected,"Fix the rule-set config.")]
    for _,_,shot in walk_shots(project):
        d=shot.get("duration_seconds"); sid=str(shot.get("id") or "shot")
        if number(d) and abs(d-expected)>tol: out.append(issue("workflow.fixed_shot_duration",sid,f"shot:{sid}.duration_seconds","Shot duration violates profile",expected,d,"Use this profile's shot duration or another profile."))
    return out

def fixed_beat_count(project,cfg):
    expected=cfg.get("beats_per_shot"); out=[]
    if isinstance(expected,bool) or not isinstance(expected,int) or expected<1: return [issue("workflow.fixed_beat_count","workflow","workflow.beats_per_shot","Invalid rule config",">= 1",expected,"Fix the rule-set config.")]
    for _,_,shot in walk_shots(project):
        actual=len(rows(shot.get("beats"))); sid=str(shot.get("id") or "shot")
        if actual!=expected: out.append(issue("workflow.fixed_beat_count",sid,f"shot:{sid}.beats","Beat count violates profile",expected,actual,"Adjust the beats or select another profile."))
    return out



def model_segment_capability(project,cfg):
    context=cfg.get("__context__",{}); capability=context.get("model_capability") if isinstance(context,dict) else None
    observations=(capability or {}).get("workbench_observations",{}).get("long_video",{}) if isinstance(capability,dict) else {}
    if observations.get("available") is not True:
        return [issue("model.segment_capability","project","generation.model_id","Selected model has no observed long-video capability",True,observations.get("available"),"Select a model with registered long-video support.")]
    bounds=observations.get("segment_seconds_range")
    durations=context.get("segment_durations_seconds",[]) if isinstance(context,dict) else []
    if not isinstance(bounds,dict) or not number(bounds.get("minimum")) or not number(bounds.get("maximum")) or not isinstance(durations,list) or not durations:
        return [issue("model.segment_capability","project","generation.segment_durations_seconds","Model capability or segment duration data is incomplete","registered bounds and non-empty duration list",durations,"Supply model capability evidence and actual segment durations.")]
    out=[]
    for duration in durations:
        if not number(duration) or duration<bounds["minimum"] or duration>bounds["maximum"]:
            out.append(issue("model.segment_capability","project","generation.segment_durations_seconds","A segment falls outside this model's workbench-observed duration range",[bounds["minimum"],bounds["maximum"]],duration,"Choose a compatible model or split the project into supported segments."))
    return out


def allowed_project_duration(project,cfg):
    allowed=cfg.get("allowed_durations_seconds",[]); actual=project.get("duration_seconds")
    if actual in allowed: return []
    return [issue("workflow.duration_allowed","project","project.duration_seconds","Project duration is not permitted by this workflow profile",allowed,actual,"Select a compatible workflow or duration.")]


BUILTIN_RULES={
 "project.required_fields":required_fields,"identity.unique_ids":unique_ids,
 "timeline.duration_consistency":duration_consistency,"timeline.beat_timing_bounds":beat_timing_bounds,
 "timeline.beat_coverage":beat_coverage,"references.resolve":references_resolve,
 "model.segment_capability":model_segment_capability,
 "workflow.duration_allowed":allowed_project_duration,"workflow.fixed_shot_duration":fixed_duration,"workflow.fixed_beat_count":fixed_beat_count,
}
