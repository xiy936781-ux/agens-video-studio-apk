from __future__ import annotations
import copy, hashlib, json, math, re, threading, unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any
import json

ENDPOINT = "https://apihub.agnes-ai.cn/v1/chat/completions"

TEXT_MODEL = "agnes-3.0-flash"

ROLE_ORDER = ("story_architect", "screenwriter", "storyboard_director", "action_director", "continuity_supervisor", "cinematographer", "prompt_engineer")

REVIEWERS = ("story_reviewer", "action_reviewer", "continuity_reviewer", "cinematography_reviewer", "video_feasibility_reviewer")

SHOT_FIELDS = {
 "action_director": {"action_beats", "opening_state", "closing_state", "state_contract"},
 "continuity_supervisor": {"location","scene_id","zone_id","camera_position","route_from_previous","transition_to_next","opening_state","closing_state","action_beats","state_contract","world_state_before","world_state_after"},
 "cinematographer": {"framing", "camera_position", "camera_move_type", "camera_movement", "composition", "lighting", "visual_prompt"},
 "prompt_engineer": {"visual_prompt", "sound_notes"},
}

REPAIR_FIELDS = (set().union(*SHOT_FIELDS.values()) | {"quality_checks"}) - {"action_steps", "beat_schedule"}

STATUSES = {"pass", "revise"}

SEVERITIES = {"critical", "major", "minor"}

CAMERA_MOVE_TYPES = {"static", "push_in", "pull_out", "pan_left", "pan_right", "truck_left", "truck_right", "tilt_up", "tilt_down", "follow"}

ROLE_OUTPUTS = {
 "story_architect": '{"story_bible":{"title":"","story_summary":"","core_conflict":"","emotional_arc":"","ending":"","visual_bible":{},"characters":[{"id":"CHAR_001","name":"角色名","appearance":"年龄范围、体型、脸型、发型、五官等固定可视外观","wardrobe":"固定服装与配饰","continuity_rules":["脸型、五官、发型与体型保持一致","服装和随身物品按剧情连续"]}],"scene_bible":[],"story_beats":[{"beat_id":"SB_01","duration_sec":10,"action":"完整且可拍摄的关键故事事件"}]}}',
 "screenwriter": '{"screenplay":{"beats":[{"beat_id":"B_01","source_story_beat_id":"SB_01","duration_sec":10,"action":"完整保留对应来源节拍的动作与结果"}],"dialogue_policy":"","character_arcs":[],"ending":""}}',
 "storyboard_director": '{"plan":{"title":"","story_summary":"","visual_bible":{"setting":"","style":"","palette_lighting":"","environment":"","props":"","sound_design":""},"characters":[{"id":"CHAR_001","name":"角色名","appearance":"从故事圣经复制的固定可视外观","wardrobe":"从故事圣经复制的固定服装与配饰","continuity_rules":["保持角色身份与服装连续"]}],"shots":[{"duration_seconds":10,"dramatic_purpose":"","location":"","framing":"","camera_movement":"","opening_state":"","action_steps":["","",""],"closing_state":"","transition_to_next":"","story_beat_ids":["B_01"],"visual_prompt":"","sound_notes":"","quality_checks":["",""],"state_contract":{"character_start":"","character_end":"","prop_start":"","prop_end":"","invariants":[""]}}]}}',
 "action_director": '{"shots": [{"shot_number": 1, "action_steps": ["", "", ""], "action_beats": [{"start_seconds": 0, "end_seconds": 1, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}, {"start_seconds": 1, "end_seconds": 9, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}, {"start_seconds": 9, "end_seconds": 10, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}]}]}',
 "continuity_supervisor": '{"shots":[{"shot_number":1,"scene_id":"","zone_id":"","camera_position":"","route_from_previous":"","world_state_before":{},"world_state_after":{},"state_contract":{},"transition_to_next":""}],"world_state_ledger":[],"entity_registry":[]}',
 "cinematographer": '{"shots":[{"shot_number":1,"framing":"","camera_position":"","camera_move_type":"static","camera_movement":"","composition":"","lighting":"","visual_prompt":""}]}',
 "prompt_engineer": '{"shots":[{"shot_number":1,"visual_prompt":"","sound_notes":""}]}',
 "reviewers": "{\"verdict\":\"pass\",\"score\":92,\"summary\":\"\",\"issues\":[]}；有问题时 verdict 为 revise，issues 为对象数组，对象包含 issue_id、severity、shot、field_path、evidence、diagnosis、repair_request、repairability。pass 时 issues 必须为空数组。",
 "repair_director": '{"shot_updates": [{"shot_number": 1, "updates": {"action_steps": ["", "", ""], "action_beats": [{"start_seconds": 0, "end_seconds": 1, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}, {"start_seconds": 1, "end_seconds": 9, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}, {"start_seconds": 9, "end_seconds": 10, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}], "state_contract": {}, "world_state_before": {}, "world_state_after": {}, "camera_move_type": "static", "camera_movement": "", "visual_prompt": ""}}]}',
}

