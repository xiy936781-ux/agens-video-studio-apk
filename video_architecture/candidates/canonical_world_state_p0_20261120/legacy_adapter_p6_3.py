"""Read-only conversion from legacy director plans to canonical state snapshots."""
from __future__ import annotations
import hashlib,re
from canonical_world_state import validate_world_state

HOLD=re.compile(r"握持|握住|紧握|手持|持有|拿起|拿着|抓住|抓取|夹住|夹持|掌中|握在|托住|捧着|手中|持砂纸|持木板")
SIDE=(('left',re.compile(r"(?:沿|在|于|对着|打磨|磨).{0,18}(?:木板)?左(?:侧)?短边|左(?:侧)?短边.{0,24}(?:打磨|磨|砂纸)")),('right',re.compile(r"(?:沿|在|于|对着|打磨|磨).{0,18}(?:木板)?右(?:侧)?短边|右(?:侧)?短边.{0,24}(?:打磨|磨|砂纸)")))

# P6.1 object-slot classification is conservative: only explicit empty markers,
# composite scene-space labels paired with traversal actions, and well-known
# atmospheric phenomena are treated as non-prop references. Unknown concrete
# objects remain blocking. Any explicit physical manipulation defeats the
# contextual/environmental exemption.
EMPTY_OBJECT_MARKERS={"无","没有","无对象","无具体对象","无物体","none","null","n/a","na","not applicable","not_applicable","不适用","未指定"}
_EMPTY_NORMALIZE=re.compile(r"[\s\u3000,，。.!！?？;；:：]+")
_SPACE_COMPOSITE=re.compile(r"(?:与|和|及).{0,12}(?:空间|区域|场景|环境)|(?:空间|区域|场景|环境).{0,12}(?:与|和|及)")
_TRAVERSE_ACTION=re.compile(r"跨过|跨越|穿过|通过|进入|走进|走入|步入|踏入|离开|走出|走向|返回|穿行")
_PHYSICAL_INTERACTION=re.compile(r"握住|握持|抓住|抓取|拿起|拿着|提起|抬起|托起|端起|递出|递给|递送|接过|接住|放下|推开|拉开|打开|关闭|擦拭|清除|搬动|拿走|夹住|夹持|按下|触碰|敲击|切割|打磨|砂磨|雕刻|旋转|使用")
_PHYSICAL_NOUN_SUFFIX=re.compile(r"(?:设备|装置|发生器|喷雾器|器具|灯具|光源|道具|工具|容器|电灯|灯|机器|器|瓶|罐|弹|杯|盒|管|架|门|窗)$")
_ENVIRONMENTAL_TERMS=("暖光","冷光","光线","灯光","环境光","热气","蒸汽","雾气","雨滴","雨丝","雨幕","水汽","烟雾","氛围","气氛","风声","雪花","尘埃","灰尘")

def _object_slot_category(value, action_text):
    """Return a non-entity category only when the action evidence supports it."""
    raw=str(value or "").strip()
    normalized=_EMPTY_NORMALIZE.sub("",raw).casefold()
    if normalized in {x.casefold().replace(" ","") for x in EMPTY_OBJECT_MARKERS}:
        return "empty_with_interaction" if _PHYSICAL_INTERACTION.search(str(action_text or "")) else "empty"
    action=str(action_text or "")
    if _PHYSICAL_INTERACTION.search(action):
        return None
    if _SPACE_COMPOSITE.search(raw) and _TRAVERSE_ACTION.search(action):
        return "scene_context"
    if raw.endswith(("空间", "区域")) and _TRAVERSE_ACTION.search(action):
        return "scene_context"
    if any(term in raw for term in _ENVIRONMENTAL_TERMS):
        if _PHYSICAL_NOUN_SUFFIX.search(raw):
            return None
        return "environmental"
    return None

