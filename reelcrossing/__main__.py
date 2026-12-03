import argparse
from pathlib import Path

from .application import Workbench
from .store import Store
from .web.http import DeskServer


def main():
    parser = argparse.ArgumentParser(description='卷渡磁带取回工作台')
    parser.add_argument('--port', type=int, default=8769, help='环回 HTTP 端口，0 表示自动分配')
    parser.add_argument('--database', type=Path, default=Path('.reelcrossing/desk.sqlite3'), help='演练数据库路径')
    options = parser.parse_args()
    with DeskServer(options.port, Workbench(Store(options.database))) as server:
        print(f'卷渡 http://127.0.0.1:{server.server_port}/reel/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
