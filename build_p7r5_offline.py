import json,hashlib,pathlib,sys
sys.path.insert(0,'.')
from director_ai2_candidate import ai_director_team as team
from video_architecture.candidates.p7_fixed_camera_contract_20261121.fixed_camera_contract import validate_fixed_camera_contract
R=pathlib.Path('video_architecture/candidates'); a=R/'p7_five_review_merge_20261121_r4'; b=R/'p7_five_review_merge_20261121_r5'; task=pathlib.Path('data/ai_director_tasks/126bb4959b564cbe9ba5c4f6f4d6b06a.json')
src=a/'P7_R4_OFFLINE_CANDIDATE.json'; assert src.is_file() and task.is_file()
H=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
task0,r40=H(task),H(src); r3=R/'p7_five_review_merge_20261121_r3/P7_R3_OFFLINE_CANDIDATE.json'; r30=H(r3)
code=[pathlib.Path(x) for x in ['server.py','director_ai2_candidate/ai_director_team.py','video_architecture/candidates/p7_root_cause_repair_20261121/ai_director_team_p7_rca_candidate.py']]; code0={str(x):H(x) for x in code}
p=json.loads(src.read_text()); old=json.loads(src.read_text()); sb=p['story_bible']; s1,s2,s3=p['shots']
G='双掌掌面与箱体通道侧端面之间保持约一掌宽的清晰可见间隙，轮廓不重叠，尚未接触。'; C='双手掌并列抵住箱体朝向通道一侧的端面同一位置。'
M1='箱体仍在工作台上向通道侧低速移动；通道侧前角点相对工作台固定前沿持续发生可辨位移，尚未与人物接触。'; M2='箱体仍向通道侧低速移动；通道侧前角点相对工作台固定前沿持续发生可辨位移，双手尚未接触。'; STOP='箱体已完全停止；通道侧前角点与工作台固定前沿的相对间距保持恒定。'
summary='固定广角全景记录木工从入口进入、在中央通道停稳后再走到工作台。浅木箱在拍摄前受到轻微初始推动，片头起低速向通道侧移动：第1、2镜各10秒内，通道侧前角点相对工作台固定前沿分别累计移动约短端面可见投影宽度的1/10。木工双手从与端面相隔约一掌宽的可见间隙伸出并列接触，施加反向阻挡力；箱体按四个连续1秒区间逐步减速并停止，木工继续保持同一接触点。'
p['story_summary']=summary; p['visual_bible']['props']='浅木色长方体收纳箱；工作台有极轻微稳定的向通道侧坡度，箱底摩擦限制速度；拍摄前有轻微初始推动。第1、2镜各10秒内，前角点相对固定前沿各移动约短端面可见投影宽度的1/10。'
p['characters'][0]['continuity_rules'][3]='收纳箱片头起低速向通道侧移动；第1、2镜各10秒位移分别约为短端面投影宽度的1/10。双掌与端面先保持一掌宽间隙，再同步接触同一位置施加反向阻挡力；箱体按四个1秒区间逐渐减速停止，双掌持续接触。'
sb['story_summary']=summary; sb['visual_bible']['framing_rules']='固定广角全景，入口、中央通道、工作台三个区域全程同框；箱体前角点相对工作台固定前沿的位移可辨，双掌与端面间一掌宽负空间及后续接触轮廓可辨；不要求手指级特写。'
sb['characters'][0]['continuity_rules'][3]=p['characters'][0]['continuity_rules'][3]
sb['scene_bible'][0]['description']='长方形木工房，左侧入口、中央通道、右侧工作台。工作台有极轻微稳定的向通道侧坡度；浅木箱拍摄前受轻微初始推动，第一帧起在坡度与箱底摩擦下低速移动。第1、2镜各10秒内，前角点相对固定前沿分别移动约短端面投影宽度的1/10。'
SB=sb['story_beats']; SB[0]['action']='木工从左侧入口进入，沿中央通道行走并在中段偏左停步点减速、双脚踩实后完全静止。箱体片头起低速向通道侧移动，第1镜10秒内前角点相对工作台固定前沿累计移动约短端面投影宽度的1/10。'; SB[0]['route_segments'][0]['action_beat_ids']=['SHOT_01_BEAT_002']
SB[1]['action']='木工从固定停步点重新迈步到右侧工作台前停下并转向箱体；双手抬起并列靠近通道侧端面，掌面与端面留约一掌宽清晰负空间，尚未接触。箱体本镜10秒内再移动约短端面投影宽度的1/10。'; SB[1]['route_segments'][0]['action_beat_ids']=['SHOT_02_BEAT_001']
SB[2]['action']='木工双掌从约一掌宽间隙同步伸出并接触箱体通道侧端面。接触后四个连续1秒区间内，前角点相对固定前沿的位移依次约为短端面投影宽度的1/18、1/25、1/35、1/60，随后完全停止；木工保持同一接触点，肩部放松、双肘小幅伸展，躯干和双脚原位。'; SB[2]['state_contract']={'object':'浅木色收纳箱','before':M2,'during':'双掌接触端面后反向阻挡；四个连续1秒区间位移依次约为短端面投影宽度的1/18、1/25、1/35、1/60。','after':STOP+' 双掌保持端面同一接触位置。'}
for i in range(3): p['screenplay']['beats'][i]['action']=SB[i]['action']
# Shot 1: 10-second relative displacement anchor.
s1['opening_state']='木工位于左侧入口门外准备进入；箱体第一帧起低速向通道侧移动，前角点相对工作台固定前沿将在本镜10秒内累计移动约短端面可见投影宽度的1/10。'
s1['closing_state']='木工在中央通道中段偏左固定点完全静止；箱体本镜累计向通道侧移动约短端面投影宽度的1/10，仍低速移动。'
s1['action_beats'][0]['world_state_delta']='木工从画外进入ZONE_LEFT_ENTRY；箱体继续低速向通道侧移动，前角点相对工作台固定前沿的位移持续增加。'
s1['action_beats'][1]['world_state_delta']='木工从入口沿中央通道移至中段偏左并逐渐减速；箱体本镜10秒内累计移动约短端面投影宽度的1/10。'
s1['action_beats'][2]['visible_result']='木工在固定停步点完全停止；箱体前角点相对工作台固定前沿累计偏移约短端面投影宽度的1/10，仍低速移动。'
s1['action_beats'][2]['world_state_delta']='木工完全静止；箱体仍低速向通道侧移动，本镜10秒累计位移约短端面投影宽度的1/10。'
s1['visual_prompt']='固定广角全景、三脚架锁定，入口、中央通道、工作台始终同框。木工从入口进入，沿中央通道行走并逐渐缩短步幅、完全停稳。浅木箱拍摄前受轻微初始推动，第一帧起在极轻微坡度与箱底摩擦下低速向通道侧移动。以通道侧前角点和工作台固定前沿为同框参照，10秒内角点累计移动约箱体短端面可见投影宽度的1/10；每2秒均可见同向偏移，无瞬移或形变。摄影机始终固定。'
s1['quality_checks']+=['箱体前角点相对固定工作台前沿的10秒位移约为短端面投影宽度的1/10且广角可辨','箱体位移连续，无瞬移、形变或参照物移动']
s1['state_contract']['prop_start']='拍摄前箱体受到轻微初始推动，第一帧起低速向通道侧移动；本镜10秒前角点相对固定前沿累计移动约短端面投影宽度的1/10。'; s1['state_contract']['prop_end']=M1; s1['state_contract']['prop_cut_in_anchor']=s1['state_contract']['prop_start']
s1['world_state_before']['PROP_BOX_state']='拍摄前受到轻微初始推动；第一帧起低速向通道侧移动，极轻微坡度提供同向分力，箱底摩擦限制速度。'; s1['world_state_after']['PROP_BOX_state']='第1镜10秒内前角点相对工作台固定前沿向通道侧累计移动约短端面投影宽度的1/10；箱体仍低速移动。'
# Shot 2: one palm-width negative space, drift remains visible.
s2['opening_state']='木工承接上一镜完全静止姿态，双脚踩实，身体朝向右侧工作台，随后重新迈步。箱体仍低速移动，本镜10秒内再向通道侧移动约短端面投影宽度的1/10。'
s2['closing_state']='木工站在工作台通道侧，双手并列悬停于箱体通道侧端面前方；'+G+'箱体本镜10秒内继续移动约短端面投影宽度的1/10，尚未接触。'
s2['action_beats'][0]['world_state_delta']='木工从固定停步点重新起步，沿通道到工作台前停下；箱体未受人物影响，本镜继续低速移动。'
s2['action_beats'][1]['world_state_delta']='木工头部和上身转向工作台观察箱体；箱体继续向通道侧移动，前角点相对固定前沿的偏移增加。'
s2['action_beats'][2]['action']='双臂向前抬起，双手并列靠近箱体通道侧端面，在端面前约一掌宽处稳定悬停，保持清晰负空间，暂不接触'
s2['action_beats'][2]['visible_result']='双掌掌面与箱体通道侧端面保持约一掌宽清晰间隙；两侧轮廓不重叠，间隙中可见背景负空间，尚未接触。'
s2['action_beats'][2]['world_state_delta']='双手并列悬停，掌面与箱体端面保持约一掌宽可见间隙。箱体本镜10秒内继续移动约短端面投影宽度的1/10。'
for h in ('left_hand','right_hand'):
 x=s2['action_beats'][2]['hand_tool_state']['participants']['CHAR_001'][h]; x['during']='向前抬起，在端面前约一掌宽处并列悬停，保留清晰间隙'; x['after']=G
