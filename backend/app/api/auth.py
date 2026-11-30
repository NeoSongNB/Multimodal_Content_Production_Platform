"""Account registration and Bearer tokens for the video workflow."""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.db import get_db
from app.models.database import User

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)
ITERATIONS = 600_000
ISSUER = "ai-slice"


class AccountCredentials(BaseModel):
    username: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{3,64}$")]
    password: Annotated[str, Field(min_length=8, max_length=128)]


def signing_key() -> str:
    value = settings.auth_secret
    if len(value.encode()) < 32:
        raise HTTPException(503, "服务未配置有效的 AUTH_SECRET")
    return value


def password_hash(password: str, salt: str) -> str:
    derived = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return f"{salt}:{derived.hex()}"


def issue_token(user: User, key: str) -> dict:
    expires_at = datetime.now(timezone.utc) + timedelta(hours=12)
    return {
        "access_token": jwt.encode({"sub": str(user.id), "exp": expires_at, "iss": ISSUER}, key, algorithm="HS256"),
        "token_type": "bearer",
    }


async def current_owner(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> UUID:
    unauthorized = HTTPException(401, "请先登录", headers={"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise unauthorized
    try:
        claims = jwt.decode(
            credentials.credentials, signing_key(), algorithms=["HS256"],
            issuer=ISSUER, options={"require": ["exp", "sub", "iss"]},
        )
        return UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise unauthorized from None


@router.post("/register", status_code=201)
async def register(data: AccountCredentials, db=Depends(get_db)):
    key = signing_key()
    encoded = await run_in_threadpool(password_hash, data.password, secrets.token_hex(16))
    user = User(username=data.username.lower(), password_hash=encoded)
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "用户名已存在") from None
    return issue_token(user, key)


@router.post("/login")
async def login(data: AccountCredentials, db=Depends(get_db)):
    key = signing_key()
    user = await db.scalar(select(User).where(User.username == data.username.lower()))
    stored_hash = user.password_hash if user else "00" * 16 + ":" + "00" * 32
    candidate = await run_in_threadpool(password_hash, data.password, stored_hash.split(":")[0])
    if not hmac.compare_digest(stored_hash, candidate) or user is None:
        raise HTTPException(401, "用户名或密码错误")
    return issue_token(user, key)


@router.get("/me")
async def me(owner: UUID = Depends(current_owner), db=Depends(get_db)):
    user = await db.get(User, owner)
    if user is None:
        raise HTTPException(401, "登录已失效")
    return {"id": user.id, "username": user.username}
