"""Offline deterministic contract for immutable facts and typed world-state."""
from __future__ import annotations
import copy

class WorldStateError(ValueError): pass

def issue(code, path, message, expected=None, actual=None):
    return {"rule_id":code,"field_path":path,"message":message,"expected":expected,"actual":actual,"severity":"error"}

def _rows(x): return x if isinstance(x,list) else []

SOURCE_PRIORITY={"user_brief":100,"creative_brief":100,"approved_user_input":100,"approved_story_bible":90,"story_bible":80,"derived":10}

def resolve_claims(claims):
    """Resolve conflicting claims by declared source authority; equal-rank conflicts stay unresolved."""
    if not isinstance(claims,list) or not claims: return {"status":"unresolved","value":None}
    valid=[]
    for claim in claims:
        if not isinstance(claim,dict) or claim.get("source") not in SOURCE_PRIORITY or claim.get("value") is None:
            return {"status":"invalid_claim","value":None}
        valid.append(claim)
    rank=max(SOURCE_PRIORITY[x["source"]] for x in valid)
    top=[x for x in valid if SOURCE_PRIORITY[x["source"]]==rank]
    values={x["value"] for x in top}
    if len(values)!=1: return {"status":"conflict","value":None,"source_priority":rank}
    return {"status":"resolved","value":next(iter(values)),"source_priority":rank}

def _index(rows, name, out):
    result={}
    for i,row in enumerate(_rows(rows)):
        if not isinstance(row,dict) or not isinstance(row.get("id"),str) or not row["id"].strip():
            out.append(issue("world.registry_id",f"{name}[{i}]","Registry entry requires a stable ID")); continue
        if row["id"] in result: out.append(issue("world.registry_duplicate_id",f"{name}.{row['id']}","Duplicate ID")); continue
        result[row["id"]]=row
    return result

def validate_fact_registry(facts):
    out=[]
    if not isinstance(facts,dict) or facts.get("schema_version")!=1:
        return {},[issue("world.registry_schema","canonical_facts.schema_version","Expected schema version 1")]
    idx={k:_index(facts.get(src),k,out) for k,src in (("entities","entities"),("locations","locations"),("frames","coordinate_frames"),("anchors","anchors"),("constraints","action_constraints"))}
    for eid,row in idx["entities"].items():
        if row.get("kind") not in ("character","prop","tool","object"):
            out.append(issue("world.entity_kind",f"entities.{eid}.kind","Unsupported entity kind"))
    for aid,row in idx["anchors"].items():
        if row.get("entity_id") not in idx["entities"]: out.append(issue("world.anchor_entity",f"anchors.{aid}.entity_id","Unknown anchor entity"))
        if row.get("frame_id") not in idx["frames"]: out.append(issue("world.anchor_frame",f"anchors.{aid}.frame_id","Unknown coordinate frame"))
        side=row.get("side_in_frame","unresolved")
        if side not in ("left","right","center","unresolved"): out.append(issue("world.anchor_side",f"anchors.{aid}.side_in_frame","Invalid frame-relative side"))
        if side!="unresolved" and not (isinstance(row.get("provenance"),dict) and row["provenance"].get("source")):
            out.append(issue("world.anchor_provenance",f"anchors.{aid}.provenance","Resolved side requires explicit provenance"))
        if "side_claims" in row:
            claim=resolve_claims(row.get("side_claims"))
            if claim["status"]=="conflict": out.append(issue("world.fact_source_conflict",f"anchors.{aid}.side_claims","Equally authoritative sources disagree; side must remain unresolved"))
            elif claim["status"]!="resolved": out.append(issue("world.fact_claim_invalid",f"anchors.{aid}.side_claims","Invalid or empty source claim"))
            elif side!=claim["value"]: out.append(issue("world.fact_authority_violation",f"anchors.{aid}.side_in_frame","Canonical side does not match the highest-authority source",claim["value"],side))
    for cid,row in idx["constraints"].items():
        if row.get("tool_id") not in idx["entities"] or idx["entities"].get(row.get("tool_id"),{}).get("kind")!="tool": out.append(issue("world.constraint_tool",f"action_constraints.{cid}.tool_id","Constraint tool must be registered"))
        target=row.get("target_entity_id"); anchor=row.get("target_anchor_id")
        if target not in idx["entities"] or anchor not in idx["anchors"] or idx["anchors"].get(anchor,{}).get("entity_id")!=target: out.append(issue("world.constraint_anchor",f"action_constraints.{cid}.target_anchor_id","Target anchor must belong to target entity"))
        if not (isinstance(row.get("provenance"),dict) and row["provenance"].get("source")): out.append(issue("world.constraint_provenance",f"action_constraints.{cid}.provenance","Locked action constraint requires provenance"))
    return idx,out

