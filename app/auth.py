import functools
import hmac
import secrets
import threading
import time
from urllib.parse import urlsplit

from flask import (
    Blueprint, g, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from . import users

bp = Blueprint("auth", __name__)

MAX_FAILURES = 5
LOCKOUT_SECONDS = 300
MIN_PASSWORD_LENGTH = 8

# Checked when there's no such user, so that takes as long as a wrong password
# and response times don't reveal which usernames exist
_NO_USER_HASH = generate_password_hash(secrets.token_hex(16))

# Per-process failed-login tracker: ip -> [timestamps]
_failures = {}
_failures_lock = threading.Lock()


def _recent_failures(ip, now):
    with _failures_lock:
        attempts = [t for t in _failures.get(ip, []) if now - t < LOCKOUT_SECONDS]
        _failures[ip] = attempts
        return len(attempts)


def _record_failure(ip, now):
    with _failures_lock:
        _failures.setdefault(ip, []).append(now)


def _safe_next(target):
    # Only allow local paths, never "//host" or absolute URLs. Control characters
    # are refused because browsers strip them, turning "/<TAB>/host" into "//host".
    if (
        target and target.startswith("/") and not target.startswith(("//", "/\\"))
        and not any(c < " " or c == "\x7f" for c in target)
    ):
        return target
    return url_for("tracks.index")


@bp.before_app_request
def load_user():
    """Set g.user from the session, unless the account or its password has changed since."""
    g.user = None
    if request.endpoint != "static" and "user_id" in session:
        user = users.get(session["user_id"])
        if user and hmac.compare_digest(user["session_key"], session["session_key"]):
            g.user = user


def _log_in(user):
    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["session_key"] = user["session_key"]


def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if g.user:
            return view(*args, **kwargs)
        if request.headers.get("HX-Request"):
            # This request is for part of a page, so come back to the page it was made from
            page = urlsplit(request.headers.get("HX-Current-URL", ""))
            login_url = url_for("auth.login", next=page.path or None)
            return "", 401, {"HX-Redirect": login_url}
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))

    return wrapped


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = session.pop("login_error", None)
    if request.method == "POST":
        ip = request.remote_addr or "unknown"
        now = time.monotonic()
        if _recent_failures(ip, now) >= MAX_FAILURES:
            error = "Too many failed attempts. Try again in a few minutes."
        else:
            user = users.find(request.form.get("username", ""))
            known_hash = user["password_hash"] if user else None
            pw_ok = check_password_hash(known_hash or _NO_USER_HASH, request.form.get("password", ""))
            if known_hash and pw_ok:
                _log_in(user)
                return redirect(_safe_next(request.args.get("next")))
            _record_failure(ip, now)
            error = "Invalid username or password."
        # Post/Redirect/Get: refreshing the page shouldn't resubmit the form
        session["login_error"] = error
        return redirect(request.full_path.rstrip("?"))
    return render_template("login.html", error=error), 401 if error else 200


def _new_password_error():
    """What's wrong with the new password in the submitted form, if anything."""
    password = request.form.get("password", "")
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    if password != request.form.get("repeat"):
        return "The new passwords don't match."
    return None


@bp.route("/password", methods=["GET", "POST"])
@login_required
def change_password():
    error, changed = None, False
    if request.method == "POST":
        # Same limit as logging in, so a borrowed session can't be used to guess
        ip = request.remote_addr or "unknown"
        now = time.monotonic()
        if _recent_failures(ip, now) >= MAX_FAILURES:
            error = "Too many failed attempts. Try again in a few minutes."
        elif not check_password_hash(g.user["password_hash"], request.form.get("current", "")):
            _record_failure(ip, now)
            error = "That isn't your current password."
        else:
            error = _new_password_error()
        if not error:
            user = users.set_password(g.user["id"], request.form["password"])
            # Keeps this session alive. Not _log_in(), which would also replace the
            # CSRF token that the page behind the dialog is still using.
            session["session_key"] = user["session_key"]
            changed = True
    return render_template(
        "partials/_password_dialog.html", error=error, changed=changed, min_length=MIN_PASSWORD_LENGTH,
    )


@bp.route("/welcome/<token>", methods=["GET", "POST"])
def welcome(token):
    """Where a link from `python -m app.users` leads: choose a password, then log in."""
    user = users.find_invite(token)
    if user is None:
        return render_template("welcome.html", user=None), 404
    error = None
    if request.method == "POST":
        error = _new_password_error()
        if not error:
            _log_in(users.set_password(user["id"], request.form["password"]))
            return redirect(url_for("tracks.index"))
    return render_template("welcome.html", user=user, error=error, min_length=MIN_PASSWORD_LENGTH)


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
