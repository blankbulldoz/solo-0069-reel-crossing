import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .errors import Rejected
from .schema import DDL, MIGRATIONS


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(DDL)
            self._migrate(db)

    @staticmethod
    def _migrate(db):
        columns = {row[1] for row in db.execute('PRAGMA table_info(items)')}
        if 'blocks' not in columns:
            for statement in MIGRATIONS:
                try:
                    db.execute(statement)
                except sqlite3.OperationalError as error:
                    if 'duplicate column name' not in str(error):
                        raise
            db.commit()

    @contextmanager
    def transaction(self, write=False):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            if write:
                db.execute('BEGIN IMMEDIATE')
            else:
                db.execute('BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()


def run_row(db, run):
    row = db.execute('SELECT * FROM runs WHERE id=?', (run,)).fetchone()
    if row is None:
        raise Rejected('run_missing', '未找到演练', 404)
    return row
