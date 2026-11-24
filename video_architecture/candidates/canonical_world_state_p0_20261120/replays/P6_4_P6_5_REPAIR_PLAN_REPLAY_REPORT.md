# P6.4 → P6.5 六任务离线修复提案回放

- 模式：离线只读；基于原始任务的 P6.4 诊断生成字段级提案。
- 自动应用/修复：**0**；任务写入、方案写入、Provider/Vision/Video 调用：**全部 0**。
- 六条源任务与原方案均未变化：**True**。

| 任务 | P6.4 | P6.4 阻断 | P6.5 提案数 | 提案校验 |
|---|---|---|---:|---|
| `972ea1d2…` | pass | 无 | 0 | pass |
| `3f29a353…` | pass | 无 | 0 | pass |
| `f68b9850…` | pass | 无 | 0 | pass |
| `4018cfff…` | blocked | continuity.prop_pickup_without_visible_contact | 1 | pass |
| `dee895fe…` | pass | 无 | 0 | pass |
| `c7b6d84f…` | blocked | continuity.cross_zone_move_not_visible | 1 | pass |

## 关键修复提案

**真实失败样本 c7b6d84f…：** 为 shot 3 提出补充入口→吧台的可见走位，并将联动范围限制在 `action_beats`、`action_steps`、`beat_schedule`、`visual_prompt`、`opening_state`、`route_from_previous`、`world_state_before.CHAR_001` 与状态契约。导演必须自行决定具体路径和时间预算；提案不编造可执行动作或秒数。

**隐式取杯样本 4018cfff…：** 为 shot 1 / beat 3 提出补充可见取杯动作、接触结果和世界状态变化，并核对手部状态；不凭空指定杯子来源。

## 人工示范验证（只在内存副本）

- 结果：**pass**；P0=pass、P1=pass、P2=not_requested、P3=not_applicable_no_tool_use、P4=pass。
- 说明：该示范是为验证接口而手工编写的测试数据，不是对用户真实镜头的擅自修复建议；其中时间分配仅用于离线测试。P2 无需触发映射修复；P3 因无工具动作而不适用。
- 原任务文件与原方案均保持未变；沙盒副本没有写回任务目录。

## 安全与回滚

- 每份提案绑定源计划 SHA-256 和原任务文件 SHA-256。
- 校验器从源计划重新运行 P6.4，核对诊断证据并重新计算字段白名单；篡改范围或伪造证据会失败。
- 语义等价状态只给出精确值预览，仍需人工批准；无自动应用接口。
- 源哈希变化、超出字段范围、新增阻断、时间重叠/越界或物理状态冲突时，丢弃候选副本并保留源计划。
- P6.5 只生成修复方案，不签发视频凭据，也不代替五审。

完整结构化回放：`replays/p6_4_p6_5_repair_plan_replay_20261121.json`
