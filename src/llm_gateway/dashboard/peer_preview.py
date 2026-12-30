"""Read bounded previews from explicitly shared directories on a LAN anchor peer."""

import json
import shlex
import subprocess
import threading
from pathlib import PurePosixPath

from . import anchors
from .coding_workspace import MAX_FILE_BYTES, MAX_IMAGE_BYTES, MAX_VIEW_CHARS, image_response

_slots = threading.BoundedSemaphore(3)

# Only this fixed program goes in the command. Paths travel separately on stdin.
# Walk from / using pinned descriptors and never follow symlinks, even in the root.
_READER = """
import json, os, stat, sys
parts, limit = json.load(sys.stdin)
try:
    fd = os.open("/", os.O_DIRECTORY | os.O_RDONLY)
    for index, part in enumerate(parts):
        flags = os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK
        if index < len(parts) - 1:
            flags |= os.O_DIRECTORY
        child = os.open(part, flags, dir_fd=fd)
        os.close(fd)
        fd = child
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        sys.exit(3)
    if info.st_size > limit:
        sys.exit(4)
    with os.fdopen(fd, "rb") as source:
        sys.stdout.buffer.write(source.read(limit + 1))
except OSError:
    sys.exit(3)
"""


def roots(peer):
    if not peer:
        return []
    return [root for root in peer.get("preview_roots", [])
            if isinstance(root, str) and root.startswith("/") and not root.startswith("//")
            and root != "/" and str(PurePosixPath(root)) == root
            and not any(part.startswith(".") for part in root.split("/"))]


def read(peer, root, path, operation):
    if (root not in roots(peer) or operation not in ("file", "image", "artifact") or len(path) > 400
            or "\\" in path or "\x00" in path
            or any(not part or part.startswith(".") for part in path.split("/"))):
        raise ValueError("Invalid peer preview path")
    limit = {"image": MAX_IMAGE_BYTES, "artifact": 32_000_000}.get(operation, MAX_FILE_BYTES)
    parts = root[1:].split("/") + path.split("/")
    def read_on_path(alias, address, network):
        command = anchors.lan_ssh(alias, address, network)
        command.append("python3 -I -B -c " + shlex.quote(_READER))
        result = subprocess.run(command, input=json.dumps([parts, limit]).encode(),
                                capture_output=True, timeout=12, check=False)
        if result.returncode == 255:
            raise ConnectionError("Could not establish SSH on this path")
        return result

    if not _slots.acquire(blocking=False):
        raise ValueError("Peer previews are busy. Try again shortly.")
    try:
        result = anchors.try_paths(peer, read_on_path)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Gateway could not reach the peer on its local network.") from exc
    finally:
        _slots.release()
    if result.returncode == 4 or len(result.stdout) > limit:
        raise ValueError("Peer file exceeds the preview limit.")
    if result.returncode == 3:
        raise ValueError("File unavailable on the peer. Check the path and file permissions.")
    if result.returncode:
        raise ValueError("Peer preview unavailable. Check that both Gateways share a local network.")
    if operation == "artifact":
        return result.stdout
    if operation == "image":
        return image_response(result.stdout)
    try:
        text = result.stdout.decode("utf-8")
        if "\x00" in text:
            raise ValueError("Binary files cannot be previewed.")
    except UnicodeError as exc:
        raise ValueError("This peer file is not UTF-8 text.") from exc
    return {"path": path, "content": text[:MAX_VIEW_CHARS], "read_only": True,
            "truncated": len(text) > MAX_VIEW_CHARS, "size_bytes": len(result.stdout)}
