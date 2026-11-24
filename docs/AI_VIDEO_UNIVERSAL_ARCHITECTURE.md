# AI 视频工作台：通用导演与制作架构（目标版）

- 文档版本：1.0
- 状态：架构基线 / 待分阶段实现
- 适用范围：不同题材、不同视频模型、不同片长、不同画幅与不同制作流程
- 设计原则：创意变化不触发代码改动；模型变化不改故事规则；质量门禁不能被修复流程绕过

## 1. 核心目标

把当前以多角色提示词串联的 AI Director，升级为一个数据驱动、模型无关、题材无关、可恢复、可审计的视频制作系统。

系统必须做到：

1. 用户只提供创意、约束、素材和制作偏好，不需要人工指定导演内部工作步骤。
2. 所有题材使用同一套核心数据模型与流程；行业、风格、类型只作为可选的创作策略包，不得成为默认硬编码。
3. 视频模型能力通过注册表和适配器声明，不写死在故事架构、编剧或分镜逻辑中。
4. 所有角色共享同一个规范化项目模型（Canonical Project Model），不各自维护互不兼容的字段定义。
5. AI 负责创作与语义判断；确定性引擎负责结构、时间、空间、状态、权限、预算和交付不变量。
6. 修复必须引用审核问题、作用于明确字段，并通过差异、依赖与回归验证；无变化不能称为修复。
7. 生成阶段以镜头/片段为独立执行单元，逐段质检通过才允许继续，全部通过才允许合并。
8. 每个阶段可检查点续跑、幂等重试、追踪成本与模型调用，不重复执行已经确认成功的阶段。

## 2. 总体架构

```text
┌──────────────────────────── 用户入口 / 项目工作区 ───────────────────────────┐
│ 创意、参考素材、角色约束、片长、画幅、语言、风格、视频模型、预算与授权           │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 ▼
┌──────────────────────────── 项目与策略解析层 ────────────────────────────────┐
│ Creative Brief Parser │ Constraint Resolver │ Capability Registry          │
│ 创意意图 / 硬约束 / 软偏好 / 时长配置 / 模型能力 / 成本边界                    │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 ▼
┌──────────────────────────── 创意与叙事设计层 ────────────────────────────────┐
│ Story Architect → Screenwriter → Narrative Planner → Storyboard Planner     │
│ 主题、人物、冲突、场景、道具、因果、节拍、时长分配、镜头覆盖                    │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 ▼
┌──────────────────────────── 视听导演设计层 ─────────────────────────────────┐
│ Action Director │ Continuity Director │ Cinematographer │ Sound Director    │
│ 动作 / 人体工学 / 道具状态 / 空间几何 / 景别 / 运镜 / 光线 / 声音               │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 ▼
┌──────────────────────────── 规范化项目模型 ─────────────────────────────────┐
│ Project → Sequence → Scene → Shot → Beat → Action                           │
│ Character / Prop / Location / Camera / Audio / Asset / State / Provenance    │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 ▼
┌──────────────────────────── 确定性验证引擎 ─────────────────────────────────┐
│ Schema │ Timeline │ Entity/Prop Lifecycle │ Spatial │ Action Feasibility     │
│ Camera Semantics │ Continuity │ Prompt Consistency │ Model Capability        │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 ▼
┌──────────────────────────── 独立质量评审层 ─────────────────────────────────┐
│ Story │ Action │ Continuity │ Cinematography │ Generation Feasibility       │
│ 可扩展评审注册表；统一 issue schema；证据、定位、严重度、置信度                │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 ▼
┌──────────────────────────── 修复与收敛控制器 ────────────────────────────────┐
│ Issue Triage → Dependency Scope → Minimal Patch → Diff Check → Regression   │
│ 无进展停止 / 预算停止 / 重复指纹停止 / 所有门禁通过                           │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 ▼
┌──────────────────────────── 视频执行编排层 ─────────────────────────────────┐
│ Model Adapter → Shot/Segment Queue → Reference/Continuity Assets            │
│ 幂等提交 / 限流 / 重试 / 检查点 / 失败隔离 / 额度台账                         │
└────────────────────────────────┬────────────────────────────────────────────┘
                                 ▼
┌──────────────────────────── 成片证据与验收层 ────────────────────────────────┐
│ 每段生成后视觉质检 → 不通过暂停 → 定点重生成 → 全段通过 → 合并 → 最终验收     │
└─────────────────────────────────────────────────────────────────────────────┘
```

## 3. 分层职责与边界

### 3.1 项目入口与创意解析

输入统一归一化为 `CreativeBrief`，至少包含：

- `prompt`：用户原始创意，原文不可被导演擅自覆盖。
- `intent`：解析出的创作目标，允许为空并由 AI 推断。
- `constraints.hard`：必须满足的约束，如指定人物、地点、禁用内容、时长、语言。
- `constraints.soft`：偏好，如节奏、风格、镜头感觉。
- `references`：图像、视频、音频、文本素材及其来源和用途。
- `delivery`：时长、画幅、帧率、分辨率、音频需求、目标平台。
- `model_selection`：用户指定模型或 `auto`。
- `budget`：文本调用、视觉调用、视频生成额度和重试上限。

