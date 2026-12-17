"""Read Benchmarking evidence without importing runtime configuration."""
import hashlib
import json
from pathlib import Path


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
