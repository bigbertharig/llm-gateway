"""Read Benchmarking evidence without importing runtime configuration."""
import hashlib
import json
import tempfile
from pathlib import Path

import httpx


EXPORT_REVISION = "c2a76574e20f67dfe6f83b30cd5efffaf6eef2a6"
EXPORT_SHA256 = "5ffebe374c860afd7b8fdf53ffbc3e8e5100183174f85c96188e5a0ce03b235b"


def install_export(target: Path) -> dict:
    """Only publish the reviewed snapshot after both file and inventory checks."""
    url = f"https://raw.githubusercontent.com/bigbertharig/benchmarking/{EXPORT_REVISION}/model_library_export.json"
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        staged = Path(work) / target.name
        with httpx.stream("GET", url, timeout=15, follow_redirects=False) as response:
            response.raise_for_status()
            with staged.open("xb") as output:
                for chunk in response.iter_bytes():
                    if output.tell() + len(chunk) > 4 * 1024 * 1024:
                        raise ValueError("Benchmark export exceeds the expected size")
                    output.write(chunk)
        if hashlib.sha256(staged.read_bytes()).hexdigest() != EXPORT_SHA256:
            raise ValueError("Unexpected Benchmarking revision")
        summary = display_summary(staged)
        staged.replace(target)
        return summary


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate model-library field")
        result[key] = value
    return result


def read_library(path: Path) -> dict:
    artifact = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    if not isinstance(artifact, dict) or artifact.get("schema") != "gpu-rig-model-library/2":
        raise ValueError("unsupported model-library schema")
    digest = artifact.get("source_sha256")
    payload = {key: value for key, value in artifact.items() if key != "source_sha256"}
    calculated = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                            ensure_ascii=True, allow_nan=False).encode("utf-8")).hexdigest()
    if digest != calculated:
        raise ValueError("invalid model-library source hash")
    return artifact


def display_summary(path: Path) -> dict:
    artifact = read_library(path)
    summary = artifact.get("summary")
    if not isinstance(summary, dict) or not isinstance(summary.get("models"), list) or not isinstance(
            summary.get("key_tests"), list):
        raise ValueError("invalid model-library summary")
    models = artifact.get("registry", {}).get("models")
    rows = summary["models"]
    if (not isinstance(models, dict) or len(rows) != len(models)
            or any(not isinstance(row, dict) or not isinstance(row.get("model"), str) for row in rows)
            or {row["model"] for row in rows} != set(models)):
        raise ValueError("inconsistent model-library inventory")
    for row in rows:
        entry = models[row["model"]]
        if row.get("status") != entry["status"] or row.get("profiles") != sorted(entry["profiles"]):
            raise ValueError("inconsistent model-library summary")
    return {"models": rows, "key_tests": summary["key_tests"], "source_sha256": artifact["source_sha256"]}
