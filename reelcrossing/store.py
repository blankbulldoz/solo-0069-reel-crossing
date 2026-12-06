import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .errors import Rejected
from .schema import DDL


def _migrate(db):
    columns = {row[1] for row in db.execute('PRAGMA table_info(tasks)')}
    if columns and 'kind' not in columns:
        db.executescript('''
CREATE TABLE tasks_new (
    run TEXT NOT NULL, drive TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'recall' CHECK (kind IN ('recall','write','eject')),
    recall INTEGER, write_id INTEGER, target TEXT,
    until INTEGER NOT NULL, plan TEXT NOT NULL,
    PRIMARY KEY (run,drive), UNIQUE (run,recall), UNIQUE (run,write_id),
    FOREIGN KEY (run,drive) REFERENCES drives(run,id),
    FOREIGN KEY (run,target) REFERENCES reels(run,id),
    FOREIGN KEY (run,recall) REFERENCES recalls(run,id),
    FOREIGN KEY (run,write_id) REFERENCES writes(run,id)
);
INSERT INTO tasks_new(run,drive,kind,recall,target,until,plan)
SELECT run,drive,
       CASE WHEN recall IS NULL THEN 'eject' ELSE 'recall' END,
       recall,target,until,plan FROM tasks;
DROP TABLE tasks;
ALTER TABLE tasks_new RENAME TO tasks;
CREATE INDEX tasks_due ON tasks(run,until,drive);
''')


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(DDL)
            _migrate(db)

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
