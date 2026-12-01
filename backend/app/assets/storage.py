"""Private object storage and a disk-backed adapter for local development."""

import asyncio
import hashlib
import hmac
import re
import shutil
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import Lock
from urllib.parse import quote, urlencode

from fastapi import HTTPException

from app.config import settings

MIME_EXTENSIONS = {"video/mp4": "mp4", "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
EXTENSION_MIME = {ext: mime for mime, ext in MIME_EXTENSIONS.items()}
KEY_PATTERN = re.compile(r"(?:staging|objects)/[a-f0-9]{32}/[a-f0-9]{32}\.(?:mp4|png|jpg|webp)")
storage_slots = asyncio.Semaphore(6)


def content_disposition(filename: str) -> str:
    return "attachment; filename*=UTF-8''" + quote(filename, safe="")


async def storage_call(operation, *args):
    async with storage_slots:
        try:
            return await asyncio.to_thread(operation, *args)
        except FileNotFoundError:
            raise HTTPException(409, "对象尚未上传或已经移除") from None
        except ObjectChanged:
            raise HTTPException(409, "上传对象已变化，请重新创建上传会话") from None
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "素材存储暂时不可用") from None


class ObjectChanged(Exception):
    pass


@dataclass(frozen=True)
class ObjectInfo:
    size: int
    mime: str
    etag: str


class TosStorage:
    def __init__(self):
        import tos

        self.tos = tos
        self.bucket = settings.tos_bucket
        self.client = tos.TosClientV2(
            settings.tos_access_key, settings.tos_secret_key, settings.tos_endpoint,
            settings.tos_region, request_timeout=20, max_retry_count=0,
        )

    def _request(self, operation, *args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except self.tos.exceptions.TosServerError as error:
            if error.status_code == 404:
                raise FileNotFoundError from None
            if error.status_code == 412:
                raise ObjectChanged from None
            raise

    def sign_put(self, key, mime, seconds):
        result = self.client.pre_signed_url(
            self.tos.HttpMethodType.Http_Method_Put, self.bucket, key,
            expires=seconds, header={"Content-Type": mime},
        )
        headers = {k: v for k, v in result.signed_header.items() if k.lower() != "host"}
        return result.signed_url, headers

    def sign_get(self, key, seconds, filename=None):
        query = {"response-cache-control": "private, no-store"}
        if filename is not None:
            query["response-content-disposition"] = content_disposition(filename)
        result = self.client.pre_signed_url(
            self.tos.HttpMethodType.Http_Method_Get, self.bucket, key, expires=seconds, query=query,
        )
        return result.signed_url

    def head(self, key):
        try:
            result = self._request(self.client.head_object, self.bucket, key)
        except FileNotFoundError:
            return None
        return ObjectInfo(result.content_length, result.content_type, result.etag)

    def probe(self, key, etag, size):
        obj = self._request(
            self.client.get_object, self.bucket, key, if_match=etag, range_start=0,
            range_end=min(127, size - 1),
        )
        try:
            return obj.read()
        finally:
            obj.resp.resp.close()

    def copy(self, source, destination, etag):
        self._request(
            self.client.copy_object, self.bucket, destination, self.bucket, source,
            copy_source_if_match=etag,
        )

    def put(self, key, path, mime):
        with path.open("rb") as stream:
            self._request(
                self.client.put_object, self.bucket, key, content=stream,
                content_length=path.stat().st_size, content_type=mime,
            )

    def delete(self, key):
        try:
            self._request(self.client.delete_object, self.bucket, key)
        except FileNotFoundError:
            pass


class LocalStorage:
    def __init__(self, root: Path, secret: str):
        self.root = root.resolve()
        self.secret = secret.encode()
        self.lock = Lock()

    def path(self, key: str) -> Path:
        if not KEY_PATTERN.fullmatch(key):
            raise HTTPException(404, "对象不存在")
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise HTTPException(404, "对象不存在")
        return path

    def token(self, method, key, expires, filename=""):
        return hmac.new(self.secret, f"{method}\n{key}\n{expires}\n{filename}".encode(), "sha256").hexdigest()

    def verify(self, method, key, expires, signature, filename=""):
        self.path(key)
        if expires <= time.time() or not hmac.compare_digest(self.token(method, key, expires, filename), signature):
            raise HTTPException(403, "对象链接无效或已过期")

    def _url(self, method, key, seconds, filename=""):
        expires = int(time.time()) + seconds
        query = {"expires": expires, "signature": self.token(method, key, expires, filename)}
        if filename:
            query["filename"] = filename
        return f"/api/v1/asset-storage/{key}?{urlencode(query)}"

    def sign_put(self, key, mime, seconds):
        return self._url("PUT", key, seconds), {"Content-Type": mime}

    def sign_get(self, key, seconds, filename=None):
        return self._url("GET", key, seconds, filename or "")

    def head(self, key):
        path = self.path(key)
        try:
            with path.open("rb") as stream:
                size = stream.seek(0, 2)
                stream.seek(0)
                etag = hashlib.file_digest(stream, "sha256").hexdigest()
        except FileNotFoundError:
            return None
        return ObjectInfo(size, EXTENSION_MIME[path.suffix[1:]], etag)

    def probe(self, key, etag, size):
        with self.lock:
            info = self.head(key)
            if info is None or info.etag != etag:
                raise ObjectChanged
            with self.path(key).open("rb") as stream:
                return stream.read(min(128, size))

    def publish_file(self, temp, key):
        with self.lock:
            temp.replace(self.path(key))

    def copy(self, source, destination, etag):
        with self.lock:
            info = self.head(source)
            if info is None or info.etag != etag:
                raise ObjectChanged
            self._copy_file(self.path(source), destination)

    def _copy_file(self, source, destination):
        from tempfile import NamedTemporaryFile

        path = self.path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
        try:
            shutil.copyfile(source, temp)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    def put(self, key, path, mime):
        with self.lock:
            self._copy_file(path, key)

    def delete(self, key):
        with self.lock:
            self.path(key).unlink(missing_ok=True)


def get_tos_storage() -> TosStorage:
    if not all(
        (settings.tos_access_key, settings.tos_secret_key, settings.tos_endpoint, settings.tos_region, settings.tos_bucket)
    ):
        raise HTTPException(503, "素材存储尚未配置")
    return TosStorage()


@lru_cache
def get_storage():
    if settings.asset_storage == "local":
        if not settings.auth_secret:
            raise HTTPException(503, "请先配置 AUTH_SECRET")
        return LocalStorage(Path(settings.storage_dir) / "assets", settings.auth_secret)
    if settings.asset_storage == "tos":
        return get_tos_storage()
    raise HTTPException(503, "素材存储尚未配置")
