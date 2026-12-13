"""Signed object endpoints used by the opt-in local storage adapter."""

import asyncio
import logging
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.config import settings
from .storage import EXTENSION_MIME, LocalStorage, content_disposition, get_storage

router = APIRouter(prefix="/api/v1/asset-storage", include_in_schema=False)


class SignedPathFilter(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, protocol, status = record.args
            if isinstance(path, str) and path.startswith("/api/v1/asset-storage/"):
                record.args = (client, method, path.partition("?")[0], protocol, status)
        return True


logging.getLogger("uvicorn.access").addFilter(SignedPathFilter())


def local_storage() -> LocalStorage:
    if settings.asset_storage != "local":
        raise HTTPException(404)
    return get_storage()


@router.put("/{key:path}", status_code=204)
async def upload(key: str, expires: int, signature: str, request: Request):
    store = local_storage()
    store.verify("PUT", key, expires, signature)
    path = store.path(key)
    mime = EXTENSION_MIME[path.suffix[1:]]
    if request.headers.get("content-type") != mime:
        raise HTTPException(415, "上传 MIME 与签名不符")
    limit = settings.asset_video_max_bytes if mime == "video/mp4" else settings.asset_image_max_bytes
    path.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            async for chunk in request.stream():
                total += len(chunk)
                if total > limit:
                    raise HTTPException(413, "文件超出大小限制")
                await asyncio.to_thread(stream.write, chunk)
            if total == 0:
                raise HTTPException(422, "不能上传空文件")
            stream.close()
            store.verify("PUT", key, expires, signature)
            await asyncio.to_thread(store.publish_file, temp, key)
        finally:
            stream.close()
            temp.unlink(missing_ok=True)
    return Response(status_code=204)


@router.api_route("/{key:path}", methods=["GET", "HEAD"])
async def read(key: str, expires: int, signature: str, request: Request, filename: str = ""):
    store = local_storage()
    store.verify("GET", key, expires, signature, filename)
    path = store.path(key)
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        raise HTTPException(404) from None
    mime = EXTENSION_MIME[path.suffix[1:]]
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if filename:
        headers["Content-Disposition"] = content_disposition(filename)
    if request.method == "HEAD":
        headers["Content-Length"] = str(size)
        return Response(headers=headers, media_type=mime)

    start, end = 0, size - 1
    status = 200
    requested = request.headers.get("range")
    # This adapter has no representation validator to satisfy If-Range.
    if requested and "if-range" not in request.headers:
        match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", requested, flags=re.IGNORECASE)
        if not match or not any(match.groups()):
            return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
        a, b = match.groups()
        if a:
            start, end = int(a), min(int(b), end) if b else end
        else:
            start = max(0, size - int(b))
        if start > end:
            return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    length = end - start + 1
    headers["Content-Length"] = str(length)

    def chunks():
        with path.open("rb") as stream:
            stream.seek(start)
            remaining = length
            while remaining and (data := stream.read(min(65536, remaining))):
                remaining -= len(data)
                yield data

    return StreamingResponse(chunks(), status_code=status, headers=headers, media_type=mime)
