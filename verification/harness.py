"""Drive the real workbench through its public loopback HTTP API.

Same launch/request conventions as ``examples/desk_walk.py``, but manifests
are supplied by the caller.  No module of ``reelcrossing`` is imported.
"""

from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


class Service:
    def __init__(self, url):
        self.url = url

    @classmethod
    @contextmanager
    def launch(cls, database):
        process = subprocess.Popen(
            [sys.executable, '-m', 'reelcrossing', '--port', '0',
             '--database', str(database)],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            line = process.stdout.readline().strip()
            if not line.startswith('卷渡 http://127.0.0.1:'):
                detail = process.stderr.read() if process.stderr else ''
                raise RuntimeError('workbench did not start: ' + line + detail)
            yield cls(line.split(' ', 1)[1].removesuffix('/reel/'))
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            process.stdout.close()
            if process.stderr:
                process.stderr.close()

    def attempt(self, path, data=None):
        """Return ``(status, payload)``; never raises for HTTP status."""
        request = Request(self.url + path) if data is None else Request(
            self.url + path, data=json.dumps(data).encode(),
            headers={'Content-Type': 'application/json'})
        try:
            with urlopen(request, timeout=10) as response:
                body = response.read()
                if response.headers.get_content_type() == 'application/json':
                    payload = json.loads(body)
                else:
                    payload = body
                return response.status, payload
        except HTTPError as error:
            raw = error.read()
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = raw
            return error.code, payload

    def request(self, path, data=None, status=200):
        code, payload = self.attempt(path, data)
        if code != status:
            raise AssertionError({'path': path, 'expected': status,
                                  'observed': code, 'payload': _brief(payload)})
        return payload


def _brief(payload):
    if isinstance(payload, bytes):
        return payload[:200]
    if isinstance(payload, dict):
        return {key: payload[key] for key in ('code', 'message') if key in payload}
    return payload


def run_case(manifest, item):
    """Import, queue, assign, settle and probe download for one item."""
    with TemporaryDirectory(prefix='reel-verify-') as tmp:
        with Service.launch(Path(tmp) / 'desk.sqlite3') as desk:
            _, view = desk.attempt('/reel/api/runs', manifest)
            if not isinstance(view, dict) or view.get('id') is None:
                return {'stage': 'import', 'status': view}
            run = view['id']
            code, queued = desk.attempt(f'/reel/api/runs/{run}/queue', {'item': item})
            if code != 200:
                return {'stage': 'queue', 'status': queued, 'run': run}
            key = queued['result']['recall']
            code, offer = desk.attempt(f'/reel/api/runs/{run}/recalls/{key}/offers')
            if code != 200:
                return {'stage': 'offer', 'status': offer, 'run': run, 'recall': key}
            chosen = next((row for row in offer['candidates'] if not row['blocked']), None)
            if chosen is None:
                return {'stage': 'offer', 'code': 'no_candidate', 'run': run,
                        'recall': key, 'candidates': offer['candidates']}
            code, assigned = desk.attempt(
                f'/reel/api/runs/{run}/recalls/{key}/assign',
                {'drive': chosen['drive'], 'revision': offer['revision']})
            if code != 200:
                return {'stage': 'assign', 'code': code, 'payload': _brief(assigned),
                        'run': run, 'recall': key}
            code, ticked = desk.attempt(f'/reel/api/runs/{run}/tick', {})
            if code != 200:
                return {'stage': 'tick', 'code': code, 'payload': _brief(ticked),
                        'run': run, 'recall': key}
            _, workspace = desk.attempt(f'/reel/api/runs/{run}')
            state = next(row for row in workspace['recalls'] if row['id'] == key)
            download_code, download = desk.attempt(
                f'/reel/api/runs/{run}/recalls/{key}/bytes')
            drive_row = next(row for row in workspace['drives']
                             if row['id'] == chosen['drive'])
            return {'stage': 'settled', 'run': run, 'recall': key,
                    'drive': chosen['drive'], 'plan': chosen['plan'],
                    'state': state, 'failure': state['failure'],
                    'download_status': download_code,
                    'download': download if download_code == 200 else None,
                    'drive_row': drive_row, 'staging': workspace['staging'],
                    'refusal': download if download_code != 200 else None}
