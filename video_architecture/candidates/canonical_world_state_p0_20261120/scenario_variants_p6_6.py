"""P6.6 offline-only competing repair scenarios for two observed blockers."""
from __future__ import annotations
import copy

P3_POLICY = {"schema_version": 1, "require_reachability": True, "require_tool_path": True, "require_timing": False}

def _hand_state():
    hand = {"before": "自然垂放空手", "during": "自然摆臂行走", "after": "自然垂放空手"}
    tools = {"before": "无工具", "during": "无工具", "after": "无工具"}
    hand["before"] = "自然下垂"; tools["before"] = "无"
    return {"participants": {"CHAR_001": {"left_hand": copy.deepcopy(hand), "right_hand": copy.deepcopy(hand), "tools": copy.deepcopy(tools)}}}

def build_walk_in_shot3(plan):
    p = copy.deepcopy(plan); s2, s3 = p["shots"][1], p["shots"][2]
    s2["zone_id"] = "ZONE_COUNTER"; s3["zone_id"] = "ZONE_COUNTER"
    s3["route_from_previous"] = "CHAR_001从入口区域（ZONE_ENTRY）沿店内通道走到吧台前方等候位置（ZONE_COUNTER），在本镜头内完成步行到达后再接取咖啡杯。"
    s3["opening_state"] = "客人（CHAR_001）从入口区域（ZONE_ENTRY）沿通道走向吧台前方等候位置；店员（CHAR_002）在吧台内侧持杯等待。"
    s3["world_state_before"]["CHAR_001"] = "位于入口区域（ZONE_ENTRY），双手自然下垂空手，面向吧台。"
    s3["state_contract"]["character_start"] = "CHAR_001从入口区域（ZONE_ENTRY）开始本镜头走位，尚未到达吧台前方等候位置。"
    s3["state_contract"]["cut_in_anchor"] = "CHAR_001位于入口区域（ZONE_ENTRY），店员在吧台内侧持杯等待。"
    move = {"start_seconds": 0, "end_seconds": 3, "subject": "避雨客人（CHAR_001）", "action": "从入口区域（ZONE_ENTRY）沿店内通道走到吧台前方等候位置（ZONE_COUNTER）并停步", "object": "无", "visible_result": "CHAR_001从入口走到吧台前方并停步，双手仍为空", "world_state_delta": "CHAR_001从ZONE_ENTRY移动至ZONE_COUNTER前方等待位置", "participant_ids": ["CHAR_001"], "hand_tool_state": _hand_state()}
    s3["action_beats"] = [move] + [copy.deepcopy(x) for x in s3["action_beats"]]
    for beat, (start, end) in zip(s3["action_beats"][1:], [(3, 5), (5, 7), (7, 10)]): beat["start_seconds"], beat["end_seconds"] = start, end
    s3["action_steps"] = ["客人（CHAR_001）从入口沿店内通道走到吧台前方等候位置并停步。", "客人伸手接杯，店员松手完成交接。", "客人捧杯至胸前，热气清晰升起。", "客人点头致谢，店员回应平静微笑。"]
    s3["beat_schedule"] = [{"start_seconds": a, "end_seconds": b, "action": t} for (a, b), t in zip([(0, 3), (3, 5), (5, 7), (7, 10)], s3["action_steps"])]
    s3["visual_prompt"] = "离线方案A。0-3秒：客人从入口区域（ZONE_ENTRY）沿通道走到吧台前方等候位置（ZONE_COUNTER）并停步；3-5秒：客人接住店员递出的咖啡杯并完成交接；5-7秒：客人把杯子捧至胸前；7-10秒：客人点头致谢。"
    return p

