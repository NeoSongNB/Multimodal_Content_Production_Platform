# AI 多模态内容生产平台

**项目 A · 视频裁切 · 图文生产 · 素材管理**

面向直播运营和内容创作者，把长视频整理成可下载的短视频切片，并为选题、长文和配图生产提供可复用的内容素材。

[视频裁切](#视频裁切) · [图文生产](#图文生产) · [素材中心与 RAG](#素材中心与-rag) · [技术栈](#技术栈) · [快速开始](#快速开始)

## 项目进度

| 模块 | 进度 | 交付结果 |
| --- | --- | --- |
| 视频裁切 | **main 已提供切片工作台** | 时间戳转录、片段方案、浏览器本地裁切并下载 ZIP |
| 视频链路升级 | **已接入** | JWT 登录、用户隔离、上传 ID、片段编辑与勾选、单片 MP4 下载 |
| 图文生产 | **已接入** | 选题和文章审核、SSE 流式写作、配图自动归档及失败项重试 |
| 素材中心 | **已接入** | 浏览器按需归档 MP4、手动上传、检索、预览下载、来源追溯、标签目录和回收站 |
| RAG | **规划接入** | 带来源的文档检索与创作上下文 |

## 视频裁切

**输入是本地长视频，交付是片段方案和裁切文件。** 视频分析从音频转录文本中寻找片段，浏览器保留原视频并负责实际裁切。

```mermaid
flowchart TD
    subgraph Browser["浏览器 · React + FFmpeg.wasm"]
        Video["选择本地长视频"] --> Audio["抽取 MP3"]
        Review["查看片段方案"] --> Export["用本地原视频裁切并下载"]
    end
    subgraph Server["服务端 · FastAPI + PostgreSQL"]
        Task["上传音频并创建任务"] --> ASR["语音识别与时间戳转录"]
        ASR --> LLM["大模型分析时间戳文本"]
        LLM --> Plans["保存片段方案"]
    end
    Audio --> Task
    Task -.->|SSE 任务进度| Review
    Plans --> Review
```

1. **抽音频。** 浏览器用 FFmpeg.wasm 将本地文件挂载到 WORKERFS，提取 16 kHz、单声道 MP3。工作台上传音频作为分析输入。
2. **排队执行。** FastAPI 保存音频，在 PostgreSQL 同一事务写入任务和投递记录，返回任务 ID。后台投递器将任务发送到 Redis 视频队列，由独立 Worker 执行。
3. **分析片段。** 豆包语音或 Groq Whisper 返回带时间戳的转录结果。文字模型根据转录内容分批推荐可独立观看的片段，去重后产出起止时间、标题、摘要和推荐评分。转录保存在任务详情中，可在分析期间或分析失败后查看。
4. **查看结果。** 前端通过 SSE 订阅进度。任务完成后展示 Clip Plans，用户可以选择片段并编辑标题、标签。
5. **导出成片。** 用户重新选择本地原视频。公开版通过 FFmpeg.wasm 裁切并下载 ZIP，ZIP 内含 MP4。本地升级版将按所选片段导出，单段直接下载 MP4，多段打包 ZIP。

**调度与恢复** · 视频和图文 Worker 各自订阅对应队列。投递失败会补投，重复消息由数据库锁和执行编号去重，工作台保留手动重试入口。

**公开版 API**

| 操作 | 接口 |
| --- | --- |
| 上传分析音频 | `POST /api/upload/audio` |
| 创建任务、查看列表与详情 | `POST /api/tasks` · `GET /api/tasks` · `GET /api/tasks/{task_id}` |
| 订阅进度 | `GET /api/tasks/{task_id}/progress` |
| 读取片段与重试任务 | `GET /api/tasks/{task_id}/clips` · `POST /api/tasks/{task_id}/retry` |

## 图文生产

图文链路复用 Project 2 的 LangGraph 工作流。用户只填选题方向即可开始，也可以引用有权访问的视频任务、Clip 或参考素材，复用标题、摘要、时间范围等文本信息。Clip Plans 生成后即可引用。

```mermaid
flowchart TD
    Direction["选题方向 + 可选素材引用"] --> Planner["Planner 生成候选选题"]
    Planner --> Topic{"选题审核"}
    Topic -->|"驳回整轮并填写反馈"| Planner
    Topic -->|"选定一个选题"| Writer["Writer 流式生成文章"]
    Writer --> Article{"文章审核"}
    Article -->|"驳回并填写反馈"| Writer
    Article -->|"通过当前版本"| Visualizer["Visualizer 提炼配图要点"]
    Visualizer --> Images["并行生图 · 逐图上传和建档"]
    Images --> Result["交付通过审核的文章与配图"]
```

| 环节 | 设计细节 |
| --- | --- |
| 选题与写作 | 默认生成 5 个候选选题和 800～1200 字文章。文章生成时通过 SSE 推送正文增量，写完后保存待审版本。 |
| 审核与恢复 | 两道审核通过 LangGraph `interrupt()` 暂停。API 校验候选轮次或文章版本后，用 `Command(resume=...)` 恢复对应线程。文章驳回时保留已选选题。 |
| 生图与交付 | 审核通过后默认并行生成 3 张图。成功图片上传 TOS 并建立素材记录，部分失败时保留成功项，重试继续处理失败项。 |
| 状态与持久化 | PostgreSQL 业务表保存选题、文章版本、审核记录和逐图结果。LangGraph Checkpoint 持久化图执行状态，支持按线程恢复。 |

两条工作流各自管理状态和重试。图文 Worker 在 LangGraph 审核点释放执行槽，审核通过或驳回后由新任务恢复工作流。

## 素材中心与 RAG

- **素材归档。** 私有 TOS 或开发用本地存储保存 MP4、PNG、JPEG 和 WebP。视频成品由用户选择归档，图文配图自动归档。PostgreSQL 保存所有者、标签和来源关系，可追溯到视频任务、Clip 或文章版本。
- **知识检索规划。** 用户选择要索引的文档后，后台解析、清洗、分块并生成向量，由 PostgreSQL + pgvector 保存。图文工作流可按次启用 RAG 并按用户权限召回片段。

## 技术栈

| 层级 | 技术 | 项目中的职责 |
| --- | --- | --- |
| 前端 | React 19 · TypeScript 6 · Vite 8 · Tailwind CSS | 视频工作台、任务详情、片段预览与导出交互 |
| 客户端媒体 | FFmpeg.wasm · WORKERFS · fflate | 读取本地视频、抽取 MP3、裁切 MP4、打包 ZIP |
| API 与调度 | Python 3.11+ · FastAPI · Celery · Redis · SSE | 接收任务，投递到独立视频、图文队列，推送进度 |
| 模型与音频 | 火山方舟 · 豆包语音 · 可兼容 Groq Whisper 和 DeepSeek · FFmpeg / ffprobe | 语音转录、文本分析和切点建议，服务端长音频分段和时长探测 |
| 业务数据库 | PostgreSQL 16 · SQLAlchemy 2 · asyncpg · Alembic | 任务、待投递记录、进度、分析结果和工作流检查点 |
| 图文编排（设计） | LangGraph · LangChain · AsyncPostgresSaver | 编排选题与写作节点，持久化审核中断并恢复 |
| 对象存储与检索（规划） | 火山引擎 TOS · Embedding · pgvector | 文件归档、文本向量索引和权限范围内的相似度检索 |

## 快速开始

运行项目 A 工作台需要 Docker Compose、Python 3.11+、[uv](https://docs.astral.sh/uv/)、Node.js 20.19+（20.x）或 22.12+、FFmpeg / ffprobe，以及选定模型供应商的 API Key。

**1. 启动 PostgreSQL 和 Redis**

```sh
git clone https://github.com/NeoSongNB/Multimodal_Content_Production_Platform.git
cd Multimodal_Content_Production_Platform
docker compose up -d postgres redis
```

**2. 配置并启动后端**

在 `backend` 目录将 `.env.example` 复制为 `.env`，为登录设置至少 32 字节的 `AUTH_SECRET`。默认数据库配置与 Compose 一致。火山引擎模式使用 `MODEL_PROVIDER=ark`。方舟文字和配图需要 `ARK_API_KEY`，可以用 `ARK_IMAGE_API_KEY` 为图片配置单独的密钥。也可通过 `ARK_SHARED_ENV_FILE` 引用本机已有的 `LLM_API_KEY` 和 `IMAGE_API_KEY`。视频转录使用豆包语音服务，需要 `VOLC_ASR_API_KEY`。服务端 FFmpeg / ffprobe 可放入 PATH 或通过 `FFMPEG_BIN_DIR` 配置。Windows 可从 [FFmpeg 下载页](https://ffmpeg.org/download.html#build-windows) 获取构建，解压后将包含两个可执行文件的 `bin` 目录加入 PATH。

```sh
cd backend
uv sync --locked
uv run alembic upgrade head
uv run uvicorn app.main:app --port 8001
```

从同一个 `backend` 目录在两个终端分别启动视频和图文 Worker。`-c` 可以为两个队列独立配置。Windows 也可以在仓库根目录运行 `start_windows.bat`，它会启动本地 Redis、API、前端和两个 Worker。

```sh
uv run celery -A app.workers.celery_app:celery_app worker -Q video --pool=threads -c 2 -n video@%h -l info
uv run celery -A app.workers.celery_app:celery_app worker -Q content --pool=threads -c 2 -n content@%h -l info
```

API 在同一 PostgreSQL 事务保存业务状态和待投递记录，并返回任务 ID。Redis 恢复后自动补投，Worker 用数据库锁和执行编号处理重复消息。视频 SSE 读取持久化进度，图文审核的草稿 SSE 可通过同一幂等键重新读取。LangGraph 在审核点保存检查点并结束本次任务，后续审核将恢复请求重新入队。

Worker 意外退出后，投递器重新发送到期的任务。视频多模态阶段复用已保存的证据，图文可补写已到达审核点或结束的检查点。数据库临时故障和超时最多尝试三次，若供应商可能已收到请求且没有持久化结果，则保留现有产物并要求人工确认。升级迁移会补投旧的待处理视频任务。迁移前先停止旧版 API 领取新任务，并等待正在处理的任务结束。多机运行时，API 和 Worker 连接相同的 PostgreSQL 和 Redis，并在同一路径挂载持久化存储，供音频、关键帧和配图暂存使用。

豆包录音文件识别标准版 2.0 使用 `ASR_PROVIDER=volcengine`、`VOLC_ASR_MODE=standard` 和同一豆包语音项目的 `VOLC_ASR_API_KEY`。后端将待转写音频暂存到配置了 `TOS_*` 的私有桶，由标准版通过短时效的 HTTPS 签名 URL 读取。后端提交后按同一任务 ID 查询带时间戳的结果，并在结束时清理暂存对象。素材中心可以继续使用 `ASSET_STORAGE=local`。TOS Endpoint 需可由豆包语音访问，桶的服务凭据需允许读写和删除 `asr-staging/` 前缀。在该前缀设置一天的生命周期，以回收进程中断时的残留文件。手动重试可复用已经保存的转写。转写中断且没有保存结果时，先确认供应商任务状态。已有极速版权限可使用 `VOLC_ASR_MODE=flash`。 [标准版接口](https://docs.volcengine.com/docs/doubao-voice/task-submission-http-1?lang=zh)

使用真实图文模型时设置 `CONTENT_MOCK=false`。本地验证素材和图文时可选择 `ASSET_STORAGE=local`，也可用 `CONTENT_MOCK=true` 跑离线流程。部署时设 `ASSET_STORAGE=tos` 并填写 `TOS_*`，使用私有 Bucket。Bucket CORS 允许工作台来源的 PUT、GET、HEAD 和签名请求头（包括 `Content-Type`），同时验证 Range 和下载文件名。为 `staging/` 配置过期回收策略。`STORAGE_DIR` 需持久化，供配图归档重试读取暂存文件。

要用本机 FreeLLMAPI 处理选题、写稿、片段推荐、标题和剪辑建议，在 `backend/.env` 设置 `TEXT_PROVIDER=freellmapi`、`FREELLMAPI_BASE_URL=http://127.0.0.1:31415/v1` 及 `FREELLMAPI_API_KEY`。密钥使用 FreeLLMAPI 的统一 API Key。`FREELLMAPI_MODEL` 默认是 `glm-4.7-flash`，也可填写本机网关模型目录中的其他 ID。配图与语音采用各自配置，完整流程仍可能消耗对应服务的额度。需要手动切回豆包文字模型时设置 `TEXT_PROVIDER=ark` 并使用已有方舟凭据。

**3. 启动工作台**

在另一个终端从仓库根目录执行。

```sh
cd frontend
npm install
npm run dev
```

当前公开版的前端锁文件在部分 npm 版本下会触发 `npm ci` 的依赖一致性错误。上面的 `npm install` 会解析并更新本地锁文件。

打开 [工作台](http://localhost:5173) 或 [后端 Swagger 文档](http://localhost:8001/docs)。Vite 已将 `/api` 代理到 8001，并为浏览器媒体处理设置 COOP / COEP 响应头。

## 源码与文档

| 入口 | 适合查看 |
| --- | --- |
| [frontend/src](frontend/src) | 视频工作台、音频抽取、SSE 订阅和浏览器切片 |
| [backend/app/api](backend/app/api) · [backend/app/workers](backend/app/workers) | FastAPI 路由和 ASR → LLM 分析 Pipeline |
| [队列投递与领取](backend/app/workers) | PostgreSQL 持久化投递、Celery 队列、幂等领取与恢复 |
| [项目概览](docs/overview.md) · [后端架构](docs/architecture.md) · [前端设计](docs/frontend-design.md) | 整体设计、页面、接口与模块边界 |
| [视频裁切](docs/video-workflow.md) · [图文工作清单](docs/content-workflow.md) · [素材中心](docs/asset-center.md) | 三条链路的接入方案与验收 |

## 多模态视频裁切

视频任务默认分析语音与画面，可切换为仅语音或仅画面。浏览器用 WORKERFS 读取本地源视频，上传所选范围的 MP3 和 JPEG 关键帧。视频 Worker 并行处理 ASR 与 OCR/VLM，根据源时间轴证据推荐片段。原视频继续用于浏览器裁切，成品可下载为 MP4 或 ZIP，也可保存到素材中心。

视频模型设置可用环境变量，或填入 `backend/.env.video.local`。变量见 [配置示例](backend/.env.example)。使用 `VIDEO_VLM_PROVIDER=ark` 时，为 `VIDEO_VLM_MODEL` 填入已开通图片理解的模型或接入点 ID。VLM 优先使用 `VIDEO_VLM_API_KEY`，也可沿用已有方舟密钥。OCR 默认调用 Tesseract，需要安装所配置语言的数据文件。纯离线联调用 `VIDEO_VLM_PROVIDER=mock`、`VIDEO_OCR_PROVIDER=mock` 和 `VIDEO_RECOMMEND_PROVIDER=mock`。如需用空语音模拟纯音乐，再启用 `VIDEO_ASR_MOCK=true`。

升级时在 `backend` 执行 `uv run python -m alembic upgrade head`。实际 API 契约和阶段工作清单见 [视频裁切链路](docs/video-workflow.md) 和 [架构文档](docs/architecture.md)。
