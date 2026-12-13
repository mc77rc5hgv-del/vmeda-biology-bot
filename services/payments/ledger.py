"""Separate owner-volume billing journal. Never opens stats.json or the learning DB."""
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .contracts import PaymentMismatch


class BillingLedger:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.backup_info = self.backup() if Path(path).is_file() else None
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
            CREATE TABLE IF NOT EXISTS orders (
              id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, request_key TEXT NOT NULL,
              tier_id INTEGER NOT NULL, subject TEXT, amount_minor INTEGER NOT NULL,
              proof TEXT NOT NULL, source TEXT NOT NULL, username TEXT,
              created REAL NOT NULL, updated REAL NOT NULL, state TEXT NOT NULL,
              provider_id TEXT UNIQUE, url TEXT, reason TEXT,
              net_minor INTEGER, fee_minor INTEGER, charge_id TEXT, checked REAL DEFAULT 0,
              UNIQUE(user_id, request_key));
            CREATE INDEX IF NOT EXISTS billing_pending ON orders(state, checked);
            CREATE INDEX IF NOT EXISTS billing_charges ON orders(charge_id) WHERE charge_id IS NOT NULL;
            CREATE TABLE IF NOT EXISTS events (
              id INTEGER PRIMARY KEY, order_id TEXT NOT NULL, at REAL NOT NULL,
              state TEXT NOT NULL, details TEXT NOT NULL);
            ''')

            # Additive migration: the verified backup above retains every original row.
            columns = {row['name'] for row in db.execute('PRAGMA table_info(orders)')}
            if 'kind' not in columns:
                db.execute("ALTER TABLE orders ADD COLUMN kind TEXT NOT NULL DEFAULT 'subscription'")

        os.chmod(self.path, 0o600)

    def backup(self):
        source = Path(self.path).resolve()
        folder = source.parent / 'billing_backups'
        folder.mkdir(mode=0o700, exist_ok=True)
        target = folder / f'billing-{time.time_ns()}.sqlite3'
        with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=10) as old:
            if old.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('Billing integrity check failed')
            with sqlite3.connect(target) as new:
                old.backup(new)
                if new.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise RuntimeError('Billing backup integrity check failed')
                for table in ('orders', 'events'):
                    query = 'SELECT * FROM orders ORDER BY id' if table == 'orders' else 'SELECT * FROM events ORDER BY id'
                    if old.execute(query).fetchall() != new.execute(query).fetchall():
                        raise RuntimeError('Billing backup data verification failed')
                count = new.execute('SELECT count(*) FROM orders').fetchone()[0]
        os.chmod(target, 0o600)
        return {'verified': True, 'orders': count, 'path': str(target)}

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, order_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
            return dict(row) if row else None

    def by_provider(self, provider_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM orders WHERE provider_id=?', (provider_id,)).fetchone()
            return dict(row) if row else None

    def existing(self, user_id, request_key):
        with self.connect() as db:
            row = db.execute('SELECT * FROM orders WHERE user_id=? AND request_key=?', (user_id, request_key)).fetchone()
            return dict(row) if row else None

    def create(self, row):
        now = time.time()
        with self.connect() as db:
            db.execute('INSERT INTO orders(id,user_id,request_key,tier_id,subject,amount_minor,proof,source,username,created,updated,state,kind) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       tuple(row[k] for k in ('id', 'user_id', 'request_key', 'tier_id', 'subject', 'amount_minor', 'proof', 'source', 'username')) + (now, now, 'creating', row.get('kind', 'subscription')))
            db.execute('INSERT INTO events(order_id,at,state,details) VALUES(?,?,?,?)', (row['id'], now, 'creating', '{}'))
        return self.get(row['id'])

    def update(self, order_id, state, *, resolve_review=False, **values):
        if not set(values) <= {'provider_id', 'url', 'reason', 'net_minor', 'fee_minor', 'charge_id', 'checked'}:
            raise ValueError('Immutable quote cannot change')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            now = time.time()
            old = db.execute('SELECT state, provider_id, charge_id FROM orders WHERE id=?', (order_id,)).fetchone()
            if not old:
                raise ValueError('Unknown order')
            for identity in ('provider_id', 'charge_id'):
                if identity in values and old[identity] is not None and old[identity] != values[identity]:
                    raise PaymentMismatch('Stored payment identity cannot change')
            # A callback / poll can never downgrade a durable settled receipt.
            if old['state'] in ('applied', 'resolved_keep') and state != old['state']:
                return
            if old['state'] == 'review' and state != 'review' and not (resolve_review and state in ('applied', 'resolved_keep')):
                return
            if old['state'] == 'confirmed' and state not in ('confirmed', 'applied', 'review', 'resolved_keep'):
                return
            if (charge := values.get('charge_id')) and db.execute(
                'SELECT 1 FROM orders WHERE charge_id=? AND id<>? LIMIT 1', (charge, order_id),
            ).fetchone():
                raise PaymentMismatch('Charge already belongs to another order')
            sets = ','.join(f'{key}=?' for key in values)
            db.execute('UPDATE orders SET state=?,updated=?' + (',' + sets if sets else '') + ' WHERE id=?',  # noqa: S608 - column names strictly allowlisted above
                       (state, now, *values.values(), order_id))
            if old['state'] != state:
                db.execute('INSERT INTO events(order_id,at,state,details) VALUES(?,?,?,?)',
                           (order_id, now, state, json.dumps(values, ensure_ascii=False)))

    def pending(self, limit=50):
        with self.connect() as db:
            # Keep failed/cancelled orders recoverable: delayed bank settlements are possible.
            return [dict(row) for row in db.execute('SELECT * FROM orders WHERE provider_id IS NOT NULL AND state NOT IN ("applied","review","resolved_keep") AND checked < ? - CASE WHEN created > ? - 3600 THEN 15 WHEN created > ? - 86400 THEN 300 ELSE 3600 END ORDER BY checked LIMIT ?',
                                                    (time.time(), time.time(), time.time(), limit))]

    def has_unbound_order(self):
        with self.connect() as db:
            return bool(db.execute('''
                SELECT 1 FROM orders WHERE provider_id IS NULL
                  AND state IN ('creating', 'creation_unknown', 'creation_closed') LIMIT 1
            ''').fetchone())

    def uncertain_creation(self, user_id, *, newer_than=None, manual=False):
        with self.connect() as db:
            if newer_than is None:
                query = 'SELECT 1 FROM orders WHERE user_id=? AND (kind="manual")=? AND state IN ("creating","creation_unknown") LIMIT 1'
                params = (user_id, manual)
            else:
                # A live creation always blocks. An old attempt that never stored a
                # provider id or checkout URL must not disable every future tariff
                # for this user forever; the original row and its events remain.
                query = '''SELECT 1 FROM orders WHERE user_id=? AND (kind="manual")=? AND
                           (state="creating" OR (state="creation_unknown" AND
                            (updated>=? OR provider_id IS NOT NULL OR url IS NOT NULL))) LIMIT 1'''
                params = (user_id, manual, newer_than)
            return db.execute(query, params).fetchone() is not None

    def manual_history(self, admin_id, limit=30, offset=0):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM orders WHERE user_id=? AND kind='manual' ORDER BY created DESC LIMIT ? OFFSET ?",
                (admin_id, limit, offset),
            )]

    def manual_notices(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('''
                SELECT * FROM orders AS o
                WHERE o.kind='manual' AND o.state IN ('applied', 'failed', 'cancelled')
                  AND NOT EXISTS (SELECT 1 FROM events AS e
                                  WHERE e.order_id=o.id AND e.state='manual_notice_' || o.state)
                ORDER BY o.updated LIMIT 10
            ''')]

    def record_event(self, order_id, state, details):
        with self.connect() as db:
            db.execute('INSERT INTO events(order_id,at,state,details) VALUES(?,?,?,?)',
                       (order_id, time.time(), state, json.dumps(details, ensure_ascii=False)))

    def events(self, order_id):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM events WHERE order_id=? ORDER BY id', (order_id,))]

    def recover_interrupted_creation(self):
        with self.connect() as db:
            ids = [row[0] for row in db.execute('SELECT id FROM orders WHERE state="creating"')]
        for order_id in ids:
            self.update(order_id, 'creation_unknown', reason='Создание было прервано. Требуется сверка с codeePay.')

    def history(self, user_id=None, limit=50, offset=0):
        with self.connect() as db:
            where = ' WHERE user_id=?' if user_id is not None else ''
            params = (user_id,) if user_id is not None else ()
            query = 'SELECT * FROM orders WHERE user_id=? ORDER BY created DESC LIMIT ? OFFSET ?' if where else 'SELECT * FROM orders ORDER BY created DESC LIMIT ? OFFSET ?'
            return [dict(row) for row in db.execute(query, (*params, limit, offset))]

    def summary(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('''SELECT strftime('%Y-%m', created+10800, 'unixepoch') AS month,
                      kind, state, count(*) AS count, sum(amount_minor) AS amount_minor,
                      sum(net_minor) AS net_minor, sum(fee_minor) AS fee_minor
                      FROM orders GROUP BY month,kind,state ORDER BY month DESC,kind,state''')]

    def paid_for_interval(self, start: float, end: float):
        """One verified payment per order, dated by its first durable paid event.

        Creation time and later review/resolution events must not move or duplicate
        a payment across daily reports.
        """
        if end <= start:
            raise ValueError('Invalid payment report interval')
        with self.connect() as db:
            return [dict(row) for row in db.execute('''
                WITH first_paid AS (
                    SELECT order_id, MIN(at) AS paid_at FROM events
                    WHERE state IN ('confirmed', 'applied', 'review', 'resolved_keep')
                    GROUP BY order_id
                )
                SELECT o.id, o.user_id, o.username, o.kind, o.tier_id, o.subject,
                       o.amount_minor, o.net_minor, o.fee_minor, o.state, p.paid_at
                FROM first_paid AS p JOIN orders AS o ON o.id = p.order_id
                WHERE p.paid_at >= ? AND p.paid_at < ? AND o.charge_id IS NOT NULL
                  AND o.state IN ('confirmed', 'applied', 'review', 'resolved_keep')
                ORDER BY p.paid_at, o.id
            ''', (start, end))]

    @staticmethod
    def public(row):
        return {'kind': row.get('kind', 'subscription'), **{key: row[key] for key in ('id', 'tier_id', 'subject', 'amount_minor', 'source', 'created', 'state', 'reason', 'net_minor', 'fee_minor', 'url')}}