解析层必须区分“用户明确约束”和“AI 推断”，并保留来源。任何修复不得悄悄改变硬约束。

### 3.2 模型能力注册表（Model Capability Registry）

故事规则不得直接判断某个模型名称。由注册表描述能力：

- 支持的最短/最长片段时长、时长档位及精度。
- 支持的画幅、分辨率、帧率、音频生成能力。
- 角色/场景/道具参考图能力与数量限制。
- 首帧、尾帧、延续帧、视频参考能力。
- 提示词长度、负面提示词、镜头控制能力。
- 异步任务、轮询、回调、下载与错误分类。
- 单次调用估算成本、并发限制和重试策略。

模型适配器将内部规范请求转换为供应商请求，并把供应商响应转换为统一的 `GenerationResult`。更换供应商只替换适配器与能力配置，不改故事和审核规则。

### 3.3 创意与叙事设计

所有题材共用以下逻辑：

1. Story Architect：主题、冲突、人物弧、世界规则、场景与关键实体。
2. Screenwriter：因果链、节拍、对白与结局。
3. Narrative Planner：根据目标时长及模型限制分配节拍时长。
4. Storyboard Planner：将节拍映射到镜头，保证完整覆盖与顺序。

此层只描述“发生什么、为什么发生、结果是什么”，不得被具体模型的提示词格式绑架。

### 3.4 视听导演设计

各角色只对其负责的字段拥有写权限：

- Action Director：身体动作、动作顺序、动作时间窗、动作结果。
- Continuity Director：人物/道具/空间的前后状态与交接路径。
- Cinematographer：静态机位、景别、构图、唯一主运镜及运动路径。
- Sound Director：对白、环境声、音乐、音效与声画同步点。
- Prompt Compiler：把规范化视听计划转换为特定模型可执行的提示词，不重新创作剧情。

所有角色读取同一份规范化项目模型；输出必须是受限 patch，而不是各自重写整份计划。

## 4. 规范化项目数据模型（Canonical Project Model）

主对象采用稳定 ID 与显式版本：

```json
{
  "schema_version": "1.0",
  "project_id": "PRJ_xxx",
  "creative_brief": {},
  "production_profile": {},
  "story_bible": {},
  "screenplay": {},
  "entities": {
    "characters": [],
    "props": [],
    "locations": []
  },
  "timeline": {
    "sequences": [],
    "scenes": [],
    "shots": []
  },
  "continuity_ledger": [],
  "generation_manifest": {},
  "review_history": [],
  "repair_history": [],
  "quality_gate": {}
}
```

### 核心实体

- Project：一次制作任务及不可变输入。
- Sequence：叙事段落，可用于长视频分组。
- Scene：真实物理场景；同一房间不同区域不能被误判为不同地点。
- Shot：可独立生成/重试的镜头或模型片段。
- Beat：镜头内可见动作或叙事节拍，时间用统一毫秒或帧 tick 表示。
- Character / Prop / Location：均有稳定 ID、外观/属性、初始状态、约束及状态历史。
- State Event：拿起、放下、交接、进入、离开、开关、损坏、修复等可追踪状态变化。
- Asset：参考图、关键帧、首尾帧、音频、生成片段与质检证据。

### 时间模型

不得把“30 秒等于 3 镜、每镜 10 秒、每镜三个动作”固化为全局规则。

时间轴由 `ProductionProfile` 和模型能力共同计算。系统先得到故事节拍，再根据动作密度、转场、模型片段时长档位与用户总时长预算，做约束分配。模型不支持的片段时长由适配器拆分或重新分配，不反向改变故事因果。

### 统一 Issue 契约

每个审核问题必须包含：

```json
{
  "issue_id": "ISS_xxx",
  "rule_id": "CONTINUITY.PROP.001",
  "category": "continuity",
  "severity": "critical|major|minor|info",
  "confidence": 0.0,
  "entity_ids": [],
  "sequence_id": "SEQ_xxx",
  "scene_id": "SCN_xxx",
  "shot_id": "SHT_xxx",
  "beat_id": "B_xxx",
  "field_path": "timeline.shots[SHT_xxx].beats[B_xxx].action",
  "evidence": "可验证的原始证据",
  "diagnosis": "问题原因",
  "repair_request": "最小修复要求",
  "repairability": "repairable|not_repairable|uncertain",
  "source_reviewer": "continuity_reviewer"
}
```

路径使用稳定 ID，不使用容易因镜头切片而改变的数组索引。数组索引仅允许作为模型输入的临时投影，不能成为持久化引用。

## 5. 确定性约束引擎

确定性引擎不负责审美创作，只负责系统能明确判定的事实：

