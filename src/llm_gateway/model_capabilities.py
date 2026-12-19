"""Descriptive Gateway projection. Only Orchestration can admit a workload."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from .model_library import read_library

SCHEMA = "gateway-model-capabilities/1"
STATES = ("qualified", "incomplete", "failed")
FIELDS = ("profile", "task", "status", "layout", "slots", "context_per_slot",
          "verified_input_tokens", "evidence_id", "score", "comparison_group")


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,191}", value)


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)


def _digest(payload):
    data = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _validate(row, profiles):
    if (not isinstance(row, dict) or set(row) != set(FIELDS)
            or row["status"] not in STATES
            or not all(_identifier(row[k]) for k in ("task", "layout", "evidence_id"))):
        raise ValueError("invalid scenario description")
    slots, context, depth = (row[k] for k in ("slots", "context_per_slot", "verified_input_tokens"))
    if any(type(n) is not int or n < 0 for n in (slots, context, depth)) or depth > context:
        raise ValueError("invalid historical measurement")
    if row["layout"] == "model_only":
        if row["profile"] != "*" or slots or context or depth:
            raise ValueError("model-level evidence cannot claim capacity")
    else:
        legacy = row["profile"] == "*" and row["status"] == "incomplete"
        if (row["profile"] not in profiles and not legacy) or not slots or not context:
            raise ValueError("unknown profile or missing scenario dimensions")
    group, score = row["comparison_group"], row["score"]
    if group is not None and not _identifier(group):
        raise ValueError("invalid comparison group")
    if score is not None and (type(score) not in (int, float) or not 0 <= score <= 1 or not group):
        raise ValueError("invalid or ungrouped scenario score")


SPEED_FIELDS = ("profile", "workload", "context", "slots", "devices", "layer_split",
                "ubatch", "samples", "decode_tps", "prefill_tps", "end_to_end_tps", "evidence_sha256")


def _validate_speed(row, profiles):
    if (not isinstance(row, dict) or set(row) != set(SPEED_FIELDS)
            or row["profile"] not in profiles or not _identifier(row["workload"])
            or not _hash(row["evidence_sha256"])
            or any(type(row[k]) is not int or row[k] <= 0 for k in ("context", "slots", "ubatch", "samples"))
            or any(type(row[k]) not in (float, int) or not math.isfinite(row[k]) or row[k] <= 0
                   for k in ("decode_tps", "prefill_tps", "end_to_end_tps"))
            or not isinstance(row["devices"], list) or not row["devices"]
            or not isinstance(row["layer_split"], list) or len(row["devices"]) != len(row["layer_split"])
            or not all(isinstance(d, str) and re.fullmatch(r"[A-Za-z0-9 +._-]{1,100}", d) for d in row["devices"])
            or not all(type(n) is int and n >= 0 for n in row["layer_split"])):
        raise ValueError("invalid historical runtime measurement")


def validate_view(view: dict) -> dict:
    if (not isinstance(view, dict) or set(view) != {"schema", "source_sha256", "models", "view_sha256"}
            or view["schema"] != SCHEMA or not _hash(view["source_sha256"])
            or not isinstance(view["models"], dict) or not view["models"]
            or view["view_sha256"] != _digest({k: v for k, v in view.items() if k != "view_sha256"})):
        raise ValueError("invalid Gateway capability snapshot")
    for model, entry in view["models"].items():
        if (not _identifier(model) or not isinstance(entry, dict)
                or set(entry) - {"runtime_metrics", "scores"} != {"status", "profiles", "scenarios"}
                or not isinstance(entry.get("runtime_metrics", []), list)
                or not _identifier(entry["status"]) or not isinstance(entry["profiles"], list)
                or not all(_identifier(profile) for profile in entry["profiles"])
                or not isinstance(entry["scenarios"], list)):
            raise ValueError("invalid model description")
        scores = entry.get("scores", {})
        if not isinstance(scores, dict):
            raise ValueError("invalid quality scores")
        for test, score in scores.items():
            if (test not in {"bbh", "gsm8k", "drop", "ifeval", "mmlu-pro", "humaneval+", "mbpp+"}
                    or not isinstance(score, dict) or set(score) != {"score", "n", "run_class", "group"}
                    or type(score["score"]) not in (float, int) or not 0 <= score["score"] <= 1
                    or score["run_class"] not in ("full", "validated", "smoke", "provisional", "legacy")
                    or not isinstance(score["group"], str) or not 0 < len(score["group"]) <= 192
                    or not ((score["n"] is None and score["run_class"] == "legacy")
                            or (type(score["n"]) is int and score["n"] > 0))):
                raise ValueError("invalid public benchmark result")
        for row in entry.get("runtime_metrics", []):
            _validate_speed(row, entry["profiles"])
        for row in entry["scenarios"]:
            _validate(row, entry["profiles"])
    return view


def project(source: Path) -> dict:
    artifact = read_library(source)
    registry = artifact.get("registry", {}).get("models")
    library = artifact.get("scenario_library")
    if (not isinstance(registry, dict) or not isinstance(library, dict)
            or library.get("schema") != "model-scenarios/1" or not isinstance(library.get("rows"), list)):
        raise ValueError("expected Benchmarking model-scenarios/1")
    models = {}
    for model, entry in registry.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("profiles"), dict):
            raise ValueError("missing registry profiles")
        models[model] = {"status": entry["status"], "profiles": sorted(entry["profiles"]), "scenarios": []}
    for item in artifact.get("summary", {}).get("models", []):
        if item.get("scores"):
            models[item["model"]]["scores"] = {
                test: dict(score=row["score"], n=row["n"], run_class=row["run_class"],
                           group=row["methodology"]["comparison_group"])
                for test, row in item["scores"].items()
            }
        for speed in item.get("runtime_metrics", []):
            models[item["model"]].setdefault("runtime_metrics", []).append(
                {k: speed[k] for k in SPEED_FIELDS})
    for row in library["rows"]:
        if (not isinstance(row, dict) or row.get("model") not in models
                or not _hash(row.get("evidence_sha256"))):
            raise ValueError("scenario missing registered model or evidence fingerprint")
        models[row["model"]]["scenarios"].append({k: row[k] for k in FIELDS})
    payload = {"schema": SCHEMA, "source_sha256": artifact["source_sha256"], "models": models}
    return validate_view({**payload, "view_sha256": _digest(payload)})


def read_view(path: Path) -> dict:
    return validate_view(json.loads(path.read_text(encoding="utf-8")))


def query(path: Path, *, model=None, task=None, status=None) -> dict:
    """Filter historical descriptions locally. No source tree or running rig required."""
    view = read_view(path)
    result = {}
    for name, entry in view["models"].items():
        if model and model != name:
            continue
        rows = [row for row in entry["scenarios"] if (not task or row["task"] == task)
                and (not status or row["status"] == status)]
        if rows or not (task or status):
            result[name] = {**entry, "scenarios": rows}
    return {"source_sha256": view["source_sha256"], "historical_only": True, "models": result}
