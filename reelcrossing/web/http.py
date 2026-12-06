import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..errors import Rejected
from .routes import route


ASSETS = Path(__file__).with_name('assets')
TYPES = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
         '.js': 'text/javascript; charset=utf-8'}


class DeskServer(ThreadingHTTPServer):
    def __init__(self, port, app):
        super().__init__(('127.0.0.1', port), Handler)
        self.app = app


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_route()

    def do_POST(self):
        self.handle_route()

    def handle_route(self):
        try:
            host = self.headers.get('Host', '')
            port = self.server.server_port
            allowed_hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
            if port == 80:
                allowed_hosts.update(('127.0.0.1', 'localhost'))
            if host not in allowed_hosts or urlsplit(self.path).netloc:
                raise Rejected('host', '工作台仅接受环回地址', 403)
            origin = self.headers.get('Origin')
            if self.command == 'POST' and origin and origin != f'http://{host}':
                raise Rejected('origin', '操作须来自工作台同一来源', 403)
            route(self)
        except Rejected as error:
            payload = {'code': error.code, 'message': str(error)}
            if error.evidence is not None:
                payload['evidence'] = error.evidence
            self.json(payload, error.status)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            logging.exception('工作台处理请求失败')
            self.json({'code': 'internal', 'message': '工作台无法处理本次请求'}, 500)

    def query_start(self):
        values = parse_qs(urlsplit(self.path).query).get('start', [])
        if not values:
            return None
        raw = values[0]
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 12:
            raise Rejected('promise_start', '承诺起始刻应为整数刻')
        return int(raw)

    def body(self):
        if self.headers.get_content_type() != 'application/json':
            raise Rejected('content_type', '请求须以 JSON 提交', 415)
        raw = self.headers.get('Content-Length', '')
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
            raise Rejected('body_size', '缺少有效的请求长度')
        length = int(raw)
        if not 0 < length <= 2097152:
            raise Rejected('body_size', '请求须小于等于 2 MiB', 413)
        try:
            return json.loads(self.rfile.read(length).decode('utf-8'))
        except (ValueError, RecursionError):
            raise Rejected('json', '无法读取 JSON 请求') from None

    def static(self, path):
        name = 'index.html' if path in ('/', '/reel/') else path.removeprefix('/reel/static/')
        if '/' in name or Path(name).suffix not in TYPES or not (ASSETS / name).is_file():
            raise Rejected('path', '找不到页面或接口', 404)
        self.respond((ASSETS / name).read_bytes(), TYPES[Path(name).suffix])

    def respond(self, data, content_type, status=200, filename=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        if filename is not None:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def json(self, value, status=200):
        self.respond(json.dumps(value, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8', status)
