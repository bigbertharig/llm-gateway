"""Read-only chat artifacts. Keep workspace handles pinned through the response."""
import io
import os
import re
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote

from fastapi.responses import Response, StreamingResponse

from .coding_workspace import _open

INLINE = {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
          ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
          ".m4a": "audio/mp4", ".pdf": "application/pdf",
          ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
          ".gif": "image/gif", ".webp": "image/webp"}


def reveal(root, path):
    if os.name != "nt":
        raise ValueError("Explorer requires a Windows Gateway")
    import pythoncom
    from win32com.shell import shell

    with _open(root, path, False) as (_, relative):
        pythoncom.CoInitialize()
        try:
            item, _ = shell.SHILCreateFromPath(str(root / relative), 0)
            shell.SHOpenFolderAndSelectItems(item[:-1], [item[-1:]], 0)
        except pythoncom.com_error as exc:
            raise ValueError("Explorer could not select this file") from exc
        finally:
            pythoncom.CoUninitialize()


def interval(value, size):
    if not value:
        return 0, size
    match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", value)
    if not match or not any(match.groups()):
        raise ValueError
    left, right = match.groups()
    start = int(left) if left else max(0, size - int(right))
    stop = min(size, int(right) + 1) if left and right else size
    if start >= stop:
        raise ValueError
    return start, stop


class ArtifactResponse(StreamingResponse):
    async def __call__(self, scope, receive, send):
        with self.resources:
            await super().__call__(scope, receive, send)


def artifact_response(root, path, byte_range, download, data=None):
    with ExitStack() as stack:
        if data is None:
            fd, _ = stack.enter_context(_open(root, path, False))
            source = stack.enter_context(os.fdopen(os.dup(fd), "rb"))
            size = os.fstat(fd).st_size
        else:
            source = stack.enter_context(io.BytesIO(data))
            size = len(data)
        media = INLINE.get(Path(path).suffix.lower())
        disposition = "attachment" if download or not media else "inline"
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                   "Accept-Ranges": "bytes", "Content-Security-Policy": "default-src 'none'; media-src 'self'",
                   "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(Path(path).name)}"}
        try:
            start, stop = interval(byte_range, size)
        except ValueError:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        if byte_range:
            headers["Content-Range"] = f"bytes {start}-{stop-1}/{size}"
        headers["Content-Length"] = str(stop - start)
        source.seek(start)

        def chunks():
            remaining = stop - start
            while remaining:
                chunk = source.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

        response = ArtifactResponse(chunks(), status_code=206 if byte_range else 200,
                                    media_type=media or "application/octet-stream", headers=headers)
        response.resources = stack.pop_all()
        return response


async def relay_artifact(request, route, security, credentials=None):
    client = request.app.state.client
    headers = {"accept-encoding": "identity", **(credentials or {})}
    if "range" in request.headers:
        headers["range"] = request.headers["range"]
    outgoing = client.build_request(request.method, route, params=request.url.query, headers=headers)
    response = await client.send(outgoing, stream=True)
    forwarded = {name: response.headers[name] for name in (
        "content-type", "content-disposition", "content-length", "content-range", "accept-ranges"
    ) if name in response.headers}

    async def chunks():
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        finally:
            await response.aclose()

    return StreamingResponse(chunks(), status_code=response.status_code, headers={**security, **forwarded})
