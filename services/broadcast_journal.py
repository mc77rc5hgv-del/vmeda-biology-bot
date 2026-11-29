"""Durable delivery checkpoints for confirmed interactive campaigns."""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class Journal:
    def __init__(self, directory):
        self.path = Path(directory) / 'broadcast.sqlite3'
        with self.connect() as db:
            db.execute('PRAGMA journal_mode = WAL')
            db.executescript("""
                CREATE TABLE IF NOT EXISTS campaign (
                    token TEXT PRIMARY KEY, owner INTEGER NOT NULL,
                    created INTEGER NOT NULL, draft TEXT NOT NULL,
                    finished INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS recipient (
                    token TEXT NOT NULL REFERENCES campaign(token),
                    user_id INTEGER NOT NULL,
                    stage INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL DEFAULT 'pending',
                    PRIMARY KEY (token, user_id)
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, token, owner, draft, recipients):
        with self.connect() as db:
            db.execute('INSERT INTO campaign (token, owner, created, draft) VALUES (?, ?, ?, ?)',
                       (token, owner, int(time.time()), draft))
            db.executemany('INSERT INTO recipient (token, user_id) VALUES (?, ?)',
                           ((token, user_id) for user_id in recipients))

    def checkpoint(self, token, user_id, stage, state):
        with self.connect() as db:
            db.execute('UPDATE recipient SET stage = ?, state = ? WHERE token = ? AND user_id = ?',
                       (stage, state, token, user_id))

    def recipients(self, token, *, resume=False):
        with self.connect() as db:
            if resume:
                db.execute("UPDATE recipient SET state = 'uncertain' WHERE token = ? AND state = 'in_flight'", (token,))
            return db.execute(
                "SELECT user_id, stage FROM recipient WHERE token = ? AND state IN ('pending', 'temporary') ORDER BY user_id",
                (token,),
            ).fetchall()

    def finish(self, token):
        with self.connect() as db:
            return bool(db.execute('UPDATE campaign SET finished = 1 WHERE token = ? AND finished = 0', (token,)).rowcount)

    def campaign(self, token, owner):
        with self.connect() as db:
            return db.execute('SELECT * FROM campaign WHERE token = ? AND owner = ?', (token, owner)).fetchone()

    def latest(self, owner):
        with self.connect() as db:
            return db.execute('SELECT token, created FROM campaign WHERE owner = ? ORDER BY rowid DESC LIMIT 8',
                              (owner,)).fetchall()

    def counts(self, token):
        with self.connect() as db:
            return dict(db.execute('SELECT state, COUNT(*) FROM recipient WHERE token = ? GROUP BY state', (token,)).fetchall())