def build_walk_in_shot2(plan):
    p = copy.deepcopy(plan); s2, s3 = p["shots"][1], p["shots"][2]
    s2["zone_id"] = "ZONE_COUNTER"; s3["zone_id"] = "ZONE_COUNTER"
    s2["route_from_previous"] = "CHAR_001从入口区域（ZONE_ENTRY）沿店内通道走向吧台前方（ZONE_COUNTER），在本镜头0-3秒步行到达并停步。"
    s2["opening_state"] = "客人（CHAR_001）刚从入口区域（ZONE_ENTRY）进入画面，沿通道走向吧台；店员（CHAR_002）已在吧台内侧持着热咖啡杯等待。"
    s2["closing_state"] = "客人（CHAR_001）已走到吧台前方等候位置并停步；店员将咖啡杯递至吧台边缘交接区等待接取。"
    s2["framing"] = "中远景双人全景，入口通道与吧台同时入画"
    s2["camera_position"] = "位于店内侧后方可同时看到入口通道和吧台交接区的位置，固定机位，保持入口至吧台的完整走位路径无遮挡。"
    s2["camera_movement"] = "摄影机保持固定，完整记录客人由入口走向吧台的连续动作。"
    s2["composition"] = "画面同时包含入口通道、客人行走路径、吧台和店员；人物移动方向清楚，吧台交接区位于画面右侧。"
    s2["world_state_before"]["CHAR_001"] = "位于入口区域（ZONE_ENTRY），双手自然垂放空手，沿通道走向吧台。"
    s2["world_state_after"]["CHAR_001"] = "位于吧台前方等候位置（ZONE_COUNTER），双手自然垂放空手，停步等待接取咖啡。"
    s2["state_contract"]["character_start"] = "CHAR_001位于入口区域（ZONE_ENTRY），尚未走到吧台。"
    s2["state_contract"]["character_end"] = "CHAR_001走到吧台前方等候位置（ZONE_COUNTER），双手空手停步。"
    s2["state_contract"]["cut_in_anchor"] = "CHAR_001刚进入店内并位于入口通道；CHAR_002在吧台内侧持有PROP_CUP。"
    s2["continuity_from_previous"] = "承接shot1：客人刚从磨砂玻璃门进入店内，起始位于入口区域，尚未到达吧台。"
    s2["action_steps"] = ["0-3秒：客人（CHAR_001）从入口区域（ZONE_ENTRY）沿店内通道走到吧台前方等候位置（ZONE_COUNTER）并停步。", "3-4秒：店员（CHAR_002）身体微微前倾，双手稳定端杯。", "4-8秒：店员将咖啡杯（PROP_CUP）向前递出，移至吧台边缘交接区。", "8-10秒：店员保持递杯姿势等待客人接取。"]
    s2["beat_schedule"] = [{"start_seconds": a, "end_seconds": b, "action": t} for (a, b), t in zip([(0, 3), (3, 4), (4, 8), (8, 10)], s2["action_steps"])]
    walk = {"start_seconds": 0, "end_seconds": 3, "subject": "避雨客人（CHAR_001）", "action": "从入口区域（ZONE_ENTRY）沿店内通道步行到吧台前方等候位置（ZONE_COUNTER）并停步", "object": "无", "visible_result": "CHAR_001由入口连续步行到吧台前方，停步时双手仍为空", "world_state_delta": "CHAR_001由ZONE_ENTRY移动至ZONE_COUNTER，站在等候位置前方", "participant_ids": ["CHAR_001"], "hand_tool_state": _hand_state()}
    old = [copy.deepcopy(x) for x in s2["action_beats"]]
    for beat, (start, end) in zip(old, [(3, 4), (4, 8), (8, 10)]): beat["start_seconds"], beat["end_seconds"] = start, end
    s2["action_beats"] = [walk] + old
    s2["visual_prompt"] = "宽幅固定中远景，同时呈现入口、通道和吧台。0-3秒：客人（CHAR_001）从入口区沿通道连续走到吧台前并停步，整个行走过程无遮挡且完整可见；店员在吧台内侧持热咖啡杯等待。3-4秒：店员前倾准备递杯；4-8秒：店员递出咖啡杯到吧台边缘；8-10秒：保持递杯姿势等待接取。"
    s3["route_from_previous"] = "承接shot2结束状态：CHAR_001已在吧台前方等候位置停步，CHAR_002在吧台内侧将PROP_CUP递至边缘交接区，等待客人接取。"
    s3["opening_state"] = "客人（CHAR_001）已站在吧台前方等候位置，双手空手；店员（CHAR_002）将咖啡杯递在交接区。"
    s3["world_state_before"]["CHAR_001"] = "位于吧台前方等候位置（ZONE_COUNTER），双手自然下垂空手，面向店员。"
    s3["state_contract"]["character_start"] = "CHAR_001已在吧台前方等候位置，双手空手，等待接杯。"
    s3["state_contract"]["cut_in_anchor"] = "CHAR_001在吧台前方等候位置停步，CHAR_002已将PROP_CUP递至吧台边缘。"
    s3["continuity_from_previous"] = "承接shot2：客人已从入口走到吧台前方并停步，店员已递出咖啡杯。"
    s3["visual_prompt"] = "吧台中景。客人已站在吧台前方，双手空手；店员在吧台内侧递出咖啡杯。0-3秒客人接杯并与店员完成交接；3-7秒客人将咖啡杯捧至胸前；7-10秒客人点头致谢，店员回应微笑。"
    return p