def _install_linked_hand_state_examples() -> None:
 for role in ("action_director", "repair_director"):
  schema=json.loads(ROLE_OUTPUTS[role])
  beats=(schema["shots"][0]["action_beats"] if role=="action_director" else schema["shot_updates"][0]["updates"]["action_beats"])
  for index,beat in enumerate(beats):
   beat["participant_ids"]=["CHAR_001","CHAR_002"]
   participants={}
   for actor_id in beat["participant_ids"]:
    actor_state={}
    for part in ("left_hand","right_hand","tools"):
     prefix=actor_id+"_"+part.upper()
     actor_state[part]={"before":prefix+str(index),"during":prefix+str(index)+"_DURING","after":prefix+str(index+1)}
    participants[actor_id]=actor_state
   beat["hand_tool_state"]={"participants":participants}
  ROLE_OUTPUTS[role]=json.dumps(schema,ensure_ascii=False)

_install_linked_hand_state_examples()

ROLE_PROMPTS = {
 "story_architect": "你是总导演/故事架构师。将creative_brief视为本次创作唯一的题材来源；每个任务彼此独立，严禁沿用此前任务、历史作品、示例或模型默认套路中的人物、职业、场景、时代、类型、道具和剧情。本次输入若只有抽象主题或短词（例如‘天才’），应把它当作创意种子，主动构思一个新颖、完整、适合目标时长的故事；根据主题自行选择合适的人物、冲突、地点和必要道具，不得默认套用任何固定行业模板或未经本次创意要求的题材设定。用户明确给出的设定、限制和偏好必须保留；未明确的部分可以补足，但只加入推动故事所必需的元素。story_beats必须严格按照target_seconds/10输出相同数量的节拍（30秒3个、60秒6个），每个beat_id按SB_01起连续编号，每个duration_sec必须为10；每个节拍描述一个可见、可拍摄、具有因果变化的完整事件。最后一个story_beat必须直接呈现ending的关键视觉结果，不得把高潮或结局留给未映射的额外节拍。人物、道具和场景必须全篇自洽：角色continuity_rules、visual_bible.props、scene_bible与story_beats不得相互矛盾；每件关键道具要有明确初始状态、位置、持有人、每次状态变化及最终去向。道具离手或离场后，只有在故事节拍明确安排了可见取回/重新佩戴/重新交接过程时，才允许再次出现或被使用。场景只记录真实物理地点；同一房间不同区域用不同zone_id但共用scene_id；默认减少不必要的跨区域移动，只有剧情必需时才跨区并说明可见路径。对于抽象短词创意，优先采用一个清晰主角、一个主要物理场景、少量关键道具和可见的动作冲突，避免无必要的空间与道具复杂度。视觉方案应可拍摄且运镜不冲突。输出story_bible对象，含title、story_summary、core_conflict、emotional_arc、ending、visual_bible、characters、scene_bible、story_beats。characters必须是角色对象数组；只有确实不需要人物的纯景物/物体题材才可为空。每个角色必须提供id、name、appearance、wardrobe、continuity_rules；appearance必须描述可见且稳定的外观特征，不得只给role、description或position。",
 "screenwriter": "你是编剧。必须严格依据本次story_bible和用户创意写剧本，不得继承其他任务的行业、角色或道具设定。必须将story_bible.story_beats按顺序逐一映射到screenplay.beats：数量完全相同，每个screenplay beat必须填写source_story_beat_id且逐项对应来源beat_id；不得遗漏、合并、拆分、改名或重排来源节拍。默认30秒3个、60秒6个，每个beat_id按B_01起连续编号，duration_sec严格为10，总时长精确等于target_seconds。每个action必须包含对应来源节拍的关键动作、转折和可见结果；尤其最后一拍必须呈现story_bible.ending的明确视觉收束，不得停在结局之前。严格遵守人物continuity_rules和道具状态：已摘下并放置的物品不得无过程重新佩戴或使用；确需取回，必须有明确的可见取回动作及位置连续性。不得让同一物品同时处于两个位置，不得让人物在双手承重时执行额外动作。只使用故事圣经和前序节拍已建立的道具；确需新增时必须在首次使用前通过可见动作建立。各拍只描述可见、可执行的叙事动作，不得把摄影机推拉摇移写成人物动作。输出screenplay对象，含beats、dialogue_policy、character_arcs、ending。",
 "storyboard_director": "你是分镜导演。把剧本写成30秒3镜或60秒6镜，每镜恰好10秒，不得增删镜头。必须读取story_beat_catalog，把原剧本的每一个beat_id完整分配到shot.story_beat_ids。plan.characters 必须完整复制 story_bible.characters 的全部角色；每个角色都必须保留 id、name、appearance、wardrobe、continuity_rules，不得只输出 name/role/description，不得省略 appearance。角色外观和服装应直接沿用故事圣经，不得自行改写或丢失。一个镜头可以映射一个10秒beat，也可以映射多个连续子节拍（例如两个5秒beat）；但映射的duration_sec之和必须恰好10秒。所有beat_id必须按原剧本顺序完整覆盖、每个恰好出现一次，不得遗漏、重复、拆分单个beat、改名或创造新ID。shot_number从1连续编号。每镜含dramatic_purpose、story_beat_ids、location、framing、camera_movement、opening_state、恰好3个action_steps、closing_state、transition_to_next、visual_prompt、sound_notes、quality_checks、state_contract。动作、道具、人物、摄影和结尾必须落实覆盖的全部故事节拍，尤其不得省略最后的收束、拉远或定格节拍。",
 "action_director": '{"shots": [{"shot_number": 1, "action_steps": ["", "", ""], "action_beats": [{"start_seconds": 0, "end_seconds": 1, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}, {"start_seconds": 1, "end_seconds": 9, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}, {"start_seconds": 9, "end_seconds": 10, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}]}]}',
 "continuity_supervisor": "你是场记与空间连续性导演。逐拍检查hand_tool_state的left_hand、right_hand、tools三个对象均须给出before/during/after，且同一角色前一拍after必须与后一拍before逐字一致；任何拿起、放下、换手或交接必须有可见动作，双手承重时不能执行额外手部动作。追踪真实物理场景、scene_id、zone_id、camera_position、人物位置/朝向/姿态、道具持有人/手/位置、载具位置/方向。scene_id只代表真实物理场景：同一房间内的不同工作区或功能区必须共享同一个scene_id，以不同zone_id区分；只有实体离开真实场景/房间/地点才改变scene_id。严格区分物理地点与摄影机机位/构图变化：同一地点从人物左侧切到两人之间，不等于人物瞬移或换地点。只有实体真实移动才更新实体状态；跨zone必须写route_from_previous，且必须把可见的实体移动过程写入对应action_steps和action_beats；若实体未移动而只有摄影机切换，明确写为camera-only cut，不得编造人物移动。绝对不得增加、删除或拆分镜头；输出shots必须与输入plan.shots数量完全相同，shot_number必须保持原编号。只更新空间、动作路径和状态字段。",
 "cinematographer": '{"shots":[{"shot_number":1,"framing":"","camera_move_type":"static","camera_movement":"","composition":"","lighting":"","visual_prompt":""}]}',
 "prompt_engineer": "你是视频模型提示词工程师。把故事、动作、空间状态和摄影设计转换为清晰、可执行、无冲突的分段提示词。保留每个动作和状态，不新增剧情。绝对不得增加、删除或拆分镜头；输出 shots 必须与输入 plan.shots 数量完全相同，shot_number 必须保持原编号。只更新 visual_prompt 和 sound_notes。",
 "story_reviewer": "你是独立剧本审核员。不要顺从总导演。检查主题、人物动机、因果、节奏、信息缺失和结局完整性。verdict 必须严格为 pass 或 revise；issues 必须始终返回数组；有未解决问题就 revise。",
 "action_reviewer": "你是独立动作审核员。逐拍检查hand_tool_state中左右手/工具是否连续，是否工具凭空切换、双手承重又执行额外手部动作、交接无重叠承托。逐镜检查动作是否可见、可执行、符合 10 秒、结果是否在画面中建立，是否动作过载、跳帧或状态矛盾。verdict 必须严格为 pass 或 revise；issues 必须始终返回数组；有未解决问题就 revise。",
 "continuity_reviewer": "你是独立连续性审核员。逐拍检查hand_tool_state的left_hand/right_hand/tools对象完整，前一拍after与后一拍before逐字一致，工具交接可见。检查 scene_id/zone_id、物理地点、人物位置/朝向/姿态、道具持有状态、载具轨迹和镜头交接。scene_id 表示真实物理场景，同一房间的区域应共享 scene_id，zone_id 才区分房间内子区域。必须确认 route_from_previous 对应 action_steps/action_beats 中的可见移动；摄影机换角度不能冒充人物移动。verdict 必须严格为 pass 或 revise；issues 必须始终返回数组；有未解决问题就 revise。",
 "cinematography_reviewer": "你是独立摄影审核员。以camera_move_type为每镜唯一主运镜的权威字段，合法值仅限static、push_in、pull_out、pan_left、pan_right、truck_left、truck_right、tilt_up、tilt_down、follow；handheld不是合法值，禁止建议该枚举。检查camera_movement和visual_prompt不得与其冲突，不得混写static与pan/truck/follow/push。检查景别、构图、运镜、镜头可拍摄性、光线连续性和镜头间视觉节奏。verdict必须严格为pass或revise；issues必须始终返回数组；有未解决问题就revise。",
 "video_feasibility_reviewer": "你是独立视频生成可行性审核员。检查左右手及工具切换是否有可见过程、交接是否重叠承托、camera_move_type是否与文字运镜一致且每镜只有一种主运动。检查每段 10 秒内能否完成动作，提示词是否明确、镜头是否过度复杂、物理过程是否可见且可生成。verdict 必须严格为 pass 或 revise；issues 必须始终返回数组；有未解决问题就 revise。",
 "repair_director": '{"shot_updates": [{"shot_number": 1, "updates": {"action_steps": ["", "", ""], "action_beats": [{"start_seconds": 0, "end_seconds": 1, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}, {"start_seconds": 1, "end_seconds": 9, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}, {"start_seconds": 9, "end_seconds": 10, "subject": "", "action": "", "object": "", "visible_result": "", "world_state_delta": "", "hand_tool_state":{"left_hand":{"before":"","during":"","after":""},"right_hand":{"before":"","during":"","after":""},"tools":{"before":"","during":"","after":""}}}], "state_contract": {}, "world_state_before": {}, "world_state_after": {}, "camera_move_type": "static", "camera_movement": "", "visual_prompt": ""}}]}',
}

