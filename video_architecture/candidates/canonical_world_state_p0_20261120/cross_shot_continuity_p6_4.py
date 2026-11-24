"""Offline P6.4 temporal continuity checks."""
from __future__ import annotations
import re
MOVE=re.compile(r"走近|走向|走到|走至|走入|走进|走出|步入|踏入|进入店内|进入画面|穿过|跨过|跨越|跨区移动|迈步|行走|抵达|前往|来到|走动|跑向")
INTERACT=re.compile(r"接过|接住|递出|递给|交接|转交|拿起|端起|捧起|抓住|握住")
HANDOVER=re.compile(r"接过|接住|承接|递出|递给|交接|转交|松开|释放|移交|传递")
PICKUP=re.compile(r"接过|接住|承接|拿起|端起|捧起|拿着|握住|抓住|抓取|拾起|托住|捧持")
RELEASE=re.compile(r"松开|释放|放下|放在|摆放|搁置|置于|放置|移交|递出")
HOLD=re.compile(r"握|托|捧|持|拿|扶|端|抓|夹|捏|承托|按压|压住|固定|贴附|贴合|挂腕|挂拢|手腕挂|挂在手腕")
EMPTY=re.compile(r"空手|无工具|未持有|没有拿|双手空|自然下垂空手|自然垂放|垂放身体|手自然垂放|手离杯身|手离杯体|手离开杯体|伸出掌心向上")
NOT_HOLD=re.compile(r"准备(?:抓取|拿起|握持)|待取|悬停|正上方|尚未接触")
ZONE=re.compile(r"\bZONE_[A-Z0-9_]+\b")

def characters(plan):
 s=plan.get('story_bible') if isinstance(plan.get('story_bible'),dict) else {}; rows=s.get('characters') or plan.get('characters') or []; out={}
 for r in rows:
  if isinstance(r,dict) and r.get('id'):
   cid=str(r['id']); out[cid]={cid,str(r.get('name') or ''),*(str(x) for x in r.get('aliases') or [])}-{''}
 return out

def props_index(plan):
 s=plan.get('story_bible') if isinstance(plan.get('story_bible'),dict) else {}; rows=[]; reg=plan.get('entity_registry')
 if isinstance(reg,dict): reg=reg.get('entities') or reg.get('items') or []
 if isinstance(reg,list): rows += [x for x in reg if isinstance(x,dict) and (x.get('kind') or x.get('type')) in (None,'prop','tool','object','physical_object')]
 vb=s.get('visual_bible') if isinstance(s.get('visual_bible'),dict) else {}
 for src in (vb.get('props'),s.get('props')):
  if isinstance(src,list): rows += [x for x in src if isinstance(x,dict)]
 out={}
 for r in rows:
  pid=str(r.get('id') or '').strip(); name=str(r.get('name') or '').strip(); pid=pid or ('NAME:'+name if name else '')
  if pid: out.setdefault(pid,set()).update(x for x in (pid,name) if x)
 cups=[k for k,v in out.items() if any('杯' in x for x in v)]
 if len(cups)==1: out[cups[0]].update({'咖啡杯','杯','杯底','杯身'})
 return out

def participant_map(beat):
 hs=beat.get('hand_tool_state') if isinstance(beat.get('hand_tool_state'),dict) else {}; p=hs.get('participants')
 if isinstance(p,dict) and p:return p
 ids=beat.get('participant_ids') if isinstance(beat.get('participant_ids'),list) else []
 return {ids[0]:hs} if len(ids)==1 else {}

def held(text,props):
 t=str(text or '')
 if not t:return None
 if EMPTY.search(t) or NOT_HOLD.search(t):return set()
 if not HOLD.search(t):return None
 matches={pid for pid,aliases in props.items() if any(a and a in t for a in aliases)}
 return matches if matches else None

