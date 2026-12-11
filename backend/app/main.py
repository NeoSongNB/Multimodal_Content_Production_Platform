import asyncio
from contextlib import suppress

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.auth import router as auth_router
from app.config import settings
from app.db import engine
from app.api.assets import router as assets_router
from app.api.content import router as content_router
from app.assets.local_api import router as local_assets_router
from app.assets.search import search_index_loop
from app.assets.service import cleanup_loop
from app.api.upload import router as upload_router
from app.api.video_inputs import router as video_input_router
from app.api.tasks import router as tasks_router
from app.api.clips import router as clips_router
from app.api.export import router as export_router
from app.services.upload_cleanup import clean_uploads_loop
from app.workers.celery_app import celery_app
from app.workers.dispatcher import dispatch_loop

app = FastAPI(
    title="AI Slice - 直播切片自动剪辑",
    description="上传直播长视频，AI 自动提取精彩片段并输出粗切视频",
    version="0.2.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 开发环境允许所有来源（含局域网 IP）
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(auth_router)
app.include_router(assets_router)
app.include_router(content_router)
app.include_router(local_assets_router)
app.include_router(upload_router)
app.include_router(video_input_router)
app.include_router(tasks_router)
app.include_router(clips_router)
app.include_router(export_router)


@app.on_event("startup")
async def startup_event():
    app.state.dispatcher = asyncio.create_task(dispatch_loop())
    app.state.upload_cleanup = asyncio.create_task(clean_uploads_loop())
    app.state.asset_cleanup = asyncio.create_task(cleanup_loop())
    app.state.asset_index = asyncio.create_task(search_index_loop())


@app.on_event("shutdown")
async def shutdown_event():
    for task in (app.state.dispatcher, app.state.upload_cleanup, app.state.asset_cleanup, app.state.asset_index):
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@app.get("/api/v1/health")
@app.get("/api/health", include_in_schema=False)
async def health():
    return {
        "status": "ok", "service": "ai-slice", "storage": "local",
        "database": engine.dialect.name, "asset_storage": settings.asset_storage,
        "content_provider": "mock" if settings.content_mock else settings.active_text_provider,
        "speech_provider": settings.speech_provider,
    }


async def check_database():
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


def check_broker():
    with celery_app.connection_for_write() as connection:
        connection.ensure_connection(max_retries=0)


@app.get("/api/v1/ready", responses={503: {"description": "Database or queue unavailable"}})
async def readiness(response: Response):
    checks = await asyncio.gather(
        asyncio.wait_for(check_database(), timeout=3),
        asyncio.wait_for(asyncio.to_thread(check_broker), timeout=3),
        return_exceptions=True,
    )
    dependencies = {name: "unavailable" if isinstance(result, BaseException) else "ok"
                    for name, result in zip(("database", "broker"), checks, strict=True)}
    if "unavailable" in dependencies.values():
        response.status_code = 503
        return {"status": "unavailable", "dependencies": dependencies}
    return {"status": "ok", "dependencies": dependencies}
