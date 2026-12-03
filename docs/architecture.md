# 项目A：AI 多模态视频处理与素材管理平台

> 2026-12-03 更新：项目 A 已使用 Celery + Redis 的独立视频和图文队列。PostgreSQL 保存投递记录、业务状态和 LangGraph 检查点。本文保留 Project 5、Project 2 的调研基线及早期设计，当前启动方式、任务投递与恢复规则见 [README](../README.md#快速开始)。

> [!NOTE]
> 本页记录项目设计与分阶段实施过程。视频链路的当前契约见 [多模态增量改造](#2026-12-02-视频多模态增量改造)，运行入口见 [README](../README.md)。

**后端架构设计与 API 契约**

> 版本：后端架构修订版 v3\
> 日期：2026-11-30\
> 设计范围：后端业务链路、模块职责、API 契约、数据库模型、异步执行与可靠性\
> 说明：本文件先冻结后端设计；前端页面、组件和交互架构另行编写。

---

## 0. 文档说明

### 0.1 设计状态标记

| 标记 | 含义 |
| --- | --- |
| **\[现有\]** | 原项目代码中已经有对应实现 |
| **\[复用改造\]** | 原项目存在相近实现，需要调整业务或接口 |
| **\[新增设计\]** | 整合后的项目需要新增，不能描述为已经实现 |
| **\[暂缓\]** | 第一阶段不做，后续按需求评估 |

本文以三个基础项目的实际代码为复用依据：

1.  Project 5：视频切片 Agent
2.  Project 2：自媒体运营 Agent
3.  Project 6/8：AI 数据中台与素材管理中心

本文描述整合后的目标架构。素材中心的源码审查、分期接口与实施清单见 [素材中心接入](asset-center.md)，对应项目 A 尚待实现的能力。

---

## 1. 项目定位与业务边界

### 1.1 项目定位

**平台提供两个独立入口。视频裁切工作流接收本地长视频，识别值得保留的片段，由用户在浏览器中选择并裁切。自媒体内容生产工作流接收选题方向，依次完成候选选题、选题审核、长文章、文章审核和配图生成。两条工作流分别启动和运行，产物可归档到同一素材中心。**

项目的核心价值：

-   从长视频中发现值得传播的片段。
-   根据用户给出的方向生成候选选题，并通过人工审核确定创作主题。
-   围绕选定主题生成长文章，支持人工反馈和多轮改写。
-   从审核通过的文章中提炼视觉要点，并行生成配图。
-   统一保存、检索、预览和复用视频、图片、文章等内容资产。

### 1.2 两条工作流与一个素材中心

| 模块 | 主要职责 | 基础项目 |
| --- | --- | --- |
| 视频裁切工作流 | 后端转录音频并生成 Clip Plans，浏览器按用户选择裁切 MP4 | Project 5 |
| 内容生产工作流 | 选题生成与审核、长文章生成与审核、视觉要点提炼、并行生图 | Project 2 |
| 素材中心 | 文件存储、元数据、分类、标签、检索、预览、下载、资产关联 | Project 6/8 |

两条工作流共享项目 A 内的素材中心。视频成品由用户选择归档，图文配图生成后逐张自动归档，选题、文章和审核记录保存在图文业务库。图文可提前引用 Clip Plans，也可主动选择已有素材作为文本上下文。详见 [3. 两条工作流怎样配合](asset-center.md#3-%E4%B8%A4%E6%9D%A1%E5%B7%A5%E4%BD%9C%E6%B5%81%E6%80%8E%E6%A0%B7%E9%85%8D%E5%90%88)。

### 1.3 必须明确的技术边界

#### 视频处理边界

-   原始视频默认保留在用户浏览器本地。
-   浏览器使用 FFmpeg.wasm 从原始视频中提取音频。
-   后端接收音频，调用 ASR 和 LLM，生成带时间范围的 Clip Plans。
-   用户选择片段后，浏览器使用 FFmpeg.wasm 从原视频中裁剪对应片段。
-   后端不负责渲染、拼接、加字幕、加特效或生成最终 MP4。
-   用户选择将裁剪好的 MP4 保存到素材中心时，浏览器再上传成品。

因此，本项目不是完整的视频编辑器。**后端负责理解内容和确定裁剪区间，浏览器负责实际裁剪。**

#### 内容生产边界

-   用户仅输入选题方向即可从自媒体工作台独立启动，也可选择有权限的视频任务、Clip 或参考素材作为上下文。Clip Plans 可读后即可联动，无需完成 MP4 裁切。
-   默认生成 5 个候选选题、800～1200 字的长文章、3 张并行配图，均可通过创作参数调整。用户选择一个候选选题，或驳回整轮候选并提交改进建议。
-   选题通过后，Writer 才开始生成长文章。
-   长文章生成后进入第二个人工审核关卡。
-   文章被驳回时，AI 根据反馈重新生成文章，再次等待审核。
-   文章通过后，Visualizer 从文章中提炼视觉要点，再由 ImageService 并行生成图片。
-   图片上传 TOS，并在素材中心创建 Asset 记录；文章和选题作为内容数据持久化。

因此，这条链路不是单独的图片生成器，而是**从选题到文章再到视觉素材的完整自媒体内容生产工作流**。

两个人工审核关卡必须区分： 1. 选题审核：通过后进入文章生成；不通过则根据反馈重新生成候选选题。 2. 文章审核：通过后进入视觉提炼和生图；不通过则根据反馈重新生成文章。

#### 多模态能力边界

项目名称中的"多模态"描述的是平台涉及视频、音频、文本和图片等多种内容形态。

当前 Project 5 的视频内容分析主要基于：

`音频 → ASR 转录文本 → LLM 分析`

不能将其描述为已经具备逐帧视觉理解、人物识别或镜头级视频语义分析。

### 1.4 最终输出

| 输出 | 具体内容 | 产生位置 |
| --- | --- | --- |
| 视频 | 用户选择并在浏览器裁剪的 MP4 | 浏览器 FFmpeg.wasm |
| 图片 | 文章配图、封面图、宣传图等 | 内容生产工作流的 ImageService |
| 文字 | 选题、长文章、标题、摘要、发布文案、视觉要点、标签 | LangGraph 内容生产工作流 |

原始视频默认不上传后端；音频作为视频分析任务的临时输入；最终视频由用户选择归档，生成图片逐张自动归档。文章、选题和审核记录保存在 PostgreSQL。

## 2. 三个基础项目的复用与改造

### 2.1 Project 5：视频裁切工作流

仓库：[Project5_Video_Slice_Agent](https://github.com/NeoSongNB/Project5_Video_Slice_Agent)

#### 可直接复用的能力

| 原模块 | 原职责 | 整合后的处理 |
| --- | --- | --- |
| `api/upload.py` | 接收视频或浏览器提取后的音频 | 保留音频上传能力，统一返回 upload_id |
| `api/tasks.py` | 创建、列表、详情、重试、删除、SSE | 保留任务管理主体，增加用户隔离和统一 API |
| `api/clips.py` | Clip 查询、编辑与选择 | 保存片段标题、标签和勾选状态 |
| `services/task_runner.py` | 进程内 asyncio Worker | 保留任务调度机制 |
| `workers/pipeline.py` | 音频 → ASR → LLM → Clip Plans | 保留核心 Pipeline |
| `services/transcriber.py` | Groq Whisper 转录、长音频处理 | 保留 |
| `services/analyzer.py` | 基于转录内容的片段分析 | 保留并扩展标签字段 |
| `services/task_progress.py` | 更新任务进度 | 保留 |

#### 必须调整的地方

1.  不再让前端传递服务器绝对路径。
2.  音频上传返回 `audio_upload_id`，任务创建时通过 ID 关联音频。
3.  统一任务状态和 SSE 接口命名。
4.  增加用户归属字段。
5.  Clip 增加标签、用户选择状态等字段。
6.  用户选择归档时，浏览器通过素材中心会话直传 MP4，服务端校验并关联 Clip 和 Task。

#### 需要保留的真实实现约束

当前 Project 5：

-   使用多个 asyncio Worker 协程处理任务。
-   所有 Worker 共享一把 `asyncio.Lock`。
-   锁只保护任务领取阶段，不保护 Pipeline 执行阶段。
-   领取任务后释放锁，多个 Pipeline 可以并行执行。
-   当前锁只在单个 Python 进程内有效。
-   `_reset_interrupted_tasks()` 会将处理中断的任务重置为 pending，重新执行任务。
-   后端只保存音频、转录结果和 Clip Plans，不保存浏览器裁剪得到的最终 MP4。
-   当前 `export.py` 没有实际的后端视频导出接口。

### 2.2 Project 2：自媒体内容生产工作流

仓库：[Project2-Social-Media-Operations-Agent](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent)

#### 原项目真实工作流

Project 2 已经包含选题、长文章和图片生成，不是只有图片生成：

```text
用户输入 topic_direction
        ↓
topic_selection 子图
  ├─ plan_topics_node：生成多个候选选题
  └─ human_select_topic_node：interrupt 等待用户选择
        ↓
write_draft_node：生成长文章
        ↓
human_review_node：interrupt 等待文章审核
  ├─ approve → extract_visuals_node
  └─ reject + feedback → write_draft_node
        ↓
generate_images_node：根据视觉要点并行生成图片
        ↓
END
```

#### 已有能力与整合方式

| Project 2 原模块 | 当前职责 | 项目 A 的处理 |
| --- | --- | --- |
| `graph/subgraphs/topic_selection.py` | 选题生成后暂停，等待用户选择一个选题 | 保留子图结构；扩展为支持驳回全部候选并带反馈重新生成 |
| `graph/nodes/planner.py` | 根据 `topic_direction` 生成候选选题 | 保留，以选题方向启动，可选注入视频任务、Clip 和参考素材上下文 |
| `graph/nodes/writer.py` | 根据 `selected_topic` 生成长文章；支持反馈重写 | 保留，以已选选题和审核反馈写作，可选注入已选参考上下文 |
| `workflow.py` 中的 `human_review_node` | 文章审核；通过进入 Visualizer，驳回回到 Writer | 保留双向路由 |
| `graph/nodes/visualizer.py` | 从文章提炼视觉要点，并调用图片服务 | 保留视觉要点提炼；将图片存储改为 TOS + AssetService |
| `graph/state.py` | `AgentState` 保存选题、文章、审核、视觉和图片结果 | 扩展为项目 A 的 `ContentProductionState` |
| `graph/utils.py` | 获取 LangGraph Checkpointer | 保留 PostgreSQL Checkpoint |
| `api/v1/workflow.py` | 启动、查询状态、恢复、历史、SSE | 保留 API 模式，改为项目 A 的业务 ID 和接口契约 |

#### 必须明确的源码差异

-   当前 Project 2 的选题子图是"生成候选选题 → 用户选择一个"，并没有"驳回全部选题 → 根据反馈重新生成候选"的分支。
-   当前 Project 2 的文章审核已经支持 `approve` 和 `reject`；驳回时会把反馈传给 Writer 重新生成文章。
-   项目 A 需要在选题子图中新增"reject + feedback → plan_topics"循环。这是整合时的业务增强，不能说成原项目已经实现。
-   当前 Project 2 通过 API 调用 `graph.ainvoke()` 运行到 `interrupt()`，通过 `Command(resume=...)` 恢复；文章生成流式输出使用 `graph.astream_events()`。第一阶段不额外引入独立 Content Worker。
-   当前图片服务将图片保存到本地 `static/images/generated`；整合后必须改为 TOS 对象存储和 Asset 元数据持久化。

#### 整合后的内容生产链路

```text
load_context
  ↓
topic_selection 子图
  ├─ plan_topics
  └─ topic_review / interrupt
       ├─ approve + selected_topic_id → END
       └─ reject + feedback → plan_topics（重新生成候选）
  ↓
write_article
  ↓
article_review / interrupt
  ├─ approve → extract_visuals
  └─ reject + feedback → write_article（重新生成文章）
  ↓
generate_images（并行）
  ↓
persist_assets
  ↓
END
```

内容生产复用 Project 2 的独立选题入口，并可选用视频任务、Clip 与参考素材。RAG 在后续知识检索阶段接入。

### 2.3 Project 6/8：素材中心与 RAG

仓库：[Project6_AI_Data_Platform](https://github.com/NeoSongNB/Project6_AI_Data_Platform)

#### 源码审查与接入边界

已审查 Project 6 `main` 的 `abed295`。原仓库的 `Material`、`/api/materials` 和 `tos_service.py` 提供元数据管理、分页、标签、目录及 TOS 签名能力。原前端上传走代理，上传登记采信客户端提交的对象键和上传者，所审路由缺少按用户归属校验。项目 A 在自身 FastAPI 内建设独立 Asset 模块，复用已有认证、异步数据库和迁移体系，加入上传会话、TOS 确认、幂等、来源追踪和软删除。

素材接入参考通用存储和管理行为。Project 6 的学员、喜报、打码、微信 ETL 与销售知识数据留在原仓库。原知识库以聊天会话和标注为数据源，其检索思路供后续 RAG 参考。审查证据和分期见 [1. Project 6 仓库审查](asset-center.md#1-project-6-%E4%BB%93%E5%BA%93%E5%AE%A1%E6%9F%A5)。

#### RAG 数据源调整

新项目的知识来源：

-   品牌规范与账号定位说明。
-   产品介绍、产品参数和产品说明书。
-   平台运营规则、内容发布规范。
-   用户上传并明确选择纳入知识库的参考文档。
-   用户明确选择纳入知识库的历史高质量文案。

知识资料的纳入方式：

1.  用户先通过素材中心上传 PDF、DOCX、TXT 等文件，文件进入 TOS，元数据写入 `assets`。
2.  用户在素材管理中选择某个 Asset，执行"加入知识库"操作。
3.  后端创建 `knowledge_documents`，关联 `asset_id`，并记录分类、版本和用户归属。
4.  后端执行解析、清洗、Chunking、Embedding，将向量写入 `knowledge_chunks`。
5.  文档状态变为 `indexed` 后，选题 Planner 和文章 Writer 才能检索到它。
6.  用户更新资料时创建新版本并重新索引；用户移除知识文档时删除对应向量，但不必删除原始 Asset。

**不是所有素材都会自动进入 RAG。** 用户上传只是成为素材；只有明确注册为 KnowledgeDocument 并完成索引后，才会参与检索。

Project 6 原来的知识接口围绕聊天会话和销售数据，不应直接作为新项目的知识 API。

---

## 3. 后端总体架构

### 3.1 架构形态

采用**模块化单体 + 进程内异步 Worker + LangGraph 工作流**。

不拆成多个微服务。FastAPI 作为统一后端入口，各业务模块通过 Service 调用，不通过 HTTP 在内部互相调用。

### 3.2 后端逻辑架构图

```mermaid
flowchart TB
    CLIENT["浏览器 / Web 工作台"]

    subgraph API["FastAPI API 层"]
        AUTH["Auth API"]
        VIDEO_API["Video Task API"]
        CONTENT_API["Content Workflow API"]
        ASSET_API["Asset API"]
        KNOWLEDGE_API["Knowledge API"]
    end

    subgraph DOMAIN["业务服务层"]
        VIDEO_SERVICE["VideoTaskService"]
        CONTENT_SERVICE["ContentWorkflowService"]
        ASSET_SERVICE["AssetService"]
        KNOWLEDGE_SERVICE["KnowledgeService"]
    end

    subgraph EXEC["执行层"]
        VIDEO_WORKER["Video Task Runner"]
        VIDEO_PIPELINE["Video Pipeline"]
        GRAPH["LangGraph ContentProductionGraph"]
        TOPIC["Topic Selection Subgraph"]
        WRITER["Article Writer"]
        REVIEW["Human Review"]
        VISUALIZER["Visualizer"]
        IMAGE_SERVICE["ImageService"]
    end

    subgraph AI["AI 能力层"]
        ASR["Groq Whisper"]
        LLM["LLM Provider"]
        EMBEDDING["Embedding"]
        IMAGE_MODEL["Image Generation Provider"]
    end

    subgraph DATA["数据与存储"]
        PG["PostgreSQL"]
        CHECKPOINT["LangGraph Checkpoint"]
        VECTOR["pgvector"]
        TOS["Volcengine TOS"]
        LOCAL["Backend Temporary Storage"]
    end

    CLIENT --> API
    API --> DOMAIN

    VIDEO_SERVICE --> PG
    VIDEO_SERVICE --> LOCAL
    VIDEO_SERVICE --> VIDEO_WORKER
    VIDEO_WORKER --> VIDEO_PIPELINE
    VIDEO_PIPELINE --> ASR
    VIDEO_PIPELINE --> LLM
    VIDEO_PIPELINE --> PG

    CONTENT_SERVICE --> PG
    CONTENT_SERVICE --> GRAPH
    GRAPH --> TOPIC
    GRAPH --> WRITER
    GRAPH --> REVIEW
    GRAPH --> VISUALIZER
    GRAPH --> IMAGE_SERVICE
    TOPIC --> LLM
    WRITER --> LLM
    VISUALIZER --> LLM
    GRAPH --> CHECKPOINT
    GRAPH -.->|"后续阶段接入 RAG"| KNOWLEDGE_SERVICE

    KNOWLEDGE_SERVICE --> PG
    KNOWLEDGE_SERVICE --> VECTOR
    IMAGE_SERVICE --> IMAGE_MODEL
    IMAGE_SERVICE --> ASSET_SERVICE

    ASSET_SERVICE --> PG
    ASSET_SERVICE --> TOS
    KNOWLEDGE_API --> KNOWLEDGE_SERVICE
    ASSET_API --> ASSET_SERVICE
```

说明：视频分析由 Project 5 的 Worker 执行；内容生产工作流沿用 Project 2 的 API 驱动 LangGraph 模式，在人工审核处中断，并由 API 通过
`Command(resume=...)` 恢复。本期图文生产由 API 驱动。

### 3.3 模块职责

| 模块 | 职责 | 不负责什么 |
| --- | --- | --- |
| Auth | 登录、身份认证、用户隔离 | 不处理业务任务 |
| Video Task | 上传音频、创建任务、查询任务和 Clip | 不裁剪 MP4 |
| Video Worker | 领取并执行视频分析任务 | 不处理内容审核 |
| Video Pipeline | ASR、LLM 分析、Clip Plans 保存 | 不调用浏览器 FFmpeg |
| ContentWorkflowService | 创建、查询、恢复内容生产工作流；管理业务 ID 与 Graph Thread | 不替代 LangGraph 节点 |
| LangGraph ContentProductionGraph | 选题生成、选题审核、文章生成、文章审核、视觉提炼和图片生成编排 | 不替代视频任务 Worker |
| ImageService | 并行调用图片模型并返回图片结果 | 不负责选题和文章生成 |
| Asset | 文件对象、元数据、关系和生命周期 | 不负责 AI 生成 |
| Knowledge | 文档解析、向量化和检索 | 不负责文件上传和文件夹管理 |

### 3.4 两条独立工作流的数据流

```mermaid
flowchart TB
    subgraph VIDEO["视频裁切工作流 · Project 5"]
        V0["用户选择本地长视频"] --> V1["浏览器提取音频并上传"]
        V1 --> V2["创建 Video Task"]
        V2 --> V3["Video Worker 执行 ASR + LLM"]
        V3 --> V4["Clip Plans 入库"]
        V4 --> V5["用户选择 Clip"]
        V5 --> V6["浏览器 FFmpeg.wasm 裁切并导出 MP4"]
    end

    subgraph CONTENT["自媒体内容生产工作流 · Project 2"]
        C0["用户输入选题方向"] --> C1["创建 Content Workflow"]
        C1 --> C2["生成候选选题"]
        C2 --> C3{"选题审核"}
        C3 -->|驳回并提交反馈| C2
        C3 -->|通过并选定| C4["流式生成长文章"]
        C4 --> C5{"文章审核"}
        C5 -->|驳回并提交反馈| C4
        C5 -->|通过| C6["提炼视觉要点"]
        C6 --> C7["并行生成图片"]
    end

    V6 -->|按需上传 MP4| ASSETS["素材中心"]
    V4 -.->|可选任务与 Clip 上下文| C1
    C7 -->|图片上传 TOS 并登记素材| ASSETS
    ASSETS -.->|可选参考素材文本| C1
```

视频裁切从本地长视频启动，图文生产从选题方向独立启动。Clip Plans 可读后即可作为图文上下文，素材中心也可提供用户主动选择的参考素材文本。两条链路独立管理状态、失败与恢复。

## 4. 工作流一：视频裁切工作流

### 4.1 业务流程

```mermaid
flowchart TD
    A["浏览器 FFmpeg.wasm 提取 MP3"] --> B["POST /uploads/audio"]
    B --> C["创建 AudioUpload 记录"]
    C --> D["POST /video-tasks"]
    D --> E["写入 tasks: pending"]
    E --> F["task_runner 领取任务"]
    F --> G["Groq Whisper ASR"]
    G --> H["保存 Transcript"]
    H --> I["DeepSeek / LLM 分析"]
    I --> J["时间范围校验、对齐、去重"]
    J --> K["保存 Clip Plans"]
    K --> L["Task completed"]
    L --> M["SSE 推送进度"]
    M --> N["前端获取 Clip 列表"]
    N --> O["用户选择 Clip"]
    O --> P["浏览器 FFmpeg.wasm 裁剪"]
    P --> Q["可选：上传 MP4 到素材中心"]
```

### 4.2 后端处理步骤

#### 第一步：接收音频

接口：`POST /api/v1/uploads/audio`

-   接收浏览器提取的 MP3。
-   使用分块读取，避免一次性将大文件加载到内存。
-   暂存到后端本地临时目录。
-   创建 `audio_uploads` 记录。
-   返回 `upload_id`，不向前端暴露服务器绝对路径。

#### 第二步：创建视频任务

接口：`POST /api/v1/video-tasks`

-   校验 `audio_upload_id` 属于当前用户。
-   将音频上传记录与任务关联。
-   保存原视频文件名、视频时长等元数据。
-   创建状态为 `pending` 的 Task。

注意：原视频文件名和时长是元数据，不代表原始视频已经上传到后端。

#### 第三步：Worker 领取任务

-   `task_runner.py` 启动多个 asyncio Worker。
-   Worker 扫描 PostgreSQL 中的 pending 任务。
-   通过共享的 `asyncio.Lock` 保护任务领取环节。
-   领取成功后更新任务状态并释放锁。
-   Worker 并行执行各自的 Pipeline。

#### 第四步：ASR 转录

-   根据 Task 内部关联的音频路径读取 MP3。
-   通过 HTTP multipart 将音频发送给 Groq Whisper。
-   获取带起止时间戳的转录文本。
-   保存转录结果。

#### 第五步：LLM 分析

-   根据转录内容推荐可独立观看的片段，以表达和主题的自然边界切分。
-   将带时间戳的转录文本分批交给 LLM。
-   识别值得保留的精彩片段。
-   输出标题、摘要、类型、起止时间和传播价值分数等。
-   对时间范围进行校验、对齐和重叠去重。
-   将 Clip Plans 保存到 `clips` 表。

\[新增设计\] 可增加 `tags` 字段，由 LLM 输出片段关键词，供素材检索和后续图片生成使用。

#### 第六步：任务完成与进度通知

-   更新任务状态、进度和错误信息。
-   前端通过 SSE 获取任务进度。
-   前端再调用 Clip 列表接口获取完整片段数据。
-   SSE 只负责任务状态和进度，不承载完整转录和 Clip 列表。

#### 第七步：浏览器实际裁剪

-   用户选择一个或多个 Clip。
-   浏览器重新读取用户本地原视频。
-   FFmpeg.wasm 按 Clip 的 `start_time` 和 `end_time` 裁剪。
-   用户可以下载到本地，也可以上传到素材中心。
-   后端签发上传会话，核验并发布对象，提交 Asset 和 Clip、Task 来源。

### 4.3 视频任务状态

建议对外统一状态：

```text
pending
   ↓
processing
   ↓
transcribing
   ↓
analyzing
   ↓
saving_results
   ↓
completed / failed
```

与 Project 5 当前状态的对应关系：

| 当前状态 | 对外统一状态 | 说明 |
| --- | --- | --- |
| `pending` | `pending` | 等待领取 |
| `downloading` | `processing` | 当前 Worker 已领取任务；并非重新下载原视频 |
| `transcribing` | `transcribing` | ASR 阶段 |
| `analyzing` | `analyzing` | LLM 分析阶段 |
| `uploading` | `saving_results` | 当前 Pipeline 保存 Clip Plans，并非上传 MP4 |
| `done` | `completed` | 任务完成 |
| `failed` | `failed` | 任务失败 |
| `clipping` | 不作为新版本对外状态 | 不代表后端正在裁剪 MP4 |

### 4.4 SSE 设计

接口：

`GET /api/v1/video-tasks/{task_id}/events`

建议推送：

```json
{
  "task_id": "uuid",
  "status": "analyzing",
  "progress": 65,
  "message": "正在分析精彩片段",
  "queue_position": null,
  "updated_at": "2026-11-30T10:00:00"
}
```

事件类型：

-   `progress`：任务进度变化。
-   `completed`：任务完成。
-   `failed`：任务失败。
-   `heartbeat`：连接保活。

现有 Project 5 的 SSE 实现是每隔约 1 秒读取一次数据库并发送进度快照；新版本可以在此基础上比较上次状态，只在数据变化时发送业务事件，并保留心跳。

### 4.5 重试和恢复

当前 Project 5 的恢复策略：

-   服务启动时检查处理中断的任务。
-   将处理中断任务重置为 pending。
-   Worker 重新执行 Pipeline。

这意味着当前不是从 ASR 或 LLM 的中间节点精确恢复，而是重新执行任务。

第一阶段可以保留该策略；后续再增加阶段级结果检查和断点续跑。

---

## 5. 工作流二：自媒体内容生产工作流

### 5.1 业务目标

这条工作流以 Project 2 的自媒体内容生产业务为基线。图文开发与验收以 [图文链路工作清单](content-workflow.md) 为准。

仅输入选题方向即可完成全流程，也可选用本人有权访问的视频任务、Clip 或参考素材。通过两道审核后，系统从已通过的文章提炼视觉要点并并行生图，自动上传 TOS 并建档。

最终输出包括：选定选题、长文章、视觉要点和一组生成图片。

### 5.2 完整工作流

```mermaid
flowchart TD
    A["用户输入选题方向"] --> B["load_context"]
    B --> D["plan_topics：生成候选选题"]
    D --> E{"选题审核"}
    E -->|驳回并提交反馈| D
    E -->|通过并选定| G["write_article：流式生成长文章"]
    G --> H{"文章审核"}
    H -->|驳回并提交反馈| G
    H -->|通过| I["extract_visuals：提炼视觉要点"]
    I --> J["generate_images：并行生图，各图片项调用 store_image"]
    J --> L["输出文章和逐图归档结果"]
```

两个审核关卡的职责不同：

| 审核关卡 | 审核对象 | 通过后的下一步 | 不通过后的处理 |
| --- | --- | --- | --- |
| 选题审核 | AI 生成的候选选题 | 选定一个选题，开始写文章 | 用户提交改进建议，重新生成候选选题 |
| 文章审核 | AI 生成的长文章 | 提炼视觉要点并生成图片 | 用户提交修改意见，Writer 重新生成文章 |

**流程约束：选题没有通过之前，不生成文章；文章没有通过之前，不进入视觉提炼和图片生成。**

### 5.3 LangGraph 节点职责

| 节点 | 职责 |
| --- | --- |
| `load_context` | 加载选题方向、创作参数及可选视频任务、Clip 和参考素材，校验引用权限 |
| `plan_topics` | 根据选题方向、可用参考资料和审核反馈生成候选选题 |
| `topic_review` | 使用 `interrupt()` 暂停，等待用户选定一个选题或驳回全部选题并提交反馈 |
| `write_article` | 根据已选选题、可用参考资料和审核反馈生成或改写长文章 |
| `article_review` | 使用 `interrupt()` 暂停，等待用户审核文章 |
| `extract_visuals` | 从审核通过的文章中提炼适合配图的视觉要点 |
| `generate_images` | 根据视觉要点并行生成图片，并调用 `store_image` 适配器逐项归档 |

### 5.4 两个审核关卡的状态流转

#### 选题审核

```text
plan_topics
    ↓
topic_review / interrupt
    ├─ approve + selected_topic_id
    │       ↓
    │   write_article
    │
    └─ reject + feedback
            ↓
        plan_topics（读取反馈，重新生成候选选题）
            ↓
        topic_review（再次等待审核）
```

当前 Project 2 的 `topic_selection` 子图只实现"生成候选选题 → 用户选择一个"。项目 A 需要增加 `reject + feedback → plan_topics` 的循环，这是新增改造。

#### 文章审核

```text
write_article
    ↓
article_review / interrupt
    ├─ approve
    │     ↓
    │  extract_visuals
    │     ↓
    │  generate_images
    │
    └─ reject + feedback
          ↓
       write_article（读取反馈，重新生成文章）
          ↓
       article_review（再次等待审核）
```

文章驳回后只重新生成文章，不重新生成已通过的选题。选题驳回后只重新生成候选选题，不进入文章生成。

建议分别设置 `topic_revision_count` 和
`article_revision_count`，并记录每次审核动作和反馈，避免两个阶段共用一个修改计数。

### 5.5 ContentProductionState

建议基于 Project 2 的 `AgentState` 扩展为
`ContentProductionState`，将选题审核与文章审核的状态字段分开。

| 字段 | 含义 |
| --- | --- |
| `workflow_id` | 内容生产业务 ID |
| `topic_direction` | 用户输入的大致选题方向 |
| `reference_asset_ids` | 可选，用户主动选择的参考素材 |
| `video_task_id`、`clip_ids` | 可选视频来源引用与 Clip Plans |
| 创作参数与来源快照 | 候选数量、文章目标长度、图片数量和可用来源的文本快照 |
| `topic_candidates` | AI 生成的候选选题列表 |
| `selected_topic_id` | 用户最终选定的候选选题 ID |
| `selected_topic` | 选定的选题文本 |
| `topic_review_feedback` | 选题驳回意见 |
| `topic_revision_count` | 选题修改轮次 |
| `article_title` | 文章标题 |
| `article_outline` | 文章大纲 |
| `article_content` | 长文章正文 |
| `article_version` | 当前文章版本 |
| `article_review_feedback` | 文章驳回意见 |
| `article_revision_count` | 文章修改轮次 |
| `visual_points` | 从审核通过的文章中提炼的视觉要点 |
| `image_generation_items` | 每张图片的生成状态和结果 |
| `generated_asset_ids` | 生成图片对应的 Asset ID |
| `node_metrics` | 节点耗时、Token 和模型信息 |
| `status` | 当前工作流状态 |
| `error` | 错误信息 |

### 5.6 工作流状态

建议对外统一状态：

```text
queued
  ↓
generating_topics
  ↓
topic_review_pending
  ├─ reject → regenerating_topics → topic_review_pending
  └─ approve → writing_article
                    ↓
              article_review_pending
                ├─ reject → rewriting_article → article_review_pending
                └─ approve → extracting_visuals
                                  ↓
                             generating_images
                                  ↓
                          persisting_assets
                                  ↓
                         completed / partial_failed / failed
```

### 5.7 Checkpoint、中断与恢复

沿用 Project 2 的执行方式：

-   `ContentWorkflowService` 创建业务记录，并为工作流分配唯一 `thread_id`。
-   Service 调用 LangGraph `ainvoke()`，Graph 执行到选题审核节点时通过 `interrupt()` 暂停。
-   用户审核选题后，API 根据 `thread_id` 调用 `Command(resume=...)` 恢复。
-   选题驳回时，Graph 将反馈传给 `plan_topics`；选题通过时，Graph 进入文章写作。
-   文章审核节点同样使用 `interrupt()`；驳回后恢复到 Writer，通过后进入 Visualizer 和图片生成。
-   PostgreSQL `AsyncPostgresSaver` 保存 Graph Checkpoint。
-   文章生成流式输出复用 Project 2 的 `astream_events()`，通过 SSE 输出生成过程。

**本期图文生产不增加独立 Content Worker。** Project 2 当前是由 API 驱动 Graph、在 interrupt 处暂停、由 API 恢复。只有未来确实需要将内容生成任务排队、跨进程调度时，再考虑增加独立 Runner。

### 5.8 业务数据与 Checkpoint 的分工

| 数据 | 保存位置 | 用途 |
| --- | --- | --- |
| Graph 执行状态 | LangGraph Checkpoint | 中断、恢复、历史状态 |
| 工作流业务记录 | `content_workflows` | 用户归属、状态、列表查询 |
| 候选选题 | `topic_candidates` | 选题候选、选择状态和版本 |
| 长文章版本 | `content_articles` | 文章内容、审核状态和版本 |
| 审核记录 | `content_reviews` | 选题/文章审核动作和反馈历史 |
| 图片生成结果 | `image_generation_items` | 每张图片的 Prompt、状态、Asset ID、错误 |
| 图片文件本体 | TOS | 图片持久化 |

### 5.9 图片存储改造

Project 2 原有图片服务写入 `static/images/generated`。项目 A 的 `build_content_graph` 已预留 `store_image` 回调。生产接入由服务端适配器将配图交给 AssetService，经持久暂存、TOS 上传与数据库提交后返回 Asset ID。每张图独立记录生成、上传、建档状态，并绑定已通过的文章版本。详见 [3.2 图文生产与配图归档](asset-center.md#32-%E5%9B%BE%E6%96%87%E7%94%9F%E4%BA%A7%E4%B8%8E%E9%85%8D%E5%9B%BE%E5%BD%92%E6%A1%A3)。

## 6. 素材中心

### 6.1 模块定位

项目 A 的 AssetService 管理存储凭证、素材元数据、检索、预览、下载和来源。PostgreSQL 保存所有者、对象键、属性与来源，私有 TOS Bucket 保存实际文件，访问时签发短期链接。前端经登录后访问素材页或在工作流内选择素材。模块与两条工作流位于同一个 FastAPI 应用内。

### 6.2 分期与分类

`media_type` 表示媒体形态，`category` 表示业务用途。先交付 MP4 和 PNG、JPEG、WebP，覆盖成品视频、图文配图和手动上传。接着加入独立目录、批量标签和回收站。音频、文档、文本素材及其知识索引属于后续扩展。

### 6.3 素材上传链路

```mermaid
sequenceDiagram
    participant FE as 浏览器
    participant API as 项目 A API
    participant TOS as 私有 TOS
    participant DB as PostgreSQL

    FE->>API: POST /assets/uploads
    API->>DB: 保存有归属的上传会话
    API-->>FE: upload_id、预签名 PUT 和请求头
    FE->>TOS: PUT 到临时对象键
    FE->>API: POST /assets/uploads/{id}/complete
    API->>TOS: 核验并发布到服务端控制的对象键
    API->>DB: 提交 Asset、来源与会话状态
    API-->>FE: 返回 Asset ID
```

对配图，图文服务端直接调用存储适配器与 AssetService。两种路径共享文件核验、归属与最终建档规则。确认失败或重放按会话恢复，完整契约见 [4. 上传和访问契约](asset-center.md#4-%E4%B8%8A%E4%BC%A0%E5%92%8C%E8%AE%BF%E9%97%AE%E5%A5%91%E7%BA%A6)。

### 6.4 不同数据的存储策略

| 数据 | 面向本次接入的存储方案 |
| --- | --- |
| 用户原始视频 | 浏览器本地 |
| 浏览器提取的音频 | 后端临时存储，供视频任务使用 |
| 转录、Clip Plans | 项目 A 视频业务数据库 |
| 成品 MP4 | 默认本地下载，用户选择保存后归档 TOS |
| 生成配图 | 逐张自动归档 TOS |
| 选题、文章版本、审核历史 | 项目 A 图文业务数据库 |
| 用户手动上传的素材 | 校验后归档 TOS，并可显式选作图文参考 |

### 6.5 素材与业务对象的关联

成品 MP4 通过授权的 Clip 派生 Task 来源。自动归档的图片关联图文工作流、已审文章版本和图片项。用户主动选择参考素材时，图文创建入口保存授权后的素材 ID 和有界文本快照。Clip Plans 上下文可在成品归档前使用。后续可增加 `cover_for` 等人工关系。

### 6.6 素材生命周期

软删除将素材从 `active` 转为 `trashed` 并停止新访问签名和新引用。若对象仍在，可恢复为 `active`。素材归档和删除与视频、图文的工作流状态独立，保留业务历史。过期的上传会话和未采用的对象按接入清单处理。回收站的永久清理属于后续能力，区分手动清除与保留期限，校验归属和关联约束，保留对象删除失败的处理记录。详见 [素材中心接入](asset-center.md)。

---

## 7. RAG 知识检索

### 7.1 RAG 在项目中的位置

本节描述后续 RAG 阶段，独立于本期图文生产交付。知识库由素材中心提供。届时内容生产通过 `use_rag` 按次启用检索，使用用户有权访问且已建立索引的资料。关闭 RAG 时跳过检索节点。视频裁切独立于知识检索。

| 接入点 | 查询依据 | 注入位置 |
| --- | --- | --- |
| 生成候选选题前 | 选题方向、目标平台 | Planner 参考账号定位、受众与历史内容 |
| 选题通过、生成文章前 | 已选选题、创作参数 | Writer 参考品牌规范、产品说明与运营规则。已召回的品牌视觉规范可供 Visualizer 使用 |

检索按用户权限过滤，返回 Top-K 片段与来源。没有索引或没有命中时，使用用户输入和可用参考素材继续流程，并记录本次检索无结果。在后续 RAG 阶段，选题或文章被驳回后复用对应阶段的检索上下文，并把审核反馈传给生成节点。

### 7.2 知识构建流程

```mermaid
flowchart TD
    A["上传文档到素材中心"] --> B["创建 KnowledgeDocument"]
    B --> C["文件解析"]
    C --> D["文本清洗"]
    D --> E["Chunking"]
    E --> F["Embedding"]
    F --> G["PostgreSQL + pgvector"]
    G --> H["标记 indexed"]

    I["内容生产工作流"] --> J["构造选题 / 文章检索 Query"]
    J --> K["按用户和分类过滤"]
    K --> L["Top-K 向量检索"]
    L --> M["整理 Retrieved Context"]
    M --> N["注入 Topic Planner / Writer"]
```

### 7.3 建议数据模型

#### knowledge_documents

| 字段 | 含义 |
| --- | --- |
| `id` | 文档 ID |
| `owner_id` | 所属用户 |
| `asset_id` | 对应素材 Asset |
| `title` | 文档标题 |
| `category` | brand/product/platform/history |
| `version` | 文档版本 |
| `status` | pending/indexing/indexed/failed |
| `indexed_at` | 索引完成时间 |
| `created_at` | 创建时间 |

#### knowledge_chunks

| 字段 | 含义 |
| --- | --- |
| `id` | Chunk ID |
| `owner_id` | 所属用户 |
| `document_id` | 来源文档 |
| `content` | 分块文本 |
| `embedding` | 向量 |
| `chunk_index` | 分块顺序 |
| `metadata` | 来源、分类、版本等 |

向量维度必须与选定的 Embedding 模型保持一致。Project 6 当前存在
`Vector(1024)` 的实现，但整合时应先确定实际采用的 Embedding
模型，再确定最终字段维度。

### 7.4 第一阶段检索策略

1.  文档解析。
2.  文本清洗。
3.  按长度和语义边界分块。
4.  Embedding。
5.  pgvector 相似度检索。
6.  Top-K 上下文注入 Prompt。

第一阶段暂不强制引入 BM25、Reranker、多路召回和复杂 Query Rewrite。

### 7.5 RAG 安全边界

-   查询必须按 `owner_id` 过滤，避免跨用户召回。
-   只索引用户明确选择的知识文档，不默认把所有素材向量化。
-   文档版本变化后应支持重新索引。
-   检索结果保留来源 Asset ID 和 Chunk ID。
-   将检索内容视为参考资料，不能让文档中的恶意指令覆盖系统规则。
-   图片本体不默认进入文本向量库；第一阶段主要索引文档和文本元数据。

---

## 8. 后端 API 设计

### 8.1 API 统一约定

统一前缀：

`/api/v1`

认证方式：

`Authorization: Bearer <JWT>`

约定：

-   所有业务资源必须校验用户归属。
-   任务、工作流、素材和知识文档统一使用 UUID 作为外部 ID。
-   不向前端返回服务器本地绝对路径。
-   列表接口统一支持 `page`、`page_size`。
-   创建任务和工作流的接口建议支持 `Idempotency-Key`。
-   SSE 使用 `text/event-stream`。
-   成功响应返回对应资源对象；错误响应统一使用 HTTP 状态码和错误信息。

### 8.2 全部接口总览

#### A. 认证与系统

| 方法 | 接口 | 说明 |
| --- | --- | --- |
| POST | `/auth/register` | 用户注册 |
| POST | `/auth/login` | 登录并签发 JWT |
| POST | `/auth/refresh` | 刷新 Token |
| POST | `/auth/logout` | 退出登录 |
| GET | `/auth/me` | 获取当前用户 |
| GET | `/health` | 服务健康检查 |

认证接口属于整合后的基础能力；如果主项目已有统一认证模块，则直接复用，不重复建设。

#### B. 视频裁切工作流

| 方法 | 接口 | 说明 |
| --- | --- | --- |
| POST | `/uploads/audio` | 上传浏览器提取的音频 |
| GET | `/uploads/{upload_id}` | 查询临时音频上传记录 |
| DELETE | `/uploads/{upload_id}` | 删除未使用的临时音频 |
| POST | `/video-tasks` | 创建视频分析任务 |
| GET | `/video-tasks` | 获取任务列表 |
| GET | `/video-tasks/{task_id}` | 获取任务详情 |
| PATCH | `/video-tasks/{task_id}` | 修改任务名称等元数据 |
| DELETE | `/video-tasks/{task_id}` | 删除或软删除任务 |
| POST | `/video-tasks/{task_id}/retry` | 重试失败任务 |
| GET | `/video-tasks/{task_id}/events` | SSE 订阅任务进度 |
| GET | `/video-tasks/{task_id}/transcript` | 获取转录文本 |
| GET | `/video-tasks/{task_id}/clips` | 获取任务的 Clip 列表 |
| PATCH | `/video-tasks/{task_id}/clips/selection` | 批量保存 Clip 选择状态 |
| GET | `/clips/{clip_id}` | 获取 Clip 详情 |
| PATCH | `/clips/{clip_id}` | 修改标题、标签和勾选状态 |

说明：

-   浏览器裁剪完成后的 MP4 不通过视频任务接口保存，而是走素材中心上传接口。

#### C. 内容生产工作流（选题、文章、视觉和图片）

| 方法 | 接口 | 说明 |
| --- | --- | --- |
| POST | `/content-workflows` | 创建内容生产工作流，生成候选选题 |
| GET | `/content-workflows` | 获取内容生产工作流列表 |
| GET | `/content-workflows/{workflow_id}` | 获取工作流状态、当前阶段和 interrupt 信息 |
| GET | `/content-workflows/{workflow_id}/topics` | 获取候选选题及审核状态 |
| GET | `/content-workflows/{workflow_id}/article` | 获取当前长文章及版本 |
| POST | `/content-workflows/{workflow_id}/resume` | 提交选题审核或文章审核，并恢复 Graph |
| POST | `/content-workflows/{workflow_id}/resume/stream` | 流式恢复 Graph，输出长文章生成/改写 Token |
| GET | `/content-workflows/{workflow_id}/outputs` | 获取文章、视觉要点和图片结果 |
| GET | `/content-workflows/{workflow_id}/history` | 获取 LangGraph 历史状态 |
| POST | `/content-workflows/{workflow_id}/retry` | 重试当前阶段的失败操作 |
| DELETE | `/content-workflows/{workflow_id}` | 取消工作流 |

同一个 `resume` 接口通过 `stage + action` 区分两个审核关卡，后端必须校验当前 Graph 是否确实停在对应审核节点，不能跳过审核直接进入下一阶段。

#### D. 素材中心

| 方法 | 接口 | 说明 |
| --- | --- | --- |
| POST | `/assets/uploads`、`/assets/uploads/{upload_id}/complete` | 申请直传会话、核验并发布 |
| DELETE | `/assets/uploads/{upload_id}` | 取消未完成会话 |
| GET | `/assets`、`/assets/{asset_id}` | 本人素材列表与详情 |
| PATCH | `/assets/{asset_id}` | 编辑素材元数据 |
| GET | `/assets/{asset_id}/preview`、`/assets/{asset_id}/download`、`/assets/{asset_id}/relations` | 签发访问链接或查询来源 |
| DELETE / GET / POST | `/assets/{asset_id}`、`/assets/trash`、`/assets/{asset_id}/restore` | 软删除、回收站及恢复 |
| POST / GET | `/assets/batch-tags`、`/tags` | 批量标签与统计 |
| GET / POST / PATCH / DELETE | `/folders`、`/folders/{folder_id}` | 目录管理 |

回收站、批量标签和文件夹随素材管理阶段上线。路由注册时将 `/assets/trash` 等静态路径放在 `/assets/{asset_id}` 之前。

#### E. 知识库与 RAG

| 方法 | 接口 | 说明 |
| --- | --- | --- |
| POST | `/knowledge/documents` | 将已有 Asset 注册为知识文档 |
| GET | `/knowledge/documents` | 获取知识文档列表 |
| GET | `/knowledge/documents/{document_id}` | 获取文档详情 |
| PATCH | `/knowledge/documents/{document_id}` | 修改分类、版本等元数据 |
| POST | `/knowledge/documents/{document_id}/index` | 启动文档索引 |
| POST | `/knowledge/documents/{document_id}/reindex` | 重新解析和向量化 |
| GET | `/knowledge/documents/{document_id}/chunks` | 查看文档分块 |
| POST | `/knowledge/search` | 测试知识检索 |
| DELETE | `/knowledge/documents/{document_id}` | 删除知识文档及其索引 |

以上是整合后的完整目标接口清单。带有 \[新增设计\] 的接口需要在整合时开发，不能当作原项目已经实现。

---

### 8.3 视频工作流接口契约

#### 1. 上传音频

`POST /api/v1/uploads/audio`

请求：`multipart/form-data`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `file` | File | 浏览器 FFmpeg.wasm 提取的 MP3 |

响应：

```json
{
  "upload_id": "uuid",
  "filename": "live_audio.mp3",
  "mime_type": "audio/mpeg",
  "size_bytes": 10485760,
  "status": "uploaded",
  "expires_at": "2026-11-30T12:00:00"
}
```

不返回 `audio_path`，服务器路径只保留在后端。

#### 2. 创建视频分析任务

`POST /api/v1/video-tasks`

请求：

```json
{
  "audio_upload_id": "uuid",
  "video_filename": "直播回放.mp4",
  "video_duration": 5400,
  "video_start_offset": 0
}
```

字段说明：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `audio_upload_id` | UUID | 已上传音频 ID |
| `video_filename` | string | 原始视频文件名 |
| `video_duration` | number | 原始视频时长，单位秒 |
| `video_start_offset` | number | 视频 PTS 偏移 |

响应：

```json
{
  "task_id": "uuid",
  "status": "pending",
  "progress": 0,
  "progress_message": "等待处理"
}
```

#### 3. 查询任务详情

`GET /api/v1/video-tasks/{task_id}`

响应重点字段：

```json
{
  "task_id": "uuid",
  "status": "completed",
  "video_filename": "直播回放.mp4",
  "video_duration": 5400,
  "progress": 100,
  "clips_count": 12,
  "error_message": null,
  "created_at": "2026-11-30T10:00:00",
  "updated_at": "2026-11-30T10:08:00"
}
```

任务详情接口可以返回 Clip 摘要；完整 Clip 列表仍由 `/clips` 接口提供。

#### 4. 查询 Clip 列表

`GET /api/v1/video-tasks/{task_id}/clips`

Clip 响应：

```json
{
  "id": "uuid",
  "clip_index": 1,
  "title": "Redis 分布式锁的核心原理",
  "summary": "介绍分布式锁的实现与常见问题",
  "clip_type": "knowledge",
  "start_time": 120.5,
  "end_time": 185.0,
  "duration": 64.5,
  "virality_score": 8,
  "tags": ["Redis", "分布式锁"],
  "is_selected": false,
  "exported_asset_id": null
}
```

`exported_asset_id` 在用户裁剪并完成 MP4 归档后，通过来源关系查询。一个 Clip 可关联多个导出成品，兼容单值响应时只返回最新的可用归档。

#### 5. 保存 Clip 选择状态

`PATCH /api/v1/video-tasks/{task_id}/clips/selection`

请求：

```json
{
  "clip_ids": ["clip-uuid-1", "clip-uuid-2"],
  "selected": true
}
```

作用：保存用户选中的片段，方便后续重新进入任务时恢复选择状态。

#### 6. 修改 Clip 元数据

`PATCH /api/v1/clips/{clip_id}`

请求：

```json
{
  "title": "新的片段标题",
  "tags": ["AI", "Agent"],
  "is_selected": true
}
```

#### 7. 订阅任务进度

`GET /api/v1/video-tasks/{task_id}/events`

SSE 事件示例：

```text
event: progress
data: {"status":"analyzing","progress":65,"message":"正在分析精彩片段"}

event: completed
data: {"status":"completed","progress":100,"message":"分析完成"}
```

#### 9. 重试任务

`POST /api/v1/video-tasks/{task_id}/retry`

建议只允许失败任务重试。已经完成的任务如果需要重新分析，创建新的 Task，避免覆盖已有结果。

#### 10. 删除任务

`DELETE /api/v1/video-tasks/{task_id}`

建议采用软删除。已上传到素材中心的视频或图片不随任务删除而级联删除。

---

### 8.4 内容生产工作流接口契约

创建、审核、SSE、结果、历史、图片项重试与取消的详细契约统一维护于 [4. 前后端协作与 API 契约](content-workflow.md#4-%E5%89%8D%E5%90%8E%E7%AB%AF%E5%8D%8F%E4%BD%9C%E4%B8%8E-api-%E5%A5%91%E7%BA%A6)。本章 §8.2 保留接口总览。对外使用业务 `workflow_id`，由服务端解析内部 Thread 并校验所有者。

### 8.5 素材中心接口契约

统一维护于 [4. 上传和访问契约](asset-center.md#4-%E4%B8%8A%E4%BC%A0%E5%92%8C%E8%AE%BF%E9%97%AE%E5%A5%91%E7%BA%A6)。浏览器申请会话时可传 `source_clip_id`，服务端校验 Clip 并派生 Task。前端使用预签名 PUT 后提交空请求体完成确认，Asset ID 在确认提交后返回。图文配图从内部服务写入相同的 Asset 模块。

---

### 8.6 RAG 接口契约

#### 1. 创建知识文档

`POST /api/v1/knowledge/documents`

请求：

```json
{
  "asset_id": "asset-uuid",
  "title": "品牌视觉规范",
  "category": "brand",
  "version": "v1"
}
```

注意：文件本体已经通过素材中心上传，这个接口只负责将 Asset 注册为知识文档。

#### 2. 建立索引

`POST /api/v1/knowledge/documents/{document_id}/index`

后端异步执行：

`解析 → 清洗 → Chunking → Embedding → pgvector`

文档状态：

`pending → indexing → indexed / failed`

#### 3. 重新索引

`POST /api/v1/knowledge/documents/{document_id}/reindex`

用于文档更新或 Embedding 模型变更后的重新构建。

#### 4. 知识检索

`POST /api/v1/knowledge/search`

请求：

```json
{
  "query": "品牌宣传图应该使用什么视觉风格？",
  "top_k": 5,
  "categories": ["brand", "product"]
}
```

响应：

```json
{
  "query": "品牌宣传图应该使用什么视觉风格？",
  "results": [
    {
      "chunk_id": "uuid",
      "document_id": "uuid",
      "asset_id": "uuid",
      "content": "知识片段内容",
      "score": 0.89,
      "source_title": "品牌视觉规范"
    }
  ]
}
```

#### 5. 其他知识接口

-   `GET /knowledge/documents`：文档列表。
-   `GET /knowledge/documents/{document_id}`：文档详情。
-   `PATCH /knowledge/documents/{document_id}`：修改元数据。
-   `GET /knowledge/documents/{document_id}/chunks`：查看分块。
-   `DELETE /knowledge/documents/{document_id}`：删除知识文档及向量索引。

---

## 9. 数据库设计

### 9.1 核心表

| 表 | 主要用途 | 来源 |
| --- | --- | --- |
| `users` | 用户身份 | 复用认证设计 |
| `audio_uploads` | 临时音频上传记录 | 新增 |
| `tasks` | 视频分析任务 | Project 5 |
| `clips` | AI 推荐片段 | Project 5 |
| `content_workflows` | 选题、文章、审核、视觉和图片的工作流业务记录 | Project 2 改造 |
| `topic_candidates` | 候选选题及选题轮次 | 新增 |
| `content_articles` | 长文章及版本 | 新增 |
| `content_reviews` | 选题与文章审核记录 | 新增 |
| `image_generation_items` | 单张图片生成记录 | 新增/改造 |
| `assets` | 统一素材元数据 | Project 6/8 改造 |
| `asset_upload_sessions` | TOS 上传会话 | 新增 |
| `asset_folders` | 素材文件夹 | 新增/改造 |
| `asset_relations` | 素材与业务对象关联 | 新增 |
| `knowledge_documents` | 知识文档 | Project 6 改造 |
| `knowledge_chunks` | 文档分块与向量 | Project 6 改造 |
| LangGraph Checkpoint 表 | Graph 状态持久化 | Project 2 |

### 9.2 关键字段

#### tasks

-   `id`
-   `owner_id`
-   `audio_upload_id`
-   `source_path`：仅后端内部使用
-   `video_filename`
-   `video_duration`
-   `video_start_offset`
-   `status`
-   `progress`
-   `progress_message`
-   `transcript_json`
-   `error_message`
-   `attempt_count`
-   `created_at`
-   `updated_at`
-   `deleted_at`

#### clips

-   `id`
-   `task_id`
-   `clip_index`
-   `title`
-   `summary`
-   `clip_type`
-   `start_time`
-   `end_time`
-   `duration`
-   `virality_score`
-   `tags`
-   `is_selected`
-   `created_at`

#### content_workflows

-   `id`
-   `owner_id`
-   `thread_id`
-   `topic_direction`
-   `reference_asset_ids`
-   `video_task_id`、`clip_ids`
-   创作参数与来源快照
-   `selected_topic_id`
-   `status`
-   `current_stage`
-   `topic_revision_count`
-   `article_revision_count`
-   `latest_article_id`
-   `error_message`
-   `created_at`
-   `updated_at`

#### topic_candidates

-   `id`
-   `workflow_id`
-   `round_no`
-   `title`
-   `summary`
-   `angle`
-   `target_audience`
-   `status`：candidate/selected/rejected
-   `created_at`

#### content_articles

-   `id`
-   `workflow_id`
-   `topic_candidate_id`
-   `version`
-   `title`
-   `outline_json`
-   `content_markdown`
-   `word_count`
-   `status`：draft/review_pending/approved/superseded
-   `created_at`
-   `updated_at`

#### content_reviews

-   `id`
-   `workflow_id`
-   `stage`：topic_review/article_review
-   `target_id`
-   `action`：approve/reject
-   `feedback`
-   `reviewer_id`
-   `created_at`

#### image_generation_items

-   `id`
-   `workflow_id`
-   `visual_point`
-   `prompt`
-   `status`
-   `asset_id`
-   `model`
-   `error_message`
-   `created_at`
-   `updated_at`

#### assets

-   `id`
-   `owner_id`
-   `filename`
-   `mime_type`
-   `media_type`
-   `category`
-   `title`
-   `description`
-   `size_bytes`
-   `checksum`（可选）
-   `storage_provider`
-   `object_key`
-   `folder_id`
-   `tags`
-   `metadata`
-   `status`
-   `download_count`
-   `created_at`
-   `updated_at`
-   `deleted_at`

#### asset_relations

-   `id`
-   `owner_id`
-   `asset_id`
-   `related_type`
-   `related_id`
-   `relation_type`
-   `created_at`

#### asset_upload_sessions

-   `id`、`owner_id`、`idempotency_key`、请求指纹。
-   临时对象键、按确认尝试隔离的候选发布键。
-   期望字节数、MIME、文件名、分类等元数据和来源 Clip。
-   会话状态、过期和清理信息、最终 `asset_id`。

`owner_id + idempotency_key`、最终对象键和来源元组使用唯一约束。会话完成与 Asset、来源关联在同一业务事务提交。

#### knowledge_documents

-   `id`
-   `owner_id`
-   `asset_id`
-   `title`
-   `category`
-   `version`
-   `status`
-   `indexed_at`
-   `created_at`
-   `updated_at`

#### knowledge_chunks

-   `id`
-   `owner_id`
-   `document_id`
-   `chunk_index`
-   `content`
-   `embedding`
-   `metadata`
-   `created_at`

### 9.3 表关系

```mermaid
erDiagram
    USERS ||--o{ TASKS : owns
    TASKS ||--o{ CLIPS : contains
    USERS ||--o{ CONTENT_WORKFLOWS : owns
    CONTENT_WORKFLOWS ||--o{ TOPIC_CANDIDATES : proposes
    CONTENT_WORKFLOWS ||--o{ CONTENT_ARTICLES : writes
    CONTENT_WORKFLOWS ||--o{ CONTENT_REVIEWS : records
    CONTENT_WORKFLOWS ||--o{ IMAGE_GENERATION_ITEMS : generates
    USERS ||--o{ ASSETS : owns
    ASSETS ||--o{ ASSET_RELATIONS : has
    ASSET_FOLDERS ||--o{ ASSETS : contains
    ASSETS ||--o| KNOWLEDGE_DOCUMENTS : indexes
    KNOWLEDGE_DOCUMENTS ||--o{ KNOWLEDGE_CHUNKS : splits
```

`asset_relations` 通过 `related_type + related_id` 关联 Task、Clip 和
Content Workflow、Content Article 等不同业务对象。

### 9.4 数据存储边界

| 数据 | 存储位置 |
| --- | --- |
| 用户、任务、Clip、工作流、素材元数据 | PostgreSQL |
| 转录文本 | PostgreSQL |
| LangGraph 状态快照 | PostgreSQL Checkpoint 表 |
| 向量索引 | PostgreSQL + pgvector |
| 生成图片、用户上传成品视频、文档 | TOS |
| 视频分析临时音频 | 后端本地临时存储 |

不要将 MP4、图片等大文件二进制直接存入 PostgreSQL。

### 9.5 索引建议

-   `tasks(owner_id, status, created_at)`
-   `clips(task_id, clip_index)`
-   `content_workflows(owner_id, status, created_at)`
-   `topic_candidates(workflow_id, round_no)`
-   `content_articles(workflow_id, version)`
-   `content_reviews(workflow_id, stage, created_at)`
-   `image_generation_items(workflow_id, status)`
-   `assets(owner_id, media_type, category, created_at)`
-   `assets(owner_id, status, created_at)`
-   `assets.tags` 使用 GIN 索引。
-   `knowledge_chunks.embedding` 使用与 pgvector 检索方式匹配的向量索引。
-   `asset_relations(asset_id)`、`asset_relations(related_type, related_id)`。

标签第一阶段可继续使用 JSONB；只有在标签权限、标签层级和复杂统计需求出现后，再考虑独立标签表。

---

## 10. 异步任务、并发与可靠性

### 10.1 两类执行路径

| 执行路径 | 处理对象 | 核心机制 |
| --- | --- | --- |
| Video Task Runner | 视频分析任务 | Project 5 的 asyncio Worker + PostgreSQL |
| ContentWorkflowService | 选题、文章、审核和图片生成 | Project 2 的 API 驱动 LangGraph + PostgreSQL Checkpoint |

本期图文生产由 API 驱动。API 调用 Graph，Graph 在人工审核节点 `interrupt()`，再由 API 使用 `Command(resume=...)` 恢复。

### 10.2 视频任务并发

第一阶段保留 Project 5 的实现：

-   单个 Uvicorn 进程。
-   启动 N 个 asyncio Worker。
-   Worker 共享一把 `asyncio.Lock`。
-   只在任务领取时加锁。
-   领取完成后释放锁。
-   Pipeline 并行执行。

当前实现依赖单进程约束。未来部署多个 Uvicorn 进程或多个服务实例时，不能继续依赖进程内锁。

优先考虑 PostgreSQL 原子领取，例如
`FOR UPDATE SKIP LOCKED`；不需要为了当前单机版本强行引入 Redis
分布式锁。

### 10.3 内容生产工作流并发

-   每个内容生产实例对应唯一 `workflow_id` 和 LangGraph `thread_id`。
-   同一个 Thread 同一时刻只允许一个执行或恢复请求，避免并发修改同一份 Graph State。
-   选题审核和文章审核通过 Checkpoint 中断，不占用后台 Worker。
-   文章生成流式输出复用 `astream_events()`。
-   单个工作流内多张图片通过 `asyncio.gather` 并行生成。
-   使用 `workflow_id + image_index` 做幂等控制，避免重试重复创建 Asset。
-   多用户之间可以并行运行不同的 Graph Thread。

### 10.4 重试策略

| 场景 | 建议 |
| --- | --- |
| ASR 超时或临时网络错误 | 有限重试 + 指数退避 |
| LLM 返回格式错误 | Schema 校验 + 有限修复重试 |
| 某张图片生成失败 | 只重试失败的图片项 |
| TOS 上传失败 | 保留上传状态并重试 |
| 用户重复点击生成 | Idempotency-Key + 工作流状态检查 |
| Worker 进程退出 | 启动时恢复未完成任务 |
| 选题反复驳回 | 独立的 topic_revision_count 上限 |
| 文章反复驳回 | 独立的 article_revision_count 上限 |

### 10.5 重启恢复

视频任务：

-   当前 Project 5 会将处理中断的任务重置为 pending。
-   重新执行整个 Pipeline。
-   第一阶段保留该行为，并记录 attempt_count。

内容生产工作流：

-   `topic_review_pending` 和 `article_review_pending` 的 Checkpoint 在重启后仍可恢复。
-   用户提交审核时，服务端根据当前中断节点校验 stage，避免错阶段恢复。
-   正在执行的 Graph 如果遇到进程中断，从最后一个持久化 Checkpoint 恢复；外部模型调用可能重试，因此 Writer、图片持久化等步骤需要幂等设计。
-   图片已成功上传但 Graph 尚未写入 Asset ID 的场景，需要通过 `workflow_id + image_index` 查询或去重，避免生成重复资产。

Checkpoint 只解决 Graph 执行状态恢复，不替代
`content_workflows`、`topic_candidates`、`content_articles`、`content_reviews`
和 `image_generation_items` 业务表。

---

## 11. 安全与可观测性

### 11.1 用户隔离

建议在以下表中增加 `owner_id`：

-   tasks
-   clips（可通过 Task 归属校验）
-   content_workflows
-   assets
-   asset_upload_sessions
-   asset_folders
-   knowledge_documents
-   knowledge_chunks

所有查询和修改必须校验用户归属。`topic_candidates`、`content_articles`、`content_reviews` 和 `image_generation_items` 等子表必须通过所属
`content_workflows.owner_id` 校验，不能只凭子表 ID 直接访问。

### 11.2 文件安全

-   后端生成 TOS Object Key，不能直接信任用户传入的对象路径。
-   校验文件大小、扩展名和 MIME 类型。
-   预签名 URL 设置有效期。
-   不向客户端暴露 TOS Secret、服务器路径和内部存储信息。
-   上传完成时校验对象是否真实存在。
-   临时文件和过期上传会话需要定时清理。

### 11.3 日志字段

建议统一记录：

-   `request_id`
-   `user_id`
-   `task_id`
-   `workflow_id`
-   `asset_id`
-   `stage`
-   `provider`
-   `model`
-   `duration_ms`
-   `input_tokens`
-   `output_tokens`
-   `status`
-   `error_code`

不在普通日志中记录密码、JWT、模型密钥和完整敏感凭证。

### 11.4 模型调用指标

复用 Project 2 的节点耗时与 Token 统计能力，记录：

-   ASR 调用耗时。
-   LLM 调用耗时。
-   图片生成耗时。
-   输入和输出 Token。
-   模型名称和 Provider。
-   成功率、失败率和重试次数。

---

## 12. 后端目录结构建议

以 Project 5 为主仓库，建议整合为：

```text
backend/
└── app/
    ├── api/
    │   └── v1/
    │       ├── auth.py
    │       ├── uploads.py
    │       ├── video_tasks.py
    │       ├── clips.py
    │       ├── content_workflows.py
    │       ├── assets.py
    │       ├── folders.py
    │       └── knowledge.py
    │
    ├── core/
    │   ├── config.py
    │   ├── security.py
    │   ├── logging.py
    │   └── exceptions.py
    │
    ├── models/
    │   ├── user.py
    │   ├── database.py
    │   ├── audio_upload.py
    │   ├── task.py
    │   ├── clip.py
    │   ├── content_workflow.py
    │   ├── topic_candidate.py
    │   ├── content_article.py
    │   ├── content_review.py
    │   ├── asset.py
    │   ├── asset_relation.py
    │   └── knowledge.py
    │
    ├── schemas/
    │   ├── video.py
    │   ├── content_workflow.py
    │   ├── topic_candidate.py
    │   ├── content_article.py
    │   ├── content_review.py
    │   ├── asset.py
    │   └── knowledge.py
    │
    ├── services/
    │   ├── video/
    │   │   ├── task_service.py
    │   │   ├── task_progress.py
    │   │   ├── task_lifecycle.py
    │   │   ├── transcriber.py
    │   │   └── analyzer.py
    │   │
    │   ├── content/
    │   │   ├── workflow_service.py
    │   │   ├── topic_planner.py
    │   │   ├── article_writer.py
    │   │   ├── visualizer.py
    │   │   └── image_service.py
    │   │
    │   ├── assets/
    │   │   ├── asset_service.py
    │   │   ├── storage_service.py
    │   │   └── relation_service.py
    │   │
    │   └── knowledge/
    │       ├── ingestion.py
    │       ├── parser.py
    │       ├── chunker.py
    │       ├── embedding.py
    │       └── retrieval.py
    │
    ├── graph/
    │   └── content_production/
    │       ├── state.py
    │       ├── workflow.py
    │       ├── utils.py
    │       ├── metrics.py
    │       ├── subgraphs/
    │       │   └── topic_selection.py
    │       └── nodes/
    │           ├── load_context.py
    │           ├── retrieve_knowledge.py
    │           ├── planner.py
    │           ├── writer.py
    │           ├── human_review.py
    │           ├── visualizer.py
    │           └── generate_images.py

    ├── workers/
    │   └── video_task_runner.py
    │
    └── main.py
```

目录是目标结构，不要求一次性移动所有文件。整合时优先保证依赖和业务边界清晰。

---

## 13. 三个项目的技术兼容方案

| 项目 | 当前实现 | 整合建议 |
| --- | --- | --- |
| Project 5 | SQLAlchemy AsyncSession + asyncpg | 作为主业务数据库访问方式 |
| Project 2 | psycopg AsyncConnectionPool + AsyncPostgresSaver | 保留 Checkpointer 独立连接池 |
| Project 6 | SQLAlchemy 同步 Session + psycopg2 | 抽离业务逻辑，逐步统一到主项目异步数据访问 |

补充：

1.  三个项目可能存在相同的顶层 `app` 包名，不能直接复制三个 `app/` 目录。
2.  LangGraph、LangChain 等依赖需要统一版本。
3.  TOS 服务统一由 Asset Storage Service 封装。
4.  LLM Provider 统一由项目内部 Service 管理，不建设独立 LLM Gateway。
5.  P6 的 Material、Knowledge 等模型需要重新定义领域归属，不能照搬销售培训业务。
6.  LangGraph Checkpointer 使用自己的连接池，但连接到同一个 PostgreSQL 实例。

---

## 14. 实际整合顺序

### 阶段 0：冻结 Project 5 基线

-   跑通音频上传。
-   跑通任务创建。
-   跑通 Worker、ASR、LLM。
-   跑通 Clip Plans 保存。
-   跑通 SSE。
-   跑通浏览器本地裁剪。
-   记录现有数据库结构和依赖版本。

验收：原有视频分析链路不退化。

### 阶段 1：统一后端 API 和数据模型

-   引入 `/api/v1` 路由。
-   音频上传返回 `upload_id`。
-   Task 通过 `audio_upload_id` 关联音频。
-   统一任务状态和响应 Schema。
-   增加用户归属字段。
-   增加 Clip 标签和选择状态。

验收：前端不再依赖服务器绝对路径，视频任务接口完整可用。

### 阶段 2：整合 Project 2 内容生产工作流

本阶段按 [7. 实施工作清单](content-workflow.md#7-%E5%AE%9E%E6%96%BD%E5%B7%A5%E4%BD%9C%E6%B8%85%E5%8D%95) 的六个子阶段依次实施，按其验收标准交付独立生产、Clip 联动、两道审核、图片归档与视频回归。图文链路消费素材中心提供的图片归档与授权引用接口，素材中心基础模块可先独立交付。

### 阶段 3：整合素材中心

按 [5. 给 Codex 的工作清单](asset-center.md#5-%E7%BB%99-codex-%E7%9A%84%E5%B7%A5%E4%BD%9C%E6%B8%85%E5%8D%95) 实施。先完成独立的 AssetService、存储适配与素材页，再接入浏览器成品 MP4、图文配图和显式参考素材，补齐目录、批量标签与回收站。图文生产的持久图片项与执行入口是自动归档的依赖。

验收包括检索、预览、下载、来源追溯、跨用户隔离、重复确认、取消后的迟到结果及本地下载回归。

### 阶段 4：接入 RAG

-   建立 KnowledgeDocument。
-   文档解析和清洗。
-   Chunking。
-   Embedding。
-   pgvector。
-   Top-K 检索。
-   启用 RAG 时，将两阶段检索结果分别注入 Planner 和 Writer。已召回的品牌视觉规范可由 Visualizer 用于配图。

验收：选题规划和长文章生成可以检索品牌规范、产品资料及运营规则，且能够隔离不同用户的知识数据。

### 阶段 5：可靠性与可观测性

-   完善任务重试。
-   完善工作流恢复。
-   增加模型调用指标。
-   增加日志与 Trace ID。
-   增加对象存储异常处理。
-   增加回归测试。

验收：两条工作流在异常、重试和重启场景下具备可验证的行为。

---

## 15. 第一阶段明确不做的内容

| 能力 | 原因 |
| --- | --- |
| 后端完整视频编辑器 | 项目只裁剪用户选中的片段 |
| 云端视频渲染集群 | 当前浏览器 FFmpeg.wasm 已能满足基础需求 |
| 视频逐帧视觉理解 | 当前 Project 5 主链路是 ASR + 文本 LLM |
| 全自动多平台发布 | 不属于当前两条工作流 |
| 独立 MCP Gateway | 当前没有必要 |
| Celery 分布式任务系统 | 当前单进程 asyncio Worker 足够 |
| Agent 微服务集群 | 当前模块化单体更合适 |
| 完整企业数据仓库 | 当前素材中心聚焦内容资产和知识检索 |
| 素材中心与 RAG 知识检索 | 素材中心按阶段 3 实施，RAG 按阶段 4 独立实施 |

---

## 16. 后端验收清单

### 视频裁切工作流

-   [ ] 浏览器提取的 MP3 可以上传。
-   [ ] 上传接口返回 `audio_upload_id`，不暴露服务器路径。
-   [ ] 可以通过 `audio_upload_id` 创建视频任务。
-   [ ] Worker 可以领取并并发执行任务。
-   [ ] Groq Whisper 返回带时间戳的转录结果。
-   [ ] LLM 能生成合法 Clip Plans。
-   [ ] Clip Plans 能持久化。
-   [ ] SSE 能推送任务进度。
-   [ ] 可以查询、修改和选择 Clip。
-   [ ] 浏览器裁剪完成后可以上传 MP4 到素材中心。

### 内容生产工作流

图文生产的验收用例和通过条件统一见 [8. 验收标准](content-workflow.md#8-%E9%AA%8C%E6%94%B6%E6%A0%87%E5%87%86)。

### 素材中心

验收以 [5.4 完成素材管理与验收](asset-center.md#54-%E5%AE%8C%E6%88%90%E7%B4%A0%E6%9D%90%E7%AE%A1%E7%90%86%E4%B8%8E%E9%AA%8C%E6%94%B6) 为准，覆盖 MP4 与图片、TOS 直传确认和归档、检索、预览、下载、来源追溯、引用、权限、幂等、回收站及视频和图文回归。

### RAG

-   [ ] 可以将 Asset 注册为知识文档。
-   [ ] 可以完成解析、分块和向量化。
-   [ ] 可以按用户权限过滤检索。
-   [ ] 可以返回 Top-K 知识片段及来源。
-   [ ] 启用 RAG 后，选题规划和长文章生成分别使用本阶段有权限的检索结果。
-   [ ] 关闭 RAG 或未检索到可用资料时，仍可完成内容生产。

---

## 17. 最终架构结论

项目 A 的后端由三个业务模块组成：

**第一条工作流：视频裁切**

`音频上传 → Task → Worker → ASR → LLM → Clip Plans`

用户选择 Clip 后，由浏览器 FFmpeg.wasm 裁切并导出 MP4，可按需上传成品。

**第二条工作流：自媒体内容生产**

`选题方向 → 候选选题 → 人工选题审核 → 流式生成长文章 → 人工文章审核 → 视觉要点提炼 → 并行生图 → TOS 与素材归档`

-   选题被驳回：根据反馈重新生成候选选题。
-   文章被驳回：根据反馈重新生成文章。
-   文章审核通过：才允许进入视觉提炼和图片生成。
-   可选视频任务、Clip 与参考素材作为上下文。RAG 由后续阶段接入。

**素材中心：统一内容资产**

`私有 TOS 对象存储 + Asset 元数据 + 标签分类 + 来源关系 + 生命周期`。RAG 在此基础上独立索引用户选定的资产。

三个基础项目的职责边界：

-   Project 5 解决"长视频中哪些片段值得保留"。
-   Project 2 解决"如何从选题到长文章，再到视觉素材完成自媒体内容生产"。
-   Project 6/8 解决"生成的内容如何存储、管理、检索和复用"。

**最终采用：FastAPI 模块化单体 + PostgreSQL/pgvector + Project 5 asyncio Worker + Project 2 LangGraph + TOS。**

先把这套后端链路和 API 契约冻结，再根据接口逐一设计前端页面和调用流程。

## 18. 原项目接口迁移映射与源码核对位置

### 18.1 Project 5 接口迁移

| Project 5 当前接口 | 新项目接口 | 处理方式 |
| --- | --- | --- |
| `POST /api/upload/audio` | `POST /api/v1/uploads/audio` | 保留上传能力，改为返回 `upload_id` |
| `POST /api/tasks` | `POST /api/v1/video-tasks` | 请求字段由服务器路径改为 `audio_upload_id` |
| `GET /api/tasks` | `GET /api/v1/video-tasks` | 增加分页和用户隔离 |
| `GET /api/tasks/{id}` | `GET /api/v1/video-tasks/{id}` | 统一响应 Schema |
| `GET /api/tasks/{id}/progress` | `GET /api/v1/video-tasks/{id}/events` | 统一 SSE 命名 |
| `POST /api/tasks/{id}/retry` | `POST /api/v1/video-tasks/{id}/retry` | 保留并调整重试规则 |
| `PATCH /api/tasks/{id}/rename` | `PATCH /api/v1/video-tasks/{id}` | 合并到资源更新接口 |
| `DELETE /api/tasks/{id}` | `DELETE /api/v1/video-tasks/{id}` | 改为软删除 |
| `GET /api/tasks/{id}/clips` | `GET /api/v1/video-tasks/{id}/clips` | 保留 |

Project 5 的 `export.py` 当前没有实际后端视频导出路由，因此新项目不应设计一个"后端裁剪视频"的接口。

### 18.2 Project 2 接口迁移

-   `POST /api/v1/workflow/start` → `POST /api/v1/content-workflows`：输入 `topic_direction`，运行到选题审核中断点。
-   `GET /api/v1/workflow/state/{thread_id}` → `GET /api/v1/content-workflows/{workflow_id}`：对外使用业务 ID，内部映射 Thread ID。
-   `POST /api/v1/workflow/resume/{thread_id}` → `POST /api/v1/content-workflows/{workflow_id}/resume`：统一处理选题审核和文章审核。
-   `POST /api/v1/workflow/stream/resume/{thread_id}` → `POST /api/v1/content-workflows/{workflow_id}/resume/stream`：保留文章首次生成和驳回重写的 Token 级 SSE。
-   `GET /api/v1/workflow/history/{thread_id}` → `GET /api/v1/content-workflows/{workflow_id}/history`：保留 Graph 历史能力。
-   `GET /api/v1/workflow/threads` → `GET /api/v1/content-workflows`：由业务表提供工作流列表。
-   `DELETE /api/v1/workflow/threads/{thread_id}` → `DELETE /api/v1/content-workflows/{workflow_id}`：先校验用户归属，再取消未完成工作流并保留已有记录。

Project 2 当前选题子图支持用户从候选列表中选择一个选题；项目 A 需要新增"驳回候选选题 + 反馈 + 重新生成"的循环。Project 2 当前文章审核已经支持 approve/reject，reject 会回到 Writer。

### 18.3 Project 6 接口参考

| Project 6 当前接口 | 项目 A 设计 |
| --- | --- |
| `GET /api/materials/list` | `GET /api/v1/assets`，按登录用户查询和分页 |
| `GET /api/materials/upload/presigned-url` | `POST /api/v1/assets/uploads`，创建绑定用户和来源的上传会话 |
| `POST /api/materials/upload` | `POST /api/v1/assets/uploads/{id}/complete`，核验对象、发布及幂等建档 |
| 素材详情、更新、预览、下载 | 同类 `/api/v1/assets/{id}` 子路径，校验归属后访问 |
| 标签、文件夹、删除 | 项目 A 的 `/tags`、`/folders` 与素材软删除接口 |
| `POST /api/knowledge/search` | 后续另建按项目 A 文档归属检索的知识接口 |

Project 6 的数据与代理上传接口留在原项目。详细审查见 [1. Project 6 仓库审查](asset-center.md#1-project-6-%E4%BB%93%E5%BA%93%E5%AE%A1%E6%9F%A5)。

### 18.4 源码核对位置

以下文件是本次架构审核时重点核对的原项目实现位置：

#### Project 5：视频切片 Agent

-   [音频和视频上传接口](https://github.com/NeoSongNB/Project5_Video_Slice_Agent/blob/main/backend/app/api/upload.py)
-   [任务管理与 SSE 接口](https://github.com/NeoSongNB/Project5_Video_Slice_Agent/blob/main/backend/app/api/tasks.py)
-   [Clip 查询与标题生成接口](https://github.com/NeoSongNB/Project5_Video_Slice_Agent/blob/main/backend/app/api/clips.py)
-   [后端导出路由占位](https://github.com/NeoSongNB/Project5_Video_Slice_Agent/blob/main/backend/app/api/export.py)
-   [进程内 Worker 调度](https://github.com/NeoSongNB/Project5_Video_Slice_Agent/blob/main/backend/app/services/task_runner.py)
-   [视频分析 Pipeline](https://github.com/NeoSongNB/Project5_Video_Slice_Agent/blob/main/backend/app/workers/pipeline.py)
-   [Task 与 Clip 数据模型](https://github.com/NeoSongNB/Project5_Video_Slice_Agent/blob/main/backend/app/models/database.py)
-   [请求与响应 Schema](https://github.com/NeoSongNB/Project5_Video_Slice_Agent/blob/main/backend/app/models/schemas.py)

#### Project 2：自媒体运营 Agent

-   [FastAPI 应用入口](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent/blob/main/app/main.py)
-   [工作流 API](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent/blob/main/app/api/v1/workflow.py)
-   [LangGraph 主工作流定义](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent/blob/main/app/graph/workflow.py)
-   [选题生成与人工选择子图](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent/blob/main/app/graph/subgraphs/topic_selection.py)
-   [AgentState 定义](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent/blob/main/app/graph/state.py)
-   [选题 Planner](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent/blob/main/app/graph/nodes/planner.py)
-   [文章 Writer](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent/blob/main/app/graph/nodes/writer.py)
-   [视觉提取与图片生成节点](https://github.com/NeoSongNB/Project2-Social-Media-Operations-Agent/blob/main/app/graph/nodes/visualizer.py)

#### Project 6：AI 数据中台

-   [素材管理 API](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/main/backend/app/routers/materials.py)
-   [TOS 对象存储服务](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/main/backend/app/services/tos_service.py)
-   [原知识库 API](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/main/backend/app/routers/knowledge.py)
-   [原 Material 与 Knowledge 数据模型](https://github.com/NeoSongNB/Project6_AI_Data_Platform/blob/main/backend/app/models/chat.py)

---

## 19. 修订结论

本次后端架构已经将原来的业务边界收敛为：

1.  **视频裁切工作流**：从本地长视频独立启动，复用 Project 5 的 ASR、LLM、Worker 和 Clip Plans，由浏览器裁切 MP4。
2.  **内容生产工作流**：从选题方向独立启动，复用 Project 2 的 LangGraph、双重人工审核、Checkpoint 和并行生图，可选视频任务、Clip 和参考素材作为上下文。
3.  **素材中心**：借鉴 Project 6 的素材管理与 TOS，落地项目 A 自己的元数据、来源、权限及恢复；后续 RAG 独立接入。

后端先按本文件确定模块、数据模型和 API 契约；前端后续只需要围绕这些接口设计页面和交互，不再反过来影响后端业务边界。

---

## 2026-12-02 视频多模态增量改造

下表为本次改造使用的实际路由前缀和契约，优先于下文早期视频接口草案。阶段、样本、验证状态见 [视频裁切链路](video-workflow.md)。

| 方法和路由 | 内容 |
| --- | --- |
| `POST /api/v1/uploads/audio` | 既有 MP3 上传，返回 `upload_id`。 |
| `POST /api/v1/uploads/video-inputs` | 创建私有会话并返回有效期与限制。提交模式、视频名、原始时长、所选范围及预期帧数。 |
| `POST /api/v1/uploads/video-inputs/{input_id}/frames` | multipart 帧和清单，使用批次键重发。 |
| `POST /api/v1/uploads/video-inputs/{input_id}/complete` | 提交最终帧键和可选音频 ID，校验完整性并确认覆盖。 |
| `POST /api/v1/video-tasks` | 接受 `video_input_id` 和模式，继续接受旧 `audio_upload_id` 请求。 |
| `GET /api/v1/video-tasks/{task_id}` | 追加模式、分支状态、覆盖、降级和提示。 |
| `GET /api/v1/video-tasks/{task_id}/context` | 所有者分页查看融合证据。 |
| `GET /api/v1/video-tasks/{task_id}/frames/{frame_id}` | 授权关键帧预览。 |
| `GET /api/v1/video-tasks/{task_id}/events` | 保持已有事件名称并附加分支状态。 |
| `POST /api/v1/video-tasks/{task_id}/retry` | 失败任务补跑，复用已确认的阶段。 |

分析输入、帧元数据和阶段证据独立存储。视觉任务可以没有音频文件，Clip 保留 evidence IDs 和 modalities。上传、预览、任务及后续归档沿用现有用户隔离。双分支使用独立数据库会话，任务进度由一个汇总入口写入。
