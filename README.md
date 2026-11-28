<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/FastAPI-0.115-009688?style=flat-square&logo=fastapi&logoColor=white" />
  <img src="https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black" />
  <img src="https://img.shields.io/badge/TypeScript-6-3178C6?style=flat-square&logo=typescript&logoColor=white" />
  <img src="https://img.shields.io/badge/FFmpeg-007808?style=flat-square&logo=ffmpeg&logoColor=white" />
  <img src="https://img.shields.io/badge/FFmpeg.wasm-Browser-FF6600?style=flat-square&logo=ffmpeg&logoColor=white" />
  <img src="https://img.shields.io/badge/License-MIT-yellow?style=flat-square" />
</p>

# ✂️ AI Slice — 直播切片自动剪辑 Agent

> 选择一场直播回放，AI 帮你找出精彩片段、配好标题文案，审核后可一键导出 ZIP 切片包。

AI Slice 是一个端到端的直播切片工作站。它把 **浏览器端音频提取 → 语音识别 → 大模型内容理解 → 精彩片段定位 → FFmpeg 一键导出** 串成全自动 Pipeline，让新媒体运营从"看 6 小时回放找素材"变成"审核 AI 输出、一键出片"。

---

## 🎬 它能做什么

| 能力 | 说明 |
|------|------|
| **浏览器端音频提取** | FFmpeg.wasm 在浏览器内提取 16 kHz 单声道、64 kbps 的 MP3，仅上传音频 |
| **智能识别高能片段** | 大模型按直播回放、面试录像或课程讲座场景分析转录文本。直播场景涵盖高能时刻、干货知识、搞笑互动、金句名言和带货亮点 |
| **时间点清单输出** | 每个精彩片段精确到秒的时间区间 + AI 标题文案，复制到剪映中一键裁切 |
| **浏览器端一键切片** | 基于 FFmpeg.wasm 在浏览器内按 AI 推荐时间段批量裁切视频，打包 ZIP 下载 |
| **🆕 爆款标题生成** | 一键生成 5 个抖音风格爆款标题（悬念/反常识/情绪化/数字化等多种风格） |
| **🆕 AI 剪辑思路** | 为每个切片生成结构化剪辑指导：特效时间点、配乐推荐、字幕贴纸、节奏控制、封面截取 |
| **爆款指数量化** | 1-10 分 Virality Score 帮你优先处理最有传播力的内容 |
| **语音转录** | Groq Whisper 云端转录，自动切分长音频 |
| **实时进度追踪** | SSE 实时推送 Pipeline 各阶段的处理进度 |
| **任务管理** | 任务列表看板、重命名、删除、重试，完整任务生命周期管理 |

---

## 🏗️ 系统架构

```
┌────────────────────────────────────────────────────────────────────┐
│                    Frontend (Vite + React 19)                      │
│  ┌────────────────┐  ┌──────────────┐  ┌──────────────────┐        │
│  │ FFmpeg.wasm    │  │  任务看板     │  │ 切片时间点清单    │      │
│  │ 浏览器端提取音频│  │  SSE 实时进度 │  │ 标题·文案·评分   │      │
│  │ WORKERFS 零拷贝│  │  重命名/删除  │  │ 一键导出操作栏   │       │
│  └───────┬────────┘  └──────────────┘  └──────────────────┘        │
│          │ POST /api/upload/audio → POST /api/tasks                │
└──────────┼─────────────────────────────────────────────────────────┘
           │ /api/*
           ▼
┌────────────────────────────────────────────────────────────────────┐
│                后端任务流（FastAPI + PostgreSQL）                  │
│  FastAPI REST API + SSE                                            │
│      │ 创建 pending 任务（上传的音频存入 ./storage）               │
│      ▼                                                             │
│  PostgreSQL（任务持久化 + pending 任务队列）                       │
│      │ 轮询领取                                                    │
│      ▼                                                             │
│  Task Runner（单 Uvicorn 进程内的数据库轮询调度器）                │
│      ├─ asyncio Worker 1 → run_video_pipeline(task_id)             │
│      ├─ asyncio Worker 2 → run_video_pipeline(task_id)             │
│      └─ … asyncio Worker N → run_video_pipeline(task_id)           │
│           │ 每个 Worker 独立处理一个任务                           │
│           ▼                                                        │
│  ASR 转录 → LLM 分析 → Clip Plans                                  │
│           │ 保存分析结果                                           │
│           ▼                                                        │
│  PostgreSQL（同一数据库，保存任务状态、转录和切片方案）            │
└────────────────────────────────────────────────────────────────────┘
```

