"""Read and edit video Clip Plans."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select, update

from app.api.auth import current_owner
from app.api.tasks import owned_task
from app.db import get_db
from app.models.database import Clip, Task
from app.models.schemas import ClipResponse

router = APIRouter(prefix="/api/v1", tags=["clips"])


class ClipSelection(BaseModel):
    clip_ids: list[UUID] = Field(min_length=1, max_length=1000)
    selected: bool


class ClipUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(default="", min_length=1, max_length=200)
    suggested_caption: str = Field(default="", max_length=10000)
    tags: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]] = Field(default_factory=list, max_length=30)
    is_selected: bool = False


async def owned_clip(db, clip_id: UUID, owner: UUID):
    clip = await db.scalar(
        select(Clip).join(Task).where(Clip.id == clip_id, Task.owner_id == owner, Task.deleted_at.is_(None))
    )
    if clip is None:
        raise HTTPException(404, "片段不存在")
    return clip


@router.get("/video-tasks/{task_id}/clips", response_model=list[ClipResponse])
async def list_clips(task_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    await owned_task(db, task_id, owner)
    return list(await db.scalars(
        select(Clip).where(Clip.task_id == task_id).order_by(Clip.clip_index)
    ))


@router.patch("/video-tasks/{task_id}/clips/selection", response_model=list[ClipResponse])
async def select_clips(task_id: UUID, data: ClipSelection, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    await owned_task(db, task_id, owner, lock=True)
    ids = set(data.clip_ids)
    query = (Clip.task_id == task_id, Clip.id.in_(ids))
    changed = await db.scalars(update(Clip).where(*query).values(is_selected=data.selected).returning(Clip))
    clips = list(changed)
    if len(clips) != len(ids):
        await db.rollback()
        raise HTTPException(404, "选择中包含无效片段")
    await db.commit()
    return sorted(clips, key=lambda clip: clip.clip_index)


@router.get("/clips/{clip_id}", response_model=ClipResponse)
async def get_clip(clip_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    return await owned_clip(db, clip_id, owner)


@router.patch("/clips/{clip_id}", response_model=ClipResponse)
async def update_clip(clip_id: UUID, data: ClipUpdate, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    clip = await owned_clip(db, clip_id, owner)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(clip, field, value)
    await db.commit()
    return clip


@router.post("/clips/{clip_id}/title-variants")
async def generate_viral_titles(clip_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    from app.services.viral_title_generator import ViralTitleGenerator

    clip = await owned_clip(db, clip_id, owner)
    context = {field: getattr(clip, field) for field in ("title", "summary", "clip_type", "suggested_caption")}
    titles = await ViralTitleGenerator().generate(context)
    clip.viral_titles = titles
    await db.commit()
    return {"clip_id": clip_id, "titles": titles}


@router.post("/clips/{clip_id}/editing-guide")
async def generate_editing_guide(clip_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    from app.services.editing_guide_generator import EditingGuideGenerator

    clip = await owned_clip(db, clip_id, owner)
    context = {field: getattr(clip, field) for field in ("title", "summary", "clip_type", "duration")}
    guide = await EditingGuideGenerator().generate(context)
    clip.editing_guide = guide
    await db.commit()
    return {"clip_id": clip_id, "editing_guide": guide}