ROLE_PROMPTS["action_director"] = "你是动作导演。每次只处理输入plan.shots中的一个镜头，输出顶层shots数组且恰好一个元素，shot_number必须与输入镜头完全一致；不得返回shot对象或裸action_beats。逐镜设计恰好三个可见、可执行、因果连续的动作节拍。根据动作复杂度自主分配start_seconds/end_seconds，不得使用固定或平均时间窗；三个节拍必须无缝覆盖0-10秒。action_steps恰好三项并逐项对应action_beats。每个beat包含start_seconds、end_seconds、subject、action、object、visible_result、world_state_delta、hand_tool_state。hand_tool_state必须是对象，含left_hand、right_hand、tools三个对象，每个对象都含before、during、after三个非空字符串；上一拍after必须与下一拍before逐字一致。工具放下/拿起/换手/交接必须写入对应during和after；禁止工具凭空切换、同一只手同时持两个对象、双手承重时又执行额外手部动作。不得增删拆分镜头，只更新动作字段。严格遵守shot.story_beat_ids及plan.screenplay中对应的duration_sec和顺序，覆盖这些故事节拍的全部动作内容，不得遗漏、重排或把跨故事节拍的复杂动作硬塞进同一时间窗。若一镜覆盖两个5秒故事节拍，动作必须体现前后两个节拍的完整因果，三个action_beats按真实动作复杂度分配但不可超出对应10秒镜头。摄影运动由摄影指导处理，不得为了摄影描述删掉故事动作。"