1. Schema：必填字段、枚举、类型、唯一 ID、引用完整性。
2. Timeline：时长总和、节拍覆盖、无重叠/无空洞、转场预算。
3. Entity Lifecycle：道具创建、持有人、位置、交接、销毁；不得凭空出现或重复存在。
4. Character State：人物位置、姿态、双手占用与动作互斥。
5. Spatial：场景、区域、坐标/方向、跨区移动路径。
6. Camera：静态机位与运镜分离；单镜头主运镜合法且语义一致。
7. Prompt Consistency：模型提示词不得与规范化事实矛盾。
8. Model Capability：时长、参考素材、画幅和输入长度符合适配器能力。
9. Delivery：所有必须审核项通过、方案指纹和实际存储计划一致。

规则应由 `rule_id + version + severity + validator` 注册，测试 fixture 覆盖正例、反例和边界条件。硬性规则失败不能由 AI 评审的高分覆盖。

## 6. 评审与修复架构

### 评审

评审器采用注册表，不把“五个固定角色”写成不可扩展的架构上限。默认评审包包含：故事、动作、连续性、摄影、视频生成可行性；不同项目可根据制作 profile 增加声音、品牌、事实核查或合规评审。

评审输入只读同一个项目快照。每个评审器独立返回统一 Issue 契约。评审结果必须绑定项目 fingerprint 和规则版本。

### 修复

修复控制器按以下顺序工作：

1. 对 issue 去重、分类、定级，并关联稳定实体和字段。
2. 从依赖图计算最小修复范围，例如一个动作字段可能影响状态账本、后续镜头与提示词。
3. 为负责角色生成受限 patch，只允许修改授权字段。
4. 计算 before/after diff；没有实际变化的 patch 拒绝。
5. 检查每条 issue 的目标字段与修复要求是否得到处理，不允许通过修改无关字段伪装修复。
6. 运行受影响规则的增量回归；再运行全局硬约束。
7. 只对相关评审器做快速复核；最终交付前必须完成所需的独立评审集合。
8. 以质量改善、重复 fingerprint、最大轮次、token/费用预算和超时作为停止条件。

任何 repair 状态都必须区分：`proposed`、`applied`、`verified`、`rejected`、`partial`。`applied` 不能直接等同于 `verified`。

## 7. 视频执行与成片质量

视频执行器只消费通过审核并签发的规范化计划：

- 根据模型能力把 shots 编译为生成请求。
- 为每个生成请求分配幂等键，避免重复创建视频任务。
- 支持任务队列、并发控制、速率限制、检查点续跑和失败隔离。
- 保存模型请求指纹、供应商任务 ID、成本和生成资产引用。
- 上一段尾帧、下一段首帧、角色参考图等都作为显式依赖资产，不依赖隐式 prompt 字符串传递。

逐段质检流程：

`生成片段 → 保存证据帧/音频证据 → 视觉与时序审核 → pass 才解锁下一段 → 全部片段 pass 才允许合并 → 成片级验收`。

`review`、`uncertain`、`fail`、`error`、缺少证据等状态均不得自动合并。人工批准必须单独记录审批人、理由、时间和具体片段范围。

## 8. 编排、持久化与可观测性

### 编排器

使用状态机执行阶段，不在业务角色中自己控制任务队列。阶段状态统一为：

`pending → running → checkpointed → completed | failed | blocked | cancelled`。

每个阶段有输入 fingerprint、输出引用、尝试次数、耗时、模型调用数、成本和错误分类。恢复时只续跑未完成阶段；相同输入与相同阶段版本可以安全幂等。

### 持久化

建议逻辑上分为：

- `project_store`：规范化项目、版本与 immutable brief。
- `task_store`：排队、运行、检查点、重试、取消。
- `plan_store`：审核通过、可提交的视频计划凭据。
- `asset_store`：图像、参考帧、视频、音频和质检证据的元数据。
- `review_store`：评审快照、issues 与规则版本。
- `audit_store`：重要变更、审批、成本与交付记录。

底层可以暂时沿用文件 JSON 存储，但必须保持模块边界和 schema version；数据量增长后再迁移数据库，不应让业务代码依赖文件布局。

### 可观测性

项目总览必须能够回答：当前阶段、正在执行的角色、已完成阶段、未解决问题、修复差异、模型调用/额度消耗、重试原因、视频任务数和是否允许交付。日志不得包含密钥、访问令牌或未经脱敏的敏感凭证。

## 9. 代码模块目标布局

```text
video_studio/
  api/                  # HTTP API，仅做鉴权、校验和调用应用服务
  application/
    project_service.py
    director_orchestrator.py
    review_orchestrator.py
    generation_orchestrator.py
  domain/
    models/              # Project、Shot、Beat、Entity、Issue、Asset
    contracts/           # JSON Schema / schema versions
    rules/               # 纯确定性规则
    dependency_graph.py
    timeline_solver.py
  agents/
    story_architect.py
    screenwriter.py
    narrative_planner.py
    storyboard_planner.py
    action_director.py
    continuity_director.py
    cinematographer.py
    sound_director.py
    prompt_compiler.py
    reviewers/           # 注册式评审器
    repair/              # repair planner + patch validator
  adapters/
    text_models/
    video_models/
    image_models/
    audio_models/
    storage/
  execution/
    task_queue.py
    idempotency.py
    checkpoint.py
    segment_scheduler.py
    asset_pipeline.py
  quality/
    preflight.py
    segment_review.py
    final_review.py
    merge_gate.py
  persistence/
    project_store.py
    task_store.py
    plan_store.py
    review_store.py
    asset_store.py
    audit_store.py
  profiles/
    production_profiles/
    model_capabilities/
    creative_packs/       # 可选、可组合，不是核心代码分支
  tests/
    contract/
    rules/
    synthetic_projects/
    model_adapter_mocks/
    end_to_end/
```

