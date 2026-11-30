---
title: 图文链路工作清单
---

# 图文链路工作清单

> [!NOTE]
> 本页记录项目设计与分阶段实施过程。当前代码的功能、配置与运行入口以 [README](../README.md) 为准。

> [!info] 开发与验收依据
> 本文统一维护项目 A 图文生产链路的已审核业务方案、接口和数据设计、实施清单与验收标准。项目 2「自媒体运营智能体」提供业务和源码基线。项目 A 总体架构见 [项目A架构文档_后端链路](architecture.md)，视频方案见 [视频裁切链路](video-workflow.md)。

## 1. 业务定位与范围

- **独立生产。** 用户仅凭 `topic_direction` 即可启动，完成选题、长文章与配图生产。默认生成 **5 个候选选题、800～1200 字文章、3 张并行配图**，支持通过创作参数调整。
- **可选联动。** 创建时可选择有权访问的视频任务、Clip 和参考素材。提交选题方向时可同时提交这些引用，服务端提取可用任务信息、Clip 标题、摘要和时间范围等文本上下文。Clip Plans 可读后即可联动，无需等待 MP4 裁切、导出或上传。两条工作流的状态、重试和取消各自管理，共享素材中心。
- **两道审核。** 选题整轮驳回回 Planner，文章驳回回 Writer 并保留已通过选题。文章通过后直接提炼视觉要点和生图。人工审核共两道。
- **交付结果。** 选题、各版文章和审核记录进入业务库。成功图片自动上传 TOS 并创建 Asset，返回文章及可访问的配图引用。单图失败保留其他成功图片，重试针对失败项。
- **暂缓。** 完整素材中心、RAG 知识检索、自主决策型多 Agent 协作、第三个人工审核关卡、独立图文任务调度系统、自媒体平台自动发布、MCP Gateway 和独立 LLM Gateway。图文生产通过统一 AssetService 接入图片归档与参考素材读取。素材中心独立开发步骤、接口和验收见 [素材中心接入](asset-center.md)。

## 2. 源码基线与改造范围

| 分类 | 源码依据与本期处理 |
| --- | --- |
| 项目 A 已有基础 | `backend/app/main.py`、`backend/app/api/tasks.py`、`backend/app/models/database.py`、`frontend/src/App.tsx` 提供 FastAPI、任务与 Clip 数据及 React 视频工作台。当前工作树已接入 `current_owner`、`SessionGate` 和视频迁移 `a614c19d823e`。第一阶段图文 Graph 已位于 `backend/app/content`，图文 API 与工作台待接入。 |
| 项目 2 已有实现 | `app/graph/workflow.py`、`subgraphs/topic_selection.py` 组装主图和选题子图。原选题中断支持选择，原文章中断支持通过或驳回。 `nodes/{planner,writer,visualizer}.py` 承载生成节点。 `services/llm_service.py` 提供结构化选题、流式写作和视觉提炼。 |
| 项目 2 可复用与需适配 | `services/image_service.py` 已用 `asyncio.gather` 并发请求，结果落本地静态目录。 `graph/utils.py` 使用 PostgreSQL Checkpointer，`api/v1/workflow.py` 按 Thread 恢复并输出文章 SSE。复用节点、提示词风格、SSE 和指标采集方式。项目 2 的依赖声明含 LangGraph 1.0.7+、LangChain 1.2.7+ 和 PostgreSQL Checkpointer 3.0.3+。项目 A 复用现有 FastAPI 和数据库层，迁移时验证并锁定兼容版本。 |
| 项目 A 新增设计 | 选题整轮驳回、独立状态模型、可选任务与 Clip 上下文、业务 API 和持久化、React 图文工作台、逐图状态与 TOS/AssetService。实施进度见第 7 节。 |