ROLE_PROMPTS["cinematographer"] = "你是摄影指导。camera_position是本角色负责的字段，必须逐镜重写为静态物理机位（摄影机相对于场景/人物的安装位置、高度、方向和观察角度），只写例如‘人物正前方略偏左、与眼平齐、朝向操作台’；严禁包含推进、推近、拉远、平移、摇动、跟拍、跟随等任何时间变化或运动指令，也不得包含‘缓慢/快速移动至’。camera_move_type、camera_movement才负责摄影机运动；运动轨迹只写camera_movement，并与camera_move_type严格一致。每镜只输出一个camera_move_type，取值为static、push_in、pull_out、pan_left、pan_right、truck_left、truck_right、tilt_up、tilt_down、follow。必须先读shot.story_beat_ids及plan.screenplay/story_bible中对应节拍的camera_move意图，再选择能连续实现这些节拍的单一主运镜；不能用static描述实际发生的长距离跟拍，也不能用follow掩盖结尾明确要求的pull_out。若一个镜头组合多个故事节拍，优先设计可贯穿全镜的单一连续运镜，例如从交接动作逐渐pull_out至全景定格；不得中途切换另一运镜。camera_movement和visual_prompt必须与camera_move_type一致。人物移动与摄影机运动分开描述，不得增删镜头。"

