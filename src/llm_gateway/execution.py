"""Per-installation execution policy for explicit heavy work. No job submission over Settings."""
import json
import os
from pathlib import Path
import tempfile

MODES = ('local', 'prefer_remote', 'remote_only')


def default_mode():
    try:
        model = Path('/proc/device-tree/model').read_bytes()
    except OSError:
        return 'local'
    return 'prefer_remote' if model.startswith(b'Raspberry Pi Zero') else 'local'


def path():
    root = os.environ.get('CLOUD_SETTINGS_ROOT') or Path.home() / '.config/llm-gateway/cloud'
    return Path(root) / 'execution.json'


def preference():
    try:
        value = json.loads(path().read_text(encoding='utf-8'))['mode']
    except FileNotFoundError:
        return default_mode()
    if value not in MODES:
        raise ValueError('Invalid stored execution preference')
    return value


def save(mode):
    if mode not in MODES:
        raise ValueError('Choose Local, Prefer remote or Remote only')
    target = path()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=target.parent, delete=False) as tmp:
        json.dump({'mode': mode}, tmp)
    os.replace(tmp.name, target)


def plan(mode, available, *, confirmed=False):
    if mode not in MODES:
        raise ValueError('Unknown execution preference')
    if mode == 'local':
        return 'local'
    if available:
        return 'remote'
    if mode == 'remote_only':
        return 'blocked'
    return 'local' if confirmed else 'ask'


def guidance():
    try:
        mode = preference()
    except (OSError, ValueError, TypeError, KeyError):
        # A damaged preference must neither break active chat nor authorize local work.
        mode = 'remote_only'
    if mode == 'local':
        return ''
    fallback = ('Never run heavy work locally.' if mode == 'remote_only' else
                'If no eligible worker is available, report why and ask before running heavy work locally.')
    return (f'Gateway execution preference: {mode}. Keep chat, edits and supervision here. '
            'For heavy tests, builds, benchmarks, downloads and storage scans use the Gateway workload '
            'runner (python -m llm_gateway.workload --help) or an admitted remote job. '
            'Check for running work before submitting. ' + fallback)
