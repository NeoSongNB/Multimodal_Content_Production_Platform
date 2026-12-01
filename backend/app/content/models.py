from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.assets.models import json_storage, now
from app.db import Base


class ContentRun(Base):
    __tablename__ = "content_workflows"
    __table_args__ = (UniqueConstraint("owner_id", "create_key", name="uq_content_owner_create"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    root_id: Mapped[UUID | None] = mapped_column(ForeignKey("content_workflows.id"), index=True)
    origin: Mapped[dict | None] = mapped_column(json_storage)
    create_key: Mapped[str] = mapped_column(String(128))
    create_fingerprint: Mapped[str] = mapped_column(String(64))
    request: Mapped[dict] = mapped_column(json_storage)
    state: Mapped[dict] = mapped_column(json_storage, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    execution_id: Mapped[UUID | None] = mapped_column()
    execution_started_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ContentAction(Base):
    __tablename__ = "content_workflow_actions"
    __table_args__ = (UniqueConstraint("workflow_id", "action_key", name="uq_content_run_action"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("content_workflows.id"), index=True)
    action_key: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(20))
    data: Mapped[dict] = mapped_column(json_storage)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ContentArticle(Base):
    __tablename__ = "content_articles"
    __table_args__ = (UniqueConstraint("workflow_id", "version", name="uq_content_article_version"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("content_workflows.id"))
    version: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    display_version: Mapped[int | None] = mapped_column(Integer)


class ContentTopicRound(Base):
    __tablename__ = "content_topic_rounds"

    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("content_workflows.id"), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidates: Mapped[list[dict]] = mapped_column(json_storage)


class GeneratedImage(Base):
    __tablename__ = "image_generation_items"
    __table_args__ = (UniqueConstraint("workflow_id", "image_index", name="uq_content_image_index"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("content_workflows.id"))
    article_id: Mapped[UUID] = mapped_column(ForeignKey("content_articles.id"))
    image_index: Mapped[int] = mapped_column(Integer)
    visual_point: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="pending")
    execution_id: Mapped[UUID | None] = mapped_column()
    mime_type: Mapped[str | None] = mapped_column(String(30))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    object_key: Mapped[str | None] = mapped_column(String(250), unique=True)
    asset_id: Mapped[UUID | None] = mapped_column(ForeignKey("assets.id"), unique=True)
    error_stage: Mapped[str | None] = mapped_column(String(15))