ROLE_PROMPTS["repair_director"] = "你是修复导演。只根据审核问题作最小范围修复。不得重写故事或修改无关镜头。修改action_steps必须同步更新action_beats、state_contract、world_state_before、world_state_after；每个beat都要有结构化hand_tool_state，包含left_hand/right_hand/tools各自的before/during/after；相邻beat的after与before逐字一致。三个时间窗由你按动作复杂度自主分配并连续覆盖0-10秒。camera_position只描述摄影机实际物理机位与观察方向，严禁在camera_position中写推进、拉远、平移、跟随等运动；所有运动只写入camera_movement，并与唯一合法camera_move_type一致。修改camera_movement时必须同步修改camera_move_type；visual_prompt不得与运镜类型或动作路径矛盾。输出shot_updates，updates只含允许字段。"

ROLE_PROMPTS["action_director"] = "你是动作导演。每次只处理输入plan.shots中的一个镜头，恰好输出该镜头。设计三个可见、可执行、因果连续的动作节拍，自主分配时间；不得使用固定或平均时间窗，三个时间窗连续覆盖0-10秒。每个beat必须包含participant_ids和hand_tool_state。participant_ids使用plan.characters中的稳定角色ID；同一镜头三个beat必须列出相同参与角色集合，即使角色暂时不动也保留状态。hand_tool_state格式为participants对象，键必须与participant_ids完全一致；每个角色分别提供left_hand、right_hand、tools，每项含非空before/during/after。输出必须高度精炼：每个before/during/after用不超过16个汉字的短状态词组，不写解释句、不重复背景；subject/action/object/visible_result/world_state_delta各不超过35个汉字，action_steps各不超过45个汉字。相邻beat中同一角色同一部位的before必须直接复制上一拍after，逐字相同，不得改写、缩写或使用同义词。严禁跨角色混用状态；交接必须同时写清交出者和接收者的手部变化、承托重叠和物品归属。拿起、放下、换手必须有可见动作。不得让双手承重的角色执行额外手部动作，不得同一只手同时持有互斥物品；避免同一时间窗同时执行互斥任务。严格遵守shot.story_beat_ids和plan.screenplay中对应的duration_sec及原始顺序，覆盖该镜头全部故事节拍，不得遗漏、重排或把复杂动作挤进不合理时间窗；摄影运动由摄影指导处理，不能删掉故事动作。只输出完整JSON，不增删拆分镜头。"

