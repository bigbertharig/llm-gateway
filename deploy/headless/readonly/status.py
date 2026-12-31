"""Loopback-only adapter for the installed Harness rig_info MCP."""
import os
from pathlib import Path
import sys
import rig_info_mcp

if __name__ == "__main__":
    base = rig_info_mcp.endpoint(os.environ.get("GATEWAY_LOCAL_URL") or "http://127.0.0.1:18080")
    keys = Path(os.environ.get("GATEWAY_API_KEYS_FILE", "/etc/llm-gateway/api_keys"))
    if keys.is_file():
        for line in keys.read_text().splitlines():
            if line.strip() and not line.strip().startswith("#"):
                os.environ["LLM_GATEWAY_API_KEY"] = line.strip()
                break
    sys.argv = [sys.argv[0], "--gateway", base]
    rig_info_mcp.main()
