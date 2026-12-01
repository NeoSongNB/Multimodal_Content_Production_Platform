from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


json_storage = JSON().with_variant(JSONB(), "postgresql")


class AssetFolder(Base):
    __tablename__ = "asset_folders"
    __table_args__ = (UniqueConstraint("owner_id", "parent_key", "name", name="uq_asset_folder_name"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    parent_id: Mapped[UUID | None] = mapped_column(ForeignKey("asset_folders.id"))
    parent_key: Mapped[str] = mapped_column(String(36))
    name: Mapped[str] = mapped_column(String(100))


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (
        Index("ix_assets_owner_status_created", "owner_id", "status", "created_at"),
        Index("ix_assets_tags", "tags", postgresql_using="gin").ddl_if(dialect="postgresql"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    folder_id: Mapped[UUID | None] = mapped_column(ForeignKey("asset_folders.id"), index=True)
    object_key: Mapped[str] = mapped_column(String(250), unique=True)
    filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(30))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    media_type: Mapped[str] = mapped_column(String(12))
    category: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(json_storage, default=list)
    status: Mapped[str] = mapped_column(String(12), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)


class AssetRelation(Base):
    __tablename__ = "asset_relations"
    __table_args__ = (
        UniqueConstraint("asset_id", "related_type", "related_id", "relation_type", name="uq_asset_relation"),
        Index("ix_asset_relations_source", "owner_id", "related_type", "related_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    asset_id: Mapped[UUID] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"))
    related_type: Mapped[str] = mapped_column(String(24))
    related_id: Mapped[UUID] = mapped_column()
    relation_type: Mapped[str] = mapped_column(String(24))


class AssetSearchRecord(Base):
    __tablename__ = "asset_search_records"
    __table_args__ = (Index("ix_asset_search_pending", "status", "next_attempt_at", "asset_id"),)

    asset_id: Mapped[UUID] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(12), default="pending")
    searchable_text: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class AssetUpload(Base):
    __tablename__ = "asset_upload_sessions"
    __table_args__ = (UniqueConstraint("owner_id", "idempotency_key", name="uq_asset_upload_owner_key"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict] = mapped_column(json_storage)
    fingerprint: Mapped[str] = mapped_column(String(64))
    object_key: Mapped[str] = mapped_column(String(250), unique=True)
    candidate_key: Mapped[str | None] = mapped_column(String(250), unique=True)
    source_etag: Mapped[str | None] = mapped_column(String(128))
    asset_id: Mapped[UUID | None] = mapped_column(ForeignKey("assets.id"), unique=True)
    status: Mapped[str] = mapped_column(String(12), default="pending")
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    cleanup_after: Mapped[datetime | None] = mapped_column(DateTime, index=True)