s2['visual_prompt']='固定广角全景，入口、中央通道、工作台持续同框。木工重新迈步走至工作台并转身观察箱体，再抬起双臂。双掌并列停在箱体通道侧端面前，掌面与端面之间保留约一掌宽清晰负空间，轮廓分离、尚未接触；不使用特写。箱体本镜10秒内继续向通道侧移动约短端面可见投影宽度的1/10，以前角点相对工作台固定前沿为参照。摄影机全程固定。'
s2['quality_checks']+=['双掌与端面约一掌宽可见负空间，明确尚未接触','箱体本镜10秒内相对工作台固定前沿继续移动约短端面投影宽度的1/10']
s2['state_contract']['prop_start']=M1; s2['state_contract']['prop_end']=M2; s2['state_contract']['invariants'][2]='箱体外观、形状与朝向不变；位置相对工作台固定前沿持续向通道侧缓慢变化，不得静止或瞬移'; s2['state_contract']['prop_cut_in_anchor']=M1
s2['world_state_before']['PROP_BOX_state']='承接第1镜结束位置，箱体仍低速向通道侧移动；第2镜10秒内前角点相对固定前沿再移动约短端面投影宽度的1/10。'; s2['world_state_after']['PROP_BOX_state']='第2镜结束时箱体仍低速向通道侧移动；本镜新增位移约短端面投影宽度的1/10；双手与端面一掌宽间隙，尚未接触。'; s2['beat_schedule'][2]['action']=s2['action_beats'][2]['action']
# Shot 3: explicit gap then four measured one-second windows.
s3['opening_state']='木工站在工作台通道侧；'+G+'箱体仍低速向通道侧移动，前角点相对固定前沿可辨。'
s3['action_beats'][0]['action']='双手从相隔约一掌宽的悬停姿态同步向前伸出，约0.5秒内跨过间隙并使掌根贴合箱体通道侧端面；接触后立即向工作台内侧施加反向阻挡力'
s3['action_beats'][0]['visible_result']='起始双掌与端面有约一掌宽清晰间隙；双手同步前移，约0.5秒后接触。以首次完整双掌接触为t=0，首个完整1秒区间前角点位移约为短端面投影宽度的1/18。'
s3['action_beats'][0]['world_state_delta']='双掌从一掌宽间隙同步伸出并接触端面，随后施加反向阻挡；接触后首个完整1秒区间位移约为短端面投影宽度的1/18。'
for h in ('left_hand','right_hand'):
 x=s3['action_beats'][0]['hand_tool_state']['participants']['CHAR_001'][h]; x['before']=G; x['during']='同步向前跨过约一掌宽间隙并接触箱体通道侧端面，随后向内施力'; x['after']=C
