DDL = '''
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, capacity INTEGER NOT NULL,
    tick INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0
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
    size INTEGER NOT NULL, digest TEXT NOT NULL, blocks TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (run,id), FOREIGN KEY (run,reel) REFERENCES reels(run,id)
);
CREATE TABLE IF NOT EXISTS recalls (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL, item TEXT NOT NULL,
    priority INTEGER NOT NULL, deadline INTEGER, created INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued','running','ready','failed','released','cancelled')),
    finished INTEGER, failure TEXT,
    UNIQUE(run,id), FOREIGN KEY (run,item) REFERENCES items(run,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_recall ON recalls(run,item)
    WHERE state IN ('queued','running','ready');
CREATE TABLE IF NOT EXISTS range_batches (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL, reel TEXT NOT NULL, drive TEXT NOT NULL,
    budget INTEGER NOT NULL, created INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued','running','ready','failed','released','cancelled')),
    finished INTEGER,
    UNIQUE(run,id),
    FOREIGN KEY (run,reel) REFERENCES reels(run,id),
    FOREIGN KEY (run,drive) REFERENCES drives(run,id)
);
CREATE TABLE IF NOT EXISTS batch_entries (
    run TEXT NOT NULL, batch INTEGER NOT NULL, seq INTEGER NOT NULL,
    item TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('blocked','pending','ready','failed')),
    failure TEXT, body BLOB,
    PRIMARY KEY (run,batch,seq),
    FOREIGN KEY (run,batch) REFERENCES range_batches(run,id),
    FOREIGN KEY (run,item) REFERENCES items(run,id)
);
CREATE TABLE IF NOT EXISTS tasks (
    run TEXT NOT NULL, drive TEXT NOT NULL, recall INTEGER, target TEXT,
    until INTEGER NOT NULL, plan TEXT NOT NULL, batch INTEGER,
    PRIMARY KEY (run,drive), UNIQUE (run,recall), UNIQUE (run,target), UNIQUE (run,batch),
    FOREIGN KEY (run,drive) REFERENCES drives(run,id),
    FOREIGN KEY (run,target) REFERENCES reels(run,id),
    FOREIGN KEY (run,recall) REFERENCES recalls(run,id),
    FOREIGN KEY (run,batch) REFERENCES range_batches(run,id)
);
CREATE INDEX IF NOT EXISTS tasks_due ON tasks(run,until,drive);
CREATE TABLE IF NOT EXISTS staging (
    run TEXT NOT NULL, recall INTEGER, batch INTEGER, bytes INTEGER NOT NULL, body BLOB,
    UNIQUE(run,recall), UNIQUE(run,batch),
    FOREIGN KEY (run,recall) REFERENCES recalls(run,id),
    FOREIGN KEY (run,batch) REFERENCES range_batches(run,id)
);
CREATE TABLE IF NOT EXISTS journal (
    seq INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id),
    tick INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS journal_run ON journal(run,seq);
'''

MIGRATIONS = (
    "ALTER TABLE items ADD COLUMN blocks TEXT NOT NULL DEFAULT '[]'",
    '''CREATE TABLE IF NOT EXISTS range_batches (
        id INTEGER PRIMARY KEY, run TEXT NOT NULL, reel TEXT NOT NULL, drive TEXT NOT NULL,
        budget INTEGER NOT NULL, created INTEGER NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('queued','running','ready','failed','released','cancelled')),
        finished INTEGER, UNIQUE(run,id),
        FOREIGN KEY (run,reel) REFERENCES reels(run,id),
        FOREIGN KEY (run,drive) REFERENCES drives(run,id)
    )''',
    '''CREATE TABLE IF NOT EXISTS batch_entries (
        run TEXT NOT NULL, batch INTEGER NOT NULL, seq INTEGER NOT NULL,
        item TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('blocked','pending','ready','failed')),
        failure TEXT, body BLOB, PRIMARY KEY (run,batch,seq),
        FOREIGN KEY (run,batch) REFERENCES range_batches(run,id),
        FOREIGN KEY (run,item) REFERENCES items(run,id)
    )''',
    'ALTER TABLE tasks ADD COLUMN batch INTEGER',
    '''CREATE TABLE IF NOT EXISTS staging_new (
        run TEXT NOT NULL, recall INTEGER, batch INTEGER, bytes INTEGER NOT NULL, body BLOB,
        UNIQUE(run,recall), UNIQUE(run,batch),
        FOREIGN KEY (run,recall) REFERENCES recalls(run,id),
        FOREIGN KEY (run,batch) REFERENCES range_batches(run,id)
    )''',
    'INSERT INTO staging_new(run,recall,bytes,body) SELECT run,recall,bytes,body FROM staging',
    'DROP TABLE staging',
    'ALTER TABLE staging_new RENAME TO staging',
)