def assert_fact_registry_unchanged(before,after):
    if before!=after: raise WorldStateError("canonical_fact_registry_mutated")

def _check_snapshot(snap,path,idx):
    out=[]
    if not isinstance(snap,dict) or not isinstance(snap.get("objects"),dict) or not isinstance(snap.get("actors"),dict):
        return [issue("world.snapshot_shape",path,"Snapshot requires objects and actors maps")]
    obj_ids={k for k,v in idx["entities"].items() if v.get("kind") in ("prop","tool","object")}
    actor_ids={k for k,v in idx["entities"].items() if v.get("kind")=="character"}
    if set(snap["objects"])!=obj_ids: out.append(issue("world.object_coverage",path+".objects","Every registered object must be tracked",sorted(obj_ids),sorted(snap["objects"])))
    if set(snap["actors"])!=actor_ids: out.append(issue("world.actor_coverage",path+".actors","Every registered character must be tracked",sorted(actor_ids),sorted(snap["actors"])))
    held={}
    for actor,state in snap["actors"].items():
        if not isinstance(state,dict): out.append(issue("world.actor_shape",path+".actors."+actor,"Actor state must be an object")); continue
        loc=state.get("location_id")
        if loc is not None and loc not in idx["locations"]: out.append(issue("world.actor_location",path+".actors."+actor,"Unknown actor location"))
        hands=state.get("hands")
        if not isinstance(hands,dict) or set(hands)!={"left","right"}: out.append(issue("world.hands_shape",path+".actors."+actor,"Hands must contain left/right only")); continue
        for hand,obj in hands.items():
            if obj is None: continue
            if obj not in obj_ids: out.append(issue("world.hand_object",path+".actors."+actor+".hands."+hand,"Unknown held object")); continue
            held.setdefault(obj,set()).add((actor,hand))
    for obj,state in snap["objects"].items():
        if not isinstance(state,dict): out.append(issue("world.object_shape",path+".objects."+obj,"Object state must be an object")); continue
        holders=state.get("holders",[]); loc=state.get("location_id"); anchor=state.get("orientation_anchor_id")
        if not isinstance(holders,list): out.append(issue("world.holders_shape",path+".objects."+obj,"holders must be an array")); holders=[]
        declared=set()
        for holder in holders:
            if not isinstance(holder,dict) or holder.get("actor_id") not in actor_ids or holder.get("hand") not in ("left","right"):
                out.append(issue("world.object_holder",path+".objects."+obj,"Invalid holder reference")); continue
            pair=(holder["actor_id"],holder["hand"])
            if pair in declared: out.append(issue("world.duplicate_grip",path+".objects."+obj,"Duplicate grip reference",None,pair))
            declared.add(pair)
        if len(declared)>2: out.append(issue("world.too_many_grips",path+".objects."+obj,"An object may be held by at most two hands",2,len(declared)))
        if declared!=held.get(obj,set()): out.append(issue("world.holder_hand_mismatch",path+".objects."+obj,"Object holder list and actor hand state disagree",sorted(declared),sorted(held.get(obj,set()))))
        if loc is not None and loc not in idx["locations"]: out.append(issue("world.object_location",path+".objects."+obj,"Unknown object location"))
        if not declared and loc is None: out.append(issue("world.object_unlocated",path+".objects."+obj,"Unheld object needs a known location"))
        if anchor is not None and (anchor not in idx["anchors"] or idx["anchors"][anchor].get("entity_id")!=obj): out.append(issue("world.orientation_anchor",path+".objects."+obj,"Orientation anchor must belong to object"))
    return out

def _has(ops,kind,pred): return any(isinstance(x,dict) and x.get("type")==kind and pred(x) for x in ops)

