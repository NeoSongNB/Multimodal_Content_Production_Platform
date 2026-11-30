---
title: 素材中心接入
date: 2026-11-30
tags:
  - 项目A
  - 素材中心
---

# 素材中心接入

> [!NOTE]
> 本页记录项目设计与分阶段实施过程。当前代码的功能、配置与运行入口以 [README](../README.md) 为准。

> [!info] 实施依据
> 本文定义项目 A 的素材中心接入契约与 Codex 工作清单。项目 A 的工作树已有视频裁切和图文 Graph 基础，素材中心属于待实施设计。相关文档见 [项目A架构文档_后端链路](architecture.md)、[4. 素材中心](frontend-design.md#4-%E7%B4%A0%E6%9D%90%E4%B8%AD%E5%BF%83)、[视频裁切链路](video-workflow.md) 和 [图文链路工作清单](content-workflow.md)。

## 1. Project 6 仓库审查

审查基线为 Project 6 `main` 的 `abed29508094bce01544b983443e6b072cac7c39`，本地对应 checkout 的 HEAD 与远端一致。项目 A 以 `D:/我懂AI/培训班/简历项目一` 当时的实际工作树为依据，HEAD 为 `6cb18af`，视频改造和图文 Graph 含未提交文件。实施前从当前工作树复核入口和 Alembic head。 [Project 6 提交](https://github.com/NeoSongNB/Project6_AI_Data_Platform/commit/abed29508094bce01544b983443e6b072cac7c39)

| 源码核对项   | Project 6 实现                                                                                                                      | 项目 A 接入决策                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| ------- | --------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 素材记录与检索 | `Material` 使用整数 ID，保存 `oss_key`、显示信息、JSONB 标签和 `folder_id`，目录也以 `file_type=folder` 记录。`/list` 支持分页、文件名/标题/描述/标签搜索，标签和关键词检索可跨目录。   | 用 UUID `Asset`、独立文件夹表及项目 A 的用户归属，借鉴字段和界面行为。可组合的文件夹、来源和标签条件一起应用。 [数据模型](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/models/chat.py#L260) · [列表查询](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/routers/materials.py#L193)                                                                                                                                                                        |
| 上传与读取   | 路由提供预签名 PUT、`POST /upload` 登记和 `/upload/proxy`。`MaterialView` 的上传入口实际走代理接口，代理端一次读入文件。预览和下载返回一小时有效的签名 GET，下载计数在签发时增加。              | 视频采用浏览器直传，配图采用服务端 SDK。借鉴签名和文件视图，在项目 A 补齐上传会话、对象校验、私有 Bucket 和短时签名。 [上传路由](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/routers/materials.py#L279) · [前端入口](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/frontend/src/components/MaterialView.tsx#L1237) · [TOS 封装](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/services/tos_service.py) |
| 鉴权与确认   | 素材路由挂载处和所审素材端点未接入按用户归属的认证依赖。登记接口采信客户端的 `oss_key`、`file_size` 和 `uploaded_by`，未查询 TOS 对象。签名方法接收 `content_type` 参数，但原实现未将它传入签名 SDK。 | 每个入口复用 `current_owner`，由后端发放并校验会话，确认阶段以服务端对象信息为准，联调验证 SDK 实际签名的请求头。 [应用入口](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/main.py#L77) · [上传登记](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/routers/materials.py#L312) · [签名方法](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/services/tos_service.py#L37)                     |
| 删除与目录   | 删除会尝试删除 TOS 对象，随后硬删 DB 记录。原存储适配器删除失败返回 `False`，该路由未判断返回值。目录删除递归处理子项，移动接口带喜报分类限制。                                                  | 先做回收站和恢复，空目录才允许删除。永久物理清理另行交付并为对象删除失败保留重试信息。 [删除素材](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/routers/materials.py#L670) · [文件夹路由](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/routers/materials.py#L1491)                                                                                                                                                                                    |
| 原领域与知识库 | 素材路由耦合学员/喜报绑定、打码和面向知识库的 CSV 导出。原知识服务处理聊天会话及标注对话，提供 pgvector 检索及回退实现。                                                              | 从项目 A 的业务模型重写通用模块。学员、喜报、打码、微信 ETL、销售 Prompt 和旧数据导入均在本次范围之外。文档索引与 RAG 留到独立阶段。 [知识服务](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/backend/app/services/knowledge.py)                                                                                                                                                                                                                                                                                                              |

以源码确认行为并独立实现项目 A 的接口和组件。原 README 标注 MIT，同时说明当前仓库缺少独立许可证文件。 [授权说明](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/abed29508094bce01544b983443e6b072cac7c39/README.md#L98)

## 2. 在项目 A 内接入

沿用项目 A 的 FastAPI、异步 SQLAlchemy、PostgreSQL、Alembic、React 和 Bearer 会话。在后端注册 `/api/v1/assets`，让视频入口和图文存储适配器共用 `AssetService`。前端工作台提供素材管理页与参考素材选择器。接入使用项目 A 自己的库表和 TOS 配置，运行时无需启动 Project 6。

| 组件 | 职责 |
| --- | --- |
| 私有 TOS Bucket | 保存 MP4、图片和待确认的临时对象。发布对象键由服务端生成，预览和下载按需获取短时 GET 链接。 |
| `assets` | UUID、`owner_id`、文件名、核验后的 MIME 与字节数、`media_type`、业务分类、标题、描述、JSONB 标签、唯一对象键、状态和时间戳。文件夹字段随目录阶段启用。 |
| `asset_upload_sessions` | 保存所有者、临时键、候选发布键、预期字节数和 MIME、来源、幂等键及请求指纹、会话状态、过期时间和最终 `asset_id`。 |
| `asset_relations` | 用 `asset_id`、`owner_id`、`related_type`、`related_id`、`relation_type` 记录来源。来源关系由服务端推导，设置唯一约束。多态引用由服务层检查对象归属及彼此关系。 |
| `asset_folders` | 管理同一所有者的目录树。限制同级重名、跨用户移动和循环移动，空目录才允许删除。 |

Asset 仅在对象检查和业务提交成功后以 `active` 状态可见。素材搜索从 `owner_id + active` 开始，再加业务过滤条件并稳定分页。软删除改为 `trashed`，停止新签名和新引用，已签发链接按原有效期失效。恢复依赖对象仍存在。读写目录、标签、来源、预览或下载都执行归属校验。删除素材保留任务、Clip、文章、审核和已落地的来源历史。

首轮支持 MP4 与可安全预览的栅格图片（PNG、JPEG、WebP）、手动上传、视频成品归档、图片自动归档、素材查询和显式引用。接着交付目录、批量标签和回收站。音频、文档和文本素材、永久清理、RAG 和自动内容包沿总体架构后续展开。原视频仍在浏览器本地，抽取音频仍供视频任务临时分析，文章与审核记录仍在图文业务库。

## 3. 两条工作流怎样配合

```mermaid
flowchart TD
    V["本地长视频"] --> P["ASR 与 LLM 生成 Clip Plans"]
    P --> C["浏览器裁切 MP4"]
    C -->|用户选择保存| A["素材中心"]
    D["选题方向"] --> W["图文生产"]
    P -.->|可选的片段文本上下文| W
    A -.->|用户选择参考素材| W
    W --> R["选题审核与文章审核"]
    R -->|文章通过| I["并行生成配图"]
    I -->|逐张自动归档| A
```

### 3.1 视频裁切与成品归档

1. 浏览器提取并上传音频，后端 Worker 运行 ASR 和 LLM，将 Clip Plans 写入业务库。用户可查看可访问片段的标题、摘要和时间范围。
2. 浏览器使用原视频和现有 FFmpeg.wasm 裁切。保留本地下载流程，在任务详情页增加「保存到素材中心」。当前 `videoClipExporter.ts` 对外只返回单片 MP4 或批量 ZIP。接入时复用裁切逻辑，向归档调用方交付逐 Clip 的 MP4 `Blob` 或流及 `clip_id`，批量本地下载仍可使用 ZIP。
3. 每个选中的 Clip 单独发放会话、直传、确认。服务端以授权 Clip 反查 Task，写入 `derived_from` Clip 和 `generated_from` Video Task 来源。确认成功后界面展示素材入口。每个导出动作使用独立幂等键，同次重试复用，用户重新裁切得到的新成品允许单独归档。
4. 归档失败单独显示和重试。视频分析任务仍可查看，本地 MP4 仍可下载。素材落库前的会话和临时对象由素材中心负责处理。

### 3.2 图文生产与配图归档

1. 图文从 `topic_direction` 独立创建。可选 `video_task_id`、`clip_ids` 和 `reference_asset_ids`，提交时校验归属。服务端把 `video_task_id` 映射为 `backend/app/content/context.py` 的 `load_clip_context` 所用的 `task_id` 参数，读取 Clip 文本。Clip Plans 入库可读后即可开始图文生产，MP4 上传与图文启动可并行发生。
2. 用户也可以从素材中心选本人可用的图、视频或后续开放的其他素材。创建接口将授权后的 ID 和有界的标题、描述、标签等文本快照交给 Planner/Writer。当前范围只用文本上下文，引用不会触发下载二进制、视频识别或 RAG。历史记录保留生成时的引用，重新打开素材仍按当前归属和状态校验。
3. 选题通过后写文章，文章通过后提炼视觉要点并行生图。当前 `build_content_graph` 已注入 `store_image(workflow_id, index, content)`。生产接入时通过业务适配器补足已审核文章版本、当前执行标识和持久化图片项，由服务端复用同一个 `AssetService` 与 TOS SDK。
4. 每张图校验实际格式和大小，上传后在同一 DB 事务写 Asset、图文工作流/文章版本/图片项来源和图片项 `asset_id`。图文只登记实际提交成功的配图。单图失败保留其他成功项，详情返回可访问的 Asset ID，预览时再申请链接。
5. 图片生成、上传和提交分开记录。`workflow_id + image_index` 对应固定图片项和已审核文章版本。在重新生成前检查可恢复产物或已上传对象，建档失败优先补建档，上传失败优先用已保存的产物补传。生成后的 bytes 先放到生命周期可控的持久暂存，完成后清理。取消和归档提交以执行标识及锁或比较更新判定先后，取消先提交时，迟到结果只进入清理流程。

## 4. 上传和访问契约

以下路径使用 `/api/v1` 前缀。Asset ID 与 UploadSession ID 均为 UUID。前端只从响应取实际签名请求头和有效期，令牌只发给项目 A API。

| 接口 | 请求和行为 |
| --- | --- |
| `POST /assets/uploads` | `Idempotency-Key` 请求头。提交 `filename`、`mime_type`、`size_bytes`、`media_type`、`category`、可选标题/描述/标签和可选的 `source_clip_id`。待上传时返回 `upload_id`、`upload_url`、`required_headers`、`expires_in`。同一用户、幂等键和请求指纹复用会话；会话已完成时返回 `upload_id`、`status=completed` 和 `asset_id`。输入变化须使用新键。 |
| `POST /assets/uploads/{upload_id}/complete` | 空请求体。确认服务读取会话，并使用自己的 TOS 客户端验证、发布和建档。返回 Asset；同一会话的完成重放返回同一 `asset_id`。 |
| `DELETE /assets/uploads/{upload_id}` | 取消未完成会话并标记待清理，已完成素材按素材生命周期处理。 |
| `GET /assets`、`GET /assets/{id}` | 查询当前用户的可用素材及分页结果。筛选支持关键词、类型、分类、标签和来源。目录上线后增加 `folder_id`。详情含归属校验后的来源信息。 |
| `PATCH /assets/{id}`、`GET /assets/{id}/relations` | 修改可编辑元数据或读取来源。上传确认、生成归档时产生的来源保持可追溯。 |
| `GET /assets/{id}/preview`、`GET /assets/{id}/download` | 对有权访问的 `active` 素材签发短时 GET，返回 `url`、`filename`、`mime_type`、`expires_in`。视频预览支持 Range，下载设置 attachment 文件名，链接过期后可重新签发。 |
| `DELETE /assets/{id}`、`GET /assets/trash`、`POST /assets/{id}/restore` | 执行软删除、查询回收站或恢复。目录与标签使用 `/folders`、`/tags` 和 `/assets/batch-tags`。 |

### 4.1 确认、重试与清理

1. **申请。** `current_owner` 提供所有者。校验文件类型、大小上限、来源和允许的分类。`video_clip` 类别要求有效的 `source_clip_id` 和 MP4，上传的源对象键由服务端分配。上传 URL 有效期可配置，过期后在有效会话内用原幂等键重新申请。Bucket CORS 允许工作台来源和实际使用的 PUT、GET、HEAD 请求及所需请求头。
2. **上传并确认。** 浏览器按返回的签名请求头 PUT。后端根据会话临时键执行 HEAD 和必要的对象内容探测，核验存在性、字节数、MIME 和文件格式。完成时重新校验 Clip/Task 归属与可用状态。文件名、MIME 等客户端声明只作为待核对的期望值。
3. **发布。** 浏览器 PUT 只签临时键。由服务端使用待确认对象的版本或条件复制发布到服务端写入的候选键，核验发布对象后才建档。实现时用锁或带租约的比较更新争抢确认，候选键按尝试隔离并预先记录，只有当前持有者能提交。签名和条件复制对所用 SDK 的支持须在联调中验证。校验后仍有效的浏览器 PUT 只可能改临时对象。
4. **提交和补偿。** `Asset + 来源关系 + completed 会话` 在同一 DB 事务提交，唯一约束兜底。发布成功但事务失败时，从会话的候选键恢复确认或回收未采用对象。对象缺失、上传过期和确认处理中使用可区分的错误状态。清理等待原 PUT 过期之后处理临时键，只删除已确认未被引用的候选对象，存储删除失败保留可重复执行的清理记录。
5. **并发与错误。** 外部 SDK 的同步 IO 放到线程池，限制上传和归档并发。跨用户资源返回 `404`，未认证返回 `401`，状态或幂等键冲突返回 `409`，文件声明或实物不合格按约定返回 `413`、`415` 或 `422`，存储暂时不可用返回 `503`。日志记录内部 ID、阶段和错误码，避免记录完整预签名 URL 或凭据。

## 5. 给 Codex 的工作清单

### 5.1 固定实施基线

- [ ] 检查 `git status`、项目 A 的 `main.py`、认证依赖、`db.py`、视频/图文入口和实际 Alembic heads。审查时已有视频迁移 `a614c19d823e`，从实施当天的实际 head 接续，保留正在开发的工作树改动。
- [ ] 验证 `TaskDetailPage.tsx` → `videoClipExporter.ts` 的单片下载和批量 ZIP，确认逐 Clip 输出接入点。核实 `content/workflow.py` 的 `store_image` 与生产图文 API、持久图片项、重试和取消的实现进度。若后三者尚未接入，可先验证独立素材与视频，待图文业务落库和执行入口完成后绑定生产适配器。

### 5.2 交付可独立验收的 Asset 模块

- [ ] 增加 `assets`、`asset_upload_sessions`、`asset_relations` 模型、索引与 Alembic 迁移。约束对象键唯一、同一会话唯一归档、同一所有者幂等键唯一，以及来源关系唯一。验证空库及已有视频数据的升级路径。
- [ ] 在项目 A 增加私有 TOS 配置和可注入的存储适配器，实现签名、HEAD、格式探测、条件发布和清理。采用独立测试 Bucket 或前缀。配置模板只写变量名和占位符，使用项目 A 自己的 `TOS_ACCESS_KEY`、`TOS_SECRET_KEY`、`TOS_ENDPOINT`、`TOS_REGION`、`TOS_BUCKET`，另加签名有效期和文件大小上限。默认以 Mock 存储联调。
- [ ] 实现创建会话、完成、取消、授权读取、分页搜索、预览、下载和元数据更新。部署或修改 Bucket CORS 时验证来源、签名请求头、MP4 Range 和下载文件名，再用合成文件执行直传 → 确认 → 读取的 TOS 集成检查。
- [ ] 在 React 的受保护路由注册素材页，复用会话和 API 客户端。提供手动上传、分页/筛选、详情、预览、下载和来源回链。

### 5.3 接入两条工作流

- [ ] 从既有裁切器暴露逐片 MP4，增加「保存到素材中心」和每片上传状态。服务端通过 `source_clip_id` 派生并验证 Task 来源，保留单片下载与批量 ZIP 回归。
- [ ] 将 `reference_asset_ids` 接入图文创建 API 与素材选择器，复用 `load_clip_context` 校验视频上下文。把经授权、有长度和数量上限的素材文本快照交给图文输入，保持两道审核及现有 SSE 行为。
- [ ] 实现 `store_image` 的生产适配器。持久化每个图片项的批准版本、当前执行标识、产物暂存引用、失败阶段和 Asset ID，落实逐项幂等、补传、补建档以及取消后的迟到结果处理。页面显示部分成功及失败项重试。

### 5.4 完成素材管理与验收

- [ ] 加入独立目录、批量标签、回收站和恢复。目录移动验证归属和树结构，空目录才删除。接通未完成上传及未采用对象的清理。永久物理删除、文件代理上传、用户手动管理通用关系和 RAG 接口在后续单独验收。
- [ ] 用 PostgreSQL 验证 JSONB 标签过滤、唯一约束和并发提交；用 Mock TOS 验证对象缺失、超限、MIME/格式不匹配、上传凭证过期、完成重放、并发确认与取消、TOS 成功后 DB 失败及清理重试。
- [ ] 用两个用户跑权限验收，覆盖详情、上传确认、签名、来源关联、标签、目录和引用。用 Mock 模型跑「仅选题」「Clip Plans 已出但尚未裁切」「显式选择已有素材」三条图文用例，以及单图部分失败、补传、补建档、取消后迟到结果。验收本地 MP4/ZIP 下载和视频任务状态未受归档失败影响。
- [ ] 交付时报告实际 migration、API、页面入口和测试结果，标明 Mock 与真实 TOS 联调的范围。涉及真实付费模型时，另行明确模型、用途、调用次数及费用风险并取得用户批准。
