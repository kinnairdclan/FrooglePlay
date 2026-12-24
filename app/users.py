"""User accounts, and the command that manages them.

Usage: python -m app.users add <name>      create an account, print its set-password link
       python -m app.users reset <name>    print a new link for a forgotten password
       python -m app.users remove <name>   delete an account and its tracks
       python -m app.users list
"""
import argparse
import hashlib
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone

from flask import current_app, has_request_context, request
from werkzeug.security import generate_password_hash

from .db import get_db

INVITE_LIFETIME = timedelta(days=7)
USERNAME = re.compile(r"[A-Za-z0-9._@+-]{1,64}")


def _hash_token(token):
    # Only the hash is stored, so a leaked database holds no usable links. The
    # tokens are long and random, so a fast hash is enough.
    return hashlib.sha256(token.encode()).hexdigest()


def get(user_id):
    return get_db().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def find(username):
    return get_db().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def insert(username, password_hash=None):
    """Add an account; the caller commits. The first one is the admin."""
    db = get_db()
    user_id = db.execute(
        "INSERT INTO users (username, password_hash, session_key, is_admin)"
        " VALUES (?, ?, ?, NOT EXISTS (SELECT 1 FROM users WHERE is_admin))",
        (username, password_hash, secrets.token_hex(16)),
    ).lastrowid
    # Tracks from before there were accounts go to whoever is first
    db.execute("UPDATE tracks SET user_id = ? WHERE user_id IS NULL", (user_id,))
    return user_id


def add(username):
    """insert() for a name someone typed; raises ValueError if it can't be used."""
    if not USERNAME.fullmatch(username):
        raise ValueError("Usernames can use letters, digits and . _ @ + - (64 at most).")
    if find(username):
        raise ValueError(f"{username} already exists.")
    return insert(username)


def delete(user_id):
    db = get_db()
    db.execute("DELETE FROM tracks WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    db.commit()


def with_track_counts():
    return get_db().execute(
        "SELECT users.*, COUNT(tracks.id) AS tracks FROM users"
        " LEFT JOIN tracks ON tracks.user_id = users.id GROUP BY users.id ORDER BY username"
    ).fetchall()


def _base_url():
    base = current_app.config["PUBLIC_BASE_URL"]
    if not base:
        # On the Users page, the address the admin is using; the command can only guess
        base = request.host_url if has_request_context() else "http://localhost:8002"
    return base.rstrip("/")


def create_invite(user_id):
    """A new set-password link for the account, replacing any unused one."""
    token = secrets.token_urlsafe(24)
    expires = datetime.now(timezone.utc) + INVITE_LIFETIME
    db = get_db()
    db.execute(
        "UPDATE users SET invite_hash = ?, invite_expires = ? WHERE id = ?",
        (_hash_token(token), expires.isoformat(), user_id),
    )
    db.commit()
    return f"{_base_url()}/welcome/{token}"


def find_invite(token):
    """The account an unused, unexpired link belongs to, or None."""
    row = get_db().execute(
        "SELECT * FROM users WHERE invite_hash = ?", (_hash_token(token),)
    ).fetchone()
    if row and datetime.fromisoformat(row["invite_expires"]) > datetime.now(timezone.utc):
        return row
    return None


def set_password(user_id, password):
    """Set the password, use up the link and end the account's existing sessions."""
    db = get_db()
    db.execute(
        "UPDATE users SET password_hash = ?, session_key = ?, invite_hash = NULL,"
        " invite_expires = NULL WHERE id = ?",
        (generate_password_hash(password), secrets.token_hex(16), user_id),
    )
    db.commit()
    return get(user_id)


# ---- command line ----------------------------------------------------------

def _print_link(username, url):
    print(f"Send {username} this link to set their password."
          f" It works once and expires in {INVITE_LIFETIME.days} days:\n{url}")


def _add(username):
    try:
        user_id = add(username)
    except ValueError as err:
        sys.exit(f"{err} (To give an existing user a new link, use reset.)")
    _print_link(username, create_invite(user_id))


def _existing(username):
    return find(username) or sys.exit(f"No such user: {username}")


def _reset(username):
    user = _existing(username)
    _print_link(user["username"], create_invite(user["id"]))


def _remove(username):
    user = _existing(username)
    count = next(row["tracks"] for row in with_track_counts() if row["id"] == user["id"])
    if input(f"Delete {user['username']} and their {count} track(s)? [y/N] ").strip().lower() != "y":
        sys.exit("Nothing deleted")
    delete(user["id"])
    print(f"Deleted {user['username']}")


def _list():
    for user in with_track_counts():
        print(user["username"] + ("  (admin)" if user["is_admin"] else "") + ("" if user["password_hash"] else "  (hasn't set a password yet)"))


def main(argv=None, app=None):
    parser = argparse.ArgumentParser(prog="python -m app.users")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("add", "create an account and print its set-password link"),
                       ("reset", "print a new set-password link"),
                       ("remove", "delete an account and its tracks")):
        commands.add_parser(name, help=text).add_argument("username")
    commands.add_parser("list", help="show all accounts")
    args = parser.parse_args(argv)

    from . import create_app

    with (app or create_app()).app_context():
        if args.command == "list":
            _list()
        else:
            {"add": _add, "reset": _reset, "remove": _remove}[args.command](args.username)


if __name__ == "__main__":
    main()
