from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from sqlalchemy import String, cast, exists, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import current_owner
from app.assets.models import Asset, AssetFolder, AssetRelation, AssetSearchRecord, now
from app.assets.schemas import (
    AccessURL, AssetDetail, AssetList, AssetPatch, AssetView, BatchMove, BatchTags, Category,
    FolderInput, FolderView, RelationView, UploadCompleted, UploadInput, UploadPending,
)
from app.assets.service import AssetService
from app.assets.storage import get_storage, storage_call
from app.config import settings
from app.content.models import ContentArticle, ContentRun
from app.db import get_db

router = APIRouter(prefix="/api/v1", tags=["assets"])


def service(db: Annotated[AsyncSession, Depends(get_db)], owner: Annotated[UUID, Depends(current_owner)]):
    return AssetService(db, owner)


Assets = Annotated[AssetService, Depends(service)]


@router.post("/assets/uploads", response_model=UploadPending | UploadCompleted)
async def start_upload(data: UploadInput, assets: Assets, key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]):
    return await assets.start_upload(data, key)


@router.post("/assets/uploads/{upload_id}/complete", response_model=AssetDetail)
async def complete_upload(upload_id: UUID, assets: Assets):
    return await assets.complete_upload(upload_id)


@router.delete("/assets/uploads/{upload_id}", status_code=204)
async def cancel_upload(upload_id: UUID, assets: Assets):
    await assets.cancel_upload(upload_id)
    return Response(status_code=204)


def tag_match(assets, tag):
    if assets.db.bind.dialect.name == "postgresql":
        return cast(Asset.tags, JSONB).contains([tag])
    values = func.json_each(Asset.tags).table_valued("value")
    return select(1).select_from(values).where(values.c.value == tag).exists()


