#!/bin/bash
# Run from the Gateway checkout as the service account after provisioning the pinned rig checkout.
set -euo pipefail
umask 077
root="$HOME/.local/share/llm-gateway/readonly-e56b09d"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
ssh rig 'set -eu; cd ~/.cache/gateway-test-worker/harness-e56b09d; test "$(git rev-parse HEAD)" = e56b09d7e0e227f90a38046f74a1a170df6fd669; git archive HEAD tools/rig_info_mcp.py tools/workspace_read_mcp.py tools/workspace_git_mcp.py tools/github_public_mcp.py mcp_servers/rig_search/rig_search' | tar -xf - -C "$tmp"
cp deploy/headless/readonly/search.py "$tmp/"
cp -r "$tmp"/mcp_servers/rig_search/rig_search "$tmp"/rig_search
tar -C "$tmp" -cf - search.py rig_search | ssh rig 'set -eu; umask 077; cd ~/.cache/gateway-test-worker; test -x search-env/bin/python; mkdir -p readonly-e56b09d; tar -C readonly-e56b09d -xf -'
mkdir -p "$root"
cp -r "$tmp"/rig_search "$tmp"/tools/*.py deploy/headless/readonly/{public,status}.py "$root/"