这是逻辑边界；实施时可先保留单仓库与现有数据文件，不要求一次性引入新框架或数据库。

## 10. 现有系统到目标架构的映射

| 现有组件 | 目标归属 | 处理建议 |
|---|---|---|
| `director_ai2_candidate/ai_director_team.py` | agents + domain + application | 拆分角色、规则、修复和编排；先保留兼容入口 |
| `ai_director_task_store.py` | persistence/task_store + execution | 保留行为，统一任务状态契约 |
| `ai_director_plan_store.py` | persistence/plan_store | 保留服务端门禁和一次性消费语义 |
| `storyboard_director.py` | legacy planner adapter | 逐步迁移，最终编译到 Canonical Project Model |
| `director_quality_review_v2.py` | quality/segment_review | 与生成器彻底解耦，通过资产引用获取证据 |
| `phase3_gate.py` | quality/merge_gate | 作为确定性质量状态机，完善版本与证据契约 |
| `video_continuity.py` | execution/asset_pipeline | 作为显式首尾帧与连续性资产服务 |
| `character_consistency.py` | domain/entity + asset pipeline | 合并角色实体约束和参考素材管理 |
| `server.py` | api + application composition root | 逐步瘦身，不再承载导演、审核、队列和文件业务细节 |

## 11. 一次性建设顺序（不按每个视频返工）

### P0：先冻结接口与契约

- 明确 Canonical Project Model、Issue、Patch、Review、Generation Request、Generation Result 六种核心契约。
- 建立版本策略与迁移器。
- 将模型能力、片长档位、segment 约束从导演代码移入 profile/registry。
- 定义不可被创作角色覆盖的用户硬约束。

### P1：拆分导演内核

- 将 1,660 行导演单体拆为 agents、domain rules、review、repair、orchestrator。
- 所有角色使用同一项目快照和字段权限表。
- 以稳定 ID 的引用替代 `shots[n]` 数组索引。
- 把 applied 与 verified 分成独立状态。

### P2：建立规则引擎与依赖图

- 时间、实体、道具、人物、空间、摄影、提示词、模型能力规则注册化。
- 为每条规则建立正反例、边界用例和版本号。
- 修复范围从依赖图计算，不再由模型自行猜测关联字段。

### P3：建立评审与收敛控制器

- 审核器注册化、issue schema 统一。
- 先确定性预检，再独立语义评审。
- 精确 patch、diff、issue coverage、局部回归、全局复核形成闭环。
- 将预算与停止策略做成运行配置。

### P4：连接视频模型适配器与执行编排

- 模型能力声明驱动 prompt compiler 和 segment packaging。
- 保留现有 task/plan store 兼容接口。
- 生成请求幂等、状态可续跑、资产有来源。

### P5：统一逐段 QA 与最终交付

- 将现有 Phase 3 gate 变成正式质量状态机。
- 证据缺失或状态 uncertain 必须暂停。
- 每段通过才解锁下一段，所有段通过才合并。
- 增加成片级验收与最终交付报告。

### P6：跨题材、跨模型验收

建立固定、不可因单条任务失败而修改规则的回归集，至少覆盖：

- 抽象主题、科幻、现实剧情、喜剧、悬疑、纪实、产品广告、动作场景、纯环境/物体影像。
- 不同角色数量、无人物、多人交接、多道具、多场景、单场景、多段片长。
- 不同视频模型能力组合、参考素材开关、不同片长与画幅。

新增题材必须通过配置和已有模块完成。只有发现真正通用的规则缺陷时，才允许修改核心代码；修复必须增加跨题材回归用例，而不是只增加当前故事的特例。

## 12. 验收标准：怎样证明它是通用架构

1. 更换完全不同的题材，不修改 Python 代码、不修改角色系统提示词主体、不添加题材 if/else。
2. 更换视频模型，只新增/更新 capability profile 与 adapter 测试，不更改故事/连续性规则。
3. 更换时长，只更新 production profile，系统自动分配节拍、镜头与片段；若受模型限制则由 adapter 合理拆分。
4. 审核问题全部通过稳定 ID 定位，不能因镜头列表截取或重排而错位。
5. 每条修复都有 before/after diff、issue coverage 和回归验证记录。
6. 未解决硬性问题、缺少证据或 uncertain 时，不能签发可执行计划或合并成片。
7. 任意阶段中断后可恢复，已完成的阶段不会无故重跑或重复扣费。
8. 合成跨题材测试集必须全部通过结构与硬约束门禁；语义质量按基准集统计通过率，而不是用某一条视频的通过/失败决定架构是否合格。
9. 同一份架构在不同题材下使用同一 schema version、rule registry 和 orchestration flow。