for h in ('left_hand','right_hand'): s3['action_beats'][1]['hand_tool_state']['participants']['CHAR_001'][h]['before']=C
s3['action_beats'][1]['action']='双掌持续抵住箱体通道侧端面施加稳定反向阻挡；以首次完整双掌接触为t=0，四个连续等长1秒区间内前角点位移依次约为短端面投影宽度的1/18、1/25、1/35、1/60；第四区间结束时停止'
s3['action_beats'][1]['visible_result']='以首次完整双掌接触为t=0，四个连续1秒区间：t=0–1秒移动约短端面投影宽度的1/18；t=1–2秒约1/25；t=2–3秒约1/35；t=3–4秒约1/60。位移逐秒缩短，约4秒后停止，此后前角点与固定前沿相对间距恒定。'
s3['action_beats'][1]['world_state_delta']='箱体在双掌反向阻挡下减速；接触后四个连续1秒区间位移依次约为短端面投影宽度的1/18、1/25、1/35、1/60，随后停止。'
s3['action_beats'][2]['visible_result']='箱体约在首次双掌完整接触后4秒停止；之后前角点与工作台固定前沿的相对间距不变。木工肩线下沉、双肘小幅伸展，躯干和双脚原位，双掌接触点不变。'
s3['action_beats'][2]['world_state_delta']='箱体在首次双掌完整接触后约4秒完全静止；木工躯干和双脚原位，通过肩部下沉、双肘小幅伸展自然放松，双掌仍保持同一接触点。'
s3['visual_prompt']='固定广角全景，入口、中央通道及工作台同框。起始双掌与箱体通道侧端面之间有约一掌宽清晰负空间；双手同步前伸，约0.5秒后掌根同时接触端面并施加反向阻挡。以首次完整双掌接触为t=0，箱体通道侧前角点相对工作台固定前沿在四个连续1秒区间内分别移动约短端面可见投影宽度的1/18、1/25、1/35、1/60；位移逐秒缩短，约4秒后停止，之后相对间距不变。木工保持双掌同一接触点，肩部下沉、双肘小幅伸展，躯干和双脚原位。摄影机绝对静止，不推拉、摇摄或变焦。'
s3['quality_checks']=['双掌从一掌宽可见间隙同步移动并接触端面','接触后四个连续1秒区间位移依次约为短端面投影宽度的1/18、1/25、1/35、1/60','箱体约4秒逐步减速停止，随后相对固定前沿不再移动','躯干和双脚原位，双掌接触点不变','机位和构图与前两镜完全一致']
s3['camera_coverage']['geometry_note']='固定广角覆盖工作台通道侧；起始一掌宽负空间可辨，随后双掌接触。以前角点相对固定前沿为参照，接触后四个连续1秒区间位移依次为短端面投影宽度的1/18、1/25、1/35、1/60，约4秒后停止；之后相对间距恒定。'
s3['state_contract']['character_start']='CHAR_001位于工作台通道侧；'+G; s3['state_contract']['prop_start']=M2; s3['state_contract']['prop_cut_in_anchor']=M2; s3['state_contract']['prop_end']=STOP
s3['state_contract']['character_end']='CHAR_001双掌抵住箱体通道侧端面同一位置；肩部自然下沉、双肘小幅伸展，躯干和双脚原位。'; s3['state_contract']['cut_in_anchor']=s3['opening_state']
s3['action_steps']=[x['action'] for x in s3['action_beats']]
s3['beat_schedule']=[dict(x,action=s3['action_beats'][i]['action']) for i,x in enumerate(s3['beat_schedule'])]
s3['world_state_before']['PROP_BOX_state']=M2; s3['world_state_after']['PROP_BOX_state']=STOP
# Cross-shot hand-state text must match exactly at the cut.
s2['state_contract']['character_end']='CHAR_001位于工作台通道侧；'+G; s3['state_contract']['character_start']=s2['state_contract']['character_end']; s3['opening_state']=s2['state_contract']['character_end']+' '+M2
# Ledger and entity registry.
p['world_state_ledger'][0]['state']='0–20秒箱体持续低速向通道侧移动；第1、2镜各10秒内，前角点相对固定前沿分别移动约短端面投影宽度的1/10。'
p['world_state_ledger'][0]['cause']='拍摄前箱体摆放时受到轻微初始推动；极轻微坡度提供向通道侧分力，箱底摩擦限制速度。两个10秒镜头各有约短端面投影宽度1/10的可见位移。'
p['world_state_ledger'][1]['state']='首次完整双掌接触后，箱体在四个连续1秒区间位移依次约为短端面投影宽度的1/18、1/25、1/35、1/60；约4秒后停止。'; p['world_state_ledger'][1]['cause']='木工双掌从约一掌宽间隙伸出并列接触箱体通道侧端面，向工作台内侧施加反向阻挡力。'
p['entity_registry'][1]['current_state']='箱体拍摄前受轻微初始推动，第一帧起低速向通道侧移动；第1、2镜各10秒内相对固定前沿分别移动约短端面投影宽度1/10；第三镜双掌跨过一掌宽间隙接触后，四个1秒区间位移依次为1/18、1/25、1/35、1/60，约4秒后静止，双掌保持同一接触点。'
p['entity_registry'][1]['continuity_rules']=['浅木色长方体外观、尺寸与朝向一致','前两镜持续低速移动，以工作台固定前沿为参照','第三镜双掌接触后逐步减速停止，之后位置不变']
p['fingerprint']=team._fingerprint(p)
b.mkdir(parents=True,exist_ok=True); cp=b/'P7_R5_OFFLINE_CANDIDATE.json'; cp.write_text(json.dumps(p,ensure_ascii=False,indent=2)+'\n')
# Local-only checks; never call the provider or video endpoint.
blockers=team._delivery_structural_blockers(p,same_physical_scene=True); fixed=validate_fixed_camera_contract(p)
ids={q.get('beat_id') for z in p['shots'] for q in z.get('action_beats',[])}; route=[]
for q in SB:
 for seg in q.get('route_segments',[]): route += seg.get('action_beat_ids',[])