本轮核对的是 `D:/我懂AI/培训班/简历项目一`（提交基线 `654909e`）与 `D:/我懂AI/培训班/项目2：自媒体运营Agent/自媒体运营智能体`（提交基线 `aa8f63e`）的实际工作树。两边均含未提交改动，迁移以实际文件及依赖锁定结果为准。[项目 A 源码](https://github.com/NeoSongNB/Multimodal_Content_Production_Platform) · [项目 2 源码](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent)

## 3. 工作流与审核

### 3.1 业务工作流

```mermaid
flowchart TD
    Input["输入选题方向"] --> Planner["Planner 生成候选选题"]
    Context["可选视频任务、Clip、参考素材"] -.-> Planner
    Planner --> Topic{"人工选题审核"}
    Topic -->|整轮驳回并反馈| Planner
    Topic -->|选定一项| Writer["Writer 流式生成长文章"]
    Context -.-> Writer
    Writer --> Article{"人工文章审核"}
    Article -->|驳回并反馈| Writer
    Article -->|通过| Visual["Visualizer 提炼视觉要点"]
    Visual --> Image["ImageService 并行生图"]
    Image --> Store["TOS 上传与素材建档"]
    Store --> Output["输出审核通过的文章及配图结果"]
```

### 3.2 LangGraph 节点与调用边界

```mermaid
flowchart LR
    API["ContentWorkflowService"] -->|ainvoke| CTX["load_context"]
    CTX --> PLAN
    subgraph TOPIC["topic_selection 子图"]
        PLAN["plan_topics"] --> TR["topic_review · interrupt"]
        TR -->|reject| PLAN
    end
    TR -->|approve| W["write_article"]
    W --> AR["article_review · interrupt"]
    AR -->|reject| W
    AR -->|approve| V["extract_visuals"]
    V --> G["generate_images"]
    G --> P["persist_assets"]
    P --> END["汇总结果"]
    API -.->|Command resume| TR
    API -.->|Command resume| AR
    W -.->|astream_events| SSE["文章 Token SSE"]
```

| 节点 | 输入与输出 |
| --- | --- |
| `load_context` | 校验引用和归属，读取并持久化本次选用的文本上下文和来源。 |
| `plan_topics` | 输入方向、上下文、参数及选题反馈，保存带 ID 的候选轮次。 |
| `topic_review` | 按候选轮次中断，校验通过或驳回后从子图退出或回到 Planner。 |
| `write_article` | 输入已选主题、上下文和文章反馈，流式生成 Markdown，完整正文成功持久化后产生待审版本。 |
| `article_review` | 按文章版本中断，批准后固定该版本作为生图来源，驳回则返回 Writer。 |
| `extract_visuals` | 只读取批准正文，产出有稳定顺序的视觉要点。 |
| `generate_images`、`persist_assets` | 逐项并发生成，逐项上传和建档，汇总最终状态。 |

Planner、Writer、Visualizer 校验失败或模型异常时记录失败节点并停止对应前向路径。空候选和空正文不能进入审核，空视觉要点不能进入生图。原图部分失败以状态字段返回并沿固定边推进，迁移时补足条件路由。

### 3.3 两道审核的状态流转

| 当前状态 | 提交动作 | 写入与下一状态 |
| --- | --- | --- |
| `topic_review_pending` | 通过，提交当前 `topic_round` 与 `selected_topic_id` | 记录审核与选中项 → `writing_article` → `article_review_pending` |
| `topic_review_pending` | 驳回，提交当前 `topic_round` 和反馈 | 记录整轮驳回、增加选题修订计数 → `regenerating_topics` → 新轮次 `topic_review_pending` |
| `article_review_pending` | 通过，提交当前 `article_version` | 固定已审核版本 → `extracting_visuals` → `generating_images` → `persisting_assets` → 汇总结果 |
| `article_review_pending` | 驳回，提交当前 `article_version` 和反馈 | 记录审核、增加文章修订计数 → `rewriting_article` → 新版本 `article_review_pending` |

创建后先进入 `generating_topics`。全部图片完成建档为 `completed`，至少一张成功且有失败项为 `partial_failed`，全部失败或上游节点失败为 `failed`。取消为 `cancelled`。选题和文章修订分别使用配置上限，耗尽后保留当前待审版本供通过或取消。具体上限在第五阶段定值并写入验收配置。

## 4. 前后端协作与 API 契约

React 工作台复用项目 A 登录会话。创建时提交方向、创作参数和可选引用，响应包含工作流 ID 及当前状态。选题通过与文章驳回用 POST + Fetch 消费文章 SSE。选题驳回与文章通过使用普通恢复接口。上下文选择复用现有视频任务列表和 Clip 列表。图片阶段由工作流详情和结果查询展示逐项进度。刷新、断流或回到页面后按 ID 查询真实状态，已提交动作不得因重新进入页面而自动再发。历史页通过业务列表进入工作流详情。

### 4.1 资源与请求

以下路径均以 `/api/v1/content-workflows` 为前缀，`{id}` 是业务 `workflow_id`。所有接口基于当前认证用户和资源归属校验，Thread ID 由服务端解析。当前 FastAPI 视频任务及 Clip 读取能力可供上下文选择复用。

| 方法与路径 | 请求或响应约定 |
| --- | --- |
| `POST /` | 必填 `topic_direction`。可传 `video_task_id`、`clip_ids`、`reference_asset_ids`、`topic_count`、`article_length`、`image_count`。可选沿用 `target_platform`、`article_tone`。响应含 `workflow_id`、`status`、`current_stage`、中断信息。 |
| `GET /`、`GET /{id}` | 列表分页返回本人工作流。详情返回状态、阶段、当前候选轮次、文章版本、修订计数、待审对象、图片进度及错误摘要。 |
| `GET /{id}/topics`、`GET /{id}/article` | 返回候选 ID、轮次和选中状态，或文章 ID、版本、Markdown 正文与审核状态。 |
| `POST /{id}/resume` | 选题驳回或文章通过。完成后返回当前状态及中断信息。图片运行中可通过详情与结果接口查询已落库的进度。 |
| `POST /{id}/resume/stream` | 选题通过或文章驳回。使用相同审核协议，返回 `text/event-stream`。 |
| `GET /{id}/outputs` | 返回已选主题、已批准文章、视觉要点和逐项结果。每项含图片项 ID、状态、错误阶段及已归档的 `asset_id` 和授权访问方式。 |
| `GET /{id}/history` | 按时间返回审核、轮次、文章版本和 Checkpoint 状态摘要。 |
| `POST /{id}/retry` | 重试当前失败节点或指定失败 `image_item_ids`，返回最新状态。 |
| `DELETE /{id}` | 取消尚未完成的工作流，保留已有记录和合法归档结果。重复取消返回当前取消状态。 |

`article_length` 以 `{min_words,max_words}` 表达目标范围，默认 `{800,1200}`，作为 Writer 的长度目标。候选与图片数量使用受服务端配置约束的正整数，Planner 和 Visualizer 按配置输出对应数量。创建时校验 Clip 与所选任务的一致性、引用权限和可读性。允许仅选 Clip，由服务端推导其任务。参数错误返回 422，未登录返回 401，资源不存在或不归属当前用户返回 404，阶段、版本或幂等冲突返回 409。

### 4.2 审核载荷与 SSE

两条审核路由都接收 `stage`（`topic_review` 或 `article_review`）、`action`（`approve` 或 `reject`）和 `data`。选题审核要求 `data.topic_round`，通过时追加 `data.selected_topic_id`。文章审核要求 `data.article_version`。两类驳回都要求非空 `data.feedback`。写操作携带 `Idempotency-Key`，其中审核按当前待审核对象校验。同一动作失败后的执行恢复走重试接口。

流式事件沿用项目 2 的 `data: {"type":"…","data":{…}}` 结构。事件顺序为 `resume → start → llm_start → llm_token… → llm_end → done`，异常发送 `error`。Token 事件带文本片段与拟生成的文章版本，`llm_end` 带可用用量，`done` 带当前状态、文章版本和待审信息。 `done` 表示当前流结束。断流后以详情和已持久化正文恢复 UI。若该次执行已中断且进入失败状态，才调用失败节点重试。

## 5. 业务数据库与 Checkpoint

复用项目 A 的 SQLAlchemy 异步会话和 Alembic。迁移以实施时当前 head 为起点。 `ContentProductionState` 继承项目 2 的状态建模方式，保留工作流 ID、上下文引用、当前候选及文章版本、两类反馈与修订数、视觉要点、图片项、节点指标和错误状态。

| 数据 | 关键字段与约束 |
| --- | --- |
| `content_workflows` | `id`、`owner_id`、唯一 `thread_id`、方向、创作参数、来源引用及快照、当前阶段、状态、两类修订数、已选题和当前文章引用。按归属与时间查询。 |
| `topic_candidates` | `workflow_id`、轮次、位置、候选 ID、标题及状态。工作流、轮次和位置唯一。 |
| `content_articles` | `workflow_id`、来源选题、版本、标题、Markdown 正文和审核状态。工作流与版本唯一。 |
| `content_reviews` | `workflow_id`、阶段、目标轮次或文章版本、动作、反馈、审核人和幂等标识。同一待审对象只接收一次有效决定。 |
| `image_generation_items` | `workflow_id`、已审核文章 ID、图片序号、视觉要点、提示词、图片状态、失败阶段、对象键和 Asset 引用。工作流与图片序号唯一。 |
| `assets` | 复用可用素材记录或建立最小图片记录，保存用户归属、对象键和图片项来源，图片项来源唯一。 |
| LangGraph Checkpoint | `AsyncPostgresSaver` 用独立 psycopg 连接池持久化 Graph 状态、中断和历史，与业务库可共享 PostgreSQL 实例。用 `thread_id` 对应唯一业务实例。 |

读取选题子图的待审快照时沿用 `aget_state(..., subgraphs=True)`。业务表负责对外查询，Checkpoint 负责 Graph 恢复。已见到的业务轮次、文章版本和审核记录可以通过稳定键重放。服务在中断、重试和恢复时核对已提交审核与 Checkpoint 是否均已推进，补齐未完成的一侧，避免重复生成已持久化的版本。

## 6. 并发、故障、重试与归档

- **执行与审核。** API 启动和续跑 LangGraph。两处人工等待由 Checkpoint 挂起。同一 Thread 同时只允许一次执行或恢复，普通和流式入口共用数据库支持的执行占用与审核校验。并发竞争只允许一份审核决定生效。同键同载荷返回既有动作状态，同键异载荷报冲突。不同 Thread 可并行。
- **重启与异常。** 待审实例重启后仍停在原轮次或版本。执行中断时，以最后持久化的 Checkpoint 和业务阶段记录定位，优先复用已提交结果，在下一次有权的恢复或重试请求中继续。对临时网络故障做有界重试，稳定错误保存阶段及原因。模型请求结果未知时先核对调用及产物记录，避免盲目重复提交。
- **取消。** 允许取消未完成的运行。取消后使原执行标识失效，续到持久化边界时核对取消状态与执行标识，迟到的提交不得推进工作流或新增用户可见素材。已上传但尚未建档的对象按同一对象键记录待清理状态。
- **逐图执行。** 每个视觉要点创建独立图片项，使用保留逐项异常结果的异步并行方式。每项依次经过模型生成、TOS 上传、素材建档，分别记录成功或失败。保持项目 2 的默认配图风格和视觉关联，重试继续围绕该项视觉要点。
- **TOS 与 Asset。** 生产 `store_image` 适配器复用统一 AssetService，记录所有者、对象键及工作流、文章版本和图片项来源。以 `workflow_id + image_index` 定位持久图片项和已审核版本。生成成功后保留可补传的产物引用直至归档确认。模型失败重试该模型项，上传失败优先补传，建档失败复用已上传对象补建档，成功项始终跳过。具体契约见 [3.2 图文生产与配图归档](asset-center.md#32-%E5%9B%BE%E6%96%87%E7%94%9F%E4%BA%A7%E4%B8%8E%E9%85%8D%E5%9B%BE%E5%BD%92%E6%A1%A3)。
- **可观测性。** 按工作流、节点、执行标识和图片项记录阶段、耗时、模型、可用 Token 数、错误分类及重试次数。日志记录关联标识，凭据与原始鉴权信息只留在受控配置中。

## 7. 实施工作清单

以下六阶段依次实施。第一阶段可使用 Mock 模型及存储验证路由。第四阶段对接 [素材中心接入](asset-center.md) 定义的 AssetService 与 TOS 适配器。

### 7.1 第一阶段：迁移 LangGraph 核心工作流

- [x] 核对项目 2 与项目 A 的实际源码及依赖。
- [x] 迁移 LangGraph 主图与选题子图。
- [x] 复用 Planner、Writer、Visualizer、ImageService。
- [x] 建立图文工作流独立状态模型。
- [x] 实现选题通过与整轮驳回。
- [x] 实现文章通过与反馈重写。
- [x] 完善节点失败路由。
- [x] 支持独立选题输入和可选 Clip 上下文。
- [x] 使用 Mock 模型验证完整业务闭环。

> [!info] 第一阶段验收记录
> 项目 A 的 `backend/app/content` 已实现核心 Graph、模型适配和 Clip Plans 归属读取。使用内存 Checkpoint、Mock 模型与 Mock 图片存储验证两道审核、整轮重做、文章重写、Token 事件、并行出图和失败阻断。生产 API、React 图文工作台、PostgreSQL Checkpoint 与 TOS 归档按后续阶段实施。![项目A已实现工作流程](media/workflow-phase-one.png)

### 7.2 第二阶段：接入项目 A 基础设施

- [ ] 复用现有 FastAPI、React、认证与用户隔离机制。
- [ ] 统一图文工作流 API 契约。
- [ ] 建立图文业务数据表与数据库迁移。
- [ ] 接入 PostgreSQL Checkpointer。
- [ ] 实现两个审核关卡的持久化与恢复。
- [ ] 保存选题轮次、文章版本、审核反馈和历史状态。
- [ ] 实现审核请求的并发控制与幂等性。
- [ ] 保留 API 驱动 LangGraph 的执行方式，不新增独立 Content Worker。

### 7.3 第三阶段：流式输出与前端工作台

- [ ] 新增独立图文生产入口。
- [ ] 实现创作方向输入与可选上下文选择。
- [ ] 实现选题审核界面。
- [ ] 实现文章 SSE 流式输出。
- [ ] 实现文章审核及重写界面。
- [ ] 实现生图进度与结果展示。
- [ ] 实现刷新、断流、退出页面后的状态恢复。
- [ ] 实现历史工作流查看。

### 7.4 第四阶段：并行生图与素材归档

- [ ] 保留多图片异步并行生成机制。
- [ ] 为每张图片独立记录生成状态。
- [ ] 建立图片与已审核文章、视觉要点的关联。
- [ ] 接入 TOS 图片存储。
- [ ] 通过生产 `store_image` 回调接入统一 AssetService，实现素材建档。
- [ ] 实现部分成功与全部失败状态。
- [ ] 实现图片项级重试。
- [ ] 区分模型生成、对象上传、素材建档三类失败。
- [ ] 避免重复生成成功图片和重复创建素材。

### 7.5 第五阶段：可靠性与可观测性

- [ ] 完善节点级重试与异常处理。
- [ ] 完善服务重启后的工作流恢复。
- [ ] 明确审核修订上限及取消机制。
- [ ] 处理工作流取消后的迟到结果。
- [ ] 保留 LLM 调用耗时统计。
- [ ] 保留 Token 使用量统计。
- [ ] 保留节点执行日志和工作流关联标识。
- [ ] 完善业务数据与 Checkpoint 的一致性。

### 7.6 第六阶段：验收与回归测试

- [ ] 独立图文生产闭环。
- [ ] 视频 Clip 联动图文生产闭环。
- [ ] 两个审核关卡的通过与驳回测试。
- [ ] 工作流中断与服务重启恢复测试。
- [ ] SSE 流式输出与断流恢复测试。
- [ ] 并行生图及部分失败重试测试。
- [ ] TOS 上传与素材建档测试。
- [ ] 用户隔离、并发审核和幂等性测试。
- [ ] 原有视频裁切链路回归测试。

## 8. 验收标准

| 验收项 | 通过条件 |
| --- | --- |
| 独立闭环与创作参数 | 仅提交方向即可走完整主链路。默认 5 个候选、文章按 800～1200 字目标写作、3 个图片项，修改参数后对应节点收到新值。 |
| 视频与参考素材联动 | 用户选取本人已有 Task、Clip 或参考素材后，Planner 和 Writer 收到经授权的上下文及可追溯来源。未裁切 MP4 时同样跑通。 |
| 两道审核 | 选题驳回生成新轮次且 Writer 未运行。文章驳回原选题不变、生成新版本且未生图。通过当前文章版本后自动启动后续节点。 |
| 中断与恢复 | 双审核点分别重启，使用同一业务 ID 恢复原轮次或版本。业务提交与 Checkpoint 更新间注入中断，恢复后无重复轮次、文章或审核记录。 |
| SSE 与页面恢复 | 首写与重写均能逐段接收正文。断流、刷新或离开后回到可查询状态，已完成的稿件和审核信息可重新加载。 |
| 并行与重试 | 三个默认图片项的模型请求可重叠。模拟单项和全部失败验证对应状态，重试只处理失败项，保留成功项。 |
| TOS 与素材 | 模拟上传失败和建档失败，分别只补传或补建档。成功图可授权查看，同一图片项重复处理只对应一份素材记录。 |
| 用户隔离与取消 | 跨用户引用和访问被拒绝。并发审核只生效一次，重复请求不会重复推进。取消后的迟到结果不推进状态或产生新的可见素材。 |
| 错误与视频回归 | 空结果和节点异常可定位及重试，节点指标与 Token 可追踪。原视频上传、任务分析、Clip 选择及浏览器 MP4 导出继续按 [视频裁切链路](video-workflow.md) 验收。 |

实施测试优先采用 Mock 模型和隔离数据库。付费模型请求需按实际模型、用途、请求数和费用风险提前确认。