PostgreSQL 同时承担任务持久化和排队职责，当前未使用 ARQ + Redis 作为任务队列。图中的 Worker 均为同一 Python 进程内的 asyncio 协程。

### 音频分析 Pipeline

前端通过 FFmpeg.wasm 在浏览器内提取音频后上传，音频接口支持 `.mp3/.wav/.m4a/.ogg`。后端 Pipeline 以音频为输入，依次完成 ASR 转录、LLM 分析和结果持久化，输出时间点清单、标题和推荐文案。

### 导出方式

分析完成后，点击「✂️ 一键切片」即可在浏览器端通过 FFmpeg.wasm 按 AI 推荐时间段批量裁切，ZIP 包含成功生成的 MP4 文件。

### 后台任务调度与并发处理

1. **任务创建**：前端上传音频后调用 `POST /api/tasks`，FastAPI 将任务写入 PostgreSQL，初始状态为 `pending`。
2. **Runner 启动与恢复**：FastAPI 启动时调用 `start_task_runner()`，先将上次中断时仍处于处理中的任务重置为 `pending`，再按 `WORKER_CONCURRENCY` 创建 asyncio Worker 协程（默认 10 个，至少 1 个）。
3. **任务领取**：每个 Worker 调用 `_claim_next_pending_task()`，通过共享的 `asyncio.Lock` 串行完成查询、状态更新和提交。每次领取创建时间最早的 `pending` 任务，并在释放锁前将状态更新为 `downloading`，避免同进程内重复领取。
4. **任务执行与空闲等待**：领取成功后，Worker 在锁外调用 `run_video_pipeline(task_id)`，独立处理该视频任务。没有待处理任务时，约 1 秒后再次扫描。
5. **任务完成**：Pipeline 将切片方案写入 PostgreSQL 并更新状态为 `done`。处理异常时尝试记录错误并标记 `failed`。SSE 从数据库读取任务状态、进度和排队信息。

```mermaid
flowchart TD
    Create["前端提交任务"] --> Pending["FastAPI 写入 PostgreSQL，状态为 pending"]
    Startup["FastAPI 启动 start_task_runner()"] --> Reset["将中断任务重置为 pending"]
    Reset --> Pool["按 WORKER_CONCURRENCY 启动 Worker 协程"]
    Pending --> Claim
    Pool --> Claim{"Worker 持锁扫描并领取任务"}
    Claim -->|无任务| Wait["等待约 1 秒"]
    Wait --> Claim
    Claim -->|领取成功| ASR["run_video_pipeline(task_id)：ASR 转录"]
    ASR --> LLM["LLM 分析生成 Clip Plans"]
    LLM --> Save["保存切片方案到 PostgreSQL"]
    Save --> Done["更新状态为 done"]
    ASR -->|处理异常| Failed["记录错误并尝试标记 failed"]
    LLM -->|处理异常| Failed
    Save -->|持久化异常| Failed
    Done --> Claim
    Failed --> Claim
```

- **任务级并发**：多个 Worker 可以同时推进不同视频任务，每个 Worker 同一时间处理一个任务。
- **Pipeline 内部顺序**：单个视频按 ASR → LLM 分析 → 结果持久化执行。Groq ASR 对长音频逐段串行转录，DeepSeek LLM 对转录文本逐批串行调用。
- **I/O 与 CPU**：ASR、LLM 和数据库操作以网络 I/O 为主，Worker 在等待 I/O 时可让出事件循环。asyncio 协程本身无法让 CPU 密集型任务获得多核并行能力，长音频分段使用的同步 FFmpeg 调用也会阻塞事件循环。

**适用范围**：当前方案面向单 Uvicorn 进程。`asyncio.Lock` 仅在当前 Python 进程内有效，直接启动多个 Uvicorn Worker 进程无法安全地共享任务领取。若未来采用多进程或多实例部署，需要引入 PostgreSQL 行级锁、原子条件更新或独立消息队列等跨进程任务领取机制。

---

## 🛠️ 技术栈

### 后端
- **Web 框架**：FastAPI (async) + Uvicorn
- **后台任务**：数据库轮询 Runner + asyncio Worker 协程池 — 单个 Python 进程内支持多个视频任务并发处理。Runner 定期扫描 PostgreSQL 中的 `pending` 任务，Worker 领取后独立执行 Pipeline。`WORKER_CONCURRENCY` 控制最大并发 Worker 数量，默认 10。
- **数据库**：PostgreSQL + SQLAlchemy 2.0 (async) + Alembic 迁移
- **文件存储**：本地文件系统 (`./storage`)


