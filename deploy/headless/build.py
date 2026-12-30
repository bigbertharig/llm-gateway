import base64
import hashlib
import pathlib
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

import requests

here = Path(__file__).resolve().parent
repo = here.parents[1]
kit = Path("kit").resolve()
kit.mkdir(exist_ok=True)
if any(
    p.name
    not in {
        "wheels",
        "revision.txt",
        "SHA256SUMS",
        "gateway.tar.gz",
        "install.sh",
        "gateway-first.sh",
        "lan.py",
        "tailscale_login.py",
        "install-login.sh",
        "wifi.py",
        "codex.tgz",
        "claude.tgz",
        *(f"layer{i}.tar.gz" for i in range(4)),
    }
    for p in kit.iterdir()
):
    raise ValueError("Unexpected files in kit. Build in a clean directory.")
s = requests.Session()
t = s.get(
    "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/python:pull"
).json()["token"]
url = "https://registry-1.docker.io/v2/library/python/"
s.headers.update(
    {
        "Authorization": "Bearer " + t,
        "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json",
    }
)


def get(path, d=None):
    r = s.get(url + path, timeout=45)
    r.raise_for_status()
    if d and hashlib.sha256(r.content).hexdigest() != d[7:]:
        raise ValueError("Invalid layer digest")
    return r


digest = "sha256:c29eba28c374ddfb2934c816aa9fa57022ef6516cb76e0ef2016bedd684a3c3b"
print(digest)
m = get("manifests/" + digest, digest).json()
for i, l in enumerate(m["layers"]):
    d = l["digest"]
    p = pathlib.Path("kit/layer%d.tar.gz" % i)
    if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest() != d[7:]:
        p.write_bytes(get("blobs/" + d, d).content)
    print(p, l["size"])
subprocess.run(
    [
        "git",
        "-C",
        str(repo),
        "archive",
        "--format=tar.gz",
        "-o",
        str(kit / "gateway.tar.gz"),
        "HEAD",
        "src",
    ],
    check=True,
)
(kit / "revision.txt").write_bytes(
    subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"])
)
wheels = kit / "wheels"
wheels.mkdir(exist_ok=True)
platforms = ["manylinux2014_aarch64"] + [
    f"manylinux_2_{n}_aarch64" for n in (17, 26, 27, 28, 31, 34)
]
subprocess.run(
    [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--only-binary=:all:",
        "--no-deps",
        *[f"--platform={p}" for p in platforms],
        "--python-version=311",
        "--abi=cp311",
        "--implementation=cp",
        "-r",
        str(here / "runtime.txt"),
        "-d",
        str(wheels),
    ],
    check=True,
)
if len(list(wheels.iterdir())) != len((here / "runtime.txt").read_text().splitlines()):
    raise ValueError("Use a fresh build directory")
for wheel in wheels.iterdir():
    with zipfile.ZipFile(wheel) as z:
        if z.testzip() or any(".data/" in n for n in z.namelist()):
            raise ValueError(wheel)
clients = {
    "codex": (
        "@openai/codex/-/codex-0.180.0-linux-arm64.tgz",
        "8biBqj5XLrjfB1PKB5/WlZjKUGhQ8koRBVi5CIRwg97ZXlcd039vizJ3gOfr/3z/0sUaI+9Rx8GVEtS+fsQ5sA==",
    ),
    "claude": (
        "@anthropic-ai/claude-code-linux-arm64/-/claude-code-linux-arm64-2.1.358.tgz",
        "Ygp6cwBQruDgABJMGuNqU9vzBke06TY2XnS6TWr+7LgQfiKSBwqrrTFmKCICdVQRZIw1+Z8OToxAMqvUq+caEg==",
    ),
}
for name, (url, expected) in clients.items():
    path = Path("kit") / (name + ".tgz")
    if not path.exists():
        with (
            urllib.request.urlopen(
                "https://registry.npmjs.org/" + url, timeout=60
            ) as res,
            path.open("wb") as out,
        ):
            shutil.copyfileobj(res, out)
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha512").digest() != base64.b64decode(expected):
            raise ValueError(f"Checksum mismatch for {name}")

for name in ("install.sh", "wifi.py", "lan.py", "gateway-first.sh", "install-login.sh", "tailscale_login.py"):
    (kit / name).write_text((here / name).read_text(), newline="\n")
with (kit / "SHA256SUMS").open("w", newline="\n") as out:
    for path in sorted(kit.rglob("*")):
        if path.is_file() and path.name != "SHA256SUMS":
            print(
                hashlib.sha256(path.read_bytes()).hexdigest(),
                path.relative_to(kit).as_posix(),
                sep="  ",
                file=out,
            )
