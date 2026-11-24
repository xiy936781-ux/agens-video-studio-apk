"""P6.7 issue-driven spatial/camera/handover refinements; isolated only."""
from __future__ import annotations
import copy
from scenario_variants_p6_6 import build_walk_in_shot2

def slot(before, during, after):
    return {"before": before, "during": during, "after": after}

def hands(actor, left, right, tools):
    return {"participants": {actor: {"left_hand": left, "right_hand": right, "tools": tools}}}

def build_issue_refined_walk_shot2_c7(plan):
    p = build_walk_in_shot2(plan); s2, s3 = p["shots"][1], p["shots"][2]
    s2.update({"camera_move_type":"static", "camera_movement":"固定机位；整个镜头不摇移、不推拉、不变焦，连续记录入口到吧台的完整走位。",
      "framing":"固定中远景双人全景；人物全身、入口通道和吧台同时入画。",
      "camera_position":"店内斜侧固定机位，覆盖入口、完整通道、吧台内侧店员和吧台外侧客人站位。",
      "composition":"左侧入口与通道，中部客人全身走位路径，右侧吧台和店员；吧台横向分隔服务区，客人与店员始终位于吧台两侧。",
      "visual_prompt":"固定中远景全身双人主镜头，禁止剪切或摄影机运动。画面左侧完整呈现入口，中央保留通道，右侧呈现横向吧台及吧台内侧店员。0-3秒：客人从入口沿通道完整步行至吧台外侧等候位置，头脚始终在画面内，运动路径不中断。3-4秒：店员在吧台内侧前倾准备递杯。4-8秒：店员始终留在吧台内侧，将咖啡杯平稳递至吧台边缘。8-10秒：客人在吧台外侧抬手准备接杯；不得出现店员绕过吧台或人物瞬移。"})
    s2["quality_checks"] = list(dict.fromkeys((s2.get("quality_checks") or []) + ["客人从入口至吧台的全身走位完整处于同一连续画面", "摄影机全程固定，不以剪切代替人物移动", "吧台清楚分隔店员内侧与客人外侧", "店员不越过吧台，咖啡杯从服务边缘递出"]))
    s3.update({"camera_move_type":"static", "camera_movement":"固定中近景；无拉远、无变焦、无机位移动。",
      "framing":"固定中近景双人交接构图，杯子和双方手部处于画面中心，双方脸部均可辨认。",
      "camera_position":"吧台外侧斜前方固定机位，略高于杯口，确保杯子、双方手部和面部同时可读。",
      "visual_prompt":"固定中近景，镜头不运动。画面中心清楚呈现咖啡杯及双方手部，人物面部位于上半部。0-1.5秒：客人手指环绕杯身、掌心贴合杯壁并握稳；店员双手继续承托。1.5-3.5秒：确认客人双手已经稳定承托后，店员再缓慢松开并撤手。3.5-7秒：客人将杯子捧到胸前。7-10秒：两人点头微笑，雨滴仅作为门窗外柔焦背景并持续流动，不冻结雨滴。"})
    s3["quality_checks"] = list(dict.fromkeys((s3.get("quality_checks") or []) + ["客人完全握稳杯身之后店员才松手", "雨滴作为持续运动的柔焦背景", "固定中近景持续保留手部与面部"]))
    p["p6_7_review_followup"] = {"five_review_rerun": False, "historical_legacy_diagnostics": "preserved_not_overwritten", "legacy_diagnostics_recompute_required": True, "note": "camera_motion_conflict/no_visible_action legacy findings remain historical evidence; new static framing requires fresh reviewer/pre-review confirmation"}
    return p