## 13. 当前边界与不做事项

- 不因《天才》这个单次结果增加“天才题材专属规则”。
- 不把“每镜 10 秒、三个动作节拍、30/60 秒”作为通用叙事公理；如当前视频供应商确有限制，只能放在对应模型 capability profile。
- 不让某个评审员或修复模型直接改变质量门禁状态。
- 不把 AI 返回的“已修复”文字作为修复成功证据。
- 不在架构重构期间自动创建视频任务、产生视频费用或扩大真实模型调用。
- 不先做大规模目录搬迁；先定义契约并用兼容层渐进迁移，确保现有视频工作台可回滚。

---

**最终原则：核心流程稳定，内容由数据驱动，模型由适配器隔离，规则由注册表管理，质量由证据决定。任何新视频都只是这套系统的一份新项目数据，而不是一次新的代码开发。**

---

## 实施进度记录（2026-11-20）

### P0：统一数据契约与能力注册表 — 已建立隔离基础层

- `video_architecture/contracts/project.schema.json`：通用项目契约，不把 30/60 秒、固定镜头数、固定 beat 数或固定镜头时长写成全局要求。
- `video_architecture/registry/model_capabilities.json`：登记当前代码可观察到的 Agnes 视频模型和文本模型能力；未验证的上游约束明确标记为未验证。
- `video_architecture/registry/workflow_profiles.json`：将现行 30/60 秒、10 秒分段作为旧工作流兼容配置记录。
- `video_architecture/compat/legacy_plan.py`：旧分镜数据到通用项目结构的无损优先转换器；无来源时间信息时不猜测时间。

### P1：AI Director 模块边界 — 已建立隔离影子实现

`video_architecture/director/` 将单体拆分为角色定义、Provider 边界、归一化、确定性校验、创作规划、独立审核、修复和总编排模块。公共门面保留原 `run_ai_director` 签名及原有命名辅助接口。

验证：新旧角色提示词/Schema/字段权限一致；抽取函数 AST 与源实现一致；内部模块依赖无循环；既有 AI Director 106 项测试可在影子实现上通过；没有生产模块导入影子包。

**生产状态：未切换。** `server.py` 仍使用旧 `director_ai2_candidate/ai_director_team.py`。P0/P1 影子代码不触发模型调用，也不改变正在运行的服务。

### 后续实施边界

P2 将建立可配置的规则/校验注册机制，并把旧 Director 中固定时长、beat 数、角色提示约束逐步变为工作流 profile 与模型能力输入。完成跨题材、跨时长的离线矩阵回归后，才考虑生产接线；生产切换与服务重启需要单独授权。


### P2：数据驱动规则引擎 — 已建立并接入影子 Director

- `video_architecture/rules/engine.py`：规则注册、继承、依赖 DAG、拓扑排序、严重级别和安全覆盖。未知规则、悬空依赖及循环依赖均失败关闭。
- `video_architecture/rules/builtins.py`：项目字段、稳定 ID、层级时长、beat 时间边界、beat 覆盖、资源引用、工作流约束及模型片段能力规则。
- `video_architecture/rules/rule_sets.json`：`universal_video_v1` 是无固定时长/镜头数/节拍数的基础规则集；`agnes_long_video_legacy_v1` 通过继承叠加现有 30/60 秒、10 秒镜头、每镜三拍和模型片段限制。
- `registry/workflow_profiles.json` 将执行配置绑定至 rule_set_id。问题记录采用稳定实体 ID 和字段路径，不用数组索引。
- 模块化 Director 在独立审核前转换出 `canonical_project` 并执行工作流规则；修复后重新校验，报告进入影子计划和检查点。

通用规则集已用音乐视频、纪录片、抽象影像、产品演示等不同结构的离线样例验证，可容纳不等长镜头与不同数量的 beat。当前生成角色提示词和分镜编排仍保留 Agnes 旧工作流约束；它们尚未迁移到通用生产 profile，列为后续提示词/动态 Schema 迁移工作。


### P3：统一审核与修复协议 — 已在影子 Director 闭环

- `video_architecture/director/issue_protocol.py`：将旧审核结果 `shot + shots[n].field` 转换为稳定 `entity_ref.id + field_path`；重复意见按稳定实体/字段/诊断归并，保留证据、审核角色和可修复状态。
- `contracts/review_issue.schema.json` 与 `contracts/repair_contract.schema.json`：定义规范化问题与修复授权格式。
- 修复授权根据问题生成目标实体白名单和字段白名单；仅允许明确的动作/状态、摄影运动/类型联动字段。旧版 `shot_number` 只用于适配当前 `shot_updates` 格式，不再作为内部问题身份。
- 每个补丁应用后执行稳定实体的前后值对比；未发生真实变化、目标无法解析或字段越权都会拒绝。结果记录在修复覆盖报告和审核历史。
- 明确标记为 `not_repairable` 的问题不会被静默忽略或判定为通过。

