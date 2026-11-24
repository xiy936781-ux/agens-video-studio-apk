# P6.2 候选修复报告

日期：2026-11-21（Asia/Shanghai）
状态：**候选实现与离线验证完成；未部署生产**

## 根因与修复范围

1. 生产 Story Bible 的 `scene_bible[].zones` 是字符串数组，例如“吧台操作区”“入口处磨砂玻璃门”；P6.1 只读取含 `zone_id` 的对象，导致有效区域被误报为 `legacy.zone_missing`。P6.2 允许字符串区域通过镜头 location/action/object 的文本证据唯一绑定到计划明确提供的 `zone_id`。
2. 动作 `object` 字段可能引用角色简称。P6.2 仅在简称是已注册角色名称/别名的后缀、该角色 ID 出现在当前动作 `participant_ids`（或手部参与者表）中、且没有同名已注册道具时才按角色引用处理。

## 安全边界

- 未修改 P6、P6.1、`server.py`、生产 `shadow_sink.py`、配置或任务数据库。
- 未新增生产开关、生产观察器接线或 MCP。
- 未重启视频工作台或其他服务。
- 未创建导演任务；provider / vision / video 调用均为 0。
- 未修改任何历史任务文件或计划。
- 区域映射只作为镜头来源元数据保存；不把镜头地点切换直接写成角色瞬移，避免破坏原有世界状态时间线约束。

## 保守规则

- 已登记实体/道具优先于角色简称。
- 未注册具体物体仍为阻断项。
- 缺少角色参与者 ID 证据时，简称仍为阻断项。
- 字符串区域无法绑定时保持未解析；出现多个 `zone_id` 等分匹配时产生 `legacy.zone_binding_ambiguous` 并阻断。
- 历史计划中字符串区域完全没有足够匹配线索时只保留未解析诊断，不新增阻断，保持既有通过结果；这不代表其区域已经被解析。
- 原有对象形式 `zones` 结构继续支持。

## 验证结果

- P6.2 专项测试：**8/8 通过**。
- 候选目录完整回归：**129 项通过，1 项历史用例跳过**。
- 五条历史任务配对回放：
  - 两条木工任务：P6.1/P6.2 均阻断，既有物理/映射问题保留。
  - 两条较早咖啡店任务：P6.1/P6.2 均通过，没有回归。
  - 最新真实生产样本 `dee895fe2ecb4c85b07a58f2bca5127f`：P6.1 阻断，P6.2 的 P0/P1 通过；角色简称识别与字符串区域绑定两个阻断消失。
- 五条源任务文件及计划 SHA-256 前后完全一致。
- 无 provider / vision / video 调用，无新增视频任务。

## 生产完整性核验

- `server.py` SHA-256：`3fe37a9df55080ec1a015f2e8eb4e745c06f31ba73095361c54bd60bd420278c`（与此前快照一致）。
- `shadow_sink.py` SHA-256：`90c9f6da5f29561d0079d4c45e3f4c750279aa447aea665f42c269fa444e60f0`（与此前快照一致）。
- `data/jobs.json` SHA-256：`6e8b8110372aa7ae15ed3ad3ba5718ae881297f486fe96ee91d156e3198d5431`（与此前快照一致），仍为 42 项。
- 服务 PID `19704`；首页 HTTP 200；未授权 `/api/jobs/list` HTTP 401。

## 文件

- `legacy_adapter_p6_2.py`：隔离映射适配器。
- `offline_pipeline_p6_2.py`：隔离离线验证流水线。
- `tests/test_p6_2_adapter_enhancement.py`：8 项新增测试。
- `replay_p6_2_adapter.py`：五任务只读回放脚本。
- `replays/P6_1_VS_P6_2_REPLAY_REPORT.md` 与 JSON：配对结果与哈希证据。

**结论：P6.2 候选修复通过当前离线测试，但尚未获得生产影子运行证据；不应自动启用或替换 P6.1。**

## Subsequent production deployment (2026-11-21)

P6.2 was subsequently deployed and enabled under a separate explicit approval. See `P6_2_PRODUCTION_DEPLOYMENT.md` and `P6_2_PRODUCTION_DEPLOYMENT.json` for the verified deployment state. The candidate-only testing and replay results above remain valid; they describe development validation before deployment.