def stable_id(prefix,name):
    known={"木板":"PROP_BOARD","木质板材":"PROP_BOARD","砂纸":"PROP_SANDPAPER","砂纸片":"PROP_SANDPAPER"}
    return known.get(str(name).strip()) or prefix+hashlib.sha256(str(name).strip().encode()).hexdigest()[:10].upper()

def strings(x):
    if isinstance(x,str): return [x]
    if isinstance(x,dict): return sum((strings(v) for v in x.values()),[])
    if isinstance(x,list): return sum((strings(v) for v in x),[])
    return []

def _lcs(a,b):
    prev=[0]*(len(str(b))+1); best=0
    for ca in str(a or ''):
        cur=[0]*(len(prev))
        for j,cb in enumerate(str(b or ''),1):
            if ca==cb:
                cur[j]=prev[j-1]+1; best=max(best,cur[j])
        prev=cur
    return best

def _zone_surfaces(shot):
    out=[]
    if not isinstance(shot,dict):return out
    if isinstance(shot.get('location'),str):out.append(shot['location'])
    for beat in shot.get('action_beats') or []:
        if isinstance(beat,dict):out.extend(str(beat.get(k) or '') for k in ('action','object','visible_result'))
    return [x for x in out if x]

def _bind_string_zone(name,plan):
    scores={}
    shots=plan.get('shots') if isinstance(plan,dict) else []
    for shot in shots if isinstance(shots,list) else []:
        if not isinstance(shot,dict):continue
        zid=str(shot.get('zone_id') or '').strip()
        if zid:scores[zid]=max(scores.get(zid,0),max((_lcs(name,x) for x in _zone_surfaces(shot)),default=0))
    ranked=sorted(scores.items(),key=lambda x:(-x[1],x[0]))
    if not ranked or ranked[0][1]<2:return None,False
    if len(ranked)>1 and ranked[0][1]==ranked[1][1]:return None,True
    return ranked[0][0],False

def _zone_location_resolution(shot,zones):
    by_id={str(z.get('zone_id')):z for z in zones if z.get('zone_id') and z.get('id')}
    wanted=str((shot or {}).get('zone_id') or '').strip()
    if wanted and wanted in by_id:
        row=by_id[wanted]
        if row.get('zone_binding_ambiguous'): return 'LOC_UNRESOLVED','ambiguous',None
        return row['id'],'exact',wanted
    location=str((shot or {}).get('location') or '').strip(); scores=[]
    if location:
        for z in zones:
            if not z.get('zone_id') or not z.get('id'): continue
            name=str(z.get('name') or '').strip()
            score=len(location) if location in name else _lcs(name,location)
            if score>=3: scores.append((score,z))
    scores.sort(key=lambda x:(-x[0],str(x[1].get('zone_id') or '')))
    if scores:
        best=scores[0][0]; winners=[z for score,z in scores if score==best]
        if len(winners)>1 or any(z.get('zone_binding_ambiguous') for z in winners): return 'LOC_UNRESOLVED','ambiguous',None
        chosen=winners[0]
        return chosen['id'],'alias_resolved' if wanted else 'location_resolved',chosen.get('zone_id')
    declared=[z for z in zones if z.get('zone_id') and z.get('id')]
    if not wanted and len(declared)==1 and not declared[0].get('zone_binding_ambiguous'):
        return declared[0]['id'],'single_zone',declared[0].get('zone_id')
    return 'LOC_UNRESOLVED','unresolved',None

def _shot_location(shot,zones):
    return _zone_location_resolution(shot,zones)[0]