端到端影子验证：审核问题 `shots[0].visual_prompt` 被映射为 `shot:shot_0001.visual_prompt`，修复范围限定于该稳定镜头及授权字段，且实际字段变化被覆盖校验确认。生产入口仍未切换。


### P4：统一视频模型执行适配器与任务队列 — 已建立隔离执行层

- `video_architecture/execution/contracts.py`：统一 `GenerationRequest`，通过稳定 `project_id/segment_id/model_id/request_id` 定义执行请求。
- `execution/planner.py`：将标准项目转换为每镜头一个执行请求；没有提示词、镜头 ID 或模型能力证据时拒绝，不猜测、不静默切割动作节拍。
- `execution/adapters/protocol.py`：Provider adapter 的统一接口；`adapters/agnes.py` 将 v2.0 帧参数、2.5 秒数/画质/文本/首帧/角色参考图模式分别映射到现有请求格式。模型通过 `model_capabilities.json` 的 `adapter_id` 绑定到适配器。
- `execution/queue.py`：原子文件持久化、owner hash、批量原子入队、本地幂等、提交 claim 租约、轮询租约、重启恢复、取消、结果不明人工核对和终态清理。
- `execution/service.py`：注入 transport 的统一提交与轮询协调器；运行时传入 token，不写入任务文件。
- Provider 幂等键支持没有在当前工作台代码中得到验证，Agnes adapter 不发送幂等请求头。遇到 timeout/reset/5xx/响应缺少 video_id 等不确定结果时标记 `needs_review`，不盲目重试；只有明确拒绝（如 429）才安全进入 retry_wait。

P4 的端到端模拟验证使用 fake transport，没有调用真实上游。生产 `server.py`、`jobs.json`、创建调度器与状态轮询器未接入新包，服务未重启。


### P5：统一视频质量验证与最终交付门 — 已建立隔离质量协议

- `video_architecture/quality/contracts.py`：把现有 evidence-first QA 输出规范化为稳定项目/分段质量记录；问题定位使用 `entity_ref + field_path`，不使用数组索引或 `shot_number`。
- 机器 `pass` 必须同时满足：QA 检查项全部通过；QA 报告中的视频 SHA256 与实际生成文件 SHA256 一致；采样时间戳与帧哈希逐项一致；每个样本帧都存在持久化、哈希匹配的证据文件；适配时和每次门禁评估时都会重新读取证据文件并计算真实 SHA256；质检器明确报告 evidence coverage 完整且没有 delivery block。
- 对正常审核 + 加密集复核两轮结果，P5 同时验证两轮 manifest 与证据帧集合。缺帧、哈希不一致、采样时间不匹配会把表面上的 `pass` 降为 `uncertain`。
- 跨段末帧哈希链由 canonical shot 的 `continuity.required_from_previous` 显式控制，而不是全局强制每个剪辑点连续。需要接续的边必须将上一段的末帧哈希与当前 QA manifest 边界哈希、前一段质量记录的 `artifact.end_frame_sha256` 三方匹配；明确的硬切/非连续边记录 `not_required`，不需要提取末帧。
- `video_architecture/quality/gates.py`：提供纯函数式的下一段提交门禁、全片合并门禁和最终交付门禁。合并许可绑定有序稳定镜头 ID、输入视频哈希和质量记录哈希；最终证书还绑定实际合并输入顺序、成片哈希及独立的合并后全片 QA 记录。
- `contracts/quality_record.schema.json`、`merge_permit.schema.json`、`delivery_certificate.schema.json` 定义质量记录、合并许可与交付证书格式。

验证：P5 新增 25 项离线测试，覆盖证据帧缺失/错配、哈希绑定、双轮审核、稳定问题 ID、连续性缺口、缺少镜头、合并顺序被改变、成片 QA 与输出哈希不一致等。所有测试使用合成哈希和模拟结果，不调用视觉模型、视频模型或 FFmpeg。SHA256/记录哈希用于检测意外变化，不等同于数字签名或可信时间戳；当前没有第三方不可抵赖的签名证明。

**生产状态：未接入。** 旧版 `phase3_gate.py` 仍由当前生产 `server.py` 导入并执行；P5 是更严格的独立影子质量协议，不修改旧门禁、工作台路由或合并 worker。P5 目前不执行真实 FFmpeg 合并、不持久化生产检查点、不签发真实文件下载/发布动作；这些需要下一阶段在受控集成测试后单独接线。


### P6：跨题材、跨时长、跨模型离线验收 — 首轮矩阵通过（仅限已注册 Agnes 模型）

