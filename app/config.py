import os
from datetime import timedelta


def _bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_config():
    """Build the Flask config dict from environment variables."""
    return {
        "SECRET_KEY": os.environ.get("SECRET_KEY"),
        # The single login from before there were accounts; imported once (see db.py)
        "FROOGLEPLAY_USERNAME": os.environ.get("FROOGLEPLAY_USERNAME"),
        "FROOGLEPLAY_PASSWORD_HASH": os.environ.get("FROOGLEPLAY_PASSWORD_HASH"),
        # Optional text shown in parentheses after the name in the header
        "FROOGLEPLAY_SUBTITLE": os.environ.get("FROOGLEPLAY_SUBTITLE", ""),
        # Where people reach the app; used to build set-password links
        "PUBLIC_BASE_URL": os.environ.get("PUBLIC_BASE_URL") or None,
        "DATABASE": os.environ.get("DATABASE"),  # defaults to <instance>/tracks.db
        # Number of reverse proxies in front of the app (0 = trust no X-Forwarded-* headers)
        "TRUST_PROXY": int(os.environ.get("FROOGLEPLAY_TRUST_PROXY") or 0),
        # Cookies ignore ports, so the default name would clash with FroogleDrive's
        # when both run on one host, each logging the other out
        "SESSION_COOKIE_NAME": "froogleplay_session",
        "SESSION_COOKIE_SECURE": _bool("FROOGLEPLAY_SECURE_COOKIES"),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "PERMANENT_SESSION_LIFETIME": timedelta(days=7),
        # Renewed by the track list instead (see tracks.py). If every response sent the
        # cookie, a slow one started before a password change would bring back the old
        # session, logging the user out
        "SESSION_REFRESH_EACH_REQUEST": False,
        "WTF_CSRF_TIME_LIMIT": None,  # token lives as long as the session
    }