def _check_transitions(beat,idx,path):
    out=[]; ops=_rows(beat.get("operations")); b=beat["state_before"]; a=beat["state_after"]
    for i,op in enumerate(ops):
        p=f"{path}.operations[{i}]"
        if not isinstance(op,dict): out.append(issue("world.operation_shape",p,"Operation must be an object")); continue
        if op.get("type") not in ("pick_up","put_down","grip","release_grip","transfer","move_actor","move_object","use","reorient"):
            out.append(issue("world.operation_type",p,"Unsupported operation type")); continue
        if op.get("visible") is not True or not str(op.get("evidence") or "").strip(): out.append(issue("world.operation_visibility",p,"Physical operation needs visible evidence"))
        if op.get("entity_id") is not None and op["entity_id"] not in idx["entities"]: out.append(issue("world.operation_entity",p,"Unknown operation entity"))
        if op.get("type")=="use":
            t,an,tool=op.get("target_entity_id"),op.get("target_anchor_id"),op.get("tool_id")
            if t not in idx["entities"] or an not in idx["anchors"] or idx["anchors"].get(an,{}).get("entity_id")!=t: out.append(issue("world.use_anchor",p,"Use anchor must belong to target entity"))
            if tool not in idx["entities"] or idx["entities"].get(tool,{}).get("kind")!="tool": out.append(issue("world.use_tool",p,"Use requires a registered tool"))
            actor,hand=op.get("actor_id"),op.get("hand")
            if actor not in idx["entities"] or idx["entities"].get(actor,{}).get("kind")!="character" or hand not in ("left","right"):
                out.append(issue("world.use_actor_hand",p,"Use must identify the character and hand holding the tool"))
            elif tool in idx["entities"]:
                for label,snap in (("before",b),("after",a)):
                    holders=snap.get("objects",{}).get(tool,{}).get("holders",[])
                    held=snap.get("actors",{}).get(actor,{}).get("hands",{}).get(hand)
                    if { (x.get("actor_id"),x.get("hand")) for x in holders if isinstance(x,dict)}.isdisjoint({(actor,hand)}) or held!=tool:
                        out.append(issue("world.use_without_possession",p+"."+label,"Tool must remain in the named actor's hand while in use",{"actor_id":actor,"hand":hand},{"holders":holders,"hand_item":held}))
    for obj in set(b["objects"])&set(a["objects"]):
        x,y=b["objects"][obj],a["objects"][obj]
        h1={(z.get("actor_id"),z.get("hand")) for z in x.get("holders",[]) if isinstance(z,dict)}
        h2={(z.get("actor_id"),z.get("hand")) for z in y.get("holders",[]) if isinstance(z,dict)}
        added=h2-h1; removed=h1-h2
        transferred=set()
        for old_actor,old_hand in removed:
            for new_actor,new_hand in added:
                if _has(ops,"transfer",lambda z:z.get("entity_id")==obj and z.get("from_actor_id")==old_actor and z.get("from_hand")==old_hand and z.get("to_actor_id")==new_actor and z.get("to_hand")==new_hand):
                    transferred.add(((old_actor,old_hand),(new_actor,new_hand)))
        transferred_old={x[0] for x in transferred}; transferred_new={x[1] for x in transferred}
        for actor,hand in added-transferred_new:
            ok=_has(ops,"pick_up",lambda z:z.get("entity_id")==obj and z.get("actor_id")==actor and z.get("hand")==hand) or _has(ops,"grip",lambda z:z.get("entity_id")==obj and z.get("actor_id")==actor and z.get("hand")==hand)
            if not ok: out.append(issue("world.grip_without_action",path+".objects."+obj,"A hand began holding the object without a visible pickup/grip/transfer operation",None,(actor,hand)))
        for actor,hand in removed-transferred_old:
            ok=_has(ops,"put_down",lambda z:z.get("entity_id")==obj and z.get("actor_id")==actor and z.get("hand")==hand) or _has(ops,"release_grip",lambda z:z.get("entity_id")==obj and z.get("actor_id")==actor and z.get("hand")==hand)
            if not ok: out.append(issue("world.release_without_action",path+".objects."+obj,"A hand stopped holding the object without a visible release/transfer operation",None,(actor,hand)))
        if not h1 and not h2 and x.get("location_id")!=y.get("location_id"):
            if not _has(ops,"move_object",lambda z:z.get("entity_id")==obj and isinstance(z.get("route"),list) and len(z["route"])>=2 and z["route"][0]==x.get("location_id") and z["route"][-1]==y.get("location_id")):
                out.append(issue("world.object_teleport",path+".objects."+obj,"Unheld object moved without visible route"))
        if x.get("orientation_anchor_id")!=y.get("orientation_anchor_id") and not _has(ops,"reorient",lambda z:z.get("entity_id")==obj and z.get("to_anchor_id")==y.get("orientation_anchor_id")):
            out.append(issue("world.reorientation_without_action",path+".objects."+obj,"Orientation changed without visible reorientation"))
    for actor in set(b["actors"])&set(a["actors"]):
        x,y=b["actors"][actor],a["actors"][actor]
        if x.get("location_id")!=y.get("location_id") and not _has(ops,"move_actor",lambda z:z.get("actor_id")==actor and isinstance(z.get("route"),list) and len(z["route"])>=2 and z["route"][0]==x.get("location_id") and z["route"][-1]==y.get("location_id")):
            out.append(issue("world.actor_teleport",path+".actors."+actor,"Actor moved without visible route"))
    return out