### AI Pipeline
- **语音识别**：Groq Whisper — 自动切分长音频，逐段串行转录
- **内容分析**：DeepSeek Chat API — 按约 6000 Token 分批串行分析，自动去重合并
- **媒体处理**：浏览器端 FFmpeg.wasm 提取音频并导出视频切片，服务端 FFmpeg / ffprobe 用于长音频分段和时长探测

### 前端
- **框架**：React 19 + TypeScript 6 + Vite 8
- **样式**：Tailwind CSS — Glassmorphism 暗色主题
- **音频提取**：FFmpeg.wasm (WORKERFS 零拷贝挂载，支持 4GB+ 视频)
- **上传**：Axios multipart 直传后端
- **实时通信**：SSE (Server-Sent Events) 进度推送

---

## 📁 项目结构

```
ai-slice-agent/
├── backend/
│   ├── app/
│   │   ├── api/                          # REST API 路由
│   │   │   ├── upload.py                 #   POST /api/upload/video | /audio
│   │   │   ├── tasks.py                  #   CRUD /api/tasks + SSE 进度 + 重命名/删除/重试
│   │   │   ├── clips.py                  #   切片列表 + 下载 + 爆款标题 + 剪辑思路
│   │   │   └── export.py                 #   导出（预留扩展）
│   │   ├── models/
│   │   │   ├── database.py               #   Task / Clip ORM 模型
│   │   │   └── schemas.py                #   Pydantic 请求/响应 Schema
│   │   ├── services/
│   │   │   ├── analyzer.py               #   DeepSeek LLM 精彩片段分析
│   │   │   ├── clipper.py                #   服务端 FFmpeg 音频提取与裁切工具
│   │   │   ├── editing_guide_generator.py #  🆕 AI 剪辑思路生成器
│   │   │   ├── ffmpeg_tools.py           #   FFmpeg 工具函数
│   │   │   ├── task_duration.py           #   视频时长自动补全（惰性 ffprobe）
│   │   │   ├── task_lifecycle.py          #   任务生命周期管理（重试/清理）
│   │   │   ├── task_progress.py           #   进度更新工具
│   │   │   ├── task_runner.py             #   数据库轮询 Runner + asyncio Worker 协程池
│   │   │   ├── transcriber.py             #   Groq Whisper 语音转录
│   │   │   └── viral_title_generator.py   #  🆕 抖音爆款标题生成器
│   │   ├── workers/
│   │   │   └── pipeline.py               #   音频转录、分析与结果持久化
│   │   ├── config.py                     #   Pydantic Settings 配置
│   │   ├── db.py                         #   AsyncEngine + Session
│   │   ├── migrate.py                    #   数据库迁移辅助
│   │   └── main.py                       #   FastAPI 应用入口 (v0.2.0)
│   ├── alembic/                          # 数据库迁移
│   ├── tests/                            # 后端测试
│   ├── pyproject.toml                    # uv 项目配置 + 依赖声明
│   ├── uv.lock                           # uv 依赖锁定文件
│   └── .env.example                      # 环境变量示例
├── frontend/
│   └── src/
│       ├── pages/
│       │   ├── UploadPage.tsx             #   拖拽上传 + 浏览器端音频提取
│       │   ├── TaskListPage.tsx           #   任务看板（删除/重试）
│       │   └── TaskDetailPage.tsx         #   任务详情 + 切片清单 + 导出操作栏
│       ├── components/
│       │   ├── FileUploader.tsx           #   拖拽文件选择器
│       │   ├── TaskCard.tsx               #   任务卡片
│       │   ├── ClipCard.tsx               #   切片结果展示（含时间点复制）
│       │   ├── EditingGuideModal.tsx      #  🆕 AI 剪辑思路弹窗
│       │   ├── LocalClipExportModal.tsx   #   浏览器端一键切片弹窗
│       │   └── ProgressBar.tsx            #   进度条
│       ├── services/
│       │   ├── api.ts                     #   Axios API 封装
│       │   ├── audioExtractor.ts          #   FFmpeg.wasm 音频提取器
│       │   ├── ffmpegRuntime.ts           #   FFmpeg.wasm 运行时管理
│       │   └── videoClipExporter.ts       #   浏览器端视频裁切导出
│       ├── types/
│       │   └── task.ts                    #   TypeScript 类型定义
│       └── utils/
│           ├── clipTime.ts                #   切片时间格式化工具
│           ├── localClipExport.ts         #   本地切片导出工具
│           ├── taskApi.ts                 #   任务 API 辅助
│           ├── taskPolling.ts             #   任务轮询工具
│           ├── taskTime.ts                #   任务时间显示工具
│           ├── uploadFlow.ts              #   上传流程工具
│           └── videoFileMatch.ts          #   视频文件匹配工具
├── docs/                                 # 项目文档
│   └── 架构图.md                          #   系统架构说明
├── scripts/                              # 运维脚本
│   ├── start_windows.ps1                 #   Windows 一键启动
│   └── stop_windows.ps1                  #   Windows 停止服务
├── docker-compose.yml                    # PostgreSQL 一键启动
├── Makefile                              # 常用命令快捷入口
├── start_windows.bat                     # Windows 一键启动入口
├── stop_windows.bat                      # Windows 停止入口
└── README.md
```

