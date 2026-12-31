from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import io
import logging
import mimetypes
import os
import secrets
import smtplib
import sqlite3
import ssl
import time
import urllib.parse
from contextlib import asynccontextmanager
from email.message import EmailMessage
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, UploadFile as StarletteUploadFile
from starlette.formparsers import MultiPartException, MultiPartParser


BASE_PATH = os.getenv("BASE_PATH", "/drop").rstrip("/")
PC_BASE_PATH = f"{BASE_PATH}-pc"
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
LOGIN_PASSWORD = os.getenv("LOGIN_PASSWORD", "")
SESSION_SECRET = os.getenv("SESSION_SECRET", "")
PULL_TOKEN = os.getenv("PULL_TOKEN", "")
PC_PULL_TOKEN = os.getenv("PC_PULL_TOKEN", "")
MAX_FILE_BYTES = int(os.getenv("MAX_FILE_BYTES", str(2 * 1024**3)))
RETENTION_HOURS = int(os.getenv("RETENTION_HOURS", "48"))

DATA_DIR = Path("/data")
FILES_DIR = DATA_DIR / "files"
DB_PATH = DATA_DIR / "drop.sqlite3"
STATIC_DIR = Path(__file__).parent / "static"
# Windows 客户端源码（install.ps1 等），镜像里位于 /app/desktop，供设置页的一键安装命令下载
DESKTOP_DIR = Path(__file__).parent.parent / "desktop"
COOKIE_NAME = "drop_session"


def required_settings() -> None:
    missing = [name for name, value in {
        "LOGIN_PASSWORD": LOGIN_PASSWORD,
        "SESSION_SECRET": SESSION_SECRET,
        "PULL_TOKEN": PULL_TOKEN,
        "PUBLIC_BASE_URL": PUBLIC_BASE_URL,
    }.items() if not value]
    if missing:
        raise RuntimeError(f"Missing required settings: {', '.join(missing)}")
    if PC_PULL_TOKEN and hmac.compare_digest(PC_PULL_TOKEN, PULL_TOKEN):
        raise RuntimeError("PC_PULL_TOKEN must be different from the iPad PULL_TOKEN")


