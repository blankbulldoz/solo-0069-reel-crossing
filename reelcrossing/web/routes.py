import re
from urllib.parse import urlsplit

from ..demo import manifest
from ..errors import Rejected


PREFIX = '/reel/api'
RUN = r'/runs/([a-f0-9]{32})'
RECALL = r'/recalls/([1-9][0-9]{0,17})'
BATCH = r'/range-batches/([1-9][0-9]{0,17})'
ENTRY = r'/entries/([0-9]{1,3})'
LABEL = r'/([A-Za-z0-9][A-Za-z0-9._-]{0,31})'


def route(handler):
    path = urlsplit(handler.path).path
    verb, app = handler.command, handler.server.app
    if verb == 'GET' and not path.startswith(PREFIX + '/'):
        return handler.static(path)
    if not path.startswith(PREFIX + '/'):
        raise Rejected('path', '找不到页面或接口', 404)
    path = path[len(PREFIX):]
    if path == '/sample' and verb == 'GET':
        return handler.json(manifest())
    if path == '/runs':
        if verb == 'GET':
            return handler.json(app.runs())
        if verb == 'POST':
            return handler.json(app.open(handler.body()), 201)
    if verb == 'GET':
        if match := re.fullmatch(RUN, path):
            return handler.json(app.view(match.group(1)))
        if match := re.fullmatch(RUN + RECALL + '/(offers|bytes)', path):
            rid, key, action = match.group(1), int(match.group(2)), match.group(3)
            if action == 'offers':
                return handler.json(app.offers(rid, key))
            name, data = app.download(rid, key)
            return handler.respond(data, 'application/octet-stream', filename=name + '.bin')
        if match := re.fullmatch(RUN + BATCH + '/plan', path):
            return handler.json(app.batch_plan(match.group(1), int(match.group(2))))
        if match := re.fullmatch(RUN + BATCH + ENTRY + '/bytes', path):
            name, data = app.download_range(match.group(1), int(match.group(2)), int(match.group(3)))
            return handler.respond(data, 'application/octet-stream',
                                   filename=f'{name}-{match.group(2)}-{match.group(3)}.bin')
    if verb == 'POST':
        if match := re.fullmatch(RUN + '/(queue|ranges|tick)', path):
            return handler.json(app.command(match.group(1), match.group(2), handler.body()))
        if match := re.fullmatch(RUN + RECALL + '/(assign|cancel|release)', path):
            return handler.json(app.command(match.group(1), match.group(3), handler.body(), int(match.group(2))))
        if match := re.fullmatch(RUN + BATCH + '/(assign|cancel|release)', path):
            action = {'assign': 'range_assign', 'cancel': 'range_cancel',
                      'release': 'range_release'}[match.group(3)]
            return handler.json(app.command(match.group(1), action, handler.body(), int(match.group(2))))
        if match := re.fullmatch(RUN + '/drives' + LABEL + '/eject', path):
            return handler.json(app.command(match.group(1), 'eject', handler.body(), match.group(2)))
        if match := re.fullmatch(RUN + '/reels' + LABEL + '/(isolate|return)', path):
            return handler.json(app.command(match.group(1), match.group(3), handler.body(), match.group(2)))
    raise Rejected('path', '找不到页面或接口', 404)