def holders(beat,pid,props,when):
 out={}
 for actor,row in participant_map(beat).items():
  if not isinstance(row,dict): continue
  for hand in ('left_hand','right_hand'):
   slot=row.get(hand) if isinstance(row.get(hand),dict) else {}
   objects=held(slot.get(when),props)
   if objects is not None:out[(str(actor),hand)]=pid in objects
 return out

def beat_text(b): return ' '.join(str(b.get(k) or '') for k in ('subject','action','object','visible_result','world_state_delta'))

def movement_beats(shot,actor,aliases):
 out=[]
 for i,b in enumerate(shot.get('action_beats') or []):
  if not isinstance(b,dict): continue
  ids=b.get('participant_ids') if isinstance(b.get('participant_ids'),list) else []
  txt=' '.join(str(b.get(k) or '') for k in ('action','visible_result','world_state_delta'))
  subject=str(b.get('subject') or '')
  actor_named=any(a and a in subject for a in aliases) or any(a and a in str(b.get('action') or '') for a in aliases)
  if actor in ids and actor_named and MOVE.search(txt): out.append({'index':i,'start':b.get('start_seconds'),'end':b.get('end_seconds')})
 return out

def semantic_state(value,props):
 t=str(value or ''); hs=held(t,props)
 status=('holding',tuple(sorted(hs))) if hs else (('empty',()) if EMPTY.search(t) else ('unknown',()))
 place=next((x for x in ('入口','吧台','交接区','胸前','身侧','桌面','台面') if x in t),None)
 return status,set(ZONE.findall(t)),place

def semantically_equivalent(a,b,props):
 x,y=semantic_state(a,props),semantic_state(b,props)
 if x[0]!=y[0] or x[0][0]=='unknown': return False
 if x[1] and y[1] and x[1].isdisjoint(y[1]): return False
 return not (x[2] and y[2] and x[2]!=y[2])

def boundary_checks(plan,props):
 issues=[]; proposals=[]; shots=plan.get('shots') or []
 for i in range(1,len(shots)):
  p,c=shots[i-1],shots[i]
  pb,cb=p.get('action_beats') or [],c.get('action_beats') or []
  if not pb or not cb or not isinstance(pb[-1],dict) or not isinstance(cb[0],dict): continue
  a,b=pb[-1],cb[0]; ai=a.get('participant_ids') if isinstance(a.get('participant_ids'),list) else []; bi=b.get('participant_ids') if isinstance(b.get('participant_ids'),list) else []
  pa,ca=participant_map(a),participant_map(b)
  for actor in sorted(set(ai)&set(bi)):
   for part in ('left_hand','right_hand','tools'):
    x=(pa.get(actor) or {}).get(part,{}) if isinstance(pa.get(actor),dict) else {}; y=(ca.get(actor) or {}).get(part,{}) if isinstance(ca.get(actor),dict) else {}
    exp=x.get('after') if isinstance(x,dict) else None; act=y.get('before') if isinstance(y,dict) else None
    if not isinstance(exp,str) or not isinstance(act,str) or exp==act: continue
    path=f'shots[{i}].action_beats[0].hand_tool_state.participants.{actor}.{part}.before'
    if semantically_equivalent(exp,act,props):
     proposals.append({'code':'continuity.safe_exact_state_copy_candidate','path':path,'authoritative_previous_after':exp,'current_before':act,'action':'copy previous after verbatim into current before on a private plan copy'})
    else: issues.append({'code':'continuity.cross_shot_hand_state_conflict','severity':'blocking','shot':c.get('shot_number',i+1),'participant_id':actor,'part':part,'expected':exp,'actual':act,'path':path})
 return issues,proposals

def _actor_route_claim(route,aliases):
 for clause in re.split(r"[。；;！!？?\n]+",str(route or "")):
  zones=list(dict.fromkeys(ZONE.findall(clause)))
  if len(zones)>=2 and MOVE.search(clause) and any(a and a in clause for a in aliases):
   return zones
 return []