def build_full_spatial_handover_4018(plan):
    p = copy.deepcopy(plan); s1, s2, s3 = p["shots"]
    # Replace the former ambiguous single cafe area with two declared zones.
    scene = p["story_bible"]["scene_bible"][0]
    scene["zones"] = [
      {"zone_id":"ZONE_ENTRY", "description":"磨砂玻璃门与门槛所在的入口内外区域，客人进门后先在此停步。"},
      {"zone_id":"ZONE_COUNTER", "description":"横向木质吧台区域；店员在吧台内侧服务，客人在吧台外侧等候和接杯。"}]
    s1["zone_id"] = "ZONE_ENTRY"; s2["zone_id"] = "ZONE_COUNTER"; s3["zone_id"] = "ZONE_COUNTER"
    # Shot 1: inward-facing camera, outward-opening door, no false view through frosted glass.
    s1.update({"camera_position":"摄影机位于店内入口侧约1.5米、门扇开启弧线之外的斜前方，固定朝向门口；门打开后能看到进入者正面，不隔着磨砂玻璃拍摄店内细节。",
      "camera_movement":"固定机位，无摇移、推拉或变焦。", "camera_move_type":"static",
      "framing":"固定中景，包含门把手、门扇开启空间、门槛和客人全身；店员与咖啡杯细节留到吧台镜头。",
      "composition":"摄影机在室内且避开门扇外旋轨迹；门向街道侧开启时远离镜头，入口打开后客人正面进入画面。室外雨景通过打开的门洞及侧窗呈现。",
      "opening_state":"客人站在店外雨中，右手尚未接触黄铜把手；磨砂玻璃门关闭，店内暖光从门缝与侧窗透出。",
      "closing_state":"客人已跨过门槛，停在店内入口区域，尚未走到吧台；磨砂玻璃门向街道侧外旋约120度并保持开启。店员仍在吧台后，咖啡杯留在木质托盘中。"})
    s1["world_state_before"]["CHAR_001"] = {"left_hand":"自然下垂", "right_hand":"悬于黄铜把手前方", "tools":"无"}
    s1["world_state_after"]["CHAR_001"] = {"left_hand":"自然垂放身侧", "right_hand":"自然垂放身侧", "tools":"无手持物品"}
    s1["world_state_after"]["CHAR_002"] = {"left_hand":"自然垂放身侧", "right_hand":"自然垂放身侧", "tools":"无手持物品"}
    s1["state_contract"].update({"character_start":"CHAR_001位于门外，右手悬于黄铜把手前方，尚未握住把手。", "character_end":"CHAR_001跨过门槛，停在店内入口区域，不宣称已到吧台。", "cut_in_anchor":"磨砂玻璃门关闭，CHAR_001在门外，摄影机在门内且避开门扇开启弧线。"})
    s1["action_steps"] = ["0-2.5秒：客人（CHAR_001）右手从把手前方伸出，握住门外侧黄铜把手。", "2.5-5秒：客人向街道侧拉动把手，门扇向外旋开至约120度，摄影机在室内门扇轨迹之外。", "5-8.5秒：客人侧身跨过门槛进入店内，右手松开把手，门保持开启。", "8.5-10秒：客人在入口内侧停步，雨水仍从衣发滴落，尚未走向吧台。"]
    s1["beat_schedule"] = [{"start_seconds":0,"end_seconds":2.5,"action":s1["action_steps"][0]}, {"start_seconds":2.5,"end_seconds":5,"action":s1["action_steps"][1]}, {"start_seconds":5,"end_seconds":8.5,"action":s1["action_steps"][2]}, {"start_seconds":8.5,"end_seconds":10,"action":s1["action_steps"][3]}]
    b0 = copy.deepcopy(s1["action_beats"][0]); b0.update({"start_seconds":0,"end_seconds":2.5,"subject":"避雨客人（CHAR_001）","action":"右手从黄铜把手前方伸出并握住把手","visible_result":"CHAR_001右手由悬空变为握住把手，左手自然下垂","world_state_delta":"CHAR_001右手建立与把手的接触，磨砂玻璃门仍关闭","participant_ids":["CHAR_001"],"hand_tool_state":{"participants":{"CHAR_001":{"left_hand":slot("自然下垂","自然下垂","自然下垂"),"right_hand":slot("悬于黄铜把手前方","握住黄铜把手","握住黄铜把手"),"tools":slot("无","接触黄铜门把手","握住门把手")}}}})
    b1 = copy.deepcopy(b0); b1.update({"start_seconds":2.5,"end_seconds":5,"action":"右手握住黄铜把手向街道侧拉动，门扇外旋打开至约120度","object":"磨砂玻璃门（PROP_001）","visible_result":"门扇向外侧平稳旋转，门洞打开，室内摄影机视线不被门扇遮挡","world_state_delta":"门从关闭变为向街道侧开启约120度，CHAR_001仍在门外门槛处","hand_tool_state":{"participants":{"CHAR_001":{"left_hand":slot("自然下垂","自然垂放身侧","自然垂放身侧"),"right_hand":slot("握住黄铜把手","向外拉动把手","松开把手"),"tools":slot("握住门把手","操作向外开启的门扇","无")}}}})
    b2 = copy.deepcopy(b1); b2.update({"start_seconds":5,"end_seconds":8.5,"action":"客人松开把手，侧身跨过门槛进入店内入口区域","object":"门槛与店内空间","visible_result":"CHAR_001从门外完整跨入室内，面部和全身无遮挡，门保持外开","world_state_delta":"CHAR_001由门外移动至ZONE_ENTRY入口内侧，门保持开启约120度","hand_tool_state":{"participants":{"CHAR_001":{"left_hand":slot("自然垂放身侧","自然垂放身侧","自然垂放身侧"),"right_hand":slot("松开把手","自然摆臂跨过门槛","自然垂放身侧"),"tools":slot("无","无","无手持物品")}}}})
    b3 = copy.deepcopy(b2); b3.update({"start_seconds":8.5,"end_seconds":10,"action":"客人在入口内侧站定并转向吧台方向","object":"无","visible_result":"CHAR_001停在入口内侧，双手空手；店员仍在吧台后","world_state_delta":"CHAR_001位于ZONE_ENTRY入口内侧，未到达吧台；咖啡杯仍在托盘","hand_tool_state":{"participants":{"CHAR_001":{"left_hand":slot("自然垂放身侧","自然垂放身侧","自然垂放身侧"),"right_hand":slot("自然垂放身侧","自然垂放身侧","自然垂放身侧"),"tools":slot("无手持物品","无手持物品","无手持物品")}}}})
    s1["action_beats"] = [b0,b1,b2,b3]
    s1["visual_prompt"] = "固定中景，摄影机在店内并避开向街道侧外旋的门扇轨迹。0-2.5秒：客人站在门外，右手从把手前方伸出握住黄铜把手；2.5-5秒：客人向街道侧拉门，门扇向外旋开约120度，外侧雨夜通过打开门洞可见；5-8.5秒：客人侧身通过门槛进入店内，面部朝向室内摄影机，右手松开把手；8.5-10秒：客人在入口内侧停步，尚未走向吧台。磨砂玻璃不用于透视店内。"
    s1["quality_checks"] = list(dict.fromkeys((s1.get("quality_checks") or []) + ["摄影机位于店内且避开外开门扇运动弧线", "右手经历悬空、握把、向外拉、松手的连续状态", "人物仅进入入口区域，不在本镜头瞬移至吧台", "磨砂玻璃不被描述为可透视清晰看见室内"]))
    # Shot 2: guest crosses only the public aisle; barista remains behind the counter.
    s2.update({"camera_move_type":"static", "camera_movement":"固定中远景机位，无摇移、推拉或变焦。",
      "framing":"固定中远景全景；入口路径、客人全身、吧台内侧店员和托盘同时可见。",
      "camera_position":"店内斜侧固定机位，从侧面同时覆盖入口至吧台通道和吧台服务边缘；摄影机不越过吧台。",
      "composition":"客人沿店内通道从入口走向吧台外侧；店员始终位于吧台内侧；吧台横向分隔两人，递杯仅通过吧台边缘完成。",
      "opening_state":"客人（CHAR_001）从入口内侧沿通道走向吧台外侧；店员（CHAR_002）留在吧台内侧，咖啡杯静置托盘，双手空手。",
      "closing_state":"客人停在吧台外侧，指尖轻触咖啡杯但尚未接稳；店员仍在吧台内侧，双手托杯，咖啡杯位于服务边缘。",
      "route_from_previous":"CHAR_001从入口区域（ZONE_ENTRY）沿店内通道走到吧台外侧等候位置（ZONE_COUNTER），在本镜头0-3秒完整可见；CHAR_002始终留在吧台内侧。"})
    s2["world_state_before"]["CHAR_001"] = {"left_hand":"自然垂放身侧","right_hand":"自然垂放身侧","tools":"无手持物品"}
    s2["world_state_before"]["CHAR_002"] = {"left_hand":"自然垂放身侧","right_hand":"自然垂放身侧","tools":"白色圆点咖啡杯静置在木质托盘中"}
    s2["world_state_after"]["CHAR_001"] = {"left_hand":"指尖轻触杯身左侧","right_hand":"指尖轻触杯身右侧","tools":"指尖接触杯身，尚未接稳"}
    s2["world_state_after"]["CHAR_002"] = {"left_hand":"托住杯底左侧","right_hand":"托住杯身右侧","tools":"双手托举咖啡杯，位于客人与店员之间"}
    s2["world_state_after"]["PROP_002"] = "由店员双手托住，位于吧台外沿与客人之间"
    s2["action_steps"] = ["0-3秒：客人从入口沿通道完整走到吧台外侧等候位置并停步。", "3-5秒：店员留在吧台内侧，从托盘中双手端起咖啡杯。", "5-8秒：店员始终站在吧台内侧，将咖啡杯递至吧台外沿，客人在外侧抬手接近。", "8-10秒：客人左右手指尖分别轻触杯身两侧，但尚未承托，店员仍双手持杯。"]
    s2["beat_schedule"] = [{"start_seconds":0,"end_seconds":3,"action":s2["action_steps"][0]}, {"start_seconds":3,"end_seconds":5,"action":s2["action_steps"][1]}, {"start_seconds":5,"end_seconds":8,"action":s2["action_steps"][2]}, {"start_seconds":8,"end_seconds":10,"action":s2["action_steps"][3]}]
    walk = {"start_seconds":0,"end_seconds":3,"subject":"避雨客人（CHAR_001）","action":"从入口区域（ZONE_ENTRY）步行到吧台外侧等候位置（ZONE_COUNTER）并停步","object":"无","visible_result":"客人全身沿连续通道移动，停在吧台外侧，双手空手","world_state_delta":"CHAR_001从ZONE_ENTRY移动至ZONE_COUNTER外侧等候位置","participant_ids":["CHAR_001"],"hand_tool_state":hands("CHAR_001",slot("自然垂放身侧","自然摆臂行走","自然垂放身侧"),slot("自然垂放身侧","自然摆臂行走","自然垂放身侧"),slot("无手持物品","无手持物品","无手持物品"))}
    pickup = {"start_seconds":3,"end_seconds":5,"subject":"店员（CHAR_002）","action":"店员留在吧台内侧，双手分别托住杯底与杯身，将白色圆点咖啡杯从木质托盘上端起","object":"白色圆点咖啡杯（PROP_002）","visible_result":"杯底离开托盘，左手托住杯底左侧，右手扶住杯身右侧，杯子由店员双手稳定持有","world_state_delta":"咖啡杯从托盘承托变为店员双手持有，托盘留在吧台","participant_ids":["CHAR_002"],"hand_tool_state":hands("CHAR_002",slot("自然垂放身侧","托住杯底左侧","托住杯底左侧"),slot("自然垂放身侧","扶住杯身右侧","扶住杯身右侧"),slot("白色圆点咖啡杯静置在木质托盘中","双手端起咖啡杯脱离托盘","双手托举咖啡杯悬空"))}
    extend = {"start_seconds":5,"end_seconds":8,"subject":"店员与客人","action":"店员始终留在吧台内侧，双手托杯向吧台外沿平稳伸出；客人在吧台外侧抬手接近杯身","object":"白色圆点咖啡杯（PROP_002）","visible_result":"咖啡杯到达吧台服务边缘但仍由店员双手承托，客人尚未握稳","world_state_delta":"咖啡杯位于吧台外沿，持有人仍为CHAR_002；CHAR_001在客人侧接近杯身","participant_ids":["CHAR_001","CHAR_002"],"hand_tool_state":{"participants":{"CHAR_002":{"left_hand":slot("托住杯底左侧","托杯向吧台边缘伸出","托住杯底左侧"),"right_hand":slot("托住杯身右侧","扶杯向吧台边缘伸出","托住杯身右侧"),"tools":slot("双手托举咖啡杯悬空","持杯递至吧台外沿","双手托举咖啡杯，位于客人与店员之间")},"CHAR_001":{"left_hand":slot("自然垂放身侧","抬手接近杯身左侧","指尖轻触杯身左侧"),"right_hand":slot("自然垂放身侧","抬手接近杯身右侧","指尖轻触杯身右侧"),"tools":slot("无手持物品","双手接近杯身","指尖接触杯身，尚未接稳")}}}}
    touch = copy.deepcopy(extend); touch.update({"start_seconds":8,"end_seconds":10,"action":"客人左右手指尖分别轻触杯身两侧，店员继续双手托住杯子等待客人接稳","visible_result":"客人两侧指尖接触杯身但掌心尚未包覆，店员双手保持承托","world_state_delta":"形成双方接触前的连续状态，咖啡杯仍由店员双手承托"})
    s2["action_beats"] = [walk,pickup,extend,touch]
    s2["visual_prompt"] = "固定中远景服务主镜头。0-3秒：客人由入口沿通道走到吧台外侧并完整停步。3-5秒：店员始终在吧台内侧，从木质托盘中拿起咖啡杯，清楚展示杯底离开托盘。5-8秒：店员不绕吧台、不离开服务区，只从吧台内侧将杯子递到外沿。8-10秒：客人从吧台外侧以左右指尖轻触杯身两侧，店员仍双手托杯。吧台始终清楚分隔两人。"
    s2["quality_checks"] = list(dict.fromkeys((s2.get("quality_checks") or []) + ["客人从入口到吧台全程可见", "店员始终处于吧台内侧，不绕过吧台", "端杯动作明确显示杯子离开托盘", "本镜头末尾杯子仍由店员双手承托，客人只有指尖接触"]))
    # Shot 3: overlap both holders until the customer has a stable grip.
    s3.update({"camera_move_type":"static", "camera_movement":"固定中近景，无拉远、无变焦、无机位移动。",
      "framing":"固定中近景双人交接构图，画面中心为杯子和双方手部，上半部保留两人面部。",
      "camera_position":"吧台外侧斜前方固定机位，略高于杯口，能同时看清两人的手指接触、杯子承托和面部表情。",
      "composition":"店员位于吧台内侧画面左方，客人位于吧台外侧画面右方；杯子位于画面中心，背景磨砂玻璃雨滴柔焦。",
      "opening_state":"客人双手指尖轻触杯身两侧，尚未接稳；店员仍以左手托杯底、右手扶杯身，咖啡杯位于吧台外沿。",
      "closing_state":"客人双手稳固捧杯至胸前，店员双手已撤开并自然垂放；两人以自然微笑和点头致谢结束。"})
    s3["world_state_before"]["CHAR_001"] = {"left_hand":"指尖轻触杯身左侧","right_hand":"指尖轻触杯身右侧","tools":"指尖接触杯身，尚未接稳"}
    s3["world_state_before"]["CHAR_002"] = {"left_hand":"托住杯底左侧","right_hand":"托住杯身右侧","tools":"双手托举咖啡杯，位于客人与店员之间"}
    s3["world_state_before"]["PROP_002"] = "由CHAR_002双手托住，位于吧台外沿"
    s3["action_steps"] = ["0-1.5秒：客人手指环绕杯身两侧，掌心贴合杯壁，双手建立稳固承托；店员仍双手托杯。", "1.5-3.5秒：确认客人已经握稳后，店员先松开右手，再松开左手，双手缓慢撤离杯体。", "3.5-7秒：客人独自双手捧杯至胸前，热气持续上升。", "7-10秒：客人向店员点头致谢，店员微笑回应；雨滴在背景玻璃上持续流动。"]
    s3["beat_schedule"] = [{"start_seconds":0,"end_seconds":1.5,"action":s3["action_steps"][0]}, {"start_seconds":1.5,"end_seconds":3.5,"action":s3["action_steps"][1]}, {"start_seconds":3.5,"end_seconds":7,"action":s3["action_steps"][2]}, {"start_seconds":7,"end_seconds":10,"action":s3["action_steps"][3]}]
    clerk_holds = {"left_hand":slot("托住杯底左侧","托住杯底左侧","托住杯底左侧"), "right_hand":slot("托住杯身右侧","托住杯身右侧","托住杯身右侧"), "tools":slot("双手托举咖啡杯，位于客人与店员之间","双手托举咖啡杯","双手托举咖啡杯，位于客人与店员之间")}
    b0 = {"start_seconds":0,"end_seconds":1.5,"subject":"客人与店员","action":"客人手指环绕杯身两侧、掌心贴合杯壁并握稳；店员继续双手托杯","object":"白色圆点热咖啡杯（PROP_002）","visible_result":"客人双手已稳定承托杯身，店员双手仍保持接触并承托，杯子没有无支撑瞬间","world_state_delta":"咖啡杯由店员单独持有转为店员与客人短暂共同承托","participant_ids":["CHAR_001","CHAR_002"],"hand_tool_state":{"participants":{"CHAR_001":{"left_hand":slot("指尖轻触杯身左侧","手指环绕杯身左侧，掌心贴合","稳固托住杯身左侧"),"right_hand":slot("指尖轻触杯身右侧","手指环绕杯身右侧，掌心贴合","稳固托住杯身右侧"),"tools":slot("指尖接触杯身，尚未接稳","双手包覆杯身两侧","双手稳固托住咖啡杯")},"CHAR_002":copy.deepcopy(clerk_holds)}}}
    b1 = {"start_seconds":1.5,"end_seconds":3.5,"subject":"店员","action":"确认客人双手已握稳后，店员先松开右手，再松开左手并缓慢撤离杯体","object":"白色圆点热咖啡杯（PROP_002）","visible_result":"客人双手全程稳固承托咖啡杯，店员双手逐步离开杯体，杯子始终有支撑","world_state_delta":"咖啡杯由双方共同承托转为仅由CHAR_001双手持有","participant_ids":["CHAR_001","CHAR_002"],"hand_tool_state":{"participants":{"CHAR_001":{"left_hand":slot("稳固托住杯身左侧","稳固托住杯身左侧","稳固托住杯身左侧"),"right_hand":slot("稳固托住杯身右侧","稳固托住杯身右侧","稳固托住杯身右侧"),"tools":slot("双手稳固托住咖啡杯","继续承托咖啡杯","双手独自持有咖啡杯")},"CHAR_002":{"left_hand":slot("托住杯底左侧","逐渐松开并撤离杯体","自然垂放身侧"),"right_hand":slot("托住杯身右侧","先松开并撤离杯体","自然垂放身侧"),"tools":slot("双手托举咖啡杯","先松右手后松左手","无手持物品")}}}}
    b2 = {"start_seconds":3.5,"end_seconds":7,"subject":"避雨客人","action":"客人独自双手将咖啡杯平稳捧至胸前","object":"白色圆点热咖啡杯（PROP_002）","visible_result":"咖啡杯稳固停在胸前，店员双手离杯自然垂放，热气持续上升","world_state_delta":"咖啡杯由吧台边缘移动至客人胸前，持有人仍为CHAR_001","participant_ids":["CHAR_001","CHAR_002"],"hand_tool_state":{"participants":{"CHAR_001":{"left_hand":slot("稳固托住杯身左侧","随双臂弯曲将杯子移至胸前","稳固托住杯身左侧胸前位"),"right_hand":slot("稳固托住杯身右侧","随双臂弯曲将杯子移至胸前","稳固托住杯身右侧胸前位"),"tools":slot("双手独自持有咖啡杯","双手将咖啡杯移至胸前","双手捧持咖啡杯于胸前")},"CHAR_002":{"left_hand":slot("自然垂放身侧","自然垂放身侧","自然垂放身侧"),"right_hand":slot("自然垂放身侧","自然垂放身侧","自然垂放身侧"),"tools":slot("无手持物品","无手持物品","无手持物品")}}}}
    b3 = {"start_seconds":7,"end_seconds":10,"subject":"避雨客人与店员","action":"客人捧杯向店员轻轻点头致谢，店员自然微笑回应；窗外雨滴持续流动","object":"无","visible_result":"两人面部表情清晰、克制自然，咖啡杯由客人稳定捧持","world_state_delta":"致谢情绪完成，人物姿态自然，背景雨滴保持运动","participant_ids":["CHAR_001","CHAR_002"],"hand_tool_state":{"participants":{"CHAR_001":{"left_hand":slot("稳固托住杯身左侧胸前位","保持捧杯姿势","稳固托住杯身左侧胸前位"),"right_hand":slot("稳固托住杯身右侧胸前位","保持捧杯姿势","稳固托住杯身右侧胸前位"),"tools":slot("双手捧持咖啡杯于胸前","保持捧杯姿势","双手捧持咖啡杯于胸前")},"CHAR_002":{"left_hand":slot("自然垂放身侧","保持自然垂放","自然垂放身侧"),"right_hand":slot("自然垂放身侧","保持自然垂放","自然垂放身侧"),"tools":slot("无手持物品","无手持物品","无手持物品")}}}}
    s3["action_beats"] = [b0,b1,b2,b3]
    s3["visual_prompt"] = "固定中近景，不拉远、不变焦。0-1.5秒：客人先用双手从两侧包覆杯身，指尖环绕、掌心贴合并握稳，店员双手继续托杯；1.5-3.5秒：客人已形成稳定承托后，店员先松右手、再松左手，缓慢撤手，杯子从未失去支撑；3.5-7秒：客人双手捧杯至胸前；7-10秒：客人向店员点头，店员微笑回应。背景磨砂玻璃雨滴以柔焦状态持续滑落，不冻结、不要求清晰细节。"
    s3["world_state_after"]["CHAR_001"] = {"left_hand":"稳固托住杯身左侧胸前位","right_hand":"稳固托住杯身右侧胸前位","tools":"双手捧持咖啡杯于胸前"}
    s3["world_state_after"]["CHAR_002"] = {"left_hand":"自然垂放身侧","right_hand":"自然垂放身侧","tools":"无手持物品"}
    s3["world_state_after"]["PROP_002"] = "由CHAR_001双手捧持，位于胸前，持续冒热气"
    s3["quality_checks"] = list(dict.fromkeys((s3.get("quality_checks") or []) + ["客人先握稳再由店员撤手，交接期间始终有承托", "镜头固定中近景，手部接触与面部表情同时清楚", "雨滴只作柔焦运动背景，不要求冻结水滴", "店员始终在吧台内侧服务"]))
    for prop in p.get("story_bible", {}).get("visual_bible", {}).get("props", []):
        if prop.get("id") == "PROP_001":
            prop["state_changes"] = "客人在店外右手先伸向黄铜把手，再握住并向街道侧拉开；摄影机位于店内且避开门扇开启弧线；客人随后跨过门槛进入店内入口区域。"
        elif prop.get("id") == "PROP_002":
            prop["holder"] = "初始静置托盘，随后店员双手端起并在吧台内侧递出；客人先双手握稳，店员再撤手，最终由客人双手持有。"
            prop["state_changes"] = "咖啡杯先静置托盘；店员留在吧台内侧双手端起并递至吧台外沿；客人先指尖接触，再双手握稳；店员随后逐步松手；咖啡杯由客人双手捧至胸前。"
        elif prop.get("id") == "PROP_003":
            prop["final_location"] = "留在吧台中央，咖啡杯被端起后托盘为空并保持静止。"
    # Keep state contracts, transitions and screenplay summaries aligned with the shot plan.
    s1["state_contract"].update({"character_start":"客人位于门外；店员在吧台内侧，咖啡杯仍在托盘。", "character_end":"客人停在ZONE_ENTRY入口内侧，尚未到达吧台；店员仍在吧台内侧。", "prop_start":"磨砂玻璃门关闭；咖啡杯静置在吧台木质托盘中。", "prop_end":"门向街道侧外旋约120度并保持开启；咖啡杯仍静置托盘。", "cut_in_anchor":"客人站在门外，右手悬于黄铜把手前方；摄影机位于店内。", "prop_cut_in_anchor":"磨砂玻璃门关闭；咖啡杯仍在吧台托盘。"})
    s2["state_contract"].update({"character_start":"客人从ZONE_ENTRY沿通道走向吧台；店员留在吧台内侧。", "character_end":"客人位于ZONE_COUNTER吧台外侧，指尖轻触杯身尚未接稳；店员在吧台内侧双手托杯。", "prop_start":"咖啡杯静置木质托盘中。", "prop_end":"咖啡杯位于吧台外沿，由店员双手托住；托盘留在吧台。", "cut_in_anchor":"客人刚在入口内侧，咖啡杯仍在托盘，店员在吧台内侧。", "prop_cut_in_anchor":"白色圆点咖啡杯静置在木质托盘中。"})
    s2["continuity_from_previous"] = "承接shot1：客人停在ZONE_ENTRY入口内侧，门保持外开；客人在本镜头内沿通道走到吧台外侧。"
    s2["transition_to_next"] = "硬切至吧台外侧中近景，保持客人指尖轻触杯身、店员双手托杯的状态。"
    s3["state_contract"].update({"character_start":"客人位于吧台外侧，双手指尖轻触杯身但尚未接稳；店员位于吧台内侧双手托杯。", "character_end":"客人独自双手捧杯于胸前并向店员致谢；店员双手离杯自然垂放。", "prop_start":"咖啡杯位于吧台外沿，店员与客人处于双手交接接触阶段。", "prop_end":"咖啡杯由客人双手持有并位于胸前，持续冒热气。", "cut_in_anchor":"客人指尖轻触杯身，店员仍以双手承托咖啡杯。", "prop_cut_in_anchor":"咖啡杯在吧台外沿，店员双手托住，客人尚未握稳。"})
    s3["continuity_from_previous"] = "承接shot2：客人指尖轻触杯身，店员仍双手托杯，咖啡杯位于吧台外沿。"
    s3["transition_to_next"] = "结尾保持固定中近景，两人完成点头致谢；雨滴仍在柔焦背景中流动。"
    screenplay = p.get("screenplay") if isinstance(p.get("screenplay"), dict) else {}
    screenplay_beats = screenplay.get("beats") if isinstance(screenplay.get("beats"), list) else []
    screenplay_actions = [
      "客人在店外伸手握住黄铜把手，向街道侧拉开外开门并进入店内入口区域，摄影机位于室内且避开门扇运动轨迹。",
      "客人从入口沿通道走到吧台外侧；店员始终留在吧台内侧，从托盘端起咖啡杯并递至吧台边缘，客人先以指尖接触杯身。",
      "客人先双手握稳咖啡杯，店员确认后再逐步松手；客人将杯子捧至胸前点头致谢，店员微笑回应，背景雨滴持续流动。"]
    for row, action in zip(screenplay_beats, screenplay_actions): row["action"] = action
    if screenplay: p["screenplay"] = screenplay
    story_beats = p.get("story_bible", {}).get("story_beats")
    if isinstance(story_beats, list):
        for row in story_beats:
            if row.get("beat_id") == "SB_01": row["action"] = screenplay_actions[0]
            elif row.get("beat_id") == "SB_02": row["action"] = screenplay_actions[1]
            elif row.get("beat_id") == "SB_03": row["action"] = screenplay_actions[2]
    p["p6_7_review_followup"] = {"five_review_rerun": False, "historical_legacy_diagnostics": "preserved_not_overwritten", "fresh_five_review_required": True, "note": "deterministic fixes do not replace independent story/action/continuity/cinematography/feasibility review"}
    return p

BUILDERS = {"c7_wide_master_camera_refined": build_issue_refined_walk_shot2_c7,
            "4018_full_spatial_handover_refined": build_full_spatial_handover_4018}
