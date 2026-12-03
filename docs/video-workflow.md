# 视频裁切链路与多模态开发清单

依据《项目 A｜多模态视频理解与智能裁切改造 SPEC》v1.0。基线是 `main` 的 `26a05d0`。目标仓库为 [Multimodal_Content_Production_Platform](https://github.com/NeoSongNB/Multimodal_Content_Production_Platform)。

## 源码基线

| 环节 | 实际入口与行为 |
| --- | --- |
| 浏览器 | `UploadPage → FileUploader → audioExtractor` 使用 WORKERFS 抽取 16 kHz 单声道 MP3。片段详情用本地原视频，经 FFmpeg.wasm 导出 MP4 或 ZIP。 |
| HTTP | 已注册 `/api/v1/uploads/audio`、`/api/v1/video-tasks` 和任务 `/events`。现有创建按音频记录锁和同一用户检查重发。 |
| 调度 | PostgreSQL 原子保存任务和投递记录，经 Redis 视频队列分发给 Celery Worker。执行编号和 PostgreSQL 锁防止重复执行，中断的付费请求无持久化结果时需要人工确认。 |
| 分析 | `pipeline.py` 转录为空时退出，现有 `ClipAnalyzer.analyze` 处理长转录及合并，Clip Plans 与完成态一同提交。 |
| 归档 | 先由浏览器裁切，再由用户选择成片上传，沿用 Asset 上传会话和 task/clip 来源。图文可读取授权 Clip。 |
| 数据 | Alembic 基线 `c96d83048dd1`。Task 音频外键已可空，`source_path` 原来必填。 |

首次本地基线构建成功，前端 29 项通过。后端基线 50 通过、1 失败，该用例依赖主机 ASR 配置，修正后使用测试内的 Groq 选择运行。

## 目标数据流

```mermaid
flowchart LR
  F[本地视频 / WORKERFS] --> A[可选 MP3]
  F --> V[场景与定时采样 / PTS / dHash]
  A --> U[私有分析输入会话]
  V --> U
  U --> W[Celery 视频 Worker]
  W --> S[ASR]
  W --> P[OCR 和视觉模型]
  S --> X[来源时间轴]
  P --> X
  X --> C[分批片段推荐]
  C --> E[本地 MP4 或 ZIP]
  E --> M[用户选择归档]
```

| 模式 | 输入 |
| --- | --- |
| `multimodal` | 工作台默认，关键帧必填，音轨存在时同时提供 MP3。 |
| `visual_only` | 输入只需关键帧。 |
| `audio_only` | 既有上传和文本分析路径。旧 API 使用音频 ID 时默认采用此模式。 |

新会话使用整数毫秒，源坐标是从原视频播放起点计时。帧清单使用源坐标，局部转录加一次范围起点，片段继续对外返回秒。历史音频任务沿用原容器偏移兼容逻辑。视觉描述使用带时间点的可复核观察，推荐引用落库证据。

## 分阶段清单

### 一、接口与本地预处理

- [x] 查阅源码、迁移、依赖和既有回归入口，记录基线。
- [x] 同步架构、实际路由和本清单。
- [x] 单入口三模式，复用本地抽音，增加场景与定时采样、实际 PTS、去重、覆盖和取消清理。
- [x] 私有会话、分批校验和幂等确认，旧建任务契约兼容，可从旧数据库升级。

### 二、双分支与时间轴

- [x] 保持 ASR 供应商及标准版恢复规则，区分无语音、无音轨和异常。
- [x] 对每帧 OCR，对小批真实图像进行视觉理解，保留可重复使用的成功批次和 OCR/VLM 区别。
- [x] 按窗口融合证据，分批生成、重叠去除并校验每条片段来源与范围。
- [x] 汇总单调进度及恢复状态，拒绝软删除与过期尝试写回，保存结果使用单事务。

### 三、链路与验收

- [x] 展示模式、证据、覆盖、降级原因，保留片段管理、下载与归档。
- [x] 验证纯音乐、无音轨、OCR 降级、亚秒偏移、超限、重试及跨用户隔离。
- [x] 记录浏览器、本地存储、数据库和方舟的实际验证，补齐 API、配置、性能表与交付报告。
- [ ] 快速动作语义、真实 ASR 联合测试、TOS 与更长视频压测待验收。


## 当前 API 和配置

所有业务请求使用现有 Bearer Token。路径沿用源码的 `/api/v1`，完整请求模型可从 FastAPI 的 `/openapi.json` 查看。

| 操作 | 路径与字段 |
| --- | --- |
| 读取上传限制 | `GET /api/v1/uploads/video-inputs/limits`，返回保留帧数、单批帧数、字节上限、分辨率、质量、场景阈值、定时与去重配置。 |
| 申请输入 | `POST /api/v1/uploads/video-inputs`，提交 `video_filename`、`analysis_mode`、`source_duration_ms`、`range_start_ms`、`range_duration_ms`、`expected_frames`。返回 `input_id`、有效期和限制。 |
| 上传帧 | `POST /api/v1/uploads/video-inputs/{input_id}/frames`，multipart 字段为 `batch_key`、`manifest`、重复的 `files`。清单按文件顺序提供 `frame_key`、`timestamp_ms`、`coverage_end_ms`、宽高、字节数、SHA-256、dHash 和采样原因。响应含服务端 `frame_id`。 |
| 确认会话 | `POST /api/v1/uploads/video-inputs/{input_id}/complete`，提交 `frame_keys`、可空 `audio_upload_id`、`audio_state`、`candidate_frames`、`coverage_limited` 及可选回退区间数。确认后可创建同一来源任务。 |
| 创建任务 | `POST /api/v1/video-tasks`，新模式使用 `video_input_id` 和可选匹配的 `analysis_mode`。旧请求仍用 `audio_upload_id`、`video_filename`、`video_duration`、可选的 `video_start_offset`。 |
| 详情和证据 | `GET /api/v1/video-tasks/{task_id}`，证据接口追加 `/context?page=1&page_size=20`，可选 `clip_id` 过滤。单帧使用 `/frames/{frame_id}`，响应为私有图像。 |
| 事件和重试 | `GET …/events` 仍提供原有 SSE 事件；进度附带分支状态。失败任务使用 `POST …/retry`；已降级完成的任务可从工作台重新创建，已有片段和归档独立保留。 |

上传批次和会话确认可用相同内容重发。摘要、格式、尺寸、时间、字节或权限不符时，服务端拒绝登记。过期未绑定输入默认 24 小时回收。任务软删除后默认保留其临时帧 24 小时，成品继续遵循素材中心生命周期。模型调用只在输入确认、建任务并被 Worker 领取后发生。

FFmpeg.wasm 以 30 秒窗口解码并从 `showinfo` 获取实际 PTS。每窗独立的 Worker 限定 WASM 堆生命周期。浏览器内置解码器能播放源格式时，失败区间可改用 `requestVideoFrameCallback` 的 `mediaTime` 和定时取样，详情标明回退。原视频以 File handle 挂载或使用临时 Blob URL，分析期间没有视频上传接口。默认采用 0.35 场景阈值、30 秒保底及距离 5 的 64 位 dHash。受窗口、帧数或时间上限约束时，工作台提示降低覆盖或缩短范围。

VLM 请求通过图片 base64 data URL 发送真实图像，启用方舟 JSON Schema 严格输出。数据库保留帧对象引用、证据与模型用量。OCR 通过有界线程池调用 Tesseract，语音与视觉分支使用独立会话。模型请求受并发、超时和每任务预算约束。失败任务由用户显式重试，成功单元依赖版本与输入指纹复用。

配置样例见 [backend/.env.example](../backend/.env.example)。开发服务器使用 localhost，生产前端使用 HTTPS，以便浏览器使用 SHA-256。验证结果、版本和边界见 [多模态视频裁切交付报告](video-multimodal-delivery.md)。
