import pytest

from app import create_app


@pytest.mark.parametrize("method, url", [
    ("get", "/"), ("get", "/password"), ("post", "/password"), ("get", "/tracks"), ("get", "/tracks/new"), ("get", "/tracks/preview"), ("post", "/tracks"),
    ("get", "/tracks/1/edit"), ("put", "/tracks/1"), ("delete", "/tracks/1"),
    ("get", "/tracks/1/source"), ("put", "/tracks/1/size"),
])
def test_login_required(client, method, url):
    resp = client.open(url, method=method.upper())
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


@pytest.mark.parametrize("current, location", [
    ("http://localhost/users", "/login?next=/users"), (None, "/login"),
])
def test_htmx_returns_to_the_page_not_the_fragment(client, current, location):
    headers = {"HX-Request": "true"} | ({"HX-Current-URL": current} if current else {})
    resp = client.get("/tracks/new", headers=headers)
    assert resp.status_code == 401
    assert resp.headers["HX-Redirect"] == location


def test_login_page(client):
    resp = client.get("/login")
    assert resp.status_code == 200 and b'name="password"' in resp.data
    assert b"Log out" not in resp.data


def test_bad_password(client):
    resp = client.post("/login?next=/tracks", data={"username": "admin", "password": "nope"})
    assert resp.status_code == 302 and resp.headers["Location"] == "/login?next=/tracks"
    resp = client.get(resp.headers["Location"])
    assert resp.status_code == 401 and b"Invalid" in resp.data
    assert b"Invalid" not in client.get("/login").data  # shown once, not on refresh
    assert client.get("/tracks").status_code == 302


def test_login_redirects_to_next(client):
    resp = client.post("/login?next=/tracks", data={"username": "admin", "password": "s3cret"})
    assert resp.headers["Location"] == "/tracks"


@pytest.mark.parametrize("nxt", ["//evil.com", "/%5Cevil.com", "https://evil.com",
                                 "/%09/evil.com", "/%0a/evil.com", "/%0d/evil.com", "/%7f/evil.com"])
def test_open_redirect_blocked(client, nxt):
    resp = client.post(f"/login?next={nxt}", data={"username": "admin", "password": "s3cret"})
    assert resp.headers["Location"] == "/"


def test_throttle(client):
    for _ in range(5):
        client.post("/login", data={"username": "admin", "password": "x"},
                    environ_base={"REMOTE_ADDR": "10.9.9.9"})
    resp = client.post("/login", data={"username": "admin", "password": "s3cret"},
                       environ_base={"REMOTE_ADDR": "10.9.9.9"}, follow_redirects=True)
    assert resp.status_code == 401
    assert b"Too many" in resp.data


@pytest.mark.parametrize("key", [None, "", "short"])
def test_weak_secret_key_refused(tmp_path, key):
    with pytest.raises(RuntimeError, match="SECRET_KEY must be"):
        create_app({"SECRET_KEY": key, "DATABASE": str(tmp_path / "db")})


def test_csrf_enforced(app, auth_client, track):
    app.config["WTF_CSRF_ENABLED"] = True
    assert auth_client.post("/tracks").status_code == 400
    assert auth_client.delete("/tracks/1").status_code == 400
    assert auth_client.post("/logout").status_code == 400
    assert b'id="track-1"' in auth_client.get("/tracks").data


def test_logout(auth_client):
    resp = auth_client.post("/logout")
    assert resp.status_code == 302 and resp.headers["Location"] == "/login"
    assert auth_client.get("/tracks").status_code == 302