def build_pickup_in_shot2(plan):
    p = copy.deepcopy(plan); s1, s2 = p["shots"][0], p["shots"][1]
    b = s1["action_beats"][2]; st = b["hand_tool_state"]["participants"]["CHAR_002"]
    for hand in ("left_hand", "right_hand"): st[hand] = {"before": "自然垂放身侧", "during": "自然垂放身侧", "after": "自然垂放身侧"}
    st["tools"] = {"before": "无手持物品", "during": "双手空手，咖啡杯静置在吧台木质托盘中", "after": "双手空手，咖啡杯静置在吧台木质托盘中"}
    s1["world_state_after"]["CHAR_002"] = {"left_hand": "自然垂放身侧", "right_hand": "自然垂放身侧", "tools": "双手空手，白色圆点咖啡杯静置在吧台木质托盘中"}
    s1["closing_state"] = "客人进入并站定，店员双手自然垂放；白色圆点咖啡杯静置在吧台木质托盘中。"
    s2["opening_state"] = "店员站在吧台后，双手空手靠近木质托盘；白色圆点咖啡杯静置在托盘中，尚未被拿起。"
    s2["world_state_before"]["CHAR_002"] = {"left_hand": "自然垂放身侧", "right_hand": "自然垂放身侧", "tools": "双手空手，白色圆点咖啡杯静置在吧台木质托盘中"}
    beat = s2["action_beats"][0]; hs = beat["hand_tool_state"]["participants"]["CHAR_002"]
    for hand in ("left_hand", "right_hand"): hs[hand]["before"] = "自然垂放身侧"
    hs["tools"]["before"] = "双手空手，咖啡杯静置在吧台木质托盘中"
    s2["visual_prompt"] = "固定近景。0-3秒：白色圆点咖啡杯静置在吧台木质托盘中，店员双手空手；店员伸出双手，分别托住杯底和杯身，清晰地将咖啡杯从托盘中端起，杯底离开托盘后稳定悬空，热气升腾。3-8秒：店员绕过吧台向客人递出咖啡杯；8-10秒：咖啡杯递到客人胸前，双方手指保持自然接触准备交接。"
    s2["action_steps"][0] = "店员（CHAR_002）先以空手接近托盘，再双手托起白色圆点咖啡杯，从吧台木质托盘上平稳端起。"
    s2["beat_schedule"][0]["action"] = s2["action_steps"][0]
    beat["action"] = "店员（CHAR_002）双手从空手状态伸向托盘，分别托住杯底与杯身，将白色圆点咖啡杯从木质托盘上平稳端起。"
    beat["visible_result"] = "双手与杯底、杯身产生清晰接触；咖啡杯完全离开托盘，稳定悬空。"
    beat["world_state_delta"] = "CHAR_002由双手空手变为双手托杯；PROP_CUP由托盘承托变为店员双手持有。"
    for hand, state in (("left_hand", "托住杯底左侧"), ("right_hand", "托住杯身右侧")):
        hs[hand]["during"] = state; hs[hand]["after"] = state
    hs["tools"]["during"] = "双手端起咖啡杯脱离托盘"; hs["tools"]["after"] = "双手托举咖啡杯悬空"
    return p

