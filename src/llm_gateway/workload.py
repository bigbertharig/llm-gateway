"""Route trusted operator workloads. Only the CLI accepts commands, never Settings."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import shutil
import time
import urllib.request
import uuid

from .execution import default_mode, plan, preference

KINDS = ('tests', 'build', 'benchmark', 'download', 'storage')
ROOT = Path(__file__).resolve().parents[2]
SOURCE = ('src', 'tests', 'tools', 'docs', 'contracts', 'deploy', 'pyproject.toml',
          'LICENSE', 'README.md', 'ARCHITECTURE.md', 'EXTERNAL_REPOS.md', '.env.example')


def job_share():
    default = '/mnt/shared/gateways/pi0' if default_mode() == 'prefer_remote' else ''
    return Path(os.getenv('GATEWAY_JOB_SHARE') or default)


def api(path, body=None):
    url = os.getenv('RIGCTL_URL', 'http://127.0.0.1:' + os.getenv('GATEWAY_PORT', '8080')).rstrip('/')
    headers = {'Content-Type':'application/json'}
    key = os.getenv('RIGCTL_KEY')
    if not key and not os.getenv('RIGCTL_URL') and os.getenv('GATEWAY_API_KEYS_FILE'):
        # Only the local service may receive its own key.
        keys = Path(os.environ['GATEWAY_API_KEYS_FILE']).read_text().splitlines()
        key = next((k.strip() for k in keys if k.strip() and not k.strip().startswith('#')), None)
    if key:
        headers['Authorization'] = 'Bearer ' + key
    req = urllib.request.Request(url + path, headers=headers,
                                 data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(req, timeout=45) as response:
        return json.load(response)


def snapshot(source, target):
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / 'source.tar'
        digest = pack(source, archive)
        # SSHFS maps identities. Only publish reviewed source in the private transfer directory.
        with archive.open('rb') as src:
            mask = os.umask(0o022)
            try:
                fd = os.open(target, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o644)
            finally:
                os.umask(mask)
            with os.fdopen(fd, 'wb') as out:
                shutil.copyfileobj(src, out, length=256*1024)
        return digest


def pack(source, target):
    # Explicit project inputs only. Never send the operator's workspace or Git history.
    if not (source / 'src/llm_gateway/app.py').is_file():
        raise ValueError('Run tests/builds from a Gateway source checkout')
    with tarfile.open(target, mode='x:') as archive:
        for name in SOURCE:
            base = source / name
            if base.is_symlink():
                raise ValueError('Symlink in source list')
            for path in sorted(base.rglob('*')) if base.is_dir() else [base]:
                if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc':
                    continue
                if path.is_symlink() or path.name == '.env' or path.suffix in ('.key','.pem','.p12'):
                    raise ValueError('Private or linked source input: ' + str(path.relative_to(source)))
                archive.add(path, arcname=str(path.relative_to(source)), recursive=False)
    with target.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def admission(share, kind, cpu_kind=None):
    if cpu_kind:
        if kind not in ('tests','build','storage') or cpu_kind == 'observe-only':
            return None, 'This workload is not eligible for CPU dispatch'
        try:
            workers = api('/v1/fleet/nodes')['nodes']
            if any(cpu_kind in w['kinds'] and w['used_slots'] < w['slots']
                   and 0 <= time.time()-w['seen'] <= 30 for w in workers):
                return 'cpu', ''
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None, 'No live Fleet worker with a free slot for ' + cpu_kind
    if not share.is_absolute() or not share.is_dir():
        return None, 'No shared job directory on this Gateway'
    try:
        if not api('/v1/capabilities').get('runtime'):
            return None, 'Gateway has no direct Orchestration connection'
        info = api('/v1/manager/status')
        if info.get('state_error') or info.get('reachable') is False or info.get('guard',{}).get('level') == 'critical':
            return None, 'Controller reports an unavailable or guarded rig'
    except (OSError, ValueError, TypeError, AttributeError):
        return None, 'Orchestration unavailable. Check the authenticated controller connection.'
    return 'rig', ''


def dispatch(kind, argv, share, *, confirm=False, cpu_kind=None, job=None, timeout=1800, needs=None):
    mode = preference()
    if mode == 'local' and cpu_kind:
        raise ValueError('Fleet payload requires a remote preference')
    worker, reason = (None, '') if mode == 'local' else admission(share, kind, cpu_kind)
    decision = plan(mode, worker is not None, confirmed=confirm)
    if decision in ('ask','blocked') or (decision == 'local' and cpu_kind):
        print(reason, file=sys.stderr)
        if decision == 'ask' and not cpu_kind:
            print('Choose retry, cancel, or approve a one-time local fallback with --allow-local-once.', file=sys.stderr)
        else:
            print('Remote execution required. No local work started.', file=sys.stderr)
        return 3
    if decision == 'local':
        if reason:
            print(reason, file=sys.stderr)
        print('Execution: local', flush=True)
        return subprocess.run([sys.executable, *argv[1:]] if argv[0]=='@python' else argv,
                              cwd=ROOT if kind in ('tests','build') else None, timeout=timeout).returncode
    # Group equivalent requests while one is in flight. A later completed run can be repeated.
    request = json.dumps([str(share), kind, cpu_kind, argv, needs], separators=(',', ':'))
    prefix = 'gateway-' + hashlib.sha256(request.encode()).hexdigest()[:20] + '-'
    generated = job is None
    job = job or prefix + uuid.uuid4().hex[:16]
    if not re.fullmatch('[a-zA-Z0-9_-]{1,80}', job):
        raise ValueError('Invalid job ID')
    print('Execution:', worker, 'Job:', job, flush=True)
    if worker == 'cpu':
        payload = json.loads(argv[0])
        if not isinstance(payload,dict) or len(argv)!=1:
            raise ValueError('Expected one JSON payload for the existing CPU worker kind')
        state = api('/v1/fleet/jobs', {'id':job,'kind':cpu_kind,'payload':payload})
        print(json.dumps({k:state.get(k) for k in ('id','node','state')}))
        return 0
    # Only one dispatch for this id. Ambiguous POSTs require reconciliation.
    existing = api('/v1/manager/runs')['runs']
    if generated:
        for row in existing:
            if (row['run'].startswith(prefix)
                    and row.get('state') not in ('finished', 'failed', 'cancelled', 'canceled')):
                print('Already submitted. Check status for', row['run'], file=sys.stderr)
                return 4
    if any(x['run']==job for x in existing) or (share/(job+'.result.json')).exists():
        print('Already submitted. Check status for', job, file=sys.stderr)
        return 4
    spec = dict(kind=kind, share=str(share), id=job, argv=argv, timeout=timeout)
    if kind in ('tests','build'):
        spec['sha256'] = snapshot(ROOT, share/(job+'.tar'))
        print('Source SHA-256:',spec['sha256'],flush=True)
    code = Path(__file__).with_name('job_worker.py').read_text(encoding='utf-8')
    api('/v1/manager/runs', dict(run=job, owner=job, argv=['python3','-I','-c',code,json.dumps(spec)],
        cwd=None,env={},resume_argv=None,auto_resume=False,needs=needs or [],note='Gateway '+kind))
    print('Submitted. Check --status',job,flush=True)
    return 0


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--share', type=Path, default=job_share())
    cli.add_argument('--allow-local-once',action='store_true')
    cli.add_argument('--cpu-kind',help='Existing CPU worker kind; pass a single JSON payload')
    cli.add_argument('--job')
    cli.add_argument('--status')
    cli.add_argument('--timeout',type=int,default=1800)
    cli.add_argument('--gpu-mib',type=int,action='append',default=[])
    cli.add_argument('kind',choices=KINDS,nargs='?')
    cli.add_argument('command',nargs=argparse.REMAINDER)
    a=cli.parse_args()
    if a.status:
        if not re.fullmatch('[a-zA-Z0-9_-]{1,80}', a.status):cli.error('Invalid job ID')
        if a.cpu_kind:
            state=api('/v1/fleet/jobs/'+a.status)
            print(json.dumps({k:state.get(k) for k in ('id','node','state','result')}))
            return {'completed': 0, 'failed': 1, 'cancelled': 1}.get(state.get('state'), 2)
        else:
            path=a.share/(a.status+'.result.json')
            if path.is_file():
                state=json.loads(path.read_text())
                print(json.dumps(state,indent=2))
                return {'passed': 0, 'failed': 1}.get(state.get('state'), 2)
            else:
                rows=[r for r in api('/v1/manager/runs')['runs'] if r['run']==a.status]
                print(rows[0]['state'] if rows else 'No receipt yet. Reconcile before retrying.')
                return 2
        return 0
    if not a.kind or not a.command or a.timeout<1 or any(n<=0 for n in a.gpu_mib):
        cli.error('Specify a workload and command with valid resource limits')
    if a.cpu_kind and a.gpu_mib:cli.error('GPU work cannot use a CPU worker')
    return dispatch(a.kind,a.command,a.share,confirm=a.allow_local_once,cpu_kind=a.cpu_kind,
                    job=a.job,timeout=a.timeout,needs=[dict(card_mb=n,count=1) for n in a.gpu_mib])


if __name__=='__main__':
    try:
        sys.exit(main())
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        sys.exit(f'Execution stopped ({type(exc).__name__}). Check job status before retrying.')
