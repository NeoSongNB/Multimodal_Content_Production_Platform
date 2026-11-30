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
    scene_mode: str = "livestream"  # 场景模式：livestream / interview / lecture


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
    suggested_caption: str
    tags: list[str] = Field(default_factory=list)
    is_selected: bool = False
    file_key: str | None = None
    download_url: str | None = None
    viral_titles: list[str] | None = None
    editing_guide: dict | None = None

    model_config = {"from_attributes": True}


class TaskResponse(BaseModel):
    """任务详情响应（含切片列表）"""

    id: UUID
    status: str
    video_filename: str
    attempt_count: int = 0
    video_duration: float | None = None
    scene_mode: str = "livestream"
    video_start_offset: float = 0.0
    progress: int
    progress_message: str
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
    clips: list[ClipResponse] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class TaskListItem(BaseModel):
    """任务列表项（不含切片）"""

    id: UUID
    status: str
    video_filename: str
    video_duration: float | None = None
    scene_mode: str = "livestream"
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


class ViralTitlesResponse(BaseModel):
    """爆款标题推荐响应"""

    clip_id: str
    viral_titles: list[str]


class EditingGuideResponse(BaseModel):
    """剪辑思路响应"""

    clip_id: str
    editing_guide: dict