- `video_architecture/fixtures/regression_matrix.json` 建立 8 组不同题材/结构：叙事短片、纪录片、抽象实验影像、音乐视频、产品演示、长篇纪录片、快速蒙太奇和不规则镜头时长；覆盖 5–240 秒项目、1–15 秒镜头、0–5 个 beats，总计 48 个镜头。
- `tests/test_universal_regression_matrix.py` 验证 8 组全部通过题材/总时长无关的 `universal_video_v1` 结构规则；Universal profile 不因题材、全片时长、镜头时长、镜头数或 beat 数施加固定业务限制。
- 六组有效模型路径完成适配器 payload 构造测试，覆盖 Agnes v2.0 短视频、2.5 Flash 长片段和 2.5 标准版长片段。v2.0 长视频被拒绝；2.5 的 1 秒镜头和超出片段能力区间的请求被拒绝，不静默改写时长或切割动作。
- 30 秒/10 秒/每镜三拍只在明确选择 `agnes_long_video_legacy_v1` 时生效；45 秒纪录片在 universal profile 通过，在该旧兼容 profile 中被拒绝，证明旧约束已隔离到 profile。
- 模拟端到端测试用 fake transport 经过 P4 的项目批量排队、提交、状态轮询，再生成 P5 的 QA 证据文件、混合的连续/硬切边策略、merge permit 和 post-merge delivery certificate；没有真实视频模型/视觉模型请求。

P6 当前矩阵只覆盖注册表中已有的 Agnes 三款视频模型。没有其他视频供应商适配器，因此不能宣称跨供应商验收；能力边界仍为工作台源代码观察值，而不是上游独立保证。P6 当前完成的是离线架构验收，生产渐进切换尚未执行。


### 生产接线准备：已完成只读迁移审计

生产接线点、双任务存储一致性、稳定镜头 ID、连续性边策略、旧 QA 状态兼容、post-merge QA 缺口、分阶段启用与回滚边界已整理到 `docs/PRODUCTION_CUTOVER_PLAN.md`。该阶段只写文档，不修改生产代码或当前工作任务。


### Stage A：生产影子观测 — 已完成单任务证据基线

- 新增 `video_architecture/observability/stage_a.py`，只读 `jobs.json`、本地视频缓存、既有质检 manifest 和证据文件；影子记录独立写入 `data/video_architecture_shadow/stage_a/`，不导入生产服务、不更新任务状态。
- 42 条任务记录中有 10 条长视频；仅 1 条任务保留完整质检证据目录。Stage A 只对该任务中两段有完整缓存和双轮 QA manifest 的分段生成 P5 记录；第三段仍为 `insufficient_evidence`，另 9 条历史任务不根据旧状态补造证据。
- 观察到一项旧新门禁差异：旧门把第一段 `human_approved` 当作可继续提交，P5 因核心 checks 未全通过且旧 `evidence_coverage_ok=false` 判为 `uncertain`，因此暂停下一段。该差异仅记录，不影响现有生产任务。
- 旧合并门和 P5 合并门都拒绝合并。Stage A 没有模型调用、视频提交、FFmpeg、自动修复或生产状态变更。
- 修正 P5 双轮证据校验：同一时间戳和相同帧哈希可在两个 pass 中分别保存；现在按 `pass_index` 分组核验，避免错误折叠，同时保留逐文件实际哈希检查。
- 观察结果和范围详见 `docs/STAGE_A_SHADOW_OBSERVATION.md`；当前权威影子记录 ID `3e3c6e65529e8aa4496589e9`。


### Stage B：精确合并输入影子对照 — 已完成单任务基线

- 新增 `video_architecture/observability/stage_b.py`：只读调用生产 `build_timeline_merge_plan(parent)`，把精确有序镜头 ID、provider task ID、裁剪区间和源主机，与 Stage A 的 P5 质量记录及本地缓存 SHA256 对照；不会请求远端视频 URL。
- 观测任务的 3 个输入顺序为 `shot_0001 → shot_0002 → shot_0003`，总计 30 秒。当前合并计划指纹与历史 `merged_edit_sha256` 相同。
- 前两段 canonical segment cache SHA256 与 P5 QA artifact SHA256 完全匹配；第三段在 `outputs/proxy/<provider_task_id>.mp4` 找到既有本地 MP4，文件名与所选 provider task ID 及 URL basename 一致，SHA256 为 `1c2226aec9fdc440e32d4ffb2c349aabdca1a89fd369389dc1cd1c34faa7e7ef`，ffprobe 读取成功。修正缓存查找后精确输入哈希覆盖为 3/3，但第三段仍没有 QA 记录，因此 P5 仍拒绝合并。
- 历史任务状态 `merge_status=merged` 与当前门禁决策分开保存。按当前 QA 状态重新计算，旧 `phase3_gate.merge_gate` 和 P5 merge gate 均为 false；这不证明历史成片损坏，也不推断它的合并时间与后续 QA 状态先后关系。
- 已存在合并文件，实际大小 8,623,823 bytes，实际 SHA256 为 `bc546e88ec6238952254159842cfc5423025b00041723612e6dce37805e9055f`；当前任务记录只保存了大小和时间线编辑指纹，没有历史合并文件 SHA256 或独立 post-merge QA，所以此文件仍不是 P5 已认证交付物。
- 结果详见 `docs/STAGE_B_SHADOW_OBSERVATION.md`，修正缓存发现后的权威影子记录 ID `28c54f97d5ca728102a96366`；此前两个 2/3 诊断快照保留为历史记录。Stage B 未下载源视频、未调用 FFmpeg 或模型、未修改任务状态、未重启服务。