def _zone_rows(plan):
 story=plan.get('story_bible') if isinstance(plan.get('story_bible'),dict) else {}; out=[]
 for scene in story.get('scene_bible') or []:
  if not isinstance(scene,dict): continue
  for row in scene.get('zones') or []:
   if isinstance(row,dict) and row.get('zone_id'):
    out.append((str(row['zone_id']),str(row.get('description') or row.get('name') or row['zone_id'])))
 return out

def _state_for_actor(shot,key,actor,aliases):
 state=shot.get(key) if isinstance(shot.get(key),dict) else {}
 if actor in state:return str(state[actor] or '')
 for alias in aliases:
  if alias in state:return str(state[alias] or '')
 return ''

def _resolve_zone_text(text,zones):
 value=str(text or '')
 exact=[zid for zid,_ in zones if zid in value]
 if len(exact)==1:return exact[0]
 terms=('入口','吧台','交接区','门口','门内','工作台','操作台','厨房','室外','室内')
 scored=[]
 for zid,desc in zones:
  hits={w for w in terms if w in desc and w in value}
  if hits:scored.append((len(hits),zid))
 if not scored:return None
 scored.sort(reverse=True); best=scored[0][0]; winners=[z for score,z in scored if score==best]
 return winners[0] if len(winners)==1 else None

def _opening_arrival_conflict(previous,current,actor,aliases,zones,movement_is_current):
 if not movement_is_current:return None
 prev_text=_state_for_actor(previous,'world_state_after',actor,aliases)
 curr_text=_state_for_actor(current,'world_state_before',actor,aliases)
 origin=_resolve_zone_text(prev_text,zones)
 destination=_resolve_zone_text(curr_text,zones) or _resolve_zone_text(current.get('location'),zones)
 if origin and destination and origin!=destination and _resolve_zone_text(curr_text,zones)==destination:
  return {'code':'continuity.opening_state_preempts_movement','severity':'blocking','shot':current.get('shot_number'),'participant_id':actor,'previous_location':origin,'opening_location':destination,'detail':'current world_state_before already places the character at the destination before the timed movement beat'}
 return None

def movement_checks(plan,chars):
 issues=[]; shots=plan.get('shots') or []
 for i in range(1,len(shots)):
  p,c=shots[i-1],shots[i]; route=str(c.get('route_from_previous') or '')
  for actor,aliases in chars.items():
   zones=_actor_route_claim(route,aliases)
   if not zones: continue
   prior=movement_beats(p,actor,aliases); curr=movement_beats(c,actor,aliases); moves=prior+curr
   if not moves:
    zone_rows=_zone_rows(plan); from_zone=next((zid for zid,_ in zone_rows if zid==zones[0]),zones[0]); to_zone=next((zid for zid,_ in zone_rows if zid==zones[-1]),None) or _resolve_zone_text(c.get('location'),zone_rows) or zones[-1]
    issues.append({'code':'continuity.cross_zone_move_not_visible','severity':'blocking','previous_shot':p.get('shot_number',i),'shot':c.get('shot_number',i+1),'participant_id':actor,'from_zone':from_zone,'to_zone':to_zone,'route_from_previous':route,'opening_state':c.get('opening_state'),'world_state_before':_state_for_actor(c,'world_state_before',actor,aliases),'arrival_already_claimed_at_opening':True,'detail':'route/opening state claims a cross-zone arrival but no timed action_beat shows the character locomotion'})
   elif curr:
    opening_issue=_opening_arrival_conflict(p,c,actor,aliases,_zone_rows(plan),True)
    if opening_issue: issues.append(opening_issue)
    interaction=[]
    for bi,b in enumerate(c.get('action_beats') or []):
     if isinstance(b,dict) and actor in (b.get('participant_ids') or []) and INTERACT.search(beat_text(b)): interaction.append(bi)
    if interaction and min(interaction)<=min(x['index'] for x in curr):
     issues.append({'code':'continuity.movement_after_interaction','severity':'blocking','shot':c.get('shot_number',i+1),'participant_id':actor,'detail':'physical interaction starts before visible arrival movement'})
 return issues