async def page_of(assets, query, page, page_size, *, include_clip_source=False):
    total = await assets.db.scalar(select(func.count()).select_from(query.subquery()))
    rows = await assets.db.scalars(
        query.order_by(Asset.created_at.desc(), Asset.id.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    items = [AssetView.model_validate(row) for row in rows]
    if include_clip_source and items:
        relations = await assets.db.execute(select(AssetRelation.asset_id, AssetRelation.related_id).where(
            AssetRelation.owner_id == assets.owner,
            AssetRelation.asset_id.in_([item.id for item in items]),
            AssetRelation.related_type == "clip",
            AssetRelation.relation_type == "derived_from",
        ))
        clips = dict(relations.all())
        for item in items:
            item.source_clip_id = clips.get(item.id)
    return AssetList(items=items, total=total, page=page, page_size=page_size)


@router.get("/assets", response_model=AssetList)
async def list_assets(
    assets: Assets, page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 24,
    keyword: Annotated[str, Query(max_length=100)] = "", media_type: Literal["video", "image"] | None = None,
    category: Category | None = None,
    tags: Annotated[list[str] | None, Query(max_length=20)] = None, folder_id: UUID | None = None,
    root_only: bool = False, source_type: Annotated[str | None, Query(max_length=24)] = None,
    source_id: UUID | None = None, include_subfolders: bool = False, include_clip_source: bool = False,
):
    query = select(Asset).where(Asset.owner_id == assets.owner, Asset.status == "active")
    if keyword.strip():
        term = keyword.strip()
        source_text = select(1).where(
            AssetSearchRecord.asset_id == Asset.id, AssetSearchRecord.status == "indexed",
            AssetSearchRecord.searchable_text.icontains(term, autoescape=True),
        )
        columns = (Asset.title, Asset.filename, Asset.description, cast(Asset.tags, String))
        query = query.where(or_(source_text.exists(), *(column.icontains(term, autoescape=True) for column in columns)))
    if media_type:
        query = query.where(Asset.media_type == media_type)
    if category:
        query = query.where(Asset.category == category)
    if folder_id:
        await assets.folder(folder_id)
        if include_subfolders:
            tree = select(AssetFolder.id).where(AssetFolder.id == folder_id).cte(recursive=True)
            tree = tree.union(select(AssetFolder.id).join(tree, AssetFolder.parent_id == tree.c.id).where(
                AssetFolder.owner_id == assets.owner,
            ))
            query = query.where(Asset.folder_id.in_(select(tree.c.id)))
        else:
            query = query.where(Asset.folder_id == folder_id)
    elif root_only:
        query = query.where(Asset.folder_id.is_(None))
    for tag in tags or ():
        query = query.where(tag_match(assets, tag))
    if source_type or source_id:
        source = select(1).where(AssetRelation.asset_id == Asset.id, AssetRelation.owner_id == assets.owner)
        if source_type:
            source = source.where(AssetRelation.related_type == source_type)
        if source_id:
            source = source.where(AssetRelation.related_id == source_id)
        query = query.where(source.exists())
    return await page_of(assets, query, page, page_size, include_clip_source=include_clip_source)


@router.get("/asset-articles")
async def list_asset_articles(assets: Assets, keyword: Annotated[str, Query(min_length=1, max_length=100)]):
    term = keyword.strip()
    if not term:
        return []
    latest_version = select(func.max(ContentArticle.version)).where(
        ContentArticle.workflow_id == ContentRun.id,
    ).correlate(ContentRun).scalar_subquery()
    title = func.coalesce(func.nullif(ContentRun.state["selected_topic"].as_string(), ""),
                          ContentRun.request["topic_direction"].as_string(), "图文文章")
    rows = (await assets.db.execute(select(ContentRun.id, title, ContentArticle.version, ContentArticle.body)
        .join(ContentArticle, ContentArticle.workflow_id == ContentRun.id)
        .where(ContentRun.owner_id == assets.owner, ContentArticle.version == latest_version,
               or_(title.icontains(term, autoescape=True), ContentArticle.body.icontains(term, autoescape=True)))
        .order_by(ContentRun.created_at.desc(), ContentRun.id.desc()).limit(12))).all()
    results = []
    for workflow_id, heading, version, body in rows:
        position = body.casefold().find(term.casefold())
        start = max(0, position - 30)
        end = start + max(96, len(term) + 48)
        excerpt = ("…" if start else "") + " ".join(body[start:end].split()) + ("…" if end < len(body) else "")
        results.append({"workflow_id": workflow_id, "title": heading, "version": version, "excerpt": excerpt})
    return results


@router.get("/assets/trash", response_model=AssetList)
async def list_trash(assets: Assets, page: Annotated[int, Query(ge=1, le=10000)] = 1,
                     page_size: Annotated[int, Query(ge=1, le=100)] = 24):
    query = select(Asset).where(Asset.owner_id == assets.owner, Asset.status == "trashed")
    return await page_of(assets, query, page, page_size)


async def lock_active_assets(assets: AssetService, asset_ids: list[UUID]):
    ids = set(asset_ids)
    rows = (await assets.db.scalars(select(Asset).where(
        Asset.id.in_(ids), Asset.owner_id == assets.owner, Asset.status == "active",
    ).order_by(Asset.id).with_for_update())).all()
    if len(rows) != len(ids):
        raise HTTPException(404, "部分素材不可用")
    return rows


@router.post("/assets/batch-move", status_code=204)
async def batch_move(data: BatchMove, assets: Assets):
    rows = await lock_active_assets(assets, data.asset_ids)
    await assets.folder(data.folder_id, lock=True)
    for row in rows:
        row.folder_id = data.folder_id
    await assets.db.commit()
    return Response(status_code=204)


@router.post("/assets/batch-tags", status_code=204)
async def batch_tags(data: BatchTags, assets: Assets):
    rows = await lock_active_assets(assets, data.asset_ids)
    removed = set(data.remove_tags)
    for row in rows:
        row.tags = list(dict.fromkeys(tag for tag in row.tags + data.add_tags if tag not in removed))
        if len(row.tags) > 20:
            raise HTTPException(422, "每份素材最多保留 20 个标签")
    await assets.db.commit()
    return Response(status_code=204)


@router.get("/assets/{asset_id}", response_model=AssetDetail)
async def get_asset(asset_id: UUID, assets: Assets):
    return await assets.detail(await assets.asset(asset_id))


@router.get("/assets/{asset_id}/relations", response_model=list[RelationView])
async def relations(asset_id: UUID, assets: Assets):
    await assets.asset(asset_id)
    return await assets.relations(asset_id)


@router.patch("/assets/{asset_id}", response_model=AssetDetail)
async def patch_asset(asset_id: UUID, data: AssetPatch, assets: Assets):
    asset = await assets.asset(asset_id, lock=True)
    fields = data.model_dump(exclude_unset=True)
    if "category" in fields and fields["category"] != asset.category:
        if fields["category"] == "video_clip" or asset.category == "video_clip":
            raise HTTPException(422, "视频片段分类由来源决定")
        if asset.media_type != "image" and fields["category"] != "upload":
            raise HTTPException(422, "该分类仅适用于图片")
    if "folder_id" in fields:
        await assets.folder(data.folder_id, lock=True)
    for key, value in fields.items():
        setattr(asset, key, value)
    await assets.db.commit()
    return await assets.detail(asset)


async def access_url(assets, asset_id, download):
    asset = await assets.asset(asset_id, lock=True)
    seconds = settings.asset_download_url_seconds
    store = get_storage()
    url = await storage_call(store.sign_get, asset.object_key, seconds, asset.filename if download else None)
    return AccessURL(url=url, filename=asset.filename, mime_type=asset.mime_type, expires_in=seconds)


@router.get("/assets/{asset_id}/preview", response_model=AccessURL)
async def preview(asset_id: UUID, assets: Assets, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return await access_url(assets, asset_id, False)


@router.get("/assets/{asset_id}/download", response_model=AccessURL)
async def download(asset_id: UUID, assets: Assets, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return await access_url(assets, asset_id, True)


@router.delete("/assets/{asset_id}", status_code=204)
async def trash(asset_id: UUID, assets: Assets):
    asset = await assets.asset(asset_id, status=None, lock=True)
    if asset.status == "active":
        asset.status, asset.deleted_at = "trashed", now()
        await assets.db.commit()
    return Response(status_code=204)


@router.post("/assets/{asset_id}/restore", response_model=AssetDetail)
async def restore(asset_id: UUID, assets: Assets):
    asset = await assets.asset(asset_id, status=None, lock=True)
    if asset.status == "trashed":
        if await storage_call(get_storage().head, asset.object_key) is None:
            raise HTTPException(409, "存储对象不存在，无法恢复")
        asset.status, asset.deleted_at = "active", None
        await assets.db.commit()
    return await assets.detail(asset)


@router.get("/tags")
async def list_tags(assets: Assets, category: Category | None = None):
    query = select(Asset.tags).where(Asset.owner_id == assets.owner, Asset.status == "active")
    if category:
        query = query.where(Asset.category == category)
    if assets.db.bind.dialect.name == "postgresql":
        expanded = query.with_only_columns(func.jsonb_array_elements_text(Asset.tags).label("name")).subquery()
    else:
        values = func.json_each(Asset.tags).table_valued("value", joins_implicitly=True)
        expanded = query.with_only_columns(values.c.value.label("name")).select_from(Asset, values).subquery()
    count = func.count().label("count")
    rows = await assets.db.execute(select(expanded.c.name, count).group_by(expanded.c.name).order_by(count.desc(), expanded.c.name))
    return [dict(row._mapping) for row in rows]


@router.get("/folders", response_model=list[FolderView])
async def list_folders(assets: Assets):
    return list(await assets.db.scalars(
        select(AssetFolder).where(AssetFolder.owner_id == assets.owner).order_by(AssetFolder.name, AssetFolder.id)
    ))


async def save_folder(assets, folder, data):
    fields = data.model_dump(exclude_unset=True)
    name = fields.get("name", folder.name)
    parent = fields.get("parent_id", folder.parent_id)
    if not name:
        raise HTTPException(422, "请输入文件夹名称")
    cursor = await assets.folder(parent)
    visited = {folder.id}
    while cursor is not None:
        if cursor.id in visited:
            raise HTTPException(409, "文件夹不能移动到自身或子目录")
        visited.add(cursor.id)
        cursor = await assets.folder(cursor.parent_id)
    parent_key = str(parent) if parent else ""
    duplicate = await assets.db.scalar(select(AssetFolder.id).where(
        AssetFolder.owner_id == assets.owner, AssetFolder.parent_key == parent_key,
        AssetFolder.name == name, AssetFolder.id != folder.id,
    ))
    if duplicate:
        raise HTTPException(409, "同级已有同名文件夹")
    folder.name, folder.parent_id, folder.parent_key = name, parent, parent_key
    assets.db.add(folder)
    await assets.db.commit()
    return folder


@router.post("/folders", response_model=FolderView, status_code=201)
async def create_folder(data: FolderInput, assets: Assets):
    await assets.lock_owner()
    return await save_folder(assets, AssetFolder(id=uuid4(), owner_id=assets.owner), data)


@router.patch("/folders/{folder_id}", response_model=FolderView)
async def patch_folder(folder_id: UUID, data: FolderInput, assets: Assets):
    await assets.lock_owner()
    return await save_folder(assets, await assets.folder(folder_id, lock=True), data)


@router.delete("/folders/{folder_id}", status_code=204)
async def delete_folder(folder_id: UUID, assets: Assets):
    await assets.lock_owner()
    folder = await assets.folder(folder_id, lock=True)
    occupied = await assets.db.scalar(select(or_(
        exists().where(Asset.folder_id == folder.id),
        exists().where(AssetFolder.parent_id == folder.id),
    )))
    if occupied:
        raise HTTPException(409, "请先移走文件夹中的素材和子文件夹")
    await assets.db.delete(folder)
    await assets.db.commit()
    return Response(status_code=204)