def validate_world_state(facts,beats):
    idx,out=validate_fact_registry(facts)
    if out: return out
    if not isinstance(beats,list) or not beats: return [issue("world.timeline_empty","world_state.beats","At least one beat is required")]
    prev=None; last=-1; seen=set()
    for i,beat in enumerate(beats):
        p=f"world_state.beats[{i}]"
        if not isinstance(beat,dict): out.append(issue("world.beat_shape",p,"Beat must be an object")); continue
        bid,order=beat.get("id"),beat.get("order")
        if not isinstance(bid,str) or not bid or bid in seen: out.append(issue("world.beat_id",p+".id","Beat ID must be unique"))
        else: seen.add(bid)
        if isinstance(order,bool) or not isinstance(order,int) or order<=last: out.append(issue("world.beat_order",p+".order","Beat order must increase"))
        else: last=order
        before,after=beat.get("state_before"),beat.get("state_after")
        out.extend(_check_snapshot(before,p+".state_before",idx)); out.extend(_check_snapshot(after,p+".state_after",idx))
        if prev is not None and before!=prev: out.append(issue("world.timeline_discontinuity",p+".state_before","Opening state must equal prior beat closing state"))
        if isinstance(before,dict) and isinstance(after,dict) and isinstance(before.get("objects"),dict) and isinstance(after.get("objects"),dict) and isinstance(before.get("actors"),dict) and isinstance(after.get("actors"),dict): out.extend(_check_transitions(beat,idx,p))
        prev=copy.deepcopy(after)
    for cid,c in idx["constraints"].items():
        matches=[]
        for i,beat in enumerate(beats):
            if not isinstance(beat,dict): continue
            for op in _rows(beat.get("operations")):
                if isinstance(op,dict) and op.get("type")=="use" and all(op.get(k)==c.get(v) for k,v in (("action","action"),("tool_id","tool_id"),("target_entity_id","target_entity_id"))): matches.append((i,op))
        if c.get("must_occur",True) and not matches: out.append(issue("world.required_action_missing",f"action_constraints.{cid}","Required story action is absent"))
        for i,op in matches:
            if op.get("target_anchor_id")!=c.get("target_anchor_id"): out.append(issue("world.locked_target_anchor",f"world_state.beats[{i}].operations","Action target differs from canonical fact",c.get("target_anchor_id"),op.get("target_anchor_id")))
    return out

def assert_world_state_valid(facts,beats):
    errors=validate_world_state(facts,beats)
    if errors: raise WorldStateError("world_state_invalid: "+", ".join(dict.fromkeys(x["rule_id"] for x in errors)))

def describe_anchor(facts,anchor_id):
    idx,errors=validate_fact_registry(facts)
    if errors: raise WorldStateError("invalid_fact_registry")
    row=idx["anchors"].get(anchor_id)
    if row is None: raise WorldStateError("unknown_anchor:"+str(anchor_id))
    semantic=str(row.get("semantic_identity") or anchor_id); side=row.get("side_in_frame","unresolved")
    if side=="unresolved": return semantic
    frame=idx["frames"][row["frame_id"]]
    return f"{frame.get('orientation_owner_label') or frame.get('origin_actor_id') or 'reference frame'} {side} {semantic}"