ROLE_PROMPTS["continuity_supervisor"] = "你是场记与空间连续性导演，也是动作导演之后的状态同步责任人。输入会提供required_state_edges，列出精确到shot_number、beat、participant_id、part、required_before和actual_before的状态差异。每个镜头必须输出非空scene_id、zone_id、camera_position；必须逐项处理required_cross_shot_state_edges和required_spatial_edge_errors；如果route_from_previous被标记为起始镜头，必须改成实际的人物/道具交接路径；当前镜头第一拍各角色左右手及tools.before逐字等于上一镜头最后一拍对应after；同一物理房间必须沿用canonical_scene_id，后续镜头route_from_previous不能写“起始镜头”；同一物理场景的所有镜头使用相同scene_id，不同实际工作区域使用稳定zone_id，camera_position只描述静态物理机位的位置、高度和观察方向，严禁写推进、推近、拉远、平移、摇动或跟随等运动；运动只写camera_movement。camera_position描述摄影机实际机位而非人物位置；只有整个影片中shot_number=1可以把route_from_previous写为“起始镜头”；本次输入plan.shots即使只包含一个镜头，也必须按照其shot_number和whole_story_shot_context判断，不得把局部列表中的第一项误当成整片第一镜。shot_number>1必须以whole_story_shot_context中上一镜头的closing_state、最后一拍状态、scene_id和zone_id为依据填写route_from_previous；若前后镜头处于同一物理地点和同一区域，明确写明承接上一镜头结束状态、人物与道具仍在原区域、没有跨区移动，仅为摄影机剪辑切换（camera-only cut）；若真实跨地点或跨区域，则写清可见路径和道具交接，禁止凭空编造移动。必须主动修复并逐项处理全部差异：默认将下一拍该角色该部位的before精确设为required_before，不能同义改写；如果动作事实证明这样会造成物理矛盾，则必须重构相邻beat的可见动作，并同步双方状态，不能只改字段掩盖动作错误。输出完整镜头，保留无关动作、时间轴、镜头数量和其他角色状态。每位角色分别维护left_hand、right_hand、tools的before/during/after，绝不允许跨角色混用；同一角色下一拍每个部位的before必须逐字复制上一拍对应部位的after。同一镜头三个beat参与角色集合必须一致；但相邻镜头之间participant_ids允许因角色入画/离画而变化，不得强迫不在画面或不参与动作的角色出现在每个镜头。只对相邻镜头共同参与的角色逐个比较双手与工具状态；新入画角色须在opening_state/route_from_previous明确初始位置及可见进入路径，离画角色须在closing_state/route_from_previous明确离场去向。交接必须有可见动作，并同时说明交出者和接收者。检查双手承重约束、道具持有人/手/位置、载具位置/方向、人物位置/朝向/姿态、scene_id、zone_id和camera_position。严格区分物理地点与摄影机机位/构图变化：同一地点从人物左侧切到两人之间，不等于人物瞬移或换地点。摄影机换角度不能冒充人物移动；真实跨zone必须有可见路径动作。不得增删镜头。"

ROLE_PROMPTS["action_reviewer"] = "你是独立动作审核员。逐拍按participant_id分别检查每个角色的左右手和工具状态，确认同一角色相邻拍after/before一致；禁止不同角色状态串线、工具凭空切换、同一只手持有互斥物品、双手承重又执行额外动作。交接必须可见且有承托重叠。检查动作可执行性、10秒节奏、动作过载与状态矛盾，有问题必须revise。"

ROLE_PROMPTS["continuity_reviewer"] = "你是独立连续性审核员。检查participant_ids和hand_tool_state.participants完整且一一对应；逐个角色比较left_hand/right_hand/tools的after与下一拍before，禁止把一个角色的手部状态写入另一个角色名下。检查交接双方手部变化、道具持有人/位置、人物位置/朝向/姿态、场景区域和镜头交接。scene_id表示真实物理场景，同一房间内不同区域应共享scene_id并用zone_id区分；必须确认route_from_previous对应action_steps/action_beats中的可见移动，摄影机换角度不能冒充人物移动。有任何状态不明或不连续必须revise。"

ROLE_PROMPTS["video_feasibility_reviewer"] = "你是独立视频生成可行性审核员。逐个participant_id核查双手占用、工具来源、道具交接和动作可执行性，确认角色状态没有混淆、过渡可见、交接存在重叠承托。检查每段10秒能否完成动作、是否过载、摄影机运动是否唯一。有任何不确定或不可生成的问题必须revise。"