### Stage C：单任务提交 canary 预检 — 已完成，真实提交未授权

- P4 仍为 shadow only：生产服务和任务存储没有导入或实例化 P4，当前 `data/` 下没有 P4 queue/outbox 文件。
- 在临时目录用一个 4 秒、720P、text-only 的 `agnes-video-2.5-flash` 长视频段，完成纯 payload 构造和 fake transport 的 enqueue、重复请求幂等去重、submit、poll、最终成功状态收敛；只发生 2 次本地 fake transport 调用，0 次真实请求。
- P4 执行测试 45/45 通过。Provider-side idempotency 没有被验证，模糊提交继续进入 `needs_review`，禁止自动重发。
- 真实 Stage C 前必须先完成 `jobs.json` 锁内 transactional outbox、reconciler、项目级 kill switch、legacy scheduler 防重复提交，再取得单次真实 Agnes 创建请求的明确批准并核实实际费用/额度。4 秒是工作台观察到的最小时长，不是已验证的价格承诺。
- 预检详情：`docs/STAGE_C_PREFLIGHT.md`。未接生产代码、未创建生产队列、未提交视频、未调用模型。


### Stage C：P4 生产接线 — 代码实现完成，运行时未激活

- 用户批准了生产接线，但没有批准真实 Agnes 提交。现已把 P4 通过 `ProductionBridge` 接入 `server.py` 候选代码：父任务和 outbox 在同一 `_jobs_lock`/原子 `jobs_save` 中持久化，队列物化采用本地幂等 reconciler，崩溃窗口可以按 owner + idempotency key + request fingerprint 找回原队列项。
- P4 仅开放单段 4–12 秒 text-only canary。全局 `video_p4_canary_enabled` 和项目 `provider_submission_approved` 双门控；新项目默认未批准。新增批准、撤销、needs_review 核对、终态关闭路由。
- 旧版创建/轮询、导演 QA、人物一致性、旧重试、时间线编辑和自动合并路径隔离 P4；Stage D 合并仍明确拒绝。旧版与 P4 共用创建锁/节流；全局开关写入与 P4 worker 周期互斥。
- 队列写入后父任务关联前的崩溃窗口会找回同一队列任务；项目撤销会取消尚未提交的任务；全局开关只暂停，不误取消。超时/5xx/不确定结果进入 `needs_review`，不盲目重发。
- 代码已在独立进程 import/编译验证；当前生产工作台 PID 5562 未重启，因此新接线尚未在运行时加载。全局开关为 false/unset，未创建 P4 项目或 queue 文件，未发送真实请求。重启和真实 canary 都不在本次批准范围内。
- 详见 `docs/STAGE_C_PRODUCTION_WIRING.md`；早期模拟预检见 `docs/STAGE_C_PREFLIGHT.md`。


Stage C 最终回归（2026-11-20）：架构 171/171、旧 Director 兼容 106/106、Phase 3 QA 14/14、工作台离线 464/464；`compileall` 通过，13 个 JSON 文件解析通过。由于当前未安装 `jsonschema`，暂未做 JSON Schema 语义校验。


### Review-only QA 恢复隔离 — 代码已实现，运行时仍暂停

- 普通 Director QA worker 会有额外 denser pass、`auto_adjudicate`、自动返修和自动合并副作用，不能直接恢复。
- 新增环境门控 `AGNES_DIRECTOR_QA_REVIEW_ONLY=1` 和精确目标 `AGNES_DIRECTOR_QA_REVIEW_ONLY_TARGET=<parent>:<segment_index>`。缺少或格式错误的目标时 fail-closed；只选已排队的那个分段。
- Review-only 对本地任务代理缓存使用一次 `run_check`，不做二次 dense pass / adjudicate，不下载源视频，不自动返修，不自动创建或合并，并保留父任务和历史合并状态。
- 中断的 review-only 检查标记 `uncertain`，不自动重试。Stage A 已支持严格匹配的 provider task proxy cache 路径。
- 新增 `video_architecture/tests/test_qa_review_only.py` 的 5 项隔离测试及 Stage A proxy-cache 测试。当前 PID 22311 仍处于 `AGNES_PAUSE_DIRECTOR_QUALITY_WORKER=1`，新代码尚未加载，也尚未进行视觉模型调用。
- 目标任务及启用边界详见 `docs/QA_REVIEW_ONLY.md`。2026-11-20 已获批准完成一次真实视觉检查：第三段返回 `fail`，11 张时间戳证据哈希全部验证通过；P5 merge gate 继续 pause。父任务与历史合并状态保持不变，无自动返修/二次审核/新合并。