checks={
 'story_route_action_ids_exist':all(x in ids for x in route),
 'story_route_action_ids_are_actual_travel_beats':route==['SHOT_01_BEAT_002','SHOT_02_BEAT_001'],
 'shot1_presence_enter_kept':any(e.get('kind')=='enter' and e.get('visible') is True for e in s1['action_beats'][0].get('presence_events',[])),
 'shot1_quantified_drift':('1/10' in s1['visual_prompt'] and '工作台固定前沿' in s1['visual_prompt']),
 'shot2_quantified_drift':('1/10' in s2['visual_prompt'] and '工作台固定前沿' in s2['visual_prompt']),
 'shot2_palm_width_gap':'一掌宽' in s2['closing_state'] and '负空间' in s2['visual_prompt'],
 'shot3_gap_transition':'一掌宽' in s3['opening_state'] and '0.5秒' in s3['action_beats'][0]['visible_result'],
 'shot3_four_one_second_intervals':all(x in s3['action_beats'][1]['visible_result'] for x in ['t=0–1秒','t=1–2秒','t=2–3秒','t=3–4秒']),
 'shot3_deceleration_values':all(x in s3['action_beats'][1]['visible_result'] for x in ['1/18','1/25','1/35','1/60']),
 'shot2_stationary_contradiction_removed':'位置未变' not in s2['state_contract']['invariants'][2] and '持续向通道侧缓慢变化' in s2['state_contract']['invariants'][2],
 'shot3_route_empty_for_in_zone_hand_motion':SB[2]['route_segments']==[],
 'shot2_to_shot3_hand_state_exact':all(s2['action_beats'][2]['hand_tool_state']['participants']['CHAR_001'][h]['after']==s3['action_beats'][0]['hand_tool_state']['participants']['CHAR_001'][h]['before'] for h in ('left_hand','right_hand')),
 'camera_static_all_shots':all(z.get('camera_move_type')=='static' for z in p['shots']),
}
try: ir=team._p7_validate_ir(team._p7_adapt_plan(p),require_camera=True)
except Exception as e: ir=[{'rule_id':'p7.validation.exception','message':type(e).__name__+': '+str(e)[:250]}]
# Recursive path-level diff against immutable R4 source.
def diff(a0,b0,path=''):
 out=[]
 if isinstance(a0,dict) and isinstance(b0,dict):
  for k in sorted(set(a0)|set(b0)):
   q=f'{path}.{k}' if path else str(k)
   if k not in a0: out.append({'path':q,'before':None,'after':b0[k]})
   elif k not in b0: out.append({'path':q,'before':a0[k],'after':None})
   else: out+=diff(a0[k],b0[k],q)
 elif isinstance(a0,list) and isinstance(b0,list):
  for i in range(max(len(a0),len(b0))):
   q=f'{path}[{i}]'
   if i>=len(a0): out.append({'path':q,'before':None,'after':b0[i]})
   elif i>=len(b0): out.append({'path':q,'before':a0[i],'after':None})
   else: out+=diff(a0[i],b0[i],q)
 elif a0!=b0: out.append({'path':path,'before':a0,'after':b0})
 return out