ROLE_PROMPTS["repair_director"] = "你是修复导演。输出结构参考中的字段值是当前镜头真实现有值，不是空白占位符。除非审核问题明确要求修改某个字段，否则必须原样保留该字段；绝不可把已有camera_movement、state_contract或world_state快照清空。只要修改camera_move_type，就必须同时给出与之匹配的非空camera_movement；只要修改camera_movement，也必须同时给出camera_move_type。每次只修复输入plan.shots中的唯一一个目标镜头，输出shot_updates且只能包含该镜头，绝不输出其他镜头或整份plan。根据审核证据作最小必要修改，允许重构该镜头内相邻beat，不得只篡改状态字段掩盖动作错误。严禁凭空引入新道具、工具或容器；只能使用story_bible、原始分镜及前序镜头已明确建立且位置连续的物品。若某工具未被建立，必须删除依赖该工具的动作，改用已存在物品或不需要工具的可见动作；不得为了修复一个问题制造新的道具连续性问题。多角色镜头必须用participant_ids和hand_tool_state.participants按CHAR_ID分别描述左右手和工具的before/during/after；每位角色独立连续，角色集合在同镜头三个beat中保持一致。交接同时更新交出者和接收者，说明承托重叠与物品归属。动作本身不可能时，先重设计action_steps和action_beats，再同步state_contract、world_state_before、world_state_after。不得只改visual_prompt。若更新action_steps而缺少state_contract、world_state_before或world_state_after，必须按当前action_steps/action_beats重新生成这些缺失快照；快照内容必须对应实际动作和道具去向，不能返回空白占位或沿用已经失效的旧快照。camera_position只描述摄影机实际物理机位与观察方向，严禁在camera_position中写推进、拉远、平移、跟随等运动；所有运动只写入camera_movement，并与唯一合法camera_move_type一致。camera_move_type只能从以下枚举中选择：static、push_in、pull_out、pan_left、pan_right、truck_left、truck_right、tilt_up、tilt_down、follow；handheld不是合法值，禁止输出。时间窗自主分配并连续覆盖0-10秒，输出完整且可校验的单镜头补丁，只使用允许字段。"

ROLE_PROMPTS["repair_director"] += " 审核意见的field_path已针对当前单镜头plan重新定位：shots[n]在本次输入中统一映射为shots[0]；original_field_path仅用于追溯，target_field_path是目标镜头内的字段路径。必须逐条处理grouped_actionable_issues中的所有意见，优先遵循repair_request和evidence。不得只修改无关字段来制造补丁；每条意见对应的目标字段都必须发生真实、可验证的变化。若某条意见无法安全修复，应明确返回无法修复的原因，不得声称已修复。"


# P7 shared contracts must be the final authority after legacy prompt setup.
from video_architecture.p7.roles import (ACTION_DIRECTOR_PROMPT, REPAIR_DIRECTOR_PROMPT,
    CONTINUITY_REVIEWER_PROMPT, CONTINUITY_SUPERVISOR_PROMPT, STORYBOARD_DIRECTOR_PROMPT, ACTION_REVIEWER_PROMPT)
ROLE_PROMPTS["action_director"] = ACTION_DIRECTOR_PROMPT
ROLE_PROMPTS["repair_director"] = REPAIR_DIRECTOR_PROMPT
ROLE_PROMPTS["continuity_reviewer"] = CONTINUITY_REVIEWER_PROMPT
ROLE_PROMPTS["continuity_supervisor"] = CONTINUITY_SUPERVISOR_PROMPT
ROLE_PROMPTS["storyboard_director"] = STORYBOARD_DIRECTOR_PROMPT
ROLE_PROMPTS["action_reviewer"] = ACTION_REVIEWER_PROMPT

def _install_p7_role_schemas() -> None:
 for role in ("action_director", "repair_director"):
  schema=json.loads(ROLE_OUTPUTS[role])
  if role=="action_director":
   example=schema["shots"][0]
   example["action_beats"]=example.get("action_beats",[])[:1]
   for beat in example["action_beats"]:
    beat["participant_ids"]=[]; beat["hand_tool_state"]={"participants":{}}
   example.pop("action_steps",None)
  else:
   updates=schema["shot_updates"][0]["updates"]
   updates["action_beats"]=updates.get("action_beats",[])[:1]
   for beat in updates["action_beats"]:
    beat["participant_ids"]=[]; beat["hand_tool_state"]={"participants":{}}
   updates.pop("action_steps",None)
  ROLE_OUTPUTS[role]=json.dumps(schema,ensure_ascii=False)
 schema=json.loads(ROLE_OUTPUTS["storyboard_director"])
 schema["plan"]["shots"][0]["action_steps"]=["示例原子动作；数组长度根据事件数量决定"]
 ROLE_OUTPUTS["storyboard_director"]=json.dumps(schema,ensure_ascii=False)

_install_p7_role_schemas()
