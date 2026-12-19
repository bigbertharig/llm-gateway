"""Sanitized dashboard upload inbox and transfer routes."""

import base64
import io
import os
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from llm_gateway.dashboard import transfers
from llm_gateway.dashboard.transfers import TransferStore
from llm_gateway.orchestration_client import ManagerError


def data_url(data: bytes, mime: str = "text/plain") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def test_chat_image_size_boundaries():
    from llm_gateway.dashboard.chat import _image_attachments

    def image(size):
        return {"name": "screen.png", "type": "image/png", "data_url": data_url(b"x" * size, "image/png")}

    mib = 1024 * 1024
    full = image(8 * mib)
    assert _image_attachments([full]) == [full]
    oversized = image(8 * mib + 1)
    with pytest.raises(ManagerError, match="8 MiB"):
        _image_attachments([oversized])
    with pytest.raises(ManagerError, match="8 MiB"):
        transfers._admit(oversized, remote=True)
    with pytest.raises(ManagerError, match="10 MiB"):
        _image_attachments([full, image(2 * mib + 1)])


def test_transfer_store_uses_generated_private_path_and_checks_integrity(tmp_path):
    root = tmp_path / "Desktop" / "Transfer"
    store = TransferStore(root)
    content = b"complete report\n" * 900
    saved = store.create({"name": "report.md", "data_url": data_url(content)})
    path = Path(saved["path"])
    assert path.parent == root
    assert path.name == f"{saved['id']}-report.md"
    assert path.read_bytes() == content
    if os.name == "nt":
        from llm_gateway.windows_acl import require_private_acl
        require_private_acl(path)
    else:
        assert path.stat().st_mode & 0o777 == 0o600
    assert datetime.fromisoformat(saved["created_at"]).utcoffset().total_seconds() == 0
    assert store.list() == [saved]
    assert store.read(saved["id"])[1] == content

    path.write_bytes(b"changed")
    with pytest.raises(ManagerError, match="integrity"):
        store.read(saved["id"])


def test_transfer_store_rejects_a_corrupt_index_path(tmp_path):
    store = TransferStore(tmp_path / "Transfer")
    saved = store.create({"name": "report.md", "data_url": data_url(b"report")})
    with sqlite3.connect(store.database) as db:
        db.execute("UPDATE transfers SET storage_name='../escape' WHERE id=?", (saved["id"],))
    with pytest.raises(ManagerError, match="index is invalid"):
        store.read(saved["id"])
    with pytest.raises(ManagerError, match="index is invalid"):
        store.list()


@pytest.mark.parametrize("item", [
    {"name": "../escape.md", "data_url": data_url(b"safe")},
    {"name": "run.exe", "data_url": data_url(b"MZ")},
    {"name": "binary.md", "data_url": data_url(b"text\x00binary")},
    {"name": "fake.pdf", "data_url": data_url(b"not a pdf", "application/pdf")},
])
def test_transfer_store_rejects_unsafe_or_mismatched_files(tmp_path, item):
    with pytest.raises(ManagerError):
        TransferStore(tmp_path / "Transfer").create(item)


def test_transfer_api_lists_downloads_and_deletes_admitted_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_TRANSFER_ROOT", str(tmp_path / "Transfer"))
    app = FastAPI()
    app.add_exception_handler(ManagerError,
        lambda request, exc: JSONResponse({"error": str(exc)}, status_code=exc.status))
    app.include_router(transfers.router)
    with TestClient(app) as client:
        uploaded = client.post("/dashboard/api/transfers", json={
            "name": "notes.md", "data_url": data_url(b"all notes")})
        assert uploaded.status_code == 200
        record = uploaded.json()
        assert record["path"].startswith(str(tmp_path / "Transfer"))
        listed = client.get("/dashboard/api/transfers").json()["transfers"]
        assert listed == [record]
        downloaded = client.get("/dashboard/api/transfers/" + record["id"])
        assert downloaded.content == b"all notes"
        assert "notes.md" in downloaded.headers["content-disposition"]
        assert client.delete("/dashboard/api/transfers/" + record["id"]).status_code == 200
        assert not Path(record["path"]).exists()
        assert client.get("/dashboard/api/transfers/" + record["id"]).status_code == 404