def _prop_mentioned(shot,pid,props):
 aliases=props.get(pid,set())
 payload=' '.join(str(shot.get(k) or '') for k in ('opening_state','closing_state','visual_prompt','world_state_before','world_state_after','route_from_previous'))
 for beat in shot.get('action_beats') or []:
  if isinstance(beat,dict): payload += ' ' + beat_text(beat) + ' ' + str(beat.get('hand_tool_state') or '')
 return any(alias and alias in payload for alias in aliases)

def handover_checks(plan,props):
 issues=[]; shots=plan.get('shots') or []
 for i in range(1,len(shots)):
  p,c=shots[i-1],shots[i]; pb=p.get('action_beats') or []; cb=c.get('action_beats') or []
  if not pb or not cb or not isinstance(pb[-1],dict) or not isinstance(cb[0],dict): continue
  for pid in props:
   if not _prop_mentioned(p,pid,props) or not _prop_mentioned(c,pid,props): continue
   x=holders(pb[-1],pid,props,'after'); y=holders(cb[0],pid,props,'before'); shared=set(x)&set(y)
   changed={h for h in shared if x[h]!=y[h]}
   if changed: issues.append({'code':'continuity.prop_holder_discontinuity_across_cut','severity':'blocking','previous_shot':p.get('shot_number',i),'shot':c.get('shot_number',i+1),'prop_id':pid,'previous_holders':sorted(h for h,v in x.items() if v),'current_holders':sorted(h for h,v in y.items() if v),'changed_shared_hands':sorted(changed)})
 for si,s in enumerate(shots,1):
  if not isinstance(s,dict): continue
  for bi,b in enumerate(s.get('action_beats') or [],1):
   if not isinstance(b,dict): continue
   participants=set(x for x in b.get('participant_ids',[]) if isinstance(x,str)); txt=beat_text(b)
   for pid in props:
    before=holders(b,pid,props,'before'); after=holders(b,pid,props,'after'); known=set(before)&set(after)
    removed={h for h in known if before[h] and not after[h]}; added={h for h in known if after[h] and not before[h]}
    before_any=any(before.values()); after_any=any(after.values())
    if removed and added:
     actors={x[0] for x in removed|added}
     if not actors.issubset(participants) or not HANDOVER.search(txt): issues.append({'code':'continuity.prop_handover_not_explicit','severity':'blocking','shot':s.get('shot_number',si),'beat':bi,'prop_id':pid,'released_by':sorted(removed),'acquired_by':sorted(added)})
    elif removed and not added and not after_any and not RELEASE.search(txt): issues.append({'code':'continuity.prop_release_without_placement','severity':'blocking','shot':s.get('shot_number',si),'beat':bi,'prop_id':pid,'released_by':sorted(removed)})
    elif added and not removed and not before_any and not PICKUP.search(txt): issues.append({'code':'continuity.prop_pickup_without_visible_contact','severity':'blocking','shot':s.get('shot_number',si),'beat':bi,'prop_id':pid,'acquired_by':sorted(added)})
 return issues

def validate_cross_shot_continuity_p6_4(plan):
 if not isinstance(plan,dict): return {'status':'blocked','issues':[{'code':'continuity.plan_shape','severity':'blocking'}],'proposals':[]}
 chars=characters(plan); props=props_index(plan); issues=movement_checks(plan,chars); more,proposals=boundary_checks(plan,props); issues+=more; issues+=handover_checks(plan,props)
 return {'status':'blocked' if issues else 'pass','issues':issues,'proposals':proposals,'summary':{'character_count':len(chars),'prop_count':len(props),'blocking_count':len(issues),'safe_alignment_proposal_count':len(proposals)}}