---

## 🚀 快速开始

### 前置要求

- Docker & Docker Compose
- Python 3.11+
- [uv](https://docs.astral.sh/uv/)（Python 包管理器）
- Node.js 20.19+（20.x）或 22.12+
- FFmpeg / ffprobe（服务端长音频分段或探测时长时使用，`brew install ffmpeg` / `apt install ffmpeg`）
- DeepSeek API Key（用于 AI 分析）
- Groq API Key（用于语音转录）

### 1. 启动基础设施

```bash
docker-compose up -d
# ✅ PostgreSQL → localhost:5432
```

### 2. 配置环境变量

```bash
cd backend
cp .env.example .env
# 编辑 .env，填入以下关键配置：
#   DEEPSEEK_API_KEY          （必填）
#   GROQ_API_KEY              （必填，语音转录）
#   STORAGE_DIR=./storage     （默认即可）
```

### 3. 启动后端（uv）

> 项目使用 [uv](https://docs.astral.sh/uv/) 管理 Python 依赖和虚拟环境。

```bash
# 接上一步，在 backend/ 目录执行

# 安装依赖（自动创建 .venv 虚拟环境）
uv sync

# 数据库迁移
uv run alembic upgrade head

# 启动 API 服务
uv run uvicorn app.main:app --reload --port 8001
```

也可以在仓库根目录使用 Makefile 快捷命令：

```bash
make sync           # 安装依赖
make dev            # 启动 API 服务
make db-upgrade     # 数据库迁移
```

### 4. 启动前端

```bash
cd frontend
npm install
npm run dev
# ✅ http://localhost:5173
```

Vite 已配置代理，`/api/*` 请求自动转发至 `http://localhost:8001`。

> **⚠️ 浏览器安全头**：FFmpeg.wasm 依赖 `SharedArrayBuffer`，需要 `Cross-Origin-Opener-Policy: same-origin` 和 `Cross-Origin-Embedder-Policy: require-corp` 响应头。Vite dev server 已自动注入。

### 5. Windows 一键启停

Windows 开发环境可直接使用仓库根目录脚本：

```bat
start_windows.bat
```

这个脚本会自动：
- 关闭旧的后端 / 前端进程
- 检查 PostgreSQL 是否可用
- 重新启动 FastAPI 和 Vite
- 将日志写入 `logs/`

Windows 如果没有全局配置 FFmpeg，也可以把 `ffmpeg.exe` 和 `ffprobe.exe` 解压到：
- `tools/ffmpeg/bin`

一键脚本和后端会优先识别这个项目内目录，不强制要求写入系统 `PATH`。

只想停服务时可使用：

```bat
stop_windows.bat
```

如需显示服务窗口，可直接运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_windows.ps1 -ShowWindows
```

---

## 📡 API 一览

### 核心接口

| 方法 | 路径 | 说明 |
|------|------|------|
| `POST` | `/api/upload/audio` | 上传浏览器端提取的音频文件 (MP3/WAV/M4A/OGG) |
| `POST` | `/api/upload/video` | 上传完整视频文件（流式写入，独立于当前音频分析流程） |
| `POST` | `/api/tasks` | 创建切片任务（后台执行） |
| `GET` | `/api/tasks` | 任务列表 |
| `GET` | `/api/tasks/{id}` | 任务详情（含切片时间点清单） |
| `PATCH` | `/api/tasks/{id}/rename` | 重命名任务标题 |
| `POST` | `/api/tasks/{id}/retry` | 重试失败/已完成的任务 |
| `DELETE` | `/api/tasks/{id}` | 删除任务及关联切片数据 |
| `GET` | `/api/tasks/{id}/progress` | SSE 实时进度流 |
| `GET` | `/api/tasks/{id}/clips` | 切片方案列表（仅已有服务端文件的记录提供下载 URL） |
| `GET` | `/api/clips/{id}/download` | 下载已有的服务端切片文件 |
| `POST` | `/api/clips/{id}/viral-titles` | 🆕 生成 5 个抖音风格爆款标题 |
| `POST` | `/api/clips/{id}/editing-guide` | 🆕 生成结构化 AI 剪辑思路 |
| `GET` | `/api/health` | 健康检查 |


启动后端后访问 http://localhost:8001/docs 查看完整 Swagger 文档。

---

## ⚙️ 环境变量说明

| 变量 | 必填 | 默认值 | 说明 |
|------|:----:|--------|------|
| `DATABASE_URL` | | `postgresql+asyncpg://slice:slice_dev@localhost:5432/ai_slice` | PostgreSQL 连接串 |
| `STORAGE_DIR` | | `./storage` | 服务端本地存储目录（上传文件） |
| `DEEPSEEK_API_KEY` | ✅ | | DeepSeek API 密钥（内容分析 + 爆款标题 + 剪辑思路） |
| `DEEPSEEK_BASE_URL` | | `https://api.deepseek.com` | DeepSeek API 地址 |
| `DEEPSEEK_MODEL` | | `deepseek-chat` | 使用的模型名 |
| `GROQ_API_KEY` | ✅ | | Groq API Key |
| `GROQ_ASR_MODEL` | | `whisper-large-v3-turbo` | Groq ASR 模型 |
| `GROQ_ASR_CHUNK_MINUTES` | | `25` | Groq 音频分段分钟数 |
| `TEMP_DIR` | | `/tmp/ai-slice` | Pipeline 临时文件目录 |
| `WORKER_CONCURRENCY` | | `10` | 后台 asyncio Worker 协程池大小，控制同时处理的视频任务数量 |
| `FFMPEG_BIN_DIR` | | | 服务端 FFmpeg / ffprobe 可执行文件目录（Windows 可指向 `tools/ffmpeg/bin`） |

---

## 🧠 语音转录

使用 Groq Whisper 进行语音转录，支持长音频自动分段。

需要在 `.env` 中配置 `GROQ_API_KEY`。

---

## 🎬 一键切片说明

浏览器端通过 FFmpeg.wasm 直接在客户端完成视频裁切，无需上传完整视频到服务器：

- 点击「✂️ 一键切片」按钮，选择本地视频文件
- FFmpeg.wasm 按 AI 推荐时间段逐个裁切
- 成功生成的切片打包为 ZIP 下载，文件按 `序号_标题.mp4` 命名

---

## ⚡ 性能瓶颈与优化

### 已解决的性能问题

| 问题 | 原因 | 解决方案 |
|------|------|----------|
| **浏览器端 OOM** | `fetchFile()` 将整个视频复制到 WASM 内存 | 改用 **WORKERFS** 零拷贝挂载，FFmpeg 按需读取 |
| **上传耗时过长** | 原方案直传 GB 级完整视频到服务器 | 浏览器端提取音频后仅上传 MP3，上传耗时取决于音频大小和网络带宽 |
| **长音频转录失败** | 云端 ASR 单文件大小限制 | 自动按配置分钟数切分音频，逐段转录后合并并修正时间偏移 |
| **SSE 进度丢失** | 多状态源可能不同步 | 进度统一写入 PostgreSQL，SSE 从数据库读取 |
| **MKV 时间戳偏移** | OBS 分段录制的 MKV 容器 PTS 起始值非零 | 前端检测并提交 `video_start_offset`，Pipeline 据此修正转录时间戳 |

### 当前已知瓶颈

#### 1. 语音转录

- Groq Whisper 受单文件大小和 API 额度限制，长音频需要分段上传并逐段转录。

**可优化方向**：
- 长音频分段后**并发**转录（当前是串行）

#### 2. 浏览器端音频提取

- FFmpeg.wasm 运行在 **WASM 单线程**，无法利用多核 CPU 或 GPU 硬件编解码

**可优化方向**：
- FFmpeg.wasm 多线程版（需 `SharedArrayBuffer`，已具备前提条件）
- 使用 WebCodecs API 替代 FFmpeg.wasm 进行音频解码（浏览器原生，接近原生性能）

#### 3. LLM 分析 — 受限于 API 吞吐

- 转录文本按约 6000 Token 分批，批次数量取决于转录文本量
- DeepSeek API 逐批串行调用，耗时受响应速度和限流影响
- 多批次结果按场景配置的重叠阈值去重合并，优先保留高分项

**可优化方向**：
- 批次间**并发**调用（注意 API rate limit）
- 在所用模型的上下文限制内调整批次大小
- 先用轻量模型粗筛，再用大模型精选

#### 4. 浏览器端视频切片

- 浏览器端 FFmpeg.wasm 逐个使用 `-c copy` 流拷贝裁切并打包 ZIP，耗时取决于切片数量、输出长度和客户端资源。

---

## 📜 License

MIT
