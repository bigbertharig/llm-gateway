"""Sanitized, operator-owned file transfers into the Gateway host."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import os
import re
import sqlite3
import subprocess
import sys
import threading
import unicodedata
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import Response

from .coding_workspace import _windows_open
from .upload_filter import IMAGE_FORMATS, MAX_UPLOAD_BYTES, clean_image, clean_text
from ..orchestration_client import ManagerError

router = APIRouter(prefix="/dashboard/api/transfers", tags=["dashboard-transfers"])

MAX_BYTES = MAX_UPLOAD_BYTES
MAX_ITEMS = 3
DATA_URL = re.compile(r"^data:([a-zA-Z0-9.+/-]+);base64,([A-Za-z0-9+/=]+)$")
TRANSFER_ID = re.compile(r"^[0-9a-f]{32}$")
# Only inspectable source text. Shell launchers, binaries and archives are excluded.
REMOTE_SOURCE = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".c", ".h", ".cpp", ".hpp", ".cs",
    ".java", ".go", ".rs", ".sql", ".css", ".json", ".toml", ".yaml", ".yml",
}
REMOTE_DOCUMENTS = {".txt", ".md", ".docx", ".pdf"} | REMOTE_SOURCE
BLOCKED_SUFFIXES = {
    ".exe", ".com", ".dll", ".msi", ".scr", ".jar", ".lnk", ".url", ".bat", ".cmd",
    ".ps1", ".sh", ".vbs", ".hta", ".docm", ".zip", ".rar", ".7z", ".iso",
}
_FILTER_SLOTS = threading.BoundedSemaphore(2)
TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".html", ".xml", ".py", ".js", ".ts", ".css", ".log"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _root() -> Path:
    configured = os.getenv("DASHBOARD_TRANSFER_ROOT")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / "Desktop" / "Transfer"


def _simple_name(value: object, remote: bool) -> str:
    if not isinstance(value, str):
        raise ManagerError(400, "transfer needs a file name")
    name = unicodedata.normalize("NFC", value.strip())
    if (not name or len(name) > 160 or Path(name).name != name
            or any(char in name for char in '\\:<>"/|?*')
            or any(unicodedata.category(char).startswith("C") for char in name)):
        raise ManagerError(400, "transfer needs a simple file name")
    if remote and (name.startswith(".") or BLOCKED_SUFFIXES.intersection(Path(name.lower()).suffixes)):
        raise ManagerError(400, "This file name or format is blocked for remote uploads")
    documents = REMOTE_DOCUMENTS if remote else TEXT_SUFFIXES | {".pdf"}
    if Path(name).suffix.lower() not in documents | IMAGE_FORMATS.keys():
        raise ManagerError(400, "unsupported transfer file type")
    return name


# Cache only reduced previews. The lookup is always after conversation authorization.
_PREVIEWS: OrderedDict[bytes, bytes] = OrderedDict()
_PREVIEW_LOCK = threading.Lock()


def chat_image_preview(data: bytes, mime: str) -> bytes:
    key = hashlib.sha256(data).digest()
    with _PREVIEW_LOCK:
        if key in _PREVIEWS:
            _PREVIEWS.move_to_end(key)
            return _PREVIEWS[key]
    suffix = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]
    preview = _filter_upload(data, suffix, preview=True)
    with _PREVIEW_LOCK:
        _PREVIEWS[key] = preview
        if len(_PREVIEWS) > 64:
            _PREVIEWS.popitem(last=False)
    return preview


def _filter_upload(data: bytes, suffix: str, *, preview: bool = False) -> bytes:
    """Run complex remote decoders outside the Gateway process without its credentials."""
    if not _FILTER_SLOTS.acquire(timeout=10 if preview else 0):
        raise ManagerError(429, "Two files are already processing. Try again shortly.")
    try:
        env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP", "LANG") if k in os.environ}
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("upload_filter.py")), suffix,
             *(["--preview"] if preview else [])],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15,
            env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ManagerError(422, "Could not process the attachment within the upload limits") from exc
    finally:
        _FILTER_SLOTS.release()
    if result.returncode == 2:
        raise ManagerError(422, "No readable text found. Use a text document or attach a screenshot.")
    if result.returncode == 3:
        raise ManagerError(413, "Use at most 100 PDF pages, 1 MiB of text or an 8 MiB still image up to 25 MP")
    if result.returncode or not result.stdout or len(result.stdout) > MAX_BYTES:
        raise ManagerError(422, "Cannot read this file. Check the format and remove any password or macros.")
    return result.stdout


def _admit(item: object, remote: bool = False) -> tuple[str, str, bytes]:
    if not isinstance(item, dict):
        raise ManagerError(400, "transfer must be an object")
    name = _simple_name(item.get("name"), remote)
    value = item.get("data_url")
    match = DATA_URL.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ManagerError(400, "transfer needs a base64 data URL")
    try:
        data = base64.b64decode(match.group(2), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ManagerError(400, "transfer contains invalid base64 data") from exc
    if not data or len(data) > MAX_BYTES:
        raise ManagerError(413, "transfer must be between 1 byte and 8 MiB")
    suffix = Path(name).suffix.lower()
    if suffix in IMAGE_FORMATS:
        mime = match.group(1)
        if mime != "image/" + IMAGE_FORMATS[suffix].lower():
            raise ManagerError(400, "Image type must match its extension")
        try:
            data = _filter_upload(data, suffix) if remote else clean_image(data, suffix)
        except ValueError as exc:
            raise ManagerError(400, "Invalid or mismatched image") from exc
    elif remote:
        if suffix in {".pdf", ".docx"}:
            data = _filter_upload(data, suffix)
        else:
            try:
                text = data.decode("utf-8-sig")
                if text.lstrip().startswith(("MZ", "%PDF-", "PK\x03\x04", "\x7fELF", "{\\rtf")):
                    raise ValueError("Mismatched document type")
                if any(unicodedata.category(c) == "Cc" and c not in "\n\t\r" for c in text):
                    raise ValueError("Unexpected control character")
                if suffix in REMOTE_SOURCE:
                    if any(unicodedata.category(c) == "Cf" for c in text) or not text.strip():
                        raise ValueError("Hidden or empty source text")
                    # Store a numbered listing, never a verbatim runnable source file.
                    if len(text) > 1024 * 1024 or text.count("\n") + text.count("\r") > 100_000:
                        raise ValueError("Source listing too large")
                    text = "\n".join(f"{n:05d} | {line}" for n, line in enumerate(text.splitlines(), 1))
                data = clean_text(text)
            except ValueError as exc:
                raise ManagerError(400, "Use a nonempty UTF-8 text file up to 1 MiB") from exc
        stem = Path(name).stem
        if suffix in REMOTE_SOURCE:
            stem = f"{stem}-{suffix[1:]}"
        name = stem[:156] + ".txt"
        mime = "text/plain"
    elif suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise ManagerError(400, "file is not a PDF")
        mime = "application/pdf"
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ManagerError(400, "text transfer must be UTF-8") from exc
        if "\x00" in text:
            raise ManagerError(400, "text transfer contains binary data")
        mime = {".json": "application/json", ".xml": "application/xml",
                ".js": "application/javascript"}.get(suffix, "text/plain")
    return name, mime, data


class TransferStore:
    def __init__(self, root: Path | None = None, *, remote: bool = False):
        self.remote = remote
        requested = root or _root()
        if requested.is_symlink():
            raise RuntimeError("transfer root cannot be a symlink")
        if remote:
            if os.name == "nt":
                from ..windows_acl import create_private_directory
                create_private_directory(requested)
            # Keep pre-policy and local IDs out of all remote operations, including chat.
            requested = requested / "remote-v1"
        if requested.is_symlink():
            raise RuntimeError("transfer root cannot be a symlink")
        self.root = requested.resolve()
        if os.name == "nt":
            from ..windows_acl import create_private_directory
            create_private_directory(requested)
        else:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.root.chmod(0o700)
        self.database = self.root / ".index.sqlite3"
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS transfers (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, mime_type TEXT NOT NULL,
                storage_name TEXT NOT NULL, size_bytes INTEGER NOT NULL,
                sha256 TEXT NOT NULL, created_at TEXT NOT NULL
            )""")
        if os.name != "nt":
            os.chmod(self.database, 0o600)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.database, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _prune_remote(self) -> None:
        # Only the staging inbox expires. Conversations have their own copies.
        cutoff = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT * FROM transfers WHERE created_at < ?", (cutoff,)).fetchall():
                self._path_for(row).unlink(missing_ok=True)
                db.execute("DELETE FROM transfers WHERE id=?", (row["id"],))

    def create(self, item: object) -> dict:
        name, mime, data = _admit(item, self.remote)
        if self.remote:
            self._prune_remote()
        transfer_id = uuid.uuid4().hex
        storage_name = transfer_id + "-" + name
        path = self.root / storage_name
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as target:
                target.write(data)
                target.flush()
                os.fsync(target.fileno())
            record = {"id": transfer_id, "name": name, "type": mime,
                      "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                      "created_at": _now(), "path": str(path)}
            with self._db() as db:
                if self.remote:
                    db.execute("BEGIN IMMEDIATE")
                    count, used = db.execute("SELECT COUNT(*), COALESCE(SUM(size_bytes),0) FROM transfers").fetchone()
                    if count >= 1000 or used + len(data) > 256 * 1024 * 1024:
                        raise ManagerError(413, "Remote inbox limit reached. Staged uploads expire after 24 hours.")
                db.execute("INSERT INTO transfers VALUES (?,?,?,?,?,?,?)", (
                    record["id"], record["name"], record["type"], storage_name, record["size_bytes"],
                    record["sha256"], record["created_at"]))
            return record
        except Exception:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            raise

    def _path_for(self, row: sqlite3.Row) -> Path:
        expected = f"{row['id']}-{row['name']}"
        if (not TRANSFER_ID.fullmatch(row["id"]) or Path(expected).name != expected
                or row["storage_name"] != expected):
            raise ManagerError(409, "transfer index is invalid")
        return self.root / expected

    def list(self) -> list[dict]:
        if self.remote:
            self._prune_remote()
        with self._db() as db:
            rows = db.execute("SELECT * FROM transfers ORDER BY created_at DESC,id DESC").fetchall()
        return [{"id": row["id"], "name": row["name"], "type": row["mime_type"],
                 "size_bytes": row["size_bytes"], "sha256": row["sha256"],
                 "created_at": row["created_at"], "path": str(self._path_for(row))} for row in rows]

    def read(self, transfer_id: str) -> tuple[dict, bytes]:
        if not isinstance(transfer_id, str) or not TRANSFER_ID.fullmatch(transfer_id):
            raise ManagerError(404, "transfer not found")
        with self._db() as db:
            row = db.execute("SELECT * FROM transfers WHERE id=?", (transfer_id,)).fetchone()
        if row is None:
            raise ManagerError(404, "transfer not found")
        if self.remote and datetime.fromisoformat(row["created_at"]) < datetime.now(timezone.utc) - timedelta(days=1):
            raise ManagerError(410, "Attachment expired. Attach the file again.")
        try:
            path = self._path_for(row)
            if os.name == "nt":
                with _windows_open(self.root, (path.name,), False) as fd:
                    data = os.read(fd, MAX_BYTES + 1)
            else:
                with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as source:
                    data = source.read(MAX_BYTES + 1)
        except (OSError, ValueError) as exc:
            raise ManagerError(409, "transferred file is unavailable") from exc
        if len(data) != row["size_bytes"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ManagerError(409, "transferred file failed its integrity check")
        record = {"id": row["id"], "name": row["name"], "type": row["mime_type"],
                  "size_bytes": row["size_bytes"], "sha256": row["sha256"],
                  "created_at": row["created_at"], "path": str(self._path_for(row))}
        return record, data

    def delete(self, transfer_id: str) -> None:
        record, _ = self.read(transfer_id)
        with self._db() as db:
            if db.execute("DELETE FROM transfers WHERE id=?", (transfer_id,)).rowcount != 1:
                raise ManagerError(404, "transfer not found")
        try:
            Path(record["path"]).unlink()
        except FileNotFoundError:
            pass


def store(remote: bool = False) -> TransferStore:
    return TransferStore(remote=remote)


def _remote(request: Request) -> bool:
    return getattr(request.state, "surface", "local") == "mobile"


def selected_items(value: object, remote: bool = False) -> list[dict]:
    if value is None or value == []:
        return []
    if (not isinstance(value, list) or len(value) > MAX_ITEMS
            or any(not isinstance(item, str) or not TRANSFER_ID.fullmatch(item) for item in value)):
        raise ManagerError(400, f"transfers must contain at most {MAX_ITEMS} transfer IDs")
    if len(set(value)) != len(value):
        raise ManagerError(400, "transfers must not contain duplicates")
    result = []
    transfer_store = store(remote)
    for transfer_id in value:
        record, data = transfer_store.read(transfer_id)
        result.append({"name": record["name"], "type": record["type"],
                       "data_url": f"data:{record['type']};base64,{base64.b64encode(data).decode()}",
                       "transfer_id": transfer_id})
    return result


@router.get("")
async def list_transfers(request: Request):
    return {"transfers": store(_remote(request)).list(), "max_bytes": MAX_BYTES}


@router.post("/remote")
async def remote_transfer(request: Request):
    if not _remote(request):
        raise ManagerError(403, "Remote proxy required")
    return await create_transfer(request)


@router.post("")
async def create_transfer(request: Request):
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError) as exc:
        raise ManagerError(400, "invalid JSON body") from exc
    remote = _remote(request)
    record = await asyncio.to_thread(lambda: store(remote).create(body))
    if remote:
        record.pop("path")
    return record


@router.get("/{transfer_id}")
async def download_transfer(transfer_id: str, request: Request):
    record, data = store(_remote(request)).read(transfer_id)
    encoded = quote(record["name"], safe="")
    return Response(data, media_type=record["type"], headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.delete("/{transfer_id}")
async def delete_transfer(transfer_id: str, request: Request):
    store(_remote(request)).delete(transfer_id)
    return {"deleted": transfer_id}
