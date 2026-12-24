import base64
import hashlib
import io
import tarfile

import pytest
from werkzeug.security import generate_password_hash

from app import create_app, fetch_ffmpeg

ENV = {
    "SECRET_KEY": "env-secret-" + "k" * 32,
    "FROOGLEPLAY_USERNAME": "envuser",
    "FROOGLEPLAY_PASSWORD_HASH": generate_password_hash("envpw"),
}


@pytest.fixture
def env_app(monkeypatch, tmp_path):
    """App configured purely from environment variables, as in Docker."""
    monkeypatch.delenv("DATABASE", raising=False)

    def make(**env):
        for key, value in {**ENV, **env}.items():
            monkeypatch.setenv(key, value)
        return create_app(instance_path=str(tmp_path / "instance"))
    return make


def test_config_from_env(env_app, tmp_path):
    app = env_app(FROOGLEPLAY_SECURE_COOKIES="yes")
    assert app.config["DATABASE"] == str(tmp_path / "instance" / "tracks.db")
    assert (tmp_path / "instance" / "tracks.db").exists()
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["TRUST_PROXY"] == 0
    # CSRF is on outside the test config, so log in the way a browser does
    client = app.test_client()
    form = client.get("/login").get_data(as_text=True)
    token = form.split('name="csrf_token" value="')[1].split('"')[0]
    resp = client.post("/login", data={"username": "envuser", "password": "envpw", "csrf_token": token})
    assert resp.status_code == 302


@pytest.mark.parametrize("value", ["", "0", "no", "false"])
def test_secure_cookies_off(env_app, value):
    assert env_app(FROOGLEPLAY_SECURE_COOKIES=value).config["SESSION_COOKIE_SECURE"] is False


def test_trust_proxy(env_app):
    assert env_app(FROOGLEPLAY_TRUST_PROXY="").config["TRUST_PROXY"] == 0
    app = env_app(FROOGLEPLAY_TRUST_PROXY="1")
    app.add_url_rule("/ip", view_func=lambda: __import__("flask").request.remote_addr)
    resp = app.test_client().get("/ip", headers={"X-Forwarded-For": "10.1.2.3"})
    assert resp.data == b"10.1.2.3"


@pytest.mark.parametrize("value", ["(Jason's Music)", "Jason's Music"])
def test_brand_subtitle(app, client, value):
    app.config["FROOGLEPLAY_SUBTITLE"] = value
    page = client.get("/login").get_data(as_text=True)
    assert "(Jason&#39;s Music)</span>" in page and "((" not in page


def test_no_brand_subtitle(client):
    assert b"brand-subtitle" not in client.get("/login").data


def test_security_headers(client):
    resp = client.get("/login")
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["Referrer-Policy"] == "same-origin"
    assert "frame-ancestors 'none'" in resp.headers["Content-Security-Policy"]
    assert "Strict-Transport-Security" not in resp.headers
    assert "Content-Security-Policy" not in client.get("/static/app.js").headers


def test_hsts_with_secure_cookies(app, client):
    app.config["SESSION_COOKIE_SECURE"] = True
    assert client.get("/login").headers["Strict-Transport-Security"] == "max-age=31536000"


@pytest.fixture
def package(monkeypatch, tmp_path):
    """Serve a tiny npm tarball in place of the real ones; returns its sha512."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        member = tarfile.TarInfo("package/a.js")
        member.size = 5
        tar.addfile(member, io.BytesIO(b"hello"))
    data = buffer.getvalue()
    monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout: io.BytesIO(data))
    monkeypatch.setattr(fetch_ffmpeg, "DEST", tmp_path / "ffmpeg")
    return base64.b64encode(hashlib.sha512(data).digest()).decode()


def test_fetch_ffmpeg(monkeypatch, tmp_path, package):
    monkeypatch.setattr(fetch_ffmpeg, "PACKAGES", {"https://x": (package, {"package/a.js": "b.js"})})
    fetch_ffmpeg.main()
    assert (tmp_path / "ffmpeg" / "b.js").read_text() == "hello"


def test_fetch_ffmpeg_checks_hash(monkeypatch, tmp_path, package):
    monkeypatch.setattr(fetch_ffmpeg, "PACKAGES", {"https://x": ("bad", {"package/a.js": "b.js"})})
    with pytest.raises(SystemExit, match="Checksum mismatch"):
        fetch_ffmpeg.main()
    assert not (tmp_path / "ffmpeg" / "b.js").exists()
