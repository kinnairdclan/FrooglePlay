import sqlite3
from datetime import timedelta

import pytest
from conftest import PASSWORD, USERNAME, WATCH_URL
from werkzeug.security import generate_password_hash

from app import create_app, users

OLD_TRACKS = """
CREATE TABLE tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL, title TEXT NOT NULL,
    thumbnail_url TEXT NOT NULL, format TEXT NOT NULL, bitrate INTEGER NOT NULL, created_at TEXT NOT NULL
);
INSERT INTO tracks VALUES (7, 'https://x', 'Old song', 'https://t', 'mp3', 192, '2026-12-22T00:00:00+00:00');
"""


@pytest.fixture
def cli(app, capsys):
    def run(*args):
        users.main(args, app)
        return capsys.readouterr().out
    return run


@pytest.fixture
def invite(cli):
    """Run a command that prints a link; returns the link's path."""
    return lambda *args: "/welcome/" + cli(*args).strip().rsplit("/welcome/", 1)[1]


def login(client, username, password):
    client.post("/login", data={"username": username, "password": password})
    return client.get("/tracks").status_code == 200


def choose(client, link, password="longenough", repeat=None):
    return client.post(link, data={"password": password, "repeat": repeat or password})


def test_invite_flow(app, invite):
    link = invite("add", "alice")
    client = app.test_client()
    assert not login(client, "alice", "")  # no password yet, so no way in
    page = client.get(link).get_data(as_text=True)
    assert 'value="alice"' in page and "autofocus" in page
    assert choose(client, link).headers["Location"] == "/"
    assert "alice" in client.get("/tracks").get_data(as_text=True)  # logged straight in
    # Once only, and the password works from now on, whatever the username's case
    assert client.get(link).status_code == 404 and choose(client, link, "different1").status_code == 404
    assert login(app.test_client(), "ALICE", "longenough")


@pytest.mark.parametrize("password, repeat, message", [
    ("short", "short", "at least 8"), ("longenough", "different", "match"),
])
def test_bad_new_password(app, invite, password, repeat, message):
    link = invite("add", "alice")
    client = app.test_client()
    assert message in choose(client, link, password, repeat).get_data(as_text=True)
    assert client.get(link).status_code == 200  # the link is still good


def test_expired_and_unknown_links(client, invite, monkeypatch):
    assert client.get("/welcome/nonsense").status_code == 404
    monkeypatch.setattr(users, "INVITE_LIFETIME", timedelta(seconds=-1))
    resp = client.get(invite("add", "alice"))
    assert resp.status_code == 404 and b"doesn't work" in resp.data


def test_reset_ends_sessions(app, auth_client, invite):
    old_link, link = invite("reset", USERNAME), invite("reset", USERNAME.upper())
    other = app.test_client()
    assert other.get(old_link).status_code == 404  # replaced by the newer one
    assert auth_client.get("/tracks").status_code == 200  # nothing changes until it's used
    choose(other, link)
    assert other.get("/tracks").status_code == 200
    assert auth_client.get("/tracks").status_code == 302
    assert not login(app.test_client(), USERNAME, PASSWORD)


def change(client, current=PASSWORD, password="brandnew1", repeat=None):
    return client.post("/password", data={
        "current": current, "password": password, "repeat": repeat or password}).get_data(as_text=True)


def test_change_password(app, auth_client):
    other = app.test_client()
    assert login(other, USERNAME, PASSWORD)
    assert 'autocomplete="current-password"' in auth_client.get("/password").get_data(as_text=True)
    assert "Password changed" in change(auth_client)
    assert auth_client.get("/tracks").status_code == 200  # this session carries on
    assert other.get("/tracks").status_code == 302  # others end
    assert not login(app.test_client(), USERNAME, PASSWORD)
    assert login(app.test_client(), USERNAME, "brandnew1")


def test_only_the_track_list_renews_the_session(auth_client, track, fake_yt_dlp):
    """A slow download's response must not overwrite the cookie a password change sets."""
    fake_yt_dlp(stream="print('audio', end='')")
    assert "Set-Cookie" not in auth_client.get("/tracks/1/source").headers
    assert "Expires=" in auth_client.get("/tracks").headers["Set-Cookie"]


@pytest.mark.parametrize("args, message", [
    ({"current": "wrong"}, "your current password"),
    ({"password": "short"}, "at least 8"),
    ({"repeat": "different"}, "match"),
])
def test_change_password_refused(app, auth_client, args, message):
    assert message in change(auth_client, **args)
    assert login(app.test_client(), USERNAME, PASSWORD)


def test_change_password_throttled(auth_client):
    for _ in range(5):
        change(auth_client, current="wrong")
    assert "Too many" in change(auth_client)


def test_tracks_are_private(app, auth_client, track, invite):
    alice = app.test_client()
    choose(alice, invite("add", "alice"))
    assert b'id="track-1"' not in alice.get("/tracks").data
    form = {"url": WATCH_URL, "format": "ogg", "bitrate": "64"}
    assert alice.get("/tracks/1/edit").status_code == 404
    assert alice.put("/tracks/1", data=form).status_code == 404
    assert alice.get("/tracks/1/source").status_code == 404
    assert alice.put("/tracks/1/size", data={"size": "5"}).status_code == 404
    alice.delete("/tracks/1")
    page = auth_client.get("/tracks").get_data(as_text=True)
    assert 'id="track-1"' in page and 'data-format="mp3"' in page

    alice.post("/tracks", data=form)
    assert b'id="track-2"' in alice.get("/tracks").data
    assert b'id="track-2"' not in auth_client.get("/tracks").data


