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
    size INTEGER NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY (run,id), FOREIGN KEY (run,reel) REFERENCES reels(run,id)
);
CREATE TABLE IF NOT EXISTS item_parts (
    run TEXT NOT NULL, item TEXT NOT NULL, ordinal INTEGER NOT NULL,
    reel TEXT NOT NULL, start INTEGER NOT NULL, size INTEGER NOT NULL,
    PRIMARY KEY (run,item,ordinal),
    FOREIGN KEY (run,item) REFERENCES items(run,id),
    FOREIGN KEY (run,reel) REFERENCES reels(run,id)
);
CREATE TABLE IF NOT EXISTS writes (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL, item TEXT NOT NULL,
    size INTEGER NOT NULL, digest TEXT NOT NULL, content BLOB NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued','running','committed','failed','aborted')),
    finished INTEGER, failure TEXT,
    UNIQUE(run,id), UNIQUE(run,item)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_write ON writes(run)
    WHERE state IN ('queued','running');
CREATE TABLE IF NOT EXISTS write_parts (
    run TEXT NOT NULL, write_id INTEGER NOT NULL, ordinal INTEGER NOT NULL,
    reel TEXT NOT NULL, start INTEGER NOT NULL, size INTEGER NOT NULL,
    offset INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'planned' CHECK (state IN ('planned','written')),
    PRIMARY KEY (run,write_id,ordinal),
    FOREIGN KEY (run,write_id) REFERENCES writes(run,id),
    FOREIGN KEY (run,reel) REFERENCES reels(run,id)
);
CREATE INDEX IF NOT EXISTS write_parts_reel ON write_parts(run,reel);
CREATE TABLE IF NOT EXISTS recalls (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL, item TEXT NOT NULL,
    priority INTEGER NOT NULL, deadline INTEGER, created INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued','running','ready','failed','released','cancelled')),
    finished INTEGER, failure TEXT,
    UNIQUE(run,id), FOREIGN KEY (run,item) REFERENCES items(run,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_recall ON recalls(run,item)
    WHERE state IN ('queued','running','ready');
CREATE TABLE IF NOT EXISTS tasks (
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
CREATE INDEX IF NOT EXISTS tasks_due ON tasks(run,until,drive);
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