def zones_from(story,plan=None):
    """Normalize object zones and bind string zones only with unique evidence."""
    out=[]
    for scene in story.get('scene_bible') or []:
        if not isinstance(scene,dict):continue
        sid=str(scene.get('scene_id') or scene.get('id') or '').strip()
        if not sid:continue
        raw_zones=scene.get('zones') or []
        for index,zone in enumerate(raw_zones if isinstance(raw_zones,list) else [],1):
            raw_props=[]
            if isinstance(zone,dict):
                zid=str(zone.get('zone_id') or zone.get('id') or f'ZONE_DECLARED_{index:02d}').strip()
                name=str(zone.get('description') or zone.get('name') or zid).strip()
                raw_props=zone.get('props_here') or zone.get('props') or []
                shape='dict'; ambiguous=False
            elif isinstance(zone,str) and zone.strip():
                name=zone.strip(); bound,ambiguous=_bind_string_zone(name,plan)
                zid=bound or f'ZONE_DECLARED_{index:02d}'; shape='string'
            else:continue
            props=[]
            for item in raw_props if isinstance(raw_props,list) else []:
                value=item if isinstance(item,str) else item.get('name') or item.get('id') if isinstance(item,dict) else ''
                value=str(value or '').strip()
                if value and value not in props:props.append(value)
            out.append({'id':f'LOC_{sid}_{zid}','name':name,'scene_id':sid,'zone_id':zid,'props_here':props,'zone_shape':shape,'zone_binding_ambiguous':ambiguous})
        if not raw_zones:out.append({'id':'LOC_'+sid,'name':scene.get('location') or scene.get('name') or sid,'scene_id':sid,'zone_id':None,'props_here':[]})
    return out

def prop_rows(story,plan=None):
    """Enrich declared visual/scene props from matching stable entity IDs only."""
    vb=story.get("visual_bible") if isinstance(story.get("visual_bible"),dict) else {}
    registry=(plan or {}).get("entity_registry") if isinstance(plan,dict) else None
    if isinstance(registry,dict): registry=registry.get("entities") or registry.get("items") or []
    registry_by_id={}
    if isinstance(registry,list):
        for row in registry:
            if not isinstance(row,dict): continue
            rid=str(row.get("id") or "").strip().casefold()
            name=str(row.get("name") or "").strip()
            kind=row.get("kind") or row.get("type")
            if rid and name and (not kind or kind in ("prop","tool","object","physical_object")):
                registry_by_id[rid]=row
    rows=[]
    for source_rows in (vb.get("props"),story.get("props")):
        if not isinstance(source_rows,list): continue
        for row in source_rows:
            if not isinstance(row,dict): continue
            copied=dict(row); rid=str(copied.get("id") or "").strip().casefold()
            match=registry_by_id.get(rid)
            if match and not str(copied.get("name") or "").strip():
                copied["name"]=match["name"]
                copied.setdefault("registry_source","entity_registry")
                copied.setdefault("kind",match.get("kind") or match.get("type") or "prop")
            rows.append(copied)
    out=[]; seen=set()
    for row in rows:
        name=str(row.get("name") or row.get("id") or "").strip(); key=name.casefold()
        if name and key not in seen:
            out.append(row); seen.add(key)
    referenced=set()
    for shot in (plan or {}).get("shots",[]) if isinstance(plan,dict) else []:
        if not isinstance(shot,dict): continue
        for beat in shot.get("action_beats") or []:
            if isinstance(beat,dict):
                name=str(beat.get("object") or "").strip()
                if name: referenced.add(name.casefold())
    for scene in story.get("scene_bible") or []:
        if not isinstance(scene,dict): continue
        for zone in scene.get("zones") or []:
            if not isinstance(zone,dict): continue
            zid=str(zone.get("zone_id") or "").strip()
            for item in zone.get("props_here") or zone.get("props") or []:
                if isinstance(item,str): name=item.strip(); extra={}
                elif isinstance(item,dict): name=str(item.get("name") or item.get("id") or "").strip(); extra=item
                else: continue
                key=name.casefold()
                if not name or key not in referenced or key in seen: continue
                recovered={"name":name,"kind":extra.get("kind") or "prop","location":zid,"registry_source":"scene_zone"}
                if extra.get("id"): recovered["id"]=extra["id"]
                out.append(recovered); seen.add(key)
    return out

