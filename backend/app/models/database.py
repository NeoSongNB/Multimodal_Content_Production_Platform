import enum
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class TaskStatus(str, enum.Enum):
    pending = "pending"
    downloading = "downloading"
    processing = "processing"
    transcribing = "transcribing"
    analyzing = "analyzing"
    clipping = "clipping"
    uploading = "uploading"
    done = "done"
    saving_results = "saving_results"
    completed = "completed"
    failed = "failed"


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(250))


class AudioUpload(Base):
    __tablename__ = "audio_uploads"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_path: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class Task(Base):
    """一个上传视频对应一个处理任务。"""

    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    audio_upload_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("audio_uploads.id", ondelete="SET NULL"))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20), default=TaskStatus.pending.value)
    video_filename: Mapped[str] = mapped_column(String(500))
    source_path: Mapped[str | None] = mapped_column(String(500))
    video_input_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("video_analysis_inputs.id", name="fk_task_video_input"), unique=True
    )
    analysis_mode: Mapped[str] = mapped_column(String(20), default="audio_only", server_default="audio_only")
    branch_status: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    video_context: Mapped[dict | None] = mapped_column(JSON)
    analysis_metrics: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    video_duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    video_start_offset: Mapped[float] = mapped_column(Float, default=0.0, server_default="0.0")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    progress_message: Mapped[str] = mapped_column(String(200), default="等待处理")
    transcript_json: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    clips: Mapped[list["Clip"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="Clip.clip_index"
    )


class Clip(Base):
    """切片结果：一个 Task 可以有多个 Clip"""

    __tablename__ = "clips"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tasks.id")
    )
    clip_index: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text)
    clip_type: Mapped[str] = mapped_column(String(50))
    start_time: Mapped[float] = mapped_column(Float)
    end_time: Mapped[float] = mapped_column(Float)
    duration: Mapped[float] = mapped_column(Float)
    virality_score: Mapped[int] = mapped_column(Integer)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    is_selected: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_supplemental: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    evidence_ids: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    modalities: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    recommendation_reason: Mapped[str | None] = mapped_column(Text)
    file_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    task: Mapped["Task"] = relationship(back_populates="clips")

class VideoAnalysisInput(Base):
    __tablename__ = "video_analysis_inputs"
    __table_args__ = (Index("ix_video_input_expiry", "status", "expires_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    video_filename: Mapped[str] = mapped_column(String(500))
    mode: Mapped[str] = mapped_column(String(20))
    source_duration_ms: Mapped[int] = mapped_column(BigInteger)
    range_start_ms: Mapped[int] = mapped_column(BigInteger)
    range_duration_ms: Mapped[int] = mapped_column(BigInteger)
    expected_frames: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="uploading")
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    audio_upload_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("audio_uploads.id", ondelete="SET NULL"))
    manifest_digest: Mapped[str | None] = mapped_column(String(64))
    coverage: Mapped[dict] = mapped_column(JSON, default=dict)
    audio_state: Mapped[str] = mapped_column(String(24), default="not_requested")

    @property
    def range_end_ms(self) -> int:
        return self.range_start_ms + self.range_duration_ms


class VideoInputBatch(Base):
    __tablename__ = "video_input_batches"

    input_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("video_analysis_inputs.id", ondelete="CASCADE"), primary_key=True
    )
    batch_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))


class VideoFrame(Base):
    __tablename__ = "video_frames"
    __table_args__ = (
        UniqueConstraint("input_id", "frame_key", name="uq_video_frame_key"),
        UniqueConstraint("input_id", "timestamp_ms", name="uq_video_frame_timestamp"),
        Index("ix_video_frame_timeline", "input_id", "timestamp_ms"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    input_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("video_analysis_inputs.id", ondelete="CASCADE"))
    frame_key: Mapped[str] = mapped_column(String(64))
    timestamp_ms: Mapped[int] = mapped_column(BigInteger)
    coverage_end_ms: Mapped[int] = mapped_column(BigInteger)
    object_key: Mapped[str] = mapped_column(String(64))
    mime_type: Mapped[str] = mapped_column(String(16))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    size_bytes: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    dhash: Mapped[str] = mapped_column(String(16))
    sample_reason: Mapped[str] = mapped_column(String(20))


class VideoAnalysisUnit(Base):
    __tablename__ = "video_analysis_units"

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    stage: Mapped[str] = mapped_column(String(16), primary_key=True)
    unit_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[dict | None] = mapped_column(JSON)
    usage: Mapped[dict] = mapped_column(JSON, default=dict)
    provider: Mapped[str] = mapped_column(String(150))
    error_code: Mapped[str | None] = mapped_column(String(64))