def build_pickup_in_shot1(plan):
    p = copy.deepcopy(plan); s1, s2 = p["shots"][0], p["shots"][1]
    beat = s1["action_beats"][2]; beat["subject"] = "客人（CHAR_001）与店员（CHAR_002）"
    beat["action"] = "客人站定并抬头注视吧台；同时，店员（CHAR_002）从吧台木质托盘中双手拿起白色圆点咖啡杯（PROP_002），清晰托住杯底与杯身。"
    beat["object"] = "白色圆点咖啡杯（PROP_002）"
    beat["visible_result"] = "客人平静注视吧台；店员双手接触咖啡杯并将杯子从托盘上端起，杯底离开托盘，热气上升。"
    beat["world_state_delta"] = "客人进入状态；咖啡杯从托盘承托变为由店员双手持有。"
    s1["action_steps"][2] = "客人站定并抬头注视吧台；店员同时从木质托盘中双手拿起咖啡杯。"
    s1["beat_schedule"][2]["action"] = s1["action_steps"][2]
    s1["visual_prompt"] = "固定中景。7-10秒：客人进入店内并站定，店员在吧台后伸手从木质托盘中拿起白色圆点咖啡杯（PROP_002），分别托住杯底与杯身，清楚展示杯子离开托盘并被双手稳定持有的过程。"
    s1["closing_state"] = "客人进入并站定；店员已经从木质托盘中拿起咖啡杯，双手稳定托杯。"
    s1["world_state_after"]["CHAR_002"]["tools"] = "双手托举咖啡杯悬空"
    s1["action_beats"][2]["hand_tool_state"]["participants"]["CHAR_002"]["tools"]["during"] = "双手托举咖啡杯悬空"
    s1["action_beats"][2]["hand_tool_state"]["participants"]["CHAR_002"]["tools"]["after"] = "双手托举咖啡杯悬空"
    s2["opening_state"] = "店员已双手托住白色圆点咖啡杯，杯子离开木质托盘并稳定悬空，准备递给客人。"
    s2["world_state_before"]["CHAR_002"] = {"left_hand": "托住杯底左侧", "right_hand": "托住杯身右侧", "tools": "双手托举咖啡杯悬空"}
    b2 = s2["action_beats"][0]
    b2["action"] = "店员双手继续托稳已端起的白色圆点咖啡杯，调整支撑位置后准备向客人递出。"
    b2["visible_result"] = "咖啡杯保持离开托盘并由店员双手稳定承托。"
    b2["world_state_delta"] = "店员保持双手持杯，咖啡杯稳定悬空并准备递出。"
    for hand, state in (("left_hand", "托住杯底左侧"), ("right_hand", "托住杯身右侧")): b2["hand_tool_state"]["participants"]["CHAR_002"][hand]["before"] = state
    b2["hand_tool_state"]["participants"]["CHAR_002"]["tools"]["before"] = "双手托举咖啡杯悬空"
    s2["action_steps"][0] = "店员双手继续托稳已端起的咖啡杯，调整支撑位置并准备递出。"
    s2["beat_schedule"][0]["action"] = s2["action_steps"][0]
    s2["visual_prompt"] = "近景。0-3秒：店员已双手托稳离开托盘的白色圆点咖啡杯，调整支撑位置，杯底与杯身接触明确；3-8秒：店员绕过吧台向客人递出咖啡杯；8-10秒：咖啡杯递到客人胸前，双方准备交接。"
    return p

VARIANTS = {"walk_shot3": build_walk_in_shot3, "walk_shot2_wide_master": build_walk_in_shot2, "pickup_shot2_explicit": build_pickup_in_shot2, "pickup_shot1_explicit": build_pickup_in_shot1}