def is_holding(text,aliases):
    value=str(text or "")
    if not any(a and a in value for a in aliases): return False
    if re.search(r"准备(?:抓取|拿起)|待取|悬停.{0,16}(?:准备|上方)",value): return False
    if re.search(r"悬停|位于|移动至|移至|靠近|上方|旁边",value) and not re.search(r"握持|握住|紧握|手持|持有|拿起|拿着|抓住|夹住|夹持|掌中|握在|托住|捧着|手中|持砂纸|持木板",value): return False
    return bool(HOLD.search(value))

def location_for(prop,zones):
    text=" ".join(str(prop.get(k) or "") for k in ("location","location_initial","initial_state","state_initial"))
    matches=[z["id"] for z in zones if z.get("zone_id") and z["zone_id"] in text]
    if len(set(matches))==1:return matches[0]
    for z in zones:
        if any(str(x)==str(prop.get("name")) for x in z.get("props_here") or []): return z["id"]
    if len(zones)==1:return zones[0]["id"]
    return "LOC_UNRESOLVED"

def _character_object_reference(obj,beat,chars,prop_aliases):
    value=str(obj or '').strip()
    if not value or value.casefold() in {str(x).casefold() for x in prop_aliases if x}:return None
    participants=set()
    ids=beat.get('participant_ids') if isinstance(beat,dict) else []
    if isinstance(ids,list):participants.update(str(x).strip() for x in ids if str(x).strip())
    hs=beat.get('hand_tool_state') if isinstance(beat,dict) else None
    hp=hs.get('participants') if isinstance(hs,dict) else None
    if isinstance(hp,dict):participants.update(str(x).strip() for x in hp if str(x).strip())
    matches=set()
    for row in chars:
        cid=str(row.get('id') or '').strip(); name=str(row.get('name') or '').strip()
        aliases=[str(x).strip() for x in (row.get('aliases') or []) if isinstance(x,(str,int)) and str(x).strip()]
        if value in (cid,name,*aliases):matches.add(cid)
        elif len(value)>=2 and cid in participants and (name.endswith(value) or any(x.endswith(value) for x in aliases)):matches.add(cid)
        elif cid in participants and any(value==name+part for part in ("面部","脸部","脸","头部","眼睛","左手","右手","手部","手臂","手指","肩部","背部","身体")):matches.add(cid)
    return next(iter(matches)) if len(matches)==1 else None

def target_side_claims(prompt,story,plan):
    claims=[]
    def add(source,text):
        text=str(text or "")
        if not re.search(r"打磨|砂磨|砂纸|摩擦|磨削|木板",text): return
        if "短边" not in text: return
        for side,word in (("left","左"),("right","右")):
            for match in re.finditer(word+r"(?:侧)?短边",text):
                claims.append({"source":source,"value":side,"evidence":text[max(0,match.start()-18):match.end()+18]})
    add("user_brief",prompt)
    # Story Bible claims are authoritative only when an actual sanding target is stated.
    for beat in story.get("story_beats") or []:
        if isinstance(beat,dict): add("story_bible", " ".join(strings(beat)))
    for prop in prop_rows(story,plan):
        add("story_bible", " ".join(strings(prop)))
    # Plan-side claims are provisional proposals; they are frozen only within this replay.
    for shot in plan.get("shots") or []:
        if not isinstance(shot,dict): continue
        # Assess each independent text surface; do not borrow a sanding verb
        # from one field to reinterpret an unrelated camera-position field.
        for key in ("visual_prompt","opening_state","closing_state","action_steps","state_contract","world_state_before","world_state_after","continuity_from_previous"):
            for value in strings(shot.get(key)): add("derived",value)
        for beat in shot.get("action_beats") or []:
            if not isinstance(beat,dict): continue
            for key in ("action","object","world_state_delta","visible_result"):
                for value in strings(beat.get(key)): add("derived",value)
    return claims

