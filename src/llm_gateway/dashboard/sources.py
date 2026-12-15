"""Format model evidence from the selected library."""

from __future__ import annotations

from typing import Any

def benchmark_evidence_summary(summary) -> dict:
    """Format published model evidence from the selected library."""
    models = summary.get("models") or []
    return {"schema": "gateway-benchmark-evidence/1", "source": summary.get("source"),
            "source_sha256": summary.get("source_sha256"),
            "connection": summary.get("connection") or {"state": "unknown"}, "models": [
        {"model": m.get("model"), "status": m.get("status"), "scores": m.get("scores") or {},
         "runtime": m.get("runtime") or {}, "profiles": m.get("profiles") or []}
        for m in models], "key_tests": summary.get("key_tests") or [],
            "error": summary.get("evidence_error") or summary.get("error")}
