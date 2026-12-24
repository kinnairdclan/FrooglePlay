import sys

import pytest

from app import create_app, users, youtube

USERNAME = "admin"
PASSWORD = "s3cret"
VIDEO = "jNQXAC9IVRw"
WATCH_URL = f"https://www.youtube.com/watch?v={VIDEO}"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("no network in tests")
    monkeypatch.setattr("urllib.request.urlopen", refuse)
    monkeypatch.setattr(youtube, "YT_DLP", ["false"])


@pytest.fixture(autouse=True)
def no_past_failures(monkeypatch):
    monkeypatch.setattr("app.auth._failures", {})  # login throttling, shared by the process


@pytest.fixture
def app(tmp_path):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-" + "k" * 32,
        "DATABASE": str(tmp_path / "tracks.db"),
        "WTF_CSRF_ENABLED": False,
    })
    with app.app_context():
        users.set_password(users.insert(USERNAME), PASSWORD)
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def auth_client(client):
    resp = client.post("/login", data={"username": USERNAME, "password": PASSWORD})
    assert resp.status_code == 302
    return client


@pytest.fixture
def track(auth_client):
    """A saved track, always with ID 1."""
    resp = auth_client.post("/tracks", data={"url": WATCH_URL, "format": "mp3", "bitrate": "192"})
    assert resp.status_code == 200 and b'id="track-1"' in resp.data
    return 1


@pytest.fixture
def fake_yt_dlp(monkeypatch, tmp_path):
    """Replace yt-dlp with a script: `probe` runs for the lookup, `stream` for the audio."""
    def install(probe="", stream=""):
        script = tmp_path / "yt_dlp.py"
        script.write_text(
            "import json, sys, time\n"
            "if '--dump-single-json' in sys.argv:\n"
            f"    {probe or 'print(json.dumps({}))'}\n"
            "else:\n"
            f"    info = json.load(sys.stdin); {stream or 'pass'}\n"
        )
        monkeypatch.setattr(youtube, "YT_DLP", [sys.executable, str(script)])
    return install
