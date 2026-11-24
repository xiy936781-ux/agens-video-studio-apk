# P6.2 生产影子接入候选补丁审查

日期：2026-11-21（Asia/Shanghai）  
状态：**补丁生成、隔离应用测试与审查通过；未部署**

## 接入设计

- 新增独立配置项 `ai_director_p6_2_shadow_enabled`，默认缺省为关闭；GET/POST `/api/config` 均回读该字段，POST 对其执行严格 Boolean 校验并持久化。
- P5 保持父级 kill switch。P5 为 false 时，P6、P6.1、P6.2 观察链全部不执行。
- P6.2 开启时，执行并分别记录 `p6`、`p6_1`、`p6_2` 三个 profile。P6.1 作为 P6.2 的固定对照基线，即使独立 P6.1 开关关闭也会为 P6.2 样本运行；不会改变 P6.1 开关本身的存储值。
- P6 / P6.1 / P6.2 的 import、validator、observer 与 sink 写入均保持独立异常隔离；影子结果不参与五审、方案签发、任务创建或交付决策。
- Sink 仅扩展允许 profile 到 `p6_2`，其余隐私过滤、字段白名单、事件大小限制、日志轮转、0600 权限与 fail-open 约束不变。
- 三个事件使用相同源计划哈希，并通过 profile 前缀重新散列 event_id，避免同源事件 ID 冲突。

## 验证

- 在临时目录复制当前 `server.py` 和 `shadow_sink.py`，用候选补丁实际应用；临时副本 `server.py` AST 解析成功。
- `patch --dry-run -p1` 对生产当前版本成功，目标仅两个文件：`server.py` 与候选目录 `shadow_sink.py`。
- P6.2 接入专项测试：4/4 通过，其中验证 P5 父开关、P6.1 对照语义、API GET/POST Boolean 持久化、三路 profile 的独立事件 ID/相同源计划哈希/日志 0600。
- P6.2 适配器专项测试：8/8 通过。
- 候选目录完整回归：133 项通过，1 项历史用例按原设计跳过。
- 五个真实历史任务的 P6.1/P6.2 离线配对结果已单独报告：最新生产形态任务的 P1 从阻断转为通过；两条木工任务仍阻断；两条既有咖啡店样本继续通过。

## 当前生产状态（只读核验）

- 配置：P5=true、P6=true、P6.1=true、P6.2=false。
- `server.py` SHA-256：`3fe37a9df55080ec1a015f2e8eb4e745c06f31ba73095361c54bd60bd420278c`。
- `shadow_sink.py` SHA-256：`90c9f6da5f29561d0079d4c45e3f4c750279aa447aea665f42c269fa444e60f0`。
- `data/jobs.json` SHA-256：`6e8b8110372aa7ae15ed3ad3ba5718ae881297f486fe96ee91d156e3198d5431`，共 42 项。
- 影子日志：4 行，SHA-256 `f785c56291346b52022bf59cd4b58a1f0dc6be89caf86ff1e5fdb4fbb58e2b81`，权限 `0600`；未出现 `p6_2` profile。
- 服务 PID `19704`；首页 HTTP 200；未授权任务 API HTTP 401。
- 本步骤未修改生产代码、配置、任务文件或影子日志；未重启服务；模型、视觉、视频调用均为 0。

## 文件与待决事项

- `P6_2_PRODUCTION_SHADOW_INTEGRATION.patch`：生产接入 unified diff。
- `build_p6_2_production_patch.py`：从当前生产基线确定性重建补丁。
- `tests/test_p6_2_production_wiring.py`：补丁临时应用和接线测试。
- `P6_2_PRODUCTION_SHADOW_INTEGRATION.md`：本审查报告。

**结论：技术补丁和隔离验证已完成，但生产尚未变更。启用需要把补丁应用到生产 `server.py` / `shadow_sink.py`、备份、做语法和服务回归、重启视频工作台并通过 `/api/config` 明确启用 P6.2；这属于生产变更，应单独取得授权。**

## Deployment completion (2026-11-21)

The reviewed patch was subsequently applied under explicit approval. The video-workbench service was restarted as PID `27379`; `ai_director_p6_2_shadow_enabled=true` was set via the authenticated config API and verified by GET. P5/P6/P6.1/P6.2 all read true. No director or video task was created, and the shadow log remains at four rows awaiting the next natural task. See `P6_2_PRODUCTION_DEPLOYMENT.md` for complete verification and backup details.
