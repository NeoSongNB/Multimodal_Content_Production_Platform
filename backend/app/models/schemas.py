from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


# ── Request Schemas ──


class TaskCreate(BaseModel):
    """创建任务请求"""

    video_path: str  # 本地存储路径
    video_filename: str
    video_start_offset: float = 0.0  # 视频 PTS 偏移（秒），OBS 分段录制时非 0
    video_duration: float | None = None  # 原视频时长（秒）


class TaskRename(BaseModel):
    """重命名任务请求"""

    video_filename: str


# ── Response Schemas ──


class ClipResponse(BaseModel):
    """切片详情响应"""

    id: UUID
    clip_index: int
    title: str
    summary: str
    clip_type: str
    start_time: float
    end_time: float
    duration: float
    virality_score: int
    tags: list[str] = Field(default_factory=list)
    is_selected: bool = False
    is_supplemental: bool = False
    evidence_ids: list[str] = Field(default_factory=list)
    modalities: list[str] = Field(default_factory=list)
    recommendation_reason: str | None = None
    file_key: str | None = None
    download_url: str | None = None

    model_config = {"from_attributes": True}


class TaskResponse(BaseModel):
    """任务详情响应（含切片列表）"""

    id: UUID
    status: str
    video_filename: str
    attempt_count: int = 0
    video_duration: float | None = None
    video_start_offset: float = 0.0
    progress: int
    progress_message: str
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
    clips: list[ClipResponse] = Field(default_factory=list)
    skipped_supplemental_count: int = 0
    analysis_mode: str = "audio_only"
    branch_status: dict = Field(default_factory=dict)
    coverage: dict | None = None
    degraded: bool = False
    warnings: list[str] = Field(default_factory=list)
    analysis_metrics: dict = Field(default_factory=dict)

    model_config = {"from_attributes": True}


class TaskListItem(BaseModel):
    """任务列表项（不含切片）"""

    id: UUID
    status: str
    video_filename: str
    video_duration: float | None = None
    progress: int
    progress_message: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ProgressEvent(BaseModel):
    """SSE 进度事件"""

    progress: int
    message: str
    status: str
    # 仅当 status == 'pending' 时有意义：表示前面还有多少个更早的 pending 任务
    # 0 = 下一个就轮到我；None = 任务已开跑，不需要排队信息
    queue_position: int | None = None
