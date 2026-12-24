import os
from datetime import datetime

from flask import Flask
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db
from .config import load_config

csrf = CSRFProtect()

MIN_SECRET_KEY_LENGTH = 32

CSP = (
    "default-src 'self'; img-src 'self' https://i.ytimg.com; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


def create_app(test_config=None, instance_path=None):
    app = Flask(__name__, instance_relative_config=True, instance_path=instance_path)
    app.config.update(load_config())
    if test_config:
        app.config.update(test_config)

    # Anyone who knows or guesses the key can forge a logged-in session cookie
    if len(app.config["SECRET_KEY"] or "") < MIN_SECRET_KEY_LENGTH:
        raise RuntimeError(
            f"SECRET_KEY must be a random string of at least {MIN_SECRET_KEY_LENGTH} characters."
            " Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\""
        )

    os.makedirs(app.instance_path, exist_ok=True)
    if not app.config.get("DATABASE"):
        app.config["DATABASE"] = os.path.join(app.instance_path, "tracks.db")

    if app.config["TRUST_PROXY"]:
        n = app.config["TRUST_PROXY"]
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n, x_prefix=n)

    csrf.init_app(app)
    db.init_app(app)

    from . import admin, auth, tracks

    app.register_blueprint(auth.bp)
    app.register_blueprint(tracks.bp)
    app.register_blueprint(admin.bp)

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        # same-origin, not no-referrer: Flask-WTF rejects HTTPS form posts that
        # carry no same-origin Referer
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if resp.mimetype == "text/html":
            resp.headers.setdefault("Content-Security-Policy", CSP)
        if app.config.get("SESSION_COOKIE_SECURE"):
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    @app.context_processor
    def brand():
        # Accept the subtitle with or without its own surrounding parentheses
        subtitle = (app.config.get("FROOGLEPLAY_SUBTITLE") or "").strip()
        if subtitle.startswith("(") and subtitle.endswith(")"):
            subtitle = subtitle[1:-1].strip()
        return {"brand_subtitle": subtitle}

    @app.template_filter("filesize")
    def filesize(num):
        if num < 1024:
            return f"{num} B"
        for unit in ("KB", "MB"):
            num /= 1024
            if num < 1024:
                return f"{num:.1f} {unit}"
        return f"{num / 1024:.1f} GB"

    @app.template_filter("datetime")
    def format_datetime(value):
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M")

    return app