def db() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    with db() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS files (
                id TEXT PRIMARY KEY,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                mime TEXT NOT NULL,
                size INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                acknowledged_at INTEGER
            )
            """
        )
        connection.execute("CREATE TABLE IF NOT EXISTS completed_uploads (batch TEXT PRIMARY KEY, created_at INTEGER NOT NULL)")
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(files)")}
        if "kind" not in columns:
            connection.execute("ALTER TABLE files ADD COLUMN kind TEXT NOT NULL DEFAULT 'file'")
        if "target" not in columns:
            connection.execute("ALTER TABLE files ADD COLUMN target TEXT NOT NULL DEFAULT 'ipad'")


def session_value() -> str:
    timestamp = str(int(time.time()))
    signature = hmac.new(SESSION_SECRET.encode(), timestamp.encode(), hashlib.sha256).hexdigest()
    return f"{timestamp}.{signature}"


def valid_session(value: str | None) -> bool:
    if not value or "." not in value:
        return False
    timestamp, signature = value.split(".", 1)
    try:
        if int(timestamp) < int(time.time()) - 90 * 24 * 3600:
            return False
    except ValueError:
        return False
    expected = hmac.new(SESSION_SECRET.encode(), timestamp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def browser_auth(request: Request) -> None:
    if not valid_session(request.cookies.get(COOKIE_NAME)):
        raise HTTPException(status_code=401, detail="请先登录")


def api_auth(request: Request, target: str = "ipad") -> None:
    authorization = request.headers.get("authorization", "")
    supplied = authorization.removeprefix("Bearer ").strip() if authorization.startswith("Bearer ") else ""
    # Existing signed iPad shortcuts may pass their token in the query string.
    if target == "ipad" and not supplied:
        supplied = request.query_params.get("token", "")
    expected = {"phone": phone_key(), "pc": PC_PULL_TOKEN, "ipad": PULL_TOKEN}[target]
    if not expected or not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="invalid token")


def api_target(request: Request) -> str:
    if request.url.path.startswith(f"{BASE_PATH}/api/phone/"):
        return "phone"
    return "pc" if request.url.path.startswith(f"{BASE_PATH}/api/pc/") else "ipad"


def check_target(target: str) -> None:
    if target == "pc" and not PC_PULL_TOKEN:
        raise HTTPException(status_code=503, detail="电脑接收尚未配置，请先设置 PC_PULL_TOKEN 并启动电脑接收程序")


def page_target(request: Request) -> str:
    return "pc" if request.url.path.startswith((f"{PC_BASE_PATH}/", f"{BASE_PATH}/pc/")) else "ipad"


def safe_name(name: str | None) -> str:
    candidate = Path((name or "file").replace("\\", "/")).name.strip()
    candidate = "".join(ch for ch in candidate if ch >= " " and ch not in '<>:"/\\|?*')
    return candidate[:180] or "file"


def cleanup_expired() -> None:
    cutoff = int(time.time()) - RETENTION_HOURS * 3600
    for part in FILES_DIR.glob("*.part"):
        try:
            if part.stat().st_mtime < cutoff:
                part.unlink()
        except FileNotFoundError:
            pass
    with db() as connection:
        connection.execute("DELETE FROM completed_uploads WHERE created_at < ?", (cutoff,))
        rows = connection.execute(
            "SELECT id, stored_name FROM files WHERE created_at < ? OR acknowledged_at IS NOT NULL", (cutoff,)
        ).fetchall()
        for row in rows:
            (FILES_DIR / row["stored_name"]).unlink(missing_ok=True)
            connection.execute("DELETE FROM files WHERE id = ?", (row["id"],))


def send_trigger_email(count: int, names: list[str]) -> None:
    host = os.getenv("SMTP_HOST", "")
    user = os.getenv("SMTP_USER", "")
    password = os.getenv("SMTP_PASSWORD", "")
    recipient = os.getenv("TRIGGER_TO", "")
    if not all((host, user, password, recipient)):
        return

    message = EmailMessage()
    message["From"] = os.getenv("SMTP_FROM", user)
    message["To"] = recipient
    message["Subject"] = os.getenv("TRIGGER_SUBJECT", "DROP_READY")
    shown = ", ".join(names[:5])
    message.set_content(
        f"服务器已收到 {count} 个文件。\n\n{shown}\n\n"
        "这是一封用于唤醒 iPad 快捷指令的自动通知邮件。"
    )
    port = int(os.getenv("SMTP_PORT", "465"))
    use_ssl = os.getenv("SMTP_SSL", "true").lower() in {"1", "true", "yes"}
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=20, context=ssl.create_default_context()) as smtp:
            smtp.login(user, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(user, password)
            smtp.send_message(message)
    logging.getLogger("uvicorn.error").info("iPad trigger email sent (%s files)", count)


@asynccontextmanager
async def lifespan(_: FastAPI):
    required_settings()
    init_db()
    cleanup_expired()
    app.state.phone_ready = asyncio.Event()
    yield


app = FastAPI(title="发到 iPad", docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount(f"{BASE_PATH}/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get(BASE_PATH, response_class=HTMLResponse)
@app.get(f"{BASE_PATH}/", response_class=HTMLResponse)
@app.get(f"{PC_BASE_PATH}/", response_class=HTMLResponse)
@app.head(f"{BASE_PATH}/")
@app.head(f"{PC_BASE_PATH}/")
def home(request: Request):
    page = "index.html" if valid_session(request.cookies.get(COOKIE_NAME)) else "login.html"
    target = page_target(request)
    prefix = PC_BASE_PATH if target == "pc" else BASE_PATH
    content = (STATIC_DIR / page).read_text(encoding="utf-8")
    content = content.replace("<head>", f'<head><base href="{prefix}/">', 1)
    content = content.replace('data-target="ipad"', f'data-target="{target}"')
    if target == "pc":
        content = content.replace("发到 iPad", "发到电脑")
    content = content.replace('href="setup/"', f'href="{BASE_PATH}/setup/"')
    content = content.replace('href="static/', f'href="{BASE_PATH}/static/').replace('src="static/', f'src="{BASE_PATH}/static/')
    return HTMLResponse(content, headers={"Cache-Control": "no-store"})


@app.get(f"{BASE_PATH}/pc")
@app.get(f"{BASE_PATH}/pc/")
@app.get(PC_BASE_PATH)
def pc_home_redirect():
    return RedirectResponse(f"{PC_BASE_PATH}/", status_code=307)


@app.get(f"{BASE_PATH}/manifest.webmanifest")
@app.get(f"{BASE_PATH}/pc/manifest.webmanifest")
@app.get(f"{PC_BASE_PATH}/manifest.webmanifest")
@app.head(f"{BASE_PATH}/manifest.webmanifest")
@app.head(f"{PC_BASE_PATH}/manifest.webmanifest")
def manifest(request: Request) -> JSONResponse:
    pc = page_target(request) == "pc"
    prefix = PC_BASE_PATH if pc else BASE_PATH
    payload = {
        "name": "发到电脑" if pc else "发到 iPad",
        "short_name": "发到电脑" if pc else "发到 iPad",
        "description": "把照片和文件发到电脑" if pc else "把照片和文件发到 iPad",
        "id": f"{prefix}/",
        "start_url": f"{prefix}/",
        "scope": f"{prefix}/",
        "display": "standalone",
        "background_color": "#f7f8fc",
        "theme_color": "#2457e6",
        "icons": [
            {"src": f"{BASE_PATH}/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": f"{BASE_PATH}/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
        "share_target": {
            "action": f"{prefix}/share",
            "method": "POST",
            "enctype": "multipart/form-data",
            "params": {
                "title": "title",
                "text": "text",
                "url": "url",
                "files": [{"name": "files", "accept": ["*/*"]}],
            },
        },
    }
    return JSONResponse(payload, media_type="application/manifest+json")


@app.get(f"{BASE_PATH}/sw.js")
@app.get(f"{PC_BASE_PATH}/sw.js")
@app.head(f"{BASE_PATH}/sw.js")
@app.head(f"{PC_BASE_PATH}/sw.js")
def service_worker(request: Request) -> FileResponse:
    prefix = PC_BASE_PATH if page_target(request) == "pc" else BASE_PATH
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript", headers={"Service-Worker-Allowed": f"{prefix}/", "Cache-Control": "no-cache"})


@app.post(f"{BASE_PATH}/login")
@app.post(f"{BASE_PATH}/pc/login")
@app.post(f"{PC_BASE_PATH}/login")
def login(request: Request, password: Annotated[str, Form()], setup: Annotated[bool, Form()] = False):
    prefix = PC_BASE_PATH if page_target(request) == "pc" else BASE_PATH
    if not hmac.compare_digest(password, LOGIN_PASSWORD):
        return RedirectResponse(f"{prefix}/?error=1" + ("&setup=1" if setup else ""), status_code=303)
    response = RedirectResponse(f"{BASE_PATH}/setup/" if setup else f"{prefix}/", status_code=303)
    for cookie_path in (f"{BASE_PATH}/", f"{PC_BASE_PATH}/"):
        response.set_cookie(COOKIE_NAME, session_value(), max_age=90 * 24 * 3600, httponly=True, secure=True, samesite="lax", path=cookie_path)
    return response


@app.post(f"{BASE_PATH}/logout")
@app.post(f"{PC_BASE_PATH}/logout")
def logout() -> RedirectResponse:
    response = RedirectResponse(f"{BASE_PATH}/", status_code=303)
    response.delete_cookie(COOKIE_NAME, path=f"{BASE_PATH}/")
    response.delete_cookie(COOKIE_NAME, path=f"{PC_BASE_PATH}/")
    return response


async def store_files(files: list[UploadFile], target: str = "ipad", *, kind: str = "file",
                      batch: str | None = None, expected_sha256: str | None = None) -> list[dict]:
    if not files:
        raise HTTPException(status_code=400, detail="没有收到文件")
    results: list[dict] = []
    created_paths: list[Path] = []
    db_rows: list[tuple] = []
    try:
        for upload in files:
            item_id = secrets.token_urlsafe(16)
            original_name = safe_name(upload.filename)
            stored_name = item_id
            destination = FILES_DIR / stored_name
            digest = hashlib.sha256()
            size = 0
            with destination.open("xb") as output:
                created_paths.append(destination)
                while chunk := await upload.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_FILE_BYTES:
                        raise HTTPException(status_code=413, detail=f"{original_name} 超过大小限制")
                    digest.update(chunk)
                    output.write(chunk)
            if expected_sha256 is not None and digest.hexdigest() != expected_sha256:
                raise HTTPException(409, "文件校验失败，请重试")
            mime = upload.content_type
            if not mime or mime == "application/octet-stream":
                mime = mimetypes.guess_type(original_name)[0] or "application/octet-stream"
            now = int(time.time())
            db_rows.append((item_id, original_name, stored_name, mime, size, digest.hexdigest(), now, target, kind))
            results.append({"id": item_id, "name": original_name, "mime": mime, "size": size})
        with db() as connection:
            if batch:
                connection.execute("INSERT INTO completed_uploads VALUES (?, ?)", (batch, int(time.time())))
            connection.executemany(
                "INSERT INTO files (id, original_name, stored_name, mime, size, sha256, created_at, target, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                db_rows,
            )
        return results
    except Exception:
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise
    finally:
        for upload in files:
            await upload.close()


@app.post(f"{BASE_PATH}/share", response_class=HTMLResponse)
@app.post(f"{BASE_PATH}/pc/share", response_class=HTMLResponse)
@app.post(f"{PC_BASE_PATH}/share", response_class=HTMLResponse)
async def share_upload(request: Request, background_tasks: BackgroundTasks):
    target = page_target(request)
    browser_auth(request)
    check_target(target)
    form = await request.form(max_part_size=MAX_FILE_BYTES)
    files = [value for _, value in form.multi_items() if isinstance(value, StarletteUploadFile)]
    kind = "file" if files else "text"
    if not files:
        text = "\n\n".join(str(form[key]) for key in ("title", "text", "url") if key in form and str(form[key]).strip())
        if text:
            files = [UploadFile(filename="分享内容.txt", file=io.BytesIO(text.encode("utf-8")))]
        else:
            return HTMLResponse("<meta charset='utf-8'><p>这次分享没有附带文件或文字，请从相册或文件管理器重新分享。</p>", status_code=400)
    cleanup_expired()
    stored = await store_files(files, target, kind=kind)
    if target == "ipad":
        background_tasks.add_task(send_trigger_email, len(stored), [item["name"] for item in stored])
    label = "电脑" if target == "pc" else "iPad"
    destination = "等待电脑在线后自动保存" if target == "pc" else "等待 iPad 接收"
    prefix = PC_BASE_PATH if target == "pc" else BASE_PATH
    return HTMLResponse(
        "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
        "<title>上传完成</title><style>body{font-family:system-ui;margin:0;display:grid;place-items:center;min-height:100vh;background:#f7f8fc}"
        ".box{text-align:center;background:#fff;padding:36px;border-radius:24px;box-shadow:0 12px 36px #20306018}.ok{font-size:64px;color:#17a765}</style>"
        f"<div class='box'><div class='ok'>✓</div><h1>已上传，发往{label}</h1><p>{len(stored)} 个文件，{destination}</p><a href='{prefix}/'>返回</a></div>"
    )


@app.get(f"{BASE_PATH}/share", response_class=HTMLResponse)
@app.get(f"{BASE_PATH}/pc/share", response_class=HTMLResponse)
@app.get(f"{PC_BASE_PATH}/share", response_class=HTMLResponse)
def share_landing(request: Request):
    prefix = PC_BASE_PATH if page_target(request) == "pc" else BASE_PATH
    return RedirectResponse(f"{prefix}/", status_code=303)


@app.post(f"{BASE_PATH}/upload")
@app.post(f"{PC_BASE_PATH}/upload")
async def browser_upload(request: Request, background_tasks: BackgroundTasks, files: Annotated[list[UploadFile], File()], target: Annotated[Literal["ipad", "pc", "phone"], Form()] = "ipad"):
    browser_auth(request)
    return await deliver(files, target, background_tasks)


def sender_key(source: str) -> str:
    return hmac.new(SESSION_SECRET.encode(), f"send-only:v1:{source}".encode(), hashlib.sha256).hexdigest()


def authorize_sender(request: Request, source: str, target: str) -> None:
    supplied = request.headers.get("X-EasyDrop-Key", "")
    if not hmac.compare_digest(supplied.encode(), sender_key(source).encode()):
        raise HTTPException(401, "invalid sender key")
    if source == target:
        raise HTTPException(400, "请选择其他设备")


CHUNK_BYTES = 8 * 1024**2
PARALLEL_BYTES = 4 * 1024**2
# Serialize retries for a batch, including a retry while the first commit is still running.
_upload_locks = [asyncio.Lock() for _ in range(64)]


async def staged_body(parts: list[Path]):
    for path in parts:
        with path.open("rb") as stream:
            while data := stream.read(256 * 1024):
                yield data


def save_parallel_part(path: Path, data: bytearray) -> None:
    # Publish only complete writes. An interrupted write can be replaced by a retry.
    if path.exists():
        if path.read_bytes() != data:
            raise HTTPException(409, "分块内容不一致")
        return
    temp = path.with_suffix(".tmp.part")
    temp.write_bytes(data)
    temp.replace(path)


def parallel_parts(batch: str, total: int) -> list[Path]:
    parts = sorted(FILES_DIR.glob(f"{batch}-" + "[0-9]" * 16 + ".part"))
    if len(parts) != (total + PARALLEL_BYTES - 1) // PARALLEL_BYTES:
        raise HTTPException(409, "分块数量不一致")
    for i, part in enumerate(parts):
        start = i * PARALLEL_BYTES
        if part.name != f"{batch}-{start:016d}.part" or part.stat().st_size != min(PARALLEL_BYTES, total - start):
            raise HTTPException(409, "分块缺失或长度不一致")
    return parts


@app.post(f"{BASE_PATH}/send/{{source}}/{{target}}/chunks/{{upload_id}}")
@app.post(f"{PC_BASE_PATH}/send/{{source}}/{{target}}/chunks/{{upload_id}}")
async def upload_chunk(request: Request, background_tasks: BackgroundTasks,
                       source: Literal["phone", "ipad", "pc", "web"], target: Literal["ipad", "pc", "phone"],
                       upload_id: UUID, offset: int, count: int = 0, parallel: bool = False):
    if source == "web":
        browser_auth(request)
    else:
        authorize_sender(request, source, target)
    check_target(target)
    if offset < 0 or not 0 <= count <= 1000:
        raise HTTPException(400, "分块参数错误")
    batch = f"{target}-{upload_id}"
    if source != "phone":
        batch = f"{source}-{batch}"
    if parallel:
        batch += "-parallel"
    path = FILES_DIR / f"{batch}.part"
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > (PARALLEL_BYTES if parallel else CHUNK_BYTES):
            raise HTTPException(413, "分块过大")
        data.extend(block)
    async with _upload_locks[upload_id.int % len(_upload_locks)]:
        with db() as connection:
            if connection.execute("SELECT 1 FROM completed_uploads WHERE batch = ?", (batch,)).fetchone():
                return {"ok": True}
        size = path.stat().st_size if path.exists() else 0
        if not count:
            if not data or (not parallel and offset > size):
                raise HTTPException(409, "分块位置错误")
            if offset + len(data) > MAX_FILE_BYTES * 1000 + 8 * 1024**2:
                raise HTTPException(413, "上传过大")
            if parallel:
                if offset % PARALLEL_BYTES:
                    raise HTTPException(400, "分块位置错误")
                save_parallel_part(FILES_DIR / f"{batch}-{offset:016d}.part", data)
                return {"ok": True}
            with path.open("a+b") as stream:
                stream.seek(offset)
                overlap = stream.read(len(data))
                if not data.startswith(overlap):
                    raise HTTPException(409, "分块内容不一致")
                stream.write(data[len(overlap):])
            return {"ok": True}
        if data or offset <= 0 or (not parallel and offset != size):
            raise HTTPException(409, "上传不完整")
        boundary = "----EasyDrop" + str(upload_id)
        ending = ("--" + boundary + "--\r\n").encode()
        parts = parallel_parts(batch, offset) if parallel else [path]
        # The closing multipart delimiter can straddle two blocks.
        tail = b""
        for part in reversed(parts):
            with part.open("rb") as stream:
                stream.seek(max(0, part.stat().st_size - (len(ending) - len(tail))))
                tail = stream.read() + tail
            if len(tail) >= len(ending):
                break
        if tail != ending:
            raise HTTPException(400, "缺少上传结束标记")
        headers = Headers({"content-type": "multipart/form-data; boundary=" + boundary})
        try:
            form = await MultiPartParser(headers, staged_body(parts), max_fields=0).parse()
        except MultiPartException as exc:
            raise HTTPException(400, "上传格式错误") from exc
        try:
            files = [value for _, value in form.multi_items() if isinstance(value, StarletteUploadFile)]
            if len(files) != count:
                raise HTTPException(409, "文件数量不一致")
            stored = await store_files(files, target, batch=batch)
        finally:
            await form.close()
        for part in parts:
            part.unlink(missing_ok=True)
        if target == "phone":
            app.state.phone_ready.set()
        if target == "ipad":
            background_tasks.add_task(send_trigger_email, count, [item["name"] for item in stored])
        return {"ok": True}


async def shortcut_part(form, target: str):
    """Shortcuts sends Base64 text in order. Only publish after verifying the original file hash."""
    check_target(target)
    if form.get("operation") == "begin":
        return {"batch": str(uuid4())}
    try:
        upload_id = UUID(str(form["batch"]))
    except (ValueError, KeyError):
        raise HTTPException(400, "无效的上传编号")
    batch = f"shortcut-{target}-{upload_id}"
    path = FILES_DIR / f"{batch}.part"
    async with _upload_locks[upload_id.int % len(_upload_locks)]:
        with db() as connection:
            if connection.execute("SELECT 1 FROM completed_uploads WHERE batch = ?", (batch,)).fetchone():
                return {"ok": True}
        if form.get("operation") == "part":
            try:
                index = int(str(form["index"]))
                encoded = str(form["piece"])
                if not 0 < len(encoded) <= PARALLEL_BYTES or index < 1:
                    raise ValueError()
                raw = base64.b64decode(encoded, validate=True)
            except (ValueError, KeyError, binascii.Error):
                raise HTTPException(400, "无效的快捷指令分块")
            start = (index - 1) * (PARALLEL_BYTES // 4 * 3)
            if start + len(raw) > MAX_FILE_BYTES:
                raise HTTPException(413, "文件超过大小限制")
            with path.open("a+b") as output:
                if start > output.tell():
                    raise HTTPException(409, "缺少前面的分块")
                output.seek(start)
                overlap = output.read(len(raw))
                if not raw.startswith(overlap):
                    raise HTTPException(409, "分块内容不一致")
                output.write(raw[len(overlap):])
            return {"ok": True}
        if form.get("operation") != "finish" or not path.exists():
            raise HTTPException(409, "文件未上传")
        name = safe_name(str(form.get("name") or "file"))
        ext = str(form.get("extension") or "").strip(". ")
        if ext.isalnum() and not name.lower().endswith("." + ext.lower()):
            name += "." + ext
        upload = UploadFile(filename=name, file=path.open("rb"))
        await store_files([upload], target, batch=batch, expected_sha256=str(form.get("sha256", "")).strip().lower())
        path.unlink(missing_ok=True)
        if target == "phone":
            app.state.phone_ready.set()
        return {"ok": True}


@app.post(f"{BASE_PATH}/send/{{source}}/{{target}}")
async def native_upload(request: Request, background_tasks: BackgroundTasks,
                        source: Literal["pc", "ipad", "phone"], target: Literal["ipad", "pc", "phone"]):
    authorize_sender(request, source, target)
    async with request.form(max_part_size=MAX_FILE_BYTES) as form:
        if source == "ipad" and "operation" in form:
            return await shortcut_part(form, target)
        files = [v for _, v in form.multi_items() if isinstance(v, StarletteUploadFile)]
        kind = "file" if files else "text"
        if not files and isinstance(form.get("text"), str) and form["text"]:
            files = [UploadFile(filename="分享内容.txt", file=io.BytesIO(form["text"].encode()))]
        return await deliver(files, target, background_tasks, kind=kind)


async def deliver(files: list[UploadFile], target: str, background_tasks: BackgroundTasks, *, kind: str = "file"):
    check_target(target)
    cleanup_expired()
    stored = await store_files(files, target, kind=kind)
    if target == "phone":
        app.state.phone_ready.set()
    if target == "ipad":
        background_tasks.add_task(send_trigger_email, len(stored), [item["name"] for item in stored])
    return {"ok": True, "files": stored, "target": target}


@app.get(f"{BASE_PATH}/api/pending")
@app.get(f"{BASE_PATH}/api/pc/pending")
def pending(request: Request):
    target = api_target(request)
    api_auth(request, target)
    cleanup_expired()
    with db() as connection:
        rows = connection.execute(
            "SELECT id, original_name, kind, mime, size, sha256, created_at FROM files WHERE acknowledged_at IS NULL AND target = ? ORDER BY created_at, rowid",
            (target,),
        ).fetchall()
    api_prefix = f"{PUBLIC_BASE_URL}/api" + ("" if target == "ipad" else f"/{target}")
    return [{
        "id": row["id"],
        "name": row["original_name"],
        "mime": row["mime"],
        "kind": row["kind"],
        "size": row["size"],
        "sha256": row["sha256"],
        "created_at": row["created_at"],
        "download_url": f"{api_prefix}/file/{urllib.parse.quote(row['id'])}",
        "ack_url": f"{api_prefix}/ack/{urllib.parse.quote(row['id'])}",
    } for row in rows]


def get_row(item_id: str, target: str = "ipad") -> sqlite3.Row:
    with db() as connection:
        row = connection.execute("SELECT * FROM files WHERE id = ? AND acknowledged_at IS NULL AND target = ?", (item_id, target)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="file not found")
    return row


@app.get(f"{BASE_PATH}/api/file/{{item_id}}")
@app.get(f"{BASE_PATH}/api/pc/file/{{item_id}}")
@app.get(f"{BASE_PATH}/api/phone/file/{{item_id}}")
def download(item_id: str, request: Request):
    target = api_target(request)
    api_auth(request, target)
    row = get_row(item_id, target)
    return file_response(row)


def file_response(row: sqlite3.Row):
    path = FILES_DIR / row["stored_name"]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="file missing")
    encoded = urllib.parse.quote(row["original_name"])
    # Cloudflare 会改写 HTML（如混淆邮箱地址），接收端校验哈希就会失败并无限重下；
    # 网页类文件按二进制下发，并用 no-transform 禁止中间代理改动内容
    mime = row["mime"]
    if "html" in mime.lower():
        mime = "application/octet-stream"
    return FileResponse(
        path,
        media_type=mime,
        filename=row["original_name"],
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store, no-transform",
        },
    )


@app.post(f"{BASE_PATH}/api/ack/{{item_id}}")
@app.post(f"{BASE_PATH}/api/pc/ack/{{item_id}}")
@app.post(f"{BASE_PATH}/api/phone/ack/{{item_id}}")
def acknowledge(item_id: str, request: Request):
    target = api_target(request)
    api_auth(request, target)
    row = get_row(item_id, target)
    return remove_file(row)


def remove_file(row: sqlite3.Row):
    item_id = row["id"]
    (FILES_DIR / row["stored_name"]).unlink(missing_ok=True)
    with db() as connection:
        connection.execute("DELETE FROM files WHERE id = ?", (item_id,))
    return {"ok": True, "id": item_id}


# Phone downloads use the existing browser login. Receiver tokens stay device-specific.
@app.get(f"{BASE_PATH}/inbox")
@app.get(f"{PC_BASE_PATH}/inbox")
def phone_inbox(request: Request):
    browser_auth(request)
    cleanup_expired()
    with db() as connection:
        rows = connection.execute(
            "SELECT id, original_name AS name, size, created_at FROM files "
            "WHERE target = 'phone' AND acknowledged_at IS NULL ORDER BY created_at DESC, id"
        ).fetchall()
    return JSONResponse([dict(row) for row in rows], headers={"Cache-Control": "private, no-store"})


@app.get(f"{BASE_PATH}/inbox/{{item_id}}")
@app.get(f"{PC_BASE_PATH}/inbox/{{item_id}}")
def phone_download(request: Request, item_id: str):
    browser_auth(request)
    cleanup_expired()
    return file_response(get_row(item_id, "phone"))


@app.post(f"{BASE_PATH}/inbox/{{item_id}}/ack")
@app.post(f"{PC_BASE_PATH}/inbox/{{item_id}}/ack")
def phone_ack(request: Request, item_id: str):
    browser_auth(request)
    return remove_file(get_row(item_id, "phone"))


def phone_key() -> str:
    return hmac.new(SESSION_SECRET.encode(), b"receive-only:v1:phone", hashlib.sha256).hexdigest()


@app.post(f"{BASE_PATH}/api/phone/enroll")
def enroll_phone(request: Request):
    browser_auth(request)
    return JSONResponse({"token": phone_key(), "send": sender_key("phone")}, headers={"Cache-Control": "no-store"})


@app.get(f"{BASE_PATH}/api/phone/pending")
async def phone_pending(request: Request, wait: bool = False):
    api_auth(request, "phone")
    ready = request.app.state.phone_ready
    ready.clear()
    items = await asyncio.to_thread(pending, request)
    if items or not wait:
        return items
    try:
        await asyncio.wait_for(ready.wait(), timeout=25)
    except asyncio.TimeoutError:
        return []
    return await asyncio.to_thread(pending, request)


@app.get(f"{BASE_PATH}/setup/")
def setup(request: Request):
    if not valid_session(request.cookies.get(COOKIE_NAME)):
        return RedirectResponse(f"{BASE_PATH}/?setup=1", status_code=303)
    return FileResponse(STATIC_DIR / "setup.html", headers={"Cache-Control": "no-store"})


@app.get(f"{BASE_PATH}/setup/config/{{target}}")
def setup_config(request: Request, target: Literal["phone", "pc", "clipboard"]):
    browser_auth(request)
    if target == "clipboard":
        return JSONResponse({"url": f"{PUBLIC_BASE_URL}/ipad-text", "key": sender_key("ipad-clipboard")},
                            headers={"Cache-Control": "private, no-store"})
    return JSONResponse({"url": f"{PUBLIC_BASE_URL}/send/ipad/{target}", "key": sender_key("ipad")},
                        headers={"Cache-Control": "private, no-store"})


@app.get(f"{BASE_PATH}/setup/{{package}}")
def package_download(package: Literal["phone.shortcut", "pc.shortcut", "clipboard.shortcut", "receive.shortcut", "EasyDrop.apk"]):
    name = {"clipboard.shortcut": "接收文字.shortcut", "phone.shortcut": "发到手机.shortcut", "pc.shortcut": "发到电脑.shortcut",
            "receive.shortcut": "接收文件新.shortcut"}.get(package, package)
    path = STATIC_DIR.parent / "packages" / package
    if not path.is_file():
        raise HTTPException(404, "安装包未发布")
    media = "application/vnd.android.package-archive" if package.endswith(".apk") else "application/octet-stream"
    # iPad Safari：中文名放 filename*（快捷指令导入后的名字取自文件名，邮件自动化按名字调用），
    # 同时给 ASCII 的 filename 作回退；nosniff 防止 iPadOS 26 把下载的文件当成 HTML。
    disposition = f"attachment; filename=\"{package}\"; filename*=UTF-8''{urllib.parse.quote(name)}"
    return FileResponse(path, media_type=media, headers={
        "Cache-Control": "no-store", "Content-Disposition": disposition, "X-Content-Type-Options": "nosniff"})


def public_origin() -> str:
    parts = urllib.parse.urlsplit(PUBLIC_BASE_URL)
    return f"{parts.scheme}://{parts.netloc}"


@app.get(f"{BASE_PATH}/setup/device/{{device}}")
def device_setup(request: Request, device: Literal["android", "ipad", "windows"]):
    """设置页上各设备的一键配置。只给已登录的浏览器，内容是个人凭据。"""
    browser_auth(request)
    headers = {"Cache-Control": "private, no-store"}
    if device == "android":
        # token 用于接收，send 用于安卓应用自带的「发到电脑 / 发到 iPad」分享入口
        query = urllib.parse.urlencode({"base": PUBLIC_BASE_URL, "token": phone_key(), "send": sender_key("phone")})
        fallback = urllib.parse.quote(f"{PUBLIC_BASE_URL}/setup/#android", safe="")
        link = (f"intent://setup?{query}#Intent;scheme=easydrop;package=xyz.easydrop.receive;"
                f"S.browser_fallback_url={fallback};end")
        return JSONResponse({"link": link}, headers=headers)
    if device == "ipad":
        return JSONResponse({"server": public_origin(), "token": PULL_TOKEN,
                             "subject": os.getenv("TRIGGER_SUBJECT", "DROP_READY"),
                             "mail": bool(os.getenv("SMTP_HOST") and os.getenv("TRIGGER_TO"))}, headers=headers)
    if not PC_PULL_TOKEN:
        raise HTTPException(503, "服务器还没有启用电脑功能，请在服务器上运行 deploy/enable-pc.sh")
    # Windows PowerShell 5.1 默认可能不启用 TLS 1.2，先打开再下载安装脚本。
    command = ("[Net.ServicePointManager]::SecurityProtocol = 'Tls12'; "
               f"$s = Invoke-RestMethod '{PUBLIC_BASE_URL}/setup/client/install.ps1'; "
               f"& ([scriptblock]::Create($s.TrimStart([char]0xFEFF))) -ServerUrl '{PUBLIC_BASE_URL}' -Token '{PC_PULL_TOKEN}' "
               f"-SenderKey '{sender_key('pc')}'")
    return JSONResponse({"command": command}, headers=headers)


@app.get(f"{BASE_PATH}/setup/client/{{name}}")
def client_file(name: Literal["install.ps1", "build-sender.ps1", "EasyDrop.cs", "receiver.py", "notifications.py", "clipboard.py"]):
    """Windows 客户端源码，公开且不含任何配置；安装脚本从这里下载其余文件。"""
    path = DESKTOP_DIR / name
    if not path.is_file():
        raise HTTPException(404, "客户端文件未打包进镜像")
    return FileResponse(path, media_type="text/plain; charset=utf-8", headers={"Cache-Control": "no-cache"})


def ipad_text_auth(request: Request):
    key = request.headers.get("X-EasyDrop-Key", "")
    if not hmac.compare_digest(key.encode(), sender_key("ipad-clipboard").encode()):
        raise HTTPException(401, "invalid key")


@app.get(f"{BASE_PATH}/ipad-text")
def ipad_text(request: Request):
    ipad_text_auth(request)
    cleanup_expired()
    with db() as connection:
        rows = connection.execute(
            "SELECT id, stored_name FROM files WHERE target='ipad' AND kind='text' "
            "AND acknowledged_at IS NULL ORDER BY created_at, rowid"
        ).fetchall()
    items = [{"text": (FILES_DIR / row["stored_name"]).read_text(encoding="utf-8"),
              "ack": f"{PUBLIC_BASE_URL}/ipad-text/{row['id']}"} for row in rows]
    return JSONResponse({"items": items}, headers={"Cache-Control": "private, no-store"})


@app.post(f"{BASE_PATH}/ipad-text/{{item_id}}")
def ipad_text_ack(request: Request, item_id: str):
    ipad_text_auth(request)
    row = get_row(item_id, "ipad")
    if row["kind"] != "text":
        raise HTTPException(404, "text not found")
    return remove_file(row)