def test_remove(auth_client, track, cli, app, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    with pytest.raises(SystemExit, match="Nothing deleted"):
        cli("remove", USERNAME)
    assert auth_client.get("/tracks").status_code == 200

    monkeypatch.setattr("builtins.input", lambda prompt: "y" if "1 track" in prompt else "")
    assert "Deleted admin" in cli("remove", USERNAME)
    assert auth_client.get("/tracks").status_code == 302
    assert not login(app.test_client(), USERNAME, PASSWORD)
    with sqlite3.connect(app.config["DATABASE"]) as db:
        assert db.execute("SELECT COUNT(*) FROM tracks").fetchone() == (0,)


def test_cli_errors(cli):
    with pytest.raises(SystemExit, match="Usernames can use"):
        cli("add", "a b")
    with pytest.raises(SystemExit, match="already exists"):
        cli("add", "Admin")
    with pytest.raises(SystemExit, match="No such user"):
        cli("reset", "nobody")


def test_cli_list_and_base_url(app, cli):
    app.config["PUBLIC_BASE_URL"] = "https://play.example.com/"
    assert "\nhttps://play.example.com/welcome/" in cli("add", "alice")
    assert cli("list").splitlines() == ["admin  (admin)", "alice  (hasn't set a password yet)"]


def old_app(tmp_path, **login):
    path = str(tmp_path / "old.db")
    with sqlite3.connect(path) as db:
        db.executescript(OLD_TRACKS)
    return lambda: create_app({"SECRET_KEY": "k" * 32, "DATABASE": path, "WTF_CSRF_ENABLED": False,
                               **{f"FROOGLEPLAY_{k}": v for k, v in login.items()}})


def test_upgrade_imports_env_login_once(tmp_path, monkeypatch):
    make = old_app(tmp_path, USERNAME="jason", PASSWORD_HASH=generate_password_hash("envpw"))
    client = make().test_client()
    assert login(client, "jason", "envpw")
    assert b"Old song" in client.get("/tracks").data

    # Later starts ignore the settings, so a removed account stays removed
    app = make()
    assert client.get("/tracks").status_code == 200
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    users.main(["remove", "jason"], app)
    assert not login(make().test_client(), "jason", "envpw")


def test_upgrade_without_env_login(tmp_path, capsys):
    """The old tracks wait for the first account instead."""
    app = old_app(tmp_path, USERNAME=None, PASSWORD_HASH=None)()
    users.main(["add", "jason"], app)
    client = app.test_client()
    choose(client, "/welcome/" + capsys.readouterr().out.strip().rsplit("/", 1)[1])
    assert b"Old song" in client.get("/tracks").data


def test_users_page_is_for_the_admin(app, auth_client, invite):
    alice = app.test_client()
    choose(alice, invite("add", "alice"))
    for method, url in (("GET", "/users"), ("GET", "/users/new"), ("POST", "/users"), ("DELETE", "/users/1")):
        assert app.test_client().open(url, method=method).status_code == 302
        assert alice.open(url, method=method, data={"username": "eve"}).status_code == 403
    assert b'href="/users"' not in alice.get("/tracks").data
    assert b'href="/users"' in auth_client.get("/tracks").data
    assert b"eve" not in auth_client.get("/users").data


def test_admin_creates_user(app, auth_client):
    assert b"New user" in auth_client.get("/users/new").data
    page = auth_client.post("/users", data={"username": " alice "}).get_data(as_text=True)
    link = page.split('value="')[1].split('"')[0]
    assert link.startswith("http://localhost/welcome/")  # the address in use, as none is configured
    alice = app.test_client()
    assert "Hasn't set a password" in auth_client.get("/users").get_data(as_text=True)
    choose(alice, link.removeprefix("http://localhost"))
    assert alice.get("/tracks").status_code == 200
    assert "Hasn't set a password" not in auth_client.get("/users").get_data(as_text=True)


@pytest.mark.parametrize("name, message", [("", "can use"), ("a b", "can use"), ("ADMIN", "already exists")])
def test_admin_create_refused(auth_client, name, message):
    page = auth_client.post("/users", data={"username": name}).get_data(as_text=True)
    assert message in page and "/welcome/" not in page


def test_admin_deletes_user(app, auth_client, track, invite):
    alice = app.test_client()
    choose(alice, invite("add", "alice"))
    alice.post("/tracks", data={"url": WATCH_URL, "format": "ogg", "bitrate": "64"})
    assert "Delete alice and their 1 track?" in auth_client.get("/users").get_data(as_text=True)
    assert auth_client.delete("/users/2").data == b""
    assert alice.get("/tracks").status_code == 302
    assert b"alice" not in auth_client.get("/users").data
    assert b'id="track-1"' in auth_client.get("/tracks").data
    with sqlite3.connect(app.config["DATABASE"]) as db:
        assert db.execute("SELECT id FROM tracks").fetchall() == [(1,)]


def test_admin_cannot_delete_self(auth_client):
    assert b'data-search="admin"' in auth_client.get("/users").data
    assert b"hx-delete" not in auth_client.get("/users").data
    assert auth_client.delete("/users/1").status_code == 409


def test_upgrade_makes_oldest_user_admin(app, cli):
    cli("add", "aaron")
    with sqlite3.connect(app.config["DATABASE"]) as db:
        db.execute("ALTER TABLE users DROP COLUMN is_admin")
    create_app({"SECRET_KEY": "k" * 32, "DATABASE": app.config["DATABASE"]})
    assert "admin  (admin)" in cli("list") and "aaron  (admin)" not in cli("list")
