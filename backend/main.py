import asyncio
import hashlib
import os
import secrets
import sqlite3
import time
import unicodedata
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints, ValidationError
from pwdlib import PasswordHash
from starlette.websockets import WebSocketDisconnect

from . import database

COOKIE_NAME = "room_chat_session"
SESSION_AGE = 7 * 24 * 60 * 60
SECURE_COOKIE = os.getenv("ROOM_CHAT_SECURE_COOKIE") == "1"
ALLOWED_ORIGINS = {
    origin.strip()
    for origin in os.getenv(
        "ROOM_CHAT_ORIGINS", "http://127.0.0.1:8000,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
}
password_hash = PasswordHash.recommended()
dummy_password = password_hash.hash(secrets.token_urlsafe(24))


@asynccontextmanager
async def lifespan(app):
    database.initialize()
    yield


app = FastAPI(lifespan=lifespan, title="在线聊天室")


class Credentials(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=24)]
    password: Annotated[str, StringConstraints(min_length=8, max_length=128)]


class OutgoingMessage(BaseModel):
    type: Literal["send"]
    client_message_id: UUID
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


@dataclass
class Peer:
    room_id: str
    token_hash: str
    expires_at: int


peers: dict[WebSocket, Peer] = {}
message_lock = asyncio.Lock()


@app.exception_handler(RequestValidationError)
async def invalid_request(request, error):
    return JSONResponse({"detail": "请检查输入格式和长度。"}, status_code=422)


def check_origin(request: Request):
    if request.headers.get("origin") not in ALLOWED_ORIGINS:
        raise HTTPException(403, "请求来源不受支持。")


def username_key(username: str):
    return unicodedata.normalize("NFKC", username).casefold()


def hash_token(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


def read_session(token: str | None):
    if not token:
        return None
    with database.connect() as db:
        return db.execute(
            """
            SELECT users.id, users.username, sessions.token_hash, sessions.expires_at
            FROM sessions JOIN users ON users.id = sessions.user_id
            WHERE sessions.token_hash = ? AND sessions.expires_at > ?
            """,
            (hash_token(token), int(time.time())),
        ).fetchone()


def require_user(request: Request):
    user = read_session(request.cookies.get(COOKIE_NAME))
    if user is None:
        raise HTTPException(401, "请先登录。")
    return user


def public_user(user):
    return {"id": user["id"], "username": user["username"]}


@app.post("/api/register", status_code=201, dependencies=[Depends(check_origin)])
def register(credentials: Credentials):
    username = credentials.username
    if not all(character.isalnum() or character == "_" for character in username):
        raise HTTPException(422, "用户名可使用文字、数字和下划线。")
    try:
        with database.connect() as db:
            db.execute(
                "INSERT INTO users (username, username_key, password_hash) VALUES (?, ?, ?)",
                (username, username_key(username), password_hash.hash(credentials.password)),
            )
    except sqlite3.IntegrityError:
        raise HTTPException(409, "这个用户名已经被注册。")
    return {"username": username}


@app.post("/api/login", dependencies=[Depends(check_origin)])
def login(credentials: Credentials, response: Response):
    with database.connect() as db:
        user = db.execute(
            "SELECT id, username, password_hash FROM users WHERE username_key = ?",
            (username_key(credentials.username),),
        ).fetchone()
    stored_hash = user["password_hash"] if user else dummy_password
    if not password_hash.verify(credentials.password, stored_hash) or user is None:
        raise HTTPException(401, "用户名或密码不正确。")

    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with database.connect() as db:
        db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        db.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (hash_token(token), user["id"], now + SESSION_AGE),
        )
    response.set_cookie(
        COOKIE_NAME, token, max_age=SESSION_AGE, httponly=True,
        samesite="lax", secure=SECURE_COOKIE,
    )
    return public_user(user)


@app.post("/api/logout", status_code=204, dependencies=[Depends(check_origin)])
async def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        token_hash = hash_token(token)
        with database.connect() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        for socket, peer in list(peers.items()):
            if peer.token_hash == token_hash:
                await close_peer(socket, 4401)
    response.delete_cookie(COOKIE_NAME, httponly=True, samesite="lax", secure=SECURE_COOKIE)


@app.get("/api/session")
def get_session(user=Depends(require_user)):
    return public_user(user)


@app.get("/api/rooms", dependencies=[Depends(require_user)])
def get_rooms():
    with database.connect() as db:
        return [dict(row) for row in db.execute("SELECT id, name FROM rooms ORDER BY rowid")]


@app.get("/api/rooms/{room_id}/messages", dependencies=[Depends(require_user)])
def get_messages(
    room_id: str,
    after: Annotated[int | None, Query(ge=0)] = None,
    before: Annotated[int | None, Query(gt=0)] = None,
    through: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
):
    if after is not None and before is not None:
        raise HTTPException(422, "after 和 before 只能选择一个。")
    if database.find_room(room_id) is None:
        raise HTTPException(404, "房间不存在。")
    return database.list_messages(room_id, after=after, before=before, through=through, limit=limit)


async def close_peer(socket: WebSocket, code: int):
    peers.pop(socket, None)
    try:
        await socket.close(code=code)
    except (RuntimeError, WebSocketDisconnect):
        pass


async def broadcast(room_id: str, message: dict):
    now = int(time.time())
    for socket, peer in list(peers.items()):
        if peer.room_id != room_id or socket not in peers:
            continue
        if peer.expires_at <= now:
            await close_peer(socket, 4401)
            continue
        try:
            await socket.send_json({"type": "message", "message": message})
        except (RuntimeError, WebSocketDisconnect):
            peers.pop(socket, None)


@app.websocket("/ws/rooms/{room_id}")
async def chat_socket(socket: WebSocket, room_id: str):
    token = socket.cookies.get(COOKIE_NAME)
    user = read_session(token)
    if socket.headers.get("origin") not in ALLOWED_ORIGINS or user is None:
        await socket.close(code=4401)
        return
    if database.find_room(room_id) is None:
        await socket.close(code=4404)
        return

    await socket.accept()
    peers[socket] = Peer(room_id, user["token_hash"], user["expires_at"])
    try:
        await socket.send_json({"type": "ready", "through": database.newest_message_id(room_id)})
        while True:
            frame = await socket.receive()
            if frame["type"] == "websocket.disconnect":
                break
            if read_session(token) is None:
                await close_peer(socket, 4401)
                break
            try:
                incoming = OutgoingMessage.model_validate_json(frame.get("text") or "")
            except ValidationError:
                await socket.send_json({"type": "error", "detail": "消息格式错误，正文应为 1–500 个字符。"})
                continue

            # Keep database IDs and the order of broadcasts aligned.
            async with message_lock:
                if socket not in peers:
                    break
                client_id = str(incoming.client_message_id)
                try:
                    message, inserted = database.save_message(room_id, user["id"], client_id, incoming.body)
                except sqlite3.OperationalError:
                    await socket.send_json({
                        "type": "error", "client_message_id": client_id, "detail": "暂时无法保存，请稍后重试。"
                    })
                    continue
                if message["body"] != incoming.body:
                    await socket.send_json({
                        "type": "error", "client_message_id": client_id, "detail": "消息编号已被使用。"
                    })
                    continue
                if inserted:
                    await broadcast(room_id, message)
                if socket in peers:
                    await socket.send_json({"type": "ack", "message": message})
    except (RuntimeError, WebSocketDisconnect):
        pass
    finally:
        peers.pop(socket, None)


frontend = database.PROJECT_ROOT / "frontend" / "dist"
if frontend.is_dir():
    app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
