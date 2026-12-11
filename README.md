# AI 多模态内容生产平台

**项目 A · 长视频切片、图文创作与素材管理工作台**

面向直播运营和内容创作者。从本地长视频中提取语音和画面证据，推荐可裁切片段。也可以从一个选题方向独立启动图文创作，经人工审核产出文章与配图。视频成片、生成图片和手动上传的媒体统一归档，保留来源，供后续创作复用。

[系统总览](#系统总览) · [视频裁切](#视频裁切) · [图文创作](#图文创作) · [素材中心](#素材中心) · [异步运行与恢复](#异步运行与恢复) · [快速开始](#快速开始) · [接口与源码](#接口与源码)

## 系统总览

![系统架构图，展示创作工作台、FastAPI、视频和图文独立队列、PostgreSQL 与本地或 TOS 存储](docs/media/readme-architecture.png)

| 工作台 | 用户输入 | 可获得的结果 |
| --- | --- | --- |
| 视频任务 | 本地长视频、分析区间和分析模式 | 语音转录、关键帧证据、带时间戳的片段方案、MP4 或 ZIP |
| 图文创作 | 选题方向、创作参数，可选 Clip 与素材引用 | 候选选题、已审文章与历史版本、配图方案和归档图片 |
| 素材中心 | 手动上传、按需保存的切片、自动归档的配图 | 可搜索、预览、下载、分类管理和追溯来源的素材 |

视频与图文分别执行。图文需要引用视频内容时，可在 Clip 方案生成后选择它，引用其标题、摘要与时间范围。媒体文件归档后，仍可定位原视频任务、片段或文章版本。

## 视频裁切

![视频裁切流程图，从本地选段、浏览器提取 MP3 和关键帧，到服务器融合证据、推荐片段、浏览器裁切和归档](docs/media/readme-video.png)

1. **选视频和区间。** 默认分析语音与画面，也可以切换到仅语音或仅画面。浏览器用 FFmpeg.wasm 读取本地原视频，按需抽取单声道 MP3、采样 JPEG 关键帧，并上传分析输入。原视频留在浏览器侧。
2. **提取证据并推荐片段。** 视频 Worker 并行处理语音转录与画面分析。ASR 提供带时间戳的语音，OCR 提取画面文字，VLM 补充视觉描述。服务端把可用证据对齐到源视频时间轴，推荐片段，并保存起止时间、标题、摘要及关联证据。详情页展示分析覆盖、证据和降级原因。
3. **审阅和导出。** 在任务详情查看进度、语音转录、关键帧和候选片段。勾选需要的片段并调整标题或标签，使用本地原视频实际裁切。单段下载 MP4，多段下载 ZIP，也可逐片保存成品到素材中心。

## 图文创作

![图文流程图，展示选题和文章审核、驳回回路、保存正文、从指定版本规划配图、逐项生成与归档](docs/media/readme-content.png)

1. **候选选题。** 填写选题方向，可选目标平台、文章语气、候选数量、篇幅和参考素材。默认生成 5 个候选，以 800～1200 字作为文章长度目标。审核时选定一个候选，或填写反馈让工作流重新生成本轮选题。
2. **生成草稿并审核。** SSE 传输写作正文增量，草稿写完后保存。通过审核会保存已批准版本，驳回则按反馈重写并保留旧稿。在画布上可回看审核记录、对比文章版本，也可从历史选题或文章另开分支。
3. **从指定文章版本创建配图方案。** 从可用文章版本选择 1 张或 2 张，先提炼对应的视觉要点。逐项确认要生成的图片，成功后自动归档。部分失败时保留已完成图片，可针对失败项重试。

两个 LangGraph 审核点都会保存检查点并结束本次执行。提交选题审核、文章驳回或终审通过后，图文 Worker 重新领取任务，从对应检查点继续。

## 素材中心

媒体支持 MP4、PNG、JPEG 和 WebP。手动上传及视频成片走「申请上传会话 → 上传 → 确认入库」流程，生成图片逐项归档。文件保存在本地存储或私有 TOS，所有者、标签、目录和来源关系保存在 PostgreSQL。

- **查找与复用。** 支持按关键词、标签、目录、类型和来源筛选。关键词可匹配素材元数据和已索引的作品来源文本，并可搜索图文工作流的最新文章。创作时由用户明确选用可访问的 Clip 或素材。
- **管理与追溯。** 支持预览、下载、编辑元数据、批量移动和打标签、移入回收站及恢复。授权访问按当前用户校验，已归档成品可追溯到任务、片段、文章版本或图片项。
- **能力边界。** 当前检索采用关键词匹配。向量知识库、RAG 自动召回、多角色审核和自动发布属于后续范围。

## 异步运行与恢复

![异步运行图，展示 HTTP 接收、数据库持久化、Redis 投递、Worker 去重、重试、状态回写与 SSE](docs/media/readme-jobs.png)

| 机制 | 如何运行 |
| --- | --- |
| 接收与执行解耦 | FastAPI 在同一事务保存业务状态和待投递记录，创建接口返回 ID。后台投递器把执行记录的 ID 发往 Redis。 |
| 队列隔离 | Celery 视频 Worker 订阅 `video`，图文 Worker 订阅 `content`。可按工作负载分别调整并发或增加 Worker。 |
| 幂等与补投 | 图文创建、审核和生成操作使用幂等键。视频创建复用同一输入的已有任务。Worker 用执行编号和 PostgreSQL 锁防止同一任务重复执行。Redis 故障或 Worker 退出后，投递器可依据数据库记录补投。 |
| 重试与恢复 | 对可重试异常退避重试，优先复用已保存的证据、产物或检查点。付费请求已经发出且结果不确定时，保留可用结果并等待人工确认。工作台提供视频和失败配图项的重试入口。 |
| 进度与断线 | 视频 SSE 基于持久化进度快照。图文写作 SSE 从数据库读取正文增量和结束状态，可使用同一审核幂等键重新读取。 |

## 技术栈

| 层级 | 组件与职责 |
| --- | --- |
| 工作台 | React 19、TypeScript、Vite、Tailwind CSS，提供任务详情、图文画布和素材管理界面。 |
| 媒体处理 | FFmpeg.wasm、WORKERFS 和 fflate，负责浏览器侧读原视频、提取分析输入、裁切和打包。服务端 FFmpeg / ffprobe 用于长音频处理等路径。 |
| API 与执行 | FastAPI、Uvicorn、Celery、Redis，负责鉴权、任务接收、后台投递、队列消费与 SSE。 |
| 工作流与模型 | LangGraph 管理审核、路由与恢复。支持豆包语音或 Groq 语音转录、Tesseract OCR、方舟视觉理解，以及可配置的文字和生图供应商。 |
| 数据与存储 | PostgreSQL、SQLAlchemy、asyncpg、Alembic 和 LangGraph PostgreSQL Checkpointer，保存业务数据、执行和审核状态。文件由本地存储或私有 TOS 保存。 |

## 快速开始

需要 Python 3.11+、[uv](https://docs.astral.sh/uv/)、Node.js 20.19+ 或 22.12+、Docker Compose，以及支持 FFmpeg.wasm 的现代浏览器。使用真实语音分段或 OCR 时，按所选模式安装 FFmpeg / ffprobe 或配好 Tesseract 与对应语言包。

### 1. 启动 PostgreSQL 和 Redis

```sh
git clone https://github.com/NeoSongNB/Multimodal_Content_Production_Platform.git
cd Multimodal_Content_Production_Platform
docker compose up -d --wait postgres redis
```

### 2. 配置并启动 API

复制 `backend/.env.example` 为 `backend/.env`，生成且保管独立的 `AUTH_SECRET`，至少 32 字节。可用 `python -c "import secrets; print(secrets.token_hex(32))"` 生成。初次启动可用本地存储和 Mock 模型，按下面配置。

```dotenv
ASSET_STORAGE=local
CONTENT_MOCK=true
VIDEO_ASR_MOCK=true
VIDEO_OCR_PROVIDER=mock
VIDEO_VLM_PROVIDER=mock
VIDEO_RECOMMEND_PROVIDER=mock
```

`VIDEO_*` 变量应导出到环境，或写入 `backend/.env.video.local`。`VIDEO_ASR_MOCK` 模拟空语音，因此建议以默认语音与画面模式或仅画面模式演示切片。两种模式都会走关键帧路径。Mock 配置用于验证流程，结果用于演示。

```sh
cd backend
uv sync --locked
uv run --no-sync python -m alembic upgrade head
uv run --no-sync python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

### 3. 启动两个 Worker

在两个终端中分别进入 `backend` 执行。`-c` 是该进程的并发数，多实例使用不同的节点名。

```sh
# 终端一
uv run --no-sync python -m celery -A app.workers.celery_app:celery_app worker -Q video --pool=threads -c 2 -n 'video@%h' -l info

# 终端二
uv run --no-sync python -m celery -A app.workers.celery_app:celery_app worker -Q content --pool=threads -c 2 -n 'content@%h' -l info
```

### 4. 启动前端

从仓库根目录进入 `frontend`。使用 `npm install` 解析当前依赖。

```sh
cd frontend
npm install
npm run dev
```

打开工作台注册账户，再从「上传视频」或「新建创作」开始。Vite 默认代理 `/api` 到端口 8001。Windows 可在 PostgreSQL 已启动、前端依赖已就绪后运行根目录的 `start_windows.bat`，脚本会应用迁移并启动 API、工作台和两个 Worker。 [打开工作台](http://localhost:5173) · [Swagger API](http://localhost:8001/docs)

<details>
<summary>切换真实模型与私有存储</summary>

| 能力 | 主要配置 |
| --- | --- |
| 文字生成与推荐 | 默认示例使用 `MODEL_PROVIDER=ark`，填写 `ARK_API_KEY`。可用 `TEXT_PROVIDER` 单独选择 `ark`、`deepseek` 或 `qwen`。图文真实生成需设置 `CONTENT_MOCK=false`。 |
| 语音转录 | Ark 配置默认使用豆包语音，需 `VOLC_ASR_API_KEY`。`VOLC_ASR_MODE=standard` 通过 TOS 暂存音频并签发短时访问地址。使用 Groq 时配置 `ASR_PROVIDER=groq` 和 `GROQ_API_KEY`。 |
| 画面与 OCR | `VIDEO_VLM_PROVIDER=ark` 时配置 `VIDEO_VLM_MODEL`，可用独立 `VIDEO_VLM_API_KEY`。Tesseract 使用本机可执行文件和对应语言包。视频配置见 `VIDEO_*` 示例。 |
| 配图 | 方舟配置使用 Seedream，支持单独配置 `ARK_IMAGE_API_KEY`。其他生图端点可按适配器配置 `CONTENT_IMAGE_*`。 |
| 媒体归档 | 本地演示使用 `ASSET_STORAGE=local`。私有 TOS 使用 `ASSET_STORAGE=tos` 和 `TOS_*`，并为前端来源配置上传和预览所需的 CORS。 |

API 和 Worker 应连接同一个 PostgreSQL 和 Redis。跨主机部署时，在相同路径挂载持久化存储，以便读取上传音频、关键帧和配图暂存文件。真实模型可能产生供应商费用。 [配置示例](backend/.env.example)

`GET /api/v1/health` 检查 API 进程是否响应。`GET /api/v1/ready` 检查数据库和 Redis 队列连接，任一连接失败时返回 HTTP 503。

**接入阿里云百炼。** 在 `backend/.env` 设置 `TEXT_PROVIDER=qwen` 并填写 `DASHSCOPE_API_KEY`。默认使用北京地域的 OpenAI 兼容地址和 `qwen-plus`，可通过 `DASHSCOPE_BASE_URL` 和 `DASHSCOPE_MODEL` 调整。千问用于选题、写稿、提取配图描述和视频文本分析。生图与语音识别由各自的供应商配置决定。 [阿里云百炼接入说明](https://help.aliyun.com/zh/model-studio/model-calling-in-sub-workspace)

</details>

## 接口与源码

| 用途 | 关键 API |
| --- | --- |
| 注册与登录 | `POST /api/v1/auth/register` · `POST /api/v1/auth/login` |
| 视频输入与任务 | `POST /api/v1/uploads/video-inputs` · `POST /api/v1/uploads/audio` · `POST /api/v1/video-tasks` |
| 视频进度与证据 | `GET /api/v1/video-tasks/{task_id}/events` · `GET /api/v1/video-tasks/{task_id}/context` · `GET /api/v1/video-tasks/{task_id}/transcript` |
| 图文创建、审核与画布 | `POST /api/v1/content-workflows` · `POST /api/v1/content-workflows/{workflow_id}/resume` · `GET /api/v1/content-workflows/{workflow_id}/canvas` |
| 正文流和配图 | `POST /api/v1/content-workflows/{workflow_id}/resume/stream` · `POST /api/v1/content-workflows/{workflow_id}/image-plans` · `POST /api/v1/content-workflows/{workflow_id}/generate-image` |
| 素材上传和检索 | `POST /api/v1/assets/uploads` · `POST /api/v1/assets/uploads/{upload_id}/complete` · `GET /api/v1/assets` · `GET /api/v1/asset-articles` |

- **应用代码** · [前端工作台](frontend/src) · [API 路由](backend/app/api) · [队列及视频 Worker](backend/app/workers) · [图文工作流](backend/app/content) · [素材服务](backend/app/assets)
- **业务专题** · [视频输入与证据](docs/video-workflow.md) · [图文章节与审核契约](docs/content-workflow.md) · [素材中心设计](docs/asset-center.md)
- **设计与演进** · [架构与原始方案](docs/architecture.md) · [前端交互验收](docs/frontend-ux-upgrade.md) · [多模态视频验收](docs/video-multimodal-delivery.md)
