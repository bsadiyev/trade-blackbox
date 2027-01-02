"""`app.db`: what is about the service only (D61, D65). Trade data stays in the trader's folder.

SQLite from the standard library, one connection behind a lock: the site is one process. The schema
version is `PRAGMA user_version`; every change is a new step in `STEPS`, never an edit of an
old one.
Tokens and codes are stored as SHA-256 hashes, the second-factor secret encrypted (`Box`).
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

STEPS = [
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        email TEXT NOT NULL UNIQUE,
        pw_hash TEXT NOT NULL,
        created_ms INTEGER NOT NULL,
        confirmed_ms INTEGER,
        totp_secret BLOB,
        totp_pending BLOB,
        totp_last INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_ms INTEGER NOT NULL,
        seen_ms INTEGER NOT NULL,
        expires_ms INTEGER NOT NULL,
        keep INTEGER NOT NULL,
        device TEXT NOT NULL
    );
    CREATE INDEX sessions_user ON sessions(user_id);
    CREATE TABLE links (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        data TEXT,
        expires_ms INTEGER NOT NULL,
        used_ms INTEGER
    );
    CREATE TABLE tickets (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        keep INTEGER NOT NULL,
        device TEXT NOT NULL,
        expires_ms INTEGER NOT NULL,
        tries INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE recovery (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        code_hash TEXT NOT NULL,
        used_ms INTEGER,
        PRIMARY KEY (user_id, code_hash)
    );
    CREATE TABLE devices (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        device TEXT NOT NULL,
        seen_ms INTEGER NOT NULL,
        PRIMARY KEY (user_id, device)
    );
    """,
    # stage H4 part A (D70): the notice before a key, and what the site knows of a connected key.
    # The key itself is never here: the supervisor keeps it, sealed, in a folder of its own.
    """
    CREATE TABLE notices (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        version INTEGER NOT NULL,
        confirmed_ms INTEGER NOT NULL,
        PRIMARY KEY (user_id, version)
    );
    CREATE TABLE api_keys (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        env TEXT NOT NULL,
        masked TEXT NOT NULL,
        added_ms INTEGER NOT NULL
    );
    """,
    # the small beta (H5a, D112): a blocked account; the waiting list for a place on a full server
    """
    ALTER TABLE users ADD COLUMN blocked_ms INTEGER;
    CREATE TABLE waitlist (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        joined_ms INTEGER NOT NULL,
        invited_ms INTEGER
    );
    """,
    # what traders write to the operator, and a request to delete everything (H5a, D113)
    """
    ALTER TABLE users ADD COLUMN deletion_ms INTEGER;
    CREATE TABLE feedback (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        sent_ms INTEGER NOT NULL,
        text TEXT NOT NULL
    );
    CREATE INDEX feedback_user ON feedback(user_id);
    """,
    # interruptions of the recording a trader was told of by mail (D132); a day after it is over a
    # row goes
    """
    CREATE TABLE interruptions (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        down_ms INTEGER NOT NULL,
        told_ms INTEGER NOT NULL,
        refused INTEGER NOT NULL DEFAULT 0,
        back_ms INTEGER
    );
    CREATE INDEX interruptions_user ON interruptions(user_id);
    """,
    # the highest account number ever given: SQLite gives the number of a deleted last account
    # again, and folders are named by it
    """
    CREATE TABLE ids (last INTEGER NOT NULL);
    INSERT INTO ids SELECT COALESCE(MAX(id), 0) FROM users;
    """,
    # a key on its way to the supervisor (D190): noted before it is handed over, gone once both
    # sides agree. It outlives the account on purpose: the key of a deleted one is taken back too
    """
    CREATE TABLE key_changes (user_id INTEGER PRIMARY KEY, since_ms INTEGER NOT NULL);
    """,
    # a beta by invitation (D211): what the operator sets while the site runs, and the invitations,
    # which outlive a key. by_operator = 0: an account that had a key. mailed_ms: the mail went out
    """
    CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE invitations (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        invited_ms INTEGER NOT NULL,
        mailed_ms INTEGER,
        by_operator INTEGER NOT NULL
    );
    INSERT INTO invitations SELECT user_id, added_ms, NULL, 0 FROM api_keys;
    """,
]

# Run at every start: what 0.4.27 and older wrote, should the site have gone back to one of them for
# a while. They know invitations only as `waitlist.invited_ms`, and not that the beta is by
# invitation.
CATCH_UP = """
    INSERT OR REPLACE INTO invitations
        SELECT user_id, invited_ms, invited_ms, 1 FROM waitlist WHERE invited_ms IS NOT NULL
        AND user_id NOT IN (SELECT user_id FROM invitations WHERE by_operator = 1);
    INSERT OR IGNORE INTO invitations
        SELECT user_id, added_ms, NULL, 0 FROM api_keys
        WHERE EXISTS (SELECT 1 FROM settings WHERE name = 'invite_only' AND value = 'on');
"""


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.execute("PRAGMA foreign_keys = ON")
        if str(path) != ":memory:":
            self.db.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def _migrate(self) -> None:
        with self.tx() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            for number, step in enumerate(STEPS[version:], start=version + 1):
                _script(db, step)
                db.execute(f"PRAGMA user_version = {number}")
            _script(db, CATCH_UP)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """One transaction; nested calls join the outer one."""
        with self.lock:
            if self.db.in_transaction:
                yield self.db
                return
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:  # a full disk may have ended it already
                    self.db.execute("ROLLBACK")
                raise

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        with self.lock:
            return self.db.execute(sql, args).fetchone()

    def all(self, sql: str, *args) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def close(self) -> None:
        with self.lock:
            self.db.close()


def _script(db: sqlite3.Connection, script: str) -> None:
    """`executescript` would commit the open transaction: run the statements one by one."""
    for statement in script.split(";"):
        if statement.strip():
            db.execute(statement)
