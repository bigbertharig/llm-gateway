#!/usr/bin/env bash
# Run from a trusted checkout as the signed-in desktop user.
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")/.."
if (( EUID == 0 )); then
    echo "Run Gateway as your desktop user without sudo." >&2
    exit 1
fi
if [[ -z ${DISPLAY:-} && -z ${WAYLAND_DISPLAY:-} ]]; then
    echo "A graphical desktop is required. For SSH or a Pi, see docs/HEADLESS_SETUP.md and docs/GETTING_STARTED.md." >&2
    exit 1
fi
python=.venv-linux/bin/python
if [[ ! -x $python ]]; then
    python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Gateway needs Python 3.11 or newer.")'
    python3 -m venv .venv-linux
fi
if [[ ! -f .venv-linux/.gateway-installed || pyproject.toml -nt .venv-linux/.gateway-installed ]]; then
    "$python" -m pip install -e .
    "$python" -m pip check
    touch .venv-linux/.gateway-installed
fi
exec "$python" -m llm_gateway.desktop_browser "$@"
