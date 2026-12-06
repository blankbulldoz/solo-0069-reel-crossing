DDL = '''
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, capacity INTEGER NOT NULL,
    tick INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0,
    arm_mode INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reels (
    run TEXT NOT NULL REFERENCES runs(id), id TEXT NOT NULL,
    capacity INTEGER NOT NULL, image BLOB NOT NULL, faults TEXT NOT NULL,
    stock TEXT NOT NULL DEFAULT 'available' CHECK (stock IN ('available','isolated')),
    PRIMARY KEY (run,id)
);
CREATE TABLE IF NOT EXISTS drives (
    run TEXT NOT NULL REFERENCES runs(id), id TEXT NOT NULL,
    load INTEGER NOT NULL, unload INTEGER NOT NULL, forward INTEGER NOT NULL,
    reverse INTEGER NOT NULL, read_rate INTEGER NOT NULL,
    reel TEXT, head INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run,id), UNIQUE (run,reel), FOREIGN KEY (run,reel) REFERENCES reels(run,id)
);
CREATE TABLE IF NOT EXISTS items (
    run TEXT NOT NULL, id TEXT NOT NULL, reel TEXT NOT NULL, start INTEGER NOT NULL,
    size INTEGER NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY (run,id), FOREIGN KEY (run,reel) REFERENCES reels(run,id)
);
CREATE TABLE IF NOT EXISTS recalls (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL, item TEXT NOT NULL,
    priority INTEGER NOT NULL, deadline INTEGER, created INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued','running','ready','failed','released','cancelled')),
    finished INTEGER, failure TEXT, drive TEXT, route TEXT,
    UNIQUE(run,id), FOREIGN KEY (run,item) REFERENCES items(run,id),
    FOREIGN KEY (run,drive) REFERENCES drives(run,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_recall ON recalls(run,item)
    WHERE state IN ('queued','running','ready');
CREATE TABLE IF NOT EXISTS tasks (
    run TEXT NOT NULL, drive TEXT NOT NULL, recall INTEGER, target TEXT,
    until INTEGER NOT NULL, plan TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'recall' CHECK (kind IN ('recall','eject','arm','tape')),
    PRIMARY KEY (run,drive), UNIQUE (run,recall), UNIQUE (run,target),
    FOREIGN KEY (run,drive) REFERENCES drives(run,id),
    FOREIGN KEY (run,target) REFERENCES reels(run,id),
    FOREIGN KEY (run,recall) REFERENCES recalls(run,id)
);
CREATE INDEX IF NOT EXISTS tasks_due ON tasks(run,until,drive);
CREATE TABLE IF NOT EXISTS arm_moves (
    run TEXT NOT NULL REFERENCES runs(id),
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('unload','load')),
    drive TEXT NOT NULL, reel TEXT NOT NULL,
    recalls TEXT NOT NULL DEFAULT '[]',
    priority INTEGER NOT NULL DEFAULT 2, deadline INTEGER,
    status TEXT NOT NULL CHECK (status IN ('waiting','running','done')),
    created INTEGER NOT NULL, start_tick INTEGER, until INTEGER,
    PRIMARY KEY (run,seq),
    FOREIGN KEY (run,drive) REFERENCES drives(run,id),
    FOREIGN KEY (run,reel) REFERENCES reels(run,id)
);
CREATE INDEX IF NOT EXISTS arm_moves_queue ON arm_moves(run,status,seq);
CREATE TABLE IF NOT EXISTS staging (
    run TEXT NOT NULL, recall INTEGER NOT NULL, bytes INTEGER NOT NULL, body BLOB,
    PRIMARY KEY (run,recall), FOREIGN KEY (run,recall) REFERENCES recalls(run,id)
);
CREATE TABLE IF NOT EXISTS journal (
    seq INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id),
    tick INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS journal_run ON journal(run,seq);
'''


def migrate(db):
    """Add columns introduced after the baseline schema to older databases."""
    existing = {}
    for table in ('runs', 'recalls', 'tasks'):
        existing[table] = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
    if 'arm_mode' not in existing['runs']:
        db.execute('ALTER TABLE runs ADD COLUMN arm_mode INTEGER NOT NULL DEFAULT 0')
    if 'drive' not in existing['recalls']:
        db.execute('ALTER TABLE recalls ADD COLUMN drive TEXT')
    if 'route' not in existing['recalls']:
        db.execute('ALTER TABLE recalls ADD COLUMN route TEXT')
    if 'kind' not in existing['tasks']:
        db.execute("ALTER TABLE tasks ADD COLUMN kind TEXT NOT NULL DEFAULT 'recall'")
