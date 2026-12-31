# Read-only Harness tools on a headless Gateway

The installation is optional. Gateway uses the pinned Harness catalog and existing Settings permissions. Workspace and Git reads remain scoped to a selected Coding workspace. No shell tool is installed.

On the rig use a dedicated directory at ~/.cache/gateway-test-worker. Clone bigbertharig/llm-harness into harness-e56b09d there and check out e56b09d7e0e227f90a38046f74a1a170df6fd669. Create a Python virtual environment named search-env and install ddgs==9.16.3 there for the optional DuckDuckGo provider. Poppler supports PDF extraction. Run searxng.sh on the rig for a new private loopback SearXNG container if the host has no instance. The container has a one-CPU limit, a private settings volume and an unless-stopped restart policy.

From the Gateway checkout, as the service account with the trusted SSH alias rig, run bash deploy/headless/readonly/install.sh. Restart the Gateway when idle. Keep the Harness checkout and search environment available on the rig. The transport uses SSH stdin with a fixed command. No public listener is needed.

## Search policy

Chat exposes search_web(query, max_results) through the same model adapter for local and cloud routes. Operators can still exercise the original Harness router directly. Its automatic routing prefers SearXNG, then DuckDuckGo, Tavily, Exa, Firecrawl and SerpApi. It tries another available backend for fewer than three unique results or the requested count when smaller. Page and PDF tools read specific public sources.

Private settings belong on the rig in ~/.config/rig-search/providers.env with mode 0600. Use the upstream rig_search environment format. Each paid provider needs its own key and positive monthly request cap. The default SQLite budget and cooldown state is shared under ~/.local/state/rig-search. Keep real values out of Git and shared storage. Public searches send query text to external services. Never include secrets or private data.

Try /search Python documentation, /rig, /models or /benchmarks in local Chat. Explicit requests run through Gateway before inference, including on Fleet text routes. For ordinary conversation the Gateway discovers tools by intent. Connections can disable individual tool groups.
