"""Single admitted Orchestration job. Inputs are bound to the submitted SHA-256."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile
import time


def run(spec):
    job = spec['id']
    share = Path(spec['share'])
    dest = share / (job + '.result.json')
    temp = dest.with_suffix('.progress')
    work = Path.home() / '.cache/gateway-test-worker'
    cwd = work / 'jobs' / job
    cwd.mkdir(parents=True, mode=0o700, exist_ok=False)
    log = cwd / 'output.log'
    result = dict(job=job, worker=socket.gethostname(), kind=spec['kind'],
                  source_sha256=spec.get('sha256'), log_path=str(log), started=time.time())

    def publish(state):
        result.update(state=state, updated=time.time())
        temp.write_text(json.dumps(result))
        temp.replace(dest)

    publish('starting')
    try:
        if spec.get('sha256'):
            source = cwd / 'source.tar'
            shutil.copyfile(share / (job + '.tar'), source)
            with source.open('rb') as f:
                if hashlib.file_digest(f, 'sha256').hexdigest() != spec['sha256']:
                    raise ValueError('Source verification failed')
            with tarfile.open(source, mode='r:') as archive:
                for entry in archive:
                    if not entry.isfile() or entry.name.startswith('/') or '..' in Path(entry.name).parts:
                        raise ValueError('Expected regular source files')
                    archive.extract(entry, cwd, filter='data')
            result['verified'] = True
        argv = spec['argv']
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'HOME': str(cwd),
               'PYTHONPATH': str(cwd / 'src'), 'PYTHONDONTWRITEBYTECODE': '1',
               'GATEWAY_FLEET_DISCOVERY': '0', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
               'CLAUDE_CODE_COMMAND': '/nonexistent/claude', 'CODEX_CHAT_COMMAND': '/nonexistent/codex',
               'GATEWAY_LIGHTWEIGHT': '0'}
        if argv[0] == '@python':
            argv = [str(work / 'venv/bin/python'), *argv[1:]]
        publish('running')
        with log.open('xb') as stream:
            completed = subprocess.run(argv, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, timeout=spec['timeout'])
        result['exit_code'] = completed.returncode
        if spec['kind'] == 'tests':
            with log.open('rb') as f:
                f.seek(max(0, log.stat().st_size - 4096))
                result['log_tail'] = f.read().decode(errors='replace')
        publish('passed' if not completed.returncode else 'failed')
        return completed.returncode
    except Exception as exc:
        result.update(error=type(exc).__name__, exit_code=1)
        publish('failed')
        return 1


if __name__ == '__main__':
    sys.exit(run(json.loads(sys.argv[1])))
