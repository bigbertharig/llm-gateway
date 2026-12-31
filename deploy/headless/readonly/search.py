"""Start the unmodified Harness router with shared, host-private provider state."""
import os
from pathlib import Path
from rig_search import mcp

if __name__ == "__main__":
    os.umask(0o077)
    config = Path.home() / ".config/rig-search/providers.env"
    if config.is_file():
        mcp.load_env_file(config)
    os.environ.setdefault("RIG_SEARCH_ALLOW_DIRECT_EGRESS", "1")
    os.environ.setdefault("RIG_SEARCH_ROUTING_MODE", "fallback")
    os.environ.setdefault("SEARXNG_URL", "http://127.0.0.1:8888")
    mcp.main()