def test_image_transfer_sanitizes_and_rechecks_content(tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.setenv("DASHBOARD_TRANSFER_ROOT", str(tmp_path / "inbox"))
    source = io.BytesIO()
    Image.new("RGB", (2, 3), "red").save(source, format="PNG")
    payload = source.getvalue() + b"private metadata"
    store = transfers.store()
    record = store.create({"name": "photo.png", "data_url": data_url(payload, "image/png")})
    item, = transfers.selected_items([record["id"]])
    assert item["type"] == "image/png"
    clean = base64.b64decode(item["data_url"].split(",")[1])
    assert b"private metadata" not in clean
    assert Image.open(io.BytesIO(clean)).size == (2, 3)
    for name, mime, data in [("photo.jpg", "image/jpeg", payload), ("photo.png", "image/png", b"fake"),
                             ("report:bad.png", "image/png", payload)]:
        with pytest.raises(ManagerError):
            store.create({"name": name, "data_url": data_url(data, mime)})


def word_file(text, *, macro=False):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("[Content_Types].xml",
            '<Types><Override PartName="/word/document.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr("word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
        archive.writestr("word/embeddings/object.bin", b"private embedded data")
        if macro:
            archive.writestr("word/vbaProject.bin", b"macro")
    return output.getvalue()


def pdf_file(text):
    stream = f"BT /F1 16 Tf 40 100 Td ({text}) Tj ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    result = "%PDF-1.4\n"
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(result))
        result += f"{index} 0 obj\n{obj}\nendobj\n"
    start = len(result)
    result += "xref\n0 6\n0000000000 65535 f \n"
    result += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    result += f"trailer\n<< /Root 1 0 R /Size 6 >>\nstartxref\n{start}\n%%EOF\n"
    return result.encode()


@pytest.mark.parametrize("suffix,data", [
    ("txt", b"\xef\xbb\xbfhello"), ("md", "hel\u202elo".encode()),
    ("docx", word_file("hello")), ("pdf", pdf_file("hello") + b"private trailing data"),
])
def test_remote_keeps_only_plain_text(tmp_path, suffix, data):
    remote = TransferStore(tmp_path / "inbox", remote=True)
    record = remote.create({"name": "report." + suffix, "data_url": data_url(data)})
    assert record["type"] == "text/plain"
    assert record["name"] == "report.txt"
    assert remote.read(record["id"])[1] == b"hello"
    assert Path(record["path"]).read_bytes() == b"hello"


@pytest.mark.parametrize("suffix,data", [
    ("html", b"html"), ("cmd", b"command"), ("svg", b"<svg/>"), ("doc", b"old Word"),
    ("docm", word_file("text")), ("docx", word_file("text", macro=True)),
    ("docx", b"not an archive"), ("txt", b"bad\x00text"), ("md", b"\xff"),
    ("pdf", b"not a PDF"), ("pdf", pdf_file("")), pytest.param("txt", b"x" * 1_048_577, id="oversize"),
])
def test_remote_rejects_unsupported_files(tmp_path, suffix, data):
    remote = TransferStore(tmp_path / "inbox", remote=True)
    with pytest.raises(ManagerError):
        remote.create({"name": "test." + suffix, "data_url": data_url(data)})
    assert remote.list() == []


def test_remote_and_local_transfers_are_separate(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_TRANSFER_ROOT", str(tmp_path / "inbox"))
    remote = transfers.store(remote=True)
    local = transfers.store()
    doc = local.create({"name": "script.js", "data_url": data_url(b"local file")})
    with pytest.raises(ManagerError):
        transfers.selected_items([doc["id"]], remote=True)
    staged = remote.create({"name": "test.md", "data_url": data_url(b"hello")})
    assert local.list() == [doc]
    with sqlite3.connect(remote.database) as db:
        db.execute("UPDATE transfers SET created_at='2000-01-01T00:00:00+00:00'")
    remote.create({"name": "test.md", "data_url": data_url(b"world")})
    assert not Path(staged["path"]).exists()
    assert Path(doc["path"]).exists()


@pytest.mark.parametrize("ext", ["py", "js", "ts", "cpp", "java", "rs", "json"])
def test_remote_source_is_only_a_numbered_text_listing(tmp_path, ext):
    remote = TransferStore(tmp_path / "inbox", remote=True)
    payload = b"first line\r\n    second line\n"
    saved = remote.create({"name": f"sample.{ext}", "data_url": data_url(payload, "application/octet-stream")})
    assert saved["name"] == f"sample-{ext}.txt"
    assert saved["type"] == "text/plain"
    assert Path(saved["path"]).suffix == ".txt"
    assert remote.read(saved["id"])[1] == b"00001 | first line\n00002 |     second line"


@pytest.mark.parametrize("name,data", [
    ("app.exe", b"program"), ("app.exe.txt", b"program"), ("unknown.xyz", b"text"),
    ("setup.msi", b"installer"), ("script.bat", b"batch"), ("run.ps1", b"shell"),
    ("binary.py", b"MZprogram"), ("hidden.py", "ab\u202ecd".encode()),
    ("program.txt", b"\x7fELF"), ("binary.js", b"abc\x01def"), ("data.md", b"%PDF-1.7"),
    ("unknown.py", b"\xff\xfe"), ("empty.py", b"  "), ("archive.txt", b"PK\x03\x04"),
])
def test_remote_rejects_ambiguous_or_active_inputs(tmp_path, name, data):
    remote = TransferStore(tmp_path / "inbox", remote=True)
    with pytest.raises(ManagerError):
        remote.create({"name": name, "data_url": data_url(data)})
    assert not remote.list()
