import sqlite3

from flask import current_app, g

# Columns that databases from earlier versions lack
MIGRATIONS = [
    ("user_id", "INTEGER REFERENCES users (id)"),  # from when there was a single login
    ("size", "INTEGER"),
    ("custom_title", "TEXT NOT NULL DEFAULT ''"),
    ("artist", "TEXT NOT NULL DEFAULT ''"),
    ("album", "TEXT NOT NULL DEFAULT ''"),
    ("genre", "TEXT NOT NULL DEFAULT ''"),
]

USERS = """
CREATE TABLE users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash  TEXT,           -- NULL until they've used their first link
    is_admin       INTEGER NOT NULL DEFAULT 0,
    session_key    TEXT NOT NULL,  -- replaced with the password, ending old sessions
    invite_hash    TEXT UNIQUE,    -- SHA-256 of their unused set-password link's token
    invite_expires TEXT
)
"""

TRACKS = """
CREATE TABLE IF NOT EXISTS tracks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER REFERENCES users (id),
    url           TEXT NOT NULL,
    title         TEXT NOT NULL,  -- YouTube's
    custom_title  TEXT NOT NULL DEFAULT '',  -- used instead of it, if set
    thumbnail_url TEXT NOT NULL,
    format        TEXT NOT NULL,
    bitrate       INTEGER NOT NULL,
    artist        TEXT NOT NULL DEFAULT '',  -- these three are optional tags for the file
    album         TEXT NOT NULL DEFAULT '',
    genre         TEXT NOT NULL DEFAULT '',
    size          INTEGER,  -- bytes of the last converted file; NULL until downloaded
    created_at    TEXT NOT NULL
)
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def _columns(db, table):
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}


def init_app(app):
    app.teardown_appcontext(close_db)
    with app.app_context():
        db = get_db()
        # Every gunicorn worker runs this at startup; the lock lets one do the work
        db.execute("BEGIN IMMEDIATE")
        db.execute(TRACKS)
        columns = _columns(db, "tracks")
        for name, decl in MIGRATIONS:
            if name not in columns:
                db.execute(f"ALTER TABLE tracks ADD COLUMN {name} {decl}")
        if not _columns(db, "users"):
            db.execute(USERS)
            _import_env_login(app.config)
        elif "is_admin" not in _columns(db, "users"):
            db.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE users SET is_admin = 1 WHERE id = (SELECT MIN(id) FROM users)")
        db.commit()


def _import_env_login(config):
    """Turn the single login that used to live in .env into the first account."""
    from . import users

    username, password_hash = config["FROOGLEPLAY_USERNAME"], config["FROOGLEPLAY_PASSWORD_HASH"]
    if username and password_hash:
        users.insert(username, password_hash)
