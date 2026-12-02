from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from typing_extensions import Annotated

Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Category = Literal["upload", "video_clip", "cover", "illustration"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Metadata(Input):
    title: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=2000)
    tags: list[Tag] = Field(default_factory=list, max_length=20)
    folder_id: UUID | None = None

    @field_validator("tags")
    @classmethod
    def unique_tags(cls, tags):
        return list(dict.fromkeys(tags))


class UploadInput(Metadata):
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=30)
    size_bytes: int = Field(gt=0)
    media_type: Literal["video", "image"]
    category: Category = "upload"
    source_clip_id: UUID | None = None

    @field_validator("filename")
    @classmethod
    def file_name_only(cls, name):
        if name in {".", ".."} or any(c in name for c in "/\\") or any(ord(c) < 32 for c in name):
            raise ValueError("文件名无效")
        return name


class AssetPatch(Metadata):
    category: Category = "upload"


class AssetView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    filename: str
    mime_type: str
    size_bytes: int
    media_type: str
    category: str
    title: str
    description: str
    tags: list[str]
    folder_id: UUID | None
    status: str
    created_at: datetime
    deleted_at: datetime | None
    source_clip_id: UUID | None = None


class RelationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    related_type: str
    related_id: UUID
    relation_type: str


class AssetDetail(AssetView):
    relations: list[RelationView]


class AssetList(BaseModel):
    items: list[AssetView]
    total: int
    page: int
    page_size: int


class UploadPending(BaseModel):
    upload_id: UUID
    status: Literal["pending"] = "pending"
    upload_url: str
    required_headers: dict[str, str]
    expires_in: int


class UploadCompleted(BaseModel):
    upload_id: UUID
    status: Literal["completed"] = "completed"
    asset_id: UUID


class AccessURL(BaseModel):
    url: str
    filename: str
    mime_type: str
    expires_in: int


class FolderInput(Input):
    name: str = Field(default="", max_length=100)
    parent_id: UUID | None = None


class FolderView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    parent_id: UUID | None


class AssetSelection(Input):
    asset_ids: list[UUID] = Field(min_length=1, max_length=100)


class BatchTags(AssetSelection):
    add_tags: list[Tag] = Field(default_factory=list, max_length=20)
    remove_tags: list[Tag] = Field(default_factory=list, max_length=20)


class BatchMove(AssetSelection):
    folder_id: UUID | None