def hand_texts(beat,actor_ids,diagnostics,path):
    hts=beat.get("hand_tool_state") if isinstance(beat.get("hand_tool_state"),dict) else {}
    participants=hts.get("participants") if isinstance(hts.get("participants"),dict) else None
    if participants is None and len(actor_ids)==1 and "left_hand" in hts:participants={actor_ids[0]:hts}
    if participants is None:diagnostics.append({"code":"legacy.hand_state_unmapped","path":path});participants={}
    out={}
    for actor in actor_ids:
        row=participants.get(actor) if isinstance(participants,dict) else None;row=row if isinstance(row,dict) else {}
        out[actor]={}
        for hand,key in (("left","left_hand"),("right","right_hand")):
            slot=row.get(key) if isinstance(row.get(key),dict) else {}
            out[actor][hand]={"before":slot.get("before"),"after":slot.get("after")}
    return out

def legacy_plan_to_canonical(plan,prompt=""):
    if not isinstance(plan,dict): return {"facts":{},"beats":[],"diagnostics":[{"code":"legacy.plan_shape"}],"validation":[]}
    story=plan.get("story_bible") if isinstance(plan.get("story_bible"),dict) else {}
    diagnostics=[];zones=zones_from(story,plan);raw_props=prop_rows(story,plan)
    if not plan.get("entity_registry"):diagnostics.append({"code":"legacy.empty_entity_registry"})
    if not plan.get("world_state_ledger"):diagnostics.append({"code":"legacy.empty_world_state_ledger"})
    character_rows=story.get("characters") or plan.get("characters") or []
    chars=[x for x in character_rows if isinstance(x,dict) and x.get("id")]
    char_ids=[str(x["id"]) for x in chars]
    character_refs={str(value).strip() for row in chars for value in (row.get("id"),row.get("name"),*(row.get("aliases") or [])) if isinstance(value,(str,int)) and str(value).strip()}
    entities=[{"id":x["id"],"kind":"character","name":x.get("name") or x["id"],"source":"story_bible"} for x in chars]
    props=[];aliases={};base_locations={}
    for row in raw_props:
        name=str(row.get("name") or row.get("id") or "").strip()
        if name=="PROP_BOARD": name="木板"
        if name=="PROP_SANDPAPER": name="砂纸"
        if not name:continue
        pid=str(row.get("id") or stable_id("PROP_",name))
        kind=row.get("kind") or ("tool" if name in ("砂纸","砂纸片") or row.get("id")=="PROP_SANDPAPER" else "prop")
        if kind not in ("tool","prop","object"):kind="prop"
        props.append({"id":pid,"kind":kind,"name":name,"source":row.get("registry_source") or "story_bible"})
        aliases[pid]=tuple(dict.fromkeys((name,pid,*[str(a) for a in row.get("aliases",[]) if isinstance(a,str)])))
        base_locations[pid]=location_for(row,zones)
    known_objects=(("木板","prop"),("砂纸","tool"))
    for known_name,known_kind in known_objects:
        already=any(known_name in vals for vals in aliases.values())
        mentioned=any(known_name in str(b.get("object") or "") or stable_id("PROP_",known_name)==str(b.get("object") or "") for sh in plan.get("shots") or [] if isinstance(sh,dict) for b in sh.get("action_beats") or [] if isinstance(b,dict))
        if mentioned and not already:
            pid=stable_id("PROP_",known_name);props.append({"id":pid,"kind":known_kind,"name":known_name,"source":"derived_known_object"});aliases[pid]=(known_name,pid)
            base_locations[pid]=zones[0]["id"] if len(zones)==1 else "LOC_UNRESOLVED"
            diagnostics.append({"code":"legacy.known_prop_recovered","entity_id":pid,"detail":"Known object explicitly referenced by action beats but absent from Story Bible prop registry"})
    entities.extend(props)
    for si,shot in enumerate(plan.get("shots") or [],1):
        if not isinstance(shot,dict): continue
        for bi,beat in enumerate(shot.get("action_beats") or [],1):
            if not isinstance(beat,dict): continue
            obj=str(beat.get("object") or "").strip()
            if not obj:continue
            prop_aliases={alias for values in aliases.values() for alias in values if alias}
            character_match=_character_object_reference(obj,beat,chars,prop_aliases)
            if character_match:
                diagnostics.append({"code":"legacy.character_reference_resolved","path":f"shots[{si-1}].action_beats[{bi-1}]","entity_id":character_match,"object":obj,"detail":"Short character reference matched a registered participant in this beat"})
                continue
            if obj in character_refs or any(alias and (alias in obj or obj in alias) for alias in prop_aliases):continue
            action_text=" ".join(str(beat.get(k) or "") for k in ("action","world_state_delta","visible_result"))
            category=_object_slot_category(obj,action_text)
            path=f"shots[{si-1}].action_beats[{bi-1}]"
            if category=="empty":
                diagnostics.append({"code":"legacy.empty_object_reference","path":path,"detail":"Explicit empty-object marker is not a physical entity"})
                continue
            if category=="empty_with_interaction":
                diagnostics.append({"code":"legacy.empty_object_with_physical_action","path":path,"detail":"An empty object marker conflicts with an explicit physical interaction; target identity remains unresolved"})
                continue
            if category=="scene_context":
                diagnostics.append({"code":"legacy.scene_context_reference","path":path,"object":obj,"detail":"Composite traversal/location wording is treated as scene context, not a prop"})
                continue
            if category=="environmental":
                diagnostics.append({"code":"legacy.environmental_reference","path":path,"object":obj,"detail":"Atmospheric or transient visual phenomenon is not promoted to a prop without explicit interaction or registry evidence"})
                continue
            code="legacy.non_entity_result_reference" if obj in ("木屑","木粉","粉尘","细粉") else "legacy.unregistered_object_reference"
            diagnostics.append({"code":code,"path":path,"object":obj,"detail":"Not promoted to a physical prop entity without explicit registry evidence"})
    if not zones:diagnostics.append({"code":"legacy.zone_missing"})
    shot_locations=[]
    for si,shot in enumerate(plan.get("shots") or [],1):
        loc,status,resolved_zone_id=_zone_location_resolution(shot,zones) if isinstance(shot,dict) else ("LOC_UNRESOLVED","unresolved",None)
        shot_locations.append(loc)
        if status=="alias_resolved":
            diagnostics.append({"code":"legacy.zone_alias_resolved","path":f"shots[{si-1}]","zone_id":shot.get("zone_id"),"resolved_zone_id":resolved_zone_id,"location":shot.get("location"),"detail":"Unknown shot zone ID uniquely matched a declared zone through its explicit location"})
        elif status=="ambiguous":
            diagnostics.append({"code":"legacy.zone_binding_ambiguous","path":f"shots[{si-1}]","zone_id":shot.get("zone_id") if isinstance(shot,dict) else None,"location":shot.get("location") if isinstance(shot,dict) else None,"detail":"Multiple declared zone IDs match equally"})
        elif status=="unresolved":
            diagnostics.append({"code":"legacy.zone_binding_unresolved","path":f"shots[{si-1}]","zone_id":shot.get("zone_id") if isinstance(shot,dict) else None,"location":shot.get("location") if isinstance(shot,dict) else None,"detail":"No reliable declared zone ID or unique location match was found"})
    if not zones or len(zones)>1 or "LOC_UNRESOLVED" in base_locations.values() or "LOC_UNRESOLVED" in shot_locations:
        if not any(z.get("id")=="LOC_UNRESOLVED" for z in zones):zones.append({"id":"LOC_UNRESOLVED","name":"位置未解析","resolution_status":"unresolved"})
    locations=[{k:v for k,v in z.items() if k in ("id","name","scene_id","zone_id","resolution_status")} for z in zones]
    actor_location=zones[0]["id"] if len(zones)==1 else "LOC_UNRESOLVED"
    frames=[{"id":"FRAME_"+c,"origin_actor_id":c,"orientation_owner_label":next((x.get("name") for x in chars if x.get("id")==c),c)} for c in char_ids]
    claims=target_side_claims(prompt,story,plan)
    rank={"user_brief":100,"story_bible":80,"derived":10};highest=max([rank[x["source"]] for x in claims],default=0)
    top=[x for x in claims if rank[x["source"]]==highest];values={x["value"] for x in top}
    side=next(iter(values)) if len(values)==1 else "unresolved"
    if len(values)>1:diagnostics.append({"code":"legacy.target_side_conflict","values":sorted(values),"source":top[0]["source"],"detail":"Equal-authority source claims disagree; no side was selected"})
    if side in ("left","right"):
        lower_conflicts=[x for x in claims if rank[x["source"]]<highest and x["value"]!=side]
        if lower_conflicts:diagnostics.append({"code":"legacy.target_side_lower_priority_conflict","canonical_side":side,"conflicting_sides":sorted({x["value"] for x in lower_conflicts}),"source":top[0]["source"],"detail":"Lower-priority plan wording contradicts the canonical source and must be repaired"})
    board=next((x for x in props if any(w in x["name"] for w in ("木板","板材"))),None)
    all_story_text=" ".join(strings(story));all_plan_text=" ".join(strings(plan.get("shots") or []))
    tool_action=bool(re.search(r"打磨|砂磨|摩擦|磨削",all_plan_text+" "+str(prompt or "")))
    registered_tool_aliases=[alias for row in props if row.get("kind")=="tool" for alias in aliases.get(row["id"],())]
    known_tool_terms=("砂纸","砂纸片","砂轮","锉刀","锯子","手锯","电钻","钻头")
    tool_text=all_plan_text+" "+str(prompt or "")
    known_tool_mentioned=any(alias and alias in tool_text for alias in (*registered_tool_aliases,*known_tool_terms))
    target_anchor_required=tool_action and known_tool_mentioned
    target=board if board and target_anchor_required and ("短边" in all_story_text+all_plan_text+prompt or "打磨" in all_plan_text) else None
    anchors=[];constraints=[];anchor_by_entity={}
    if target:
        aid="ANCHOR_"+target["id"]+"_SHORT_EDGE_TARGET";anchor_by_entity[target["id"]]=aid
        anchors.append({"id":aid,"entity_id":target["id"],"kind":"short_edge_target","semantic_identity":target["name"]+"短边目标","frame_id":frames[0]["id"] if frames else "FRAME_UNRESOLVED","side_in_frame":side,"provenance":{"source":top[0]["source"] if top else "derived","status":"provisional"}})
        if side=="unresolved":diagnostics.append({"code":"legacy.target_side_unresolved","entity_id":target["id"],"claim_values":sorted(values)})
    elif target_anchor_required:diagnostics.append({"code":"legacy.target_anchor_missing","detail":"A registered tool action requires an explicit canonical target anchor"})
    for tool in (x for x in props if x["kind"]=="tool"):
        if target and target["id"] in anchor_by_entity:
            constraints.append({"id":"ACTION_"+tool["id"]+"_TO_TARGET","action":"sand","tool_id":tool["id"],"target_entity_id":target["id"],"target_anchor_id":anchor_by_entity[target["id"]],"must_occur":True,"provenance":{"source":"derived","status":"provisional"}})
    facts={"schema_version":1,"entities":entities,"locations":locations,"coordinate_frames":frames,"anchors":anchors,"action_constraints":constraints}

    def snapshot(hand_text,when):
        actors={};holders={pid:[] for pid in aliases}
        for actor in char_ids:
            hands={}
            for hand in ("left","right"):
                text=(hand_text.get(actor) or {}).get(hand,{}).get(when)
                found=next((pid for pid,vals in aliases.items() if is_holding(text,vals)),None)
                hands[hand]=found
                if found:holders[found].append({"actor_id":actor,"hand":hand})
            actors[actor]={"location_id":actor_location,"hands":hands}
        objects={pid:{"holders":holders[pid],"location_id":base_locations.get(pid,"LOC_UNRESOLVED"),"orientation_anchor_id":None} for pid in aliases}
        return {"objects":objects,"actors":actors}

    beats=[];order=0
    for si,shot in enumerate(plan.get("shots") or [],1):
        if not isinstance(shot,dict):continue
        shot_location_id=shot_locations[si-1] if si-1<len(shot_locations) else "LOC_UNRESOLVED"
        for bi,beat in enumerate(shot.get("action_beats") or [],1):
            if not isinstance(beat,dict):continue
            order+=1;path=f"shots[{si-1}].action_beats[{bi-1}]"
            hands=hand_texts(beat,char_ids,diagnostics,path)
            before=snapshot(hands,"before");after=snapshot(hands,"after")
            action=str(beat.get("action") or "");visible=str(beat.get("visible_result") or "")
            evidence=(action+"；"+visible).strip("；");ops=[]
            for pid in aliases:
                old={(x["actor_id"],x["hand"]) for x in before["objects"][pid]["holders"]}
                new={(x["actor_id"],x["hand"]) for x in after["objects"][pid]["holders"]}
                for actor,hand in new-old:ops.append({"type":"pick_up" if not old else "grip","entity_id":pid,"actor_id":actor,"hand":hand,"visible":bool(evidence),"evidence":evidence or "legacy hand state changed"})
                for actor,hand in old-new:ops.append({"type":"put_down" if not new else "release_grip","entity_id":pid,"actor_id":actor,"hand":hand,"visible":bool(evidence),"evidence":evidence or "legacy hand state changed"})
            text=" ".join(str(beat.get(k) or "") for k in ("action","object","world_state_delta","visible_result"))
            for tool in (x for x in props if x["kind"]=="tool"):
                before_hs=before["objects"][tool["id"]]["holders"]
                after_hs=after["objects"][tool["id"]]["holders"]
                tool_in_scope=bool(before_hs or after_hs or any(a in text for a in aliases[tool["id"]]))
                if target and tool_in_scope and re.search(r"打磨|砂磨|摩擦|磨削",text):
                    if len(after_hs)==1 and len(before_hs)==1 and after_hs[0]==before_hs[0]:
                        actor,hand=after_hs[0]["actor_id"],after_hs[0]["hand"]
                        ops.append({"type":"use","action":"sand","tool_id":tool["id"],"actor_id":actor,"hand":hand,"target_entity_id":target["id"],"target_anchor_id":anchor_by_entity[target["id"]],"visible":bool(evidence),"evidence":evidence or "legacy sanding action"})
                    else:diagnostics.append({"code":"legacy.tool_holder_unresolved","path":path,"tool_id":tool["id"],"before_holders":before_hs,"after_holders":after_hs})
            beats.append({"id":f"SHOT_{si:03d}_BEAT_{bi:02d}","order":order,"shot_id":f"SHOT_{si:03d}","state_before":before,"state_after":after,"operations":ops,"legacy_source":{"shot_number":shot.get("shot_number",si),"beat_index":bi-1,"zone_id":shot.get("zone_id"),"location_id":shot_location_id}})
    validation=validate_world_state(facts,beats)
    return {"facts":facts,"beats":beats,"diagnostics":diagnostics,"validation":validation,"summary":{"entities":len(entities),"characters":len(char_ids),"props":len(props),"locations":len(locations),"anchors":len(anchors),"constraints":len(constraints),"beats":len(beats),"diagnostic_count":len(diagnostics),"validation_issue_count":len(validation)}}