patches=diff(old,p); (b/'P7_R5_PATCH.json').write_text(json.dumps({'source':'P7_R4_OFFLINE_CANDIDATE.json','source_sha256':r40,'source_task_id':json.loads(task.read_text())['task_id'],'source_task_sha256':task0,'scope':'isolated_offline_candidate_only','production_write':False,'model_calls':0,'video_calls':0,'patches':patches},ensure_ascii=False,indent=2)+'\n')
# Re-hash inputs and relevant production files after the isolated build.
task1,r41,r31=H(task),H(src),H(r3); code1={str(x):H(x) for x in code}
csha=H(cp)
fail=[k for k,v in checks.items() if not v]
validation={'source_r4_sha256':r40,'source_r4_sha256_after':r41,'source_r3_sha256':r30,'source_r3_sha256_after':r31,'source_task_sha256_before':task0,'source_task_sha256_after':task1,'candidate_file_sha256':csha,'candidate_fingerprint':p['fingerprint'],'patch_count':len(patches),'ai_director_structural_blockers':blockers,'structural_blocker_count':len(blockers),'fixed_camera_issues':fixed,'fixed_camera_issue_count':len(fixed),'p7_ir_issues':ir,'p7_ir_issue_count':len(ir),'manual_checks':checks,'manual_check_failures':fail,'model_calls':0,'video_calls':0,'persistent_task_writes':0,'service_restart':False,'production_code_changed':code0!=code1,'production_code_hashes_before':code0,'production_code_hashes_after':code1,'r4_candidate_unchanged':r40==r41,'r3_candidate_unchanged':r30==r31,'original_task_unchanged':task0==task1,'scope':'isolated_offline_candidate_only'}
(b/'P7_R5_OFFLINE_VALIDATION.json').write_text(json.dumps(validation,ensure_ascii=False,indent=2)+'\n')
md=['# P7 R5 离线候选验证','',f'- 候选 SHA-256：`{csha}`',f'- Director fingerprint：`{p["fingerprint"]}`',f'- 基于 R4 SHA-256：`{r40}`',f'- 修改字段数：{len(patches)}',f'- Director 结构阻断项：{len(blockers)}',f'- 固定机位问题：{len(fixed)}',f'- P7 IR 问题：{len(ir)}',f'- 手工约束检查：{sum(checks.values())}/{len(checks)}','', '## 修正内容','1. Story route 的 action_beat_ids 改为实际存在的两个跨区移动 beat；入镜事件仍独立保留，第三镜手臂动作不伪装成跨区路线。','2. 第1、2镜各10秒的箱体位移分别锚定为短端面投影宽度的1/10，参照固定工作台前沿。','3. 第2镜双掌与端面保留一掌宽可见负空间；第三镜沿用该间隙并在约0.5秒内接触。','4. 接触后四个连续1秒区间位移依次为1/18、1/25、1/35、1/60，约4秒后停止。','5. 清除第二镜“箱子位置未变”与持续滑动要求的内部矛盾。','', '## 执行边界','仅生成新 R5 离线候选和本地确定性校验；未调用模型、未创建视频任务、未消耗视频额度、未改原任务/生产代码、未重启服务。']
(b/'P7_R5_OFFLINE_VALIDATION.md').write_text('\n'.join(md)+'\n')
manifest=[]
for q in sorted(b.iterdir()):
 if q.is_file() and q.name!='SHA256SUMS': manifest.append(f'{H(q)}  {q.name}')
(b/'SHA256SUMS').write_text('\n'.join(manifest)+'\n')
print(json.dumps({'candidate_dir':str(b),'candidate_sha256':csha,'fingerprint':p['fingerprint'],'patch_count':len(patches),'structural_blockers':blockers,'fixed_camera_issues':fixed,'p7_ir_issues':ir,'manual_checks':checks,'manual_failures':fail,'task_unchanged':task0==task1,'r4_unchanged':r40==r41,'r3_unchanged':r30==r31,'production_code_changed':code0!=code1,'files':[q.name for q in sorted(b.iterdir()) if q.is_file()]},ensure_ascii=False,indent=2))
