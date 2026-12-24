import io
import json

import pytest
from conftest import VIDEO, WATCH_URL

from app import youtube

OTHER = "dQw4w9WgXcQ"


def form(**changes):
    return {"url": WATCH_URL, "format": "mp3", "bitrate": "192", **changes}


def set_title(monkeypatch, body):
    monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout: io.BytesIO(body))


@pytest.mark.parametrize("url", [
    WATCH_URL,
    f"http://youtube.com/watch?v={VIDEO}&list=PL123&t=5s",
    f"https://m.youtube.com/watch?app=desktop&v={VIDEO}",
    f"https://music.youtube.com/watch?v={VIDEO}",
    f"https://youtu.be/{VIDEO}?si=abc",
    f"https://www.youtube.com/shorts/{VIDEO}",
    f"https://www.youtube.com/live/{VIDEO}?feature=share",
    f"https://www.youtube.com/embed/{VIDEO}",
    f"  https://WWW.YouTube.com/watch?v={VIDEO}  ",
])
def test_video_id(url):
    assert youtube.video_id(url) == VIDEO


@pytest.mark.parametrize("url", [
    "", "nonsense", VIDEO, f"ftp://youtube.com/watch?v={VIDEO}", f"https://evil.com/watch?v={VIDEO}",
    f"https://youtube.com.evil.com/watch?v={VIDEO}", "https://www.youtube.com/watch",
    "https://www.youtube.com/watch?v=short", f"https://www.youtube.com/watch?v={VIDEO}x",
    "https://www.youtube.com/playlist?list=PL123", "https://www.youtube.com/@jawed",
    "https://youtu.be/", "https://[bad/",
])
def test_not_a_video(url):
    assert youtube.video_id(url) is None


def test_index_redirects(auth_client):
    assert auth_client.get("/").headers["Location"] == "/tracks"


def test_search_box(auth_client):
    assert b'type="search"' in auth_client.get("/tracks").data


def test_new_dialog(auth_client):
    page = auth_client.get("/tracks/new").get_data(as_text=True)
    assert "New track" in page and 'hx-post="/tracks"' in page
    assert '<option value="mp3" selected>' in page and '<option value="192" selected>' in page


def test_preview(auth_client, monkeypatch):
    def preview(url):
        return auth_client.get("/tracks/preview", query_string={"url": url}).get_data(as_text=True)
    page = preview(WATCH_URL)  # YouTube can't be reached
    assert f"/vi/{VIDEO}/" in page and "look up this video" in page
    set_title(monkeypatch, b'{"title": "Me <at> the zoo"}')
    assert "Me &lt;at&gt; the zoo" in preview(f" https://youtu.be/{VIDEO} ")
    assert "look like a link" in preview("https://example.com/")
    assert preview("").strip() == ""


def test_create(auth_client, monkeypatch):
    set_title(monkeypatch, b'{"title": "Me <at> the zoo"}')
    row = auth_client.post("/tracks", data=form(
        url=f"https://youtu.be/{VIDEO}", format="opus", bitrate="96")).get_data(as_text=True)
    assert "data-autostart" in row and "<html" not in row

    page = auth_client.get("/tracks").get_data(as_text=True)
    assert "Me &lt;at&gt; the zoo" in page
    assert f'href="{WATCH_URL}"' in page
    assert f'src="https://i.ytimg.com/vi/{VIDEO}/mqdefault.jpg"' in page
    assert 'data-encoder="libopus"' in page and 'data-bitrate="96"' in page
    assert "data-autostart" not in page  # only just after saving, not on every visit


@pytest.mark.parametrize("body", [b"not json", b"{}", b'{"title": ""}'])
def test_title_falls_back_to_id(auth_client, monkeypatch, body):
    set_title(monkeypatch, body)
    assert f'data-title="{VIDEO}"'.encode() in auth_client.post("/tracks", data=form()).data


def test_create_bad_url(auth_client):
    resp = auth_client.post("/tracks", data=form(url="https://example.com/x", bitrate="64"))
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200 and resp.headers["HX-Retarget"] == "#dialog"
    assert "look like a link" in page
    assert 'value="https://example.com/x"' in page and '<option value="64" selected>' in page
    assert b'class="track"' not in auth_client.get("/tracks").data


def test_tags(auth_client, track):
    assert b'data-artist="" data-album="" data-genre=""' in auth_client.get("/tracks").data
    auth_client.put("/tracks/1/size", data={"size": "2048"})
    row = auth_client.put("/tracks/1", data=form(artist=" Björk ", album=' Rock & "Roll" ', genre="Jazz")).get_data(as_text=True)
    assert 'data-artist="Björk" data-album="Rock &amp; &#34;Roll&#34;" data-genre="Jazz"' in row and "2.0 KB" not in row
    page = auth_client.get("/tracks/1/edit").get_data(as_text=True)
    assert 'name="artist" value="Björk"' in page and page.index('name="artist"') < page.index('name="album"')
    assert 'name="album" value="Rock &amp; &#34;Roll&#34;"' in page and 'name="genre" value="Jazz"' in page
    row = auth_client.post("/tracks", data=form(genre="Folk")).get_data(as_text=True)
    assert '<div class="track-details">Folk</div>' in row


def test_custom_title(auth_client, monkeypatch):
    set_title(monkeypatch, b'{"title": "YouTube title"}')
    row = auth_client.post("/tracks", data=form(custom_title=" Mine ")).get_data(as_text=True)
    assert 'data-title="Mine"' in row and ">Mine</a>" in row and "YouTube title" not in row
    page = auth_client.get("/tracks/1/edit").get_data(as_text=True)
    assert 'name="custom_title" value="Mine"' in page and "YouTube title" in page  # in the preview
    assert page.index('name="custom_title"') < page.index('name="artist"')
    # Clearing it goes back to YouTube's
    assert 'data-title="YouTube title"' in auth_client.put("/tracks/1", data=form()).get_data(as_text=True)


@pytest.mark.parametrize("changes", [{"custom_title": "x" * 201}, {"artist": "x" * 201}, {"album": "x" * 201}, {"genre": "x" * 201}, {"format": "exe"}, {"bitrate": "1"}, {"bitrate": "x"}])
def test_create_bad_choice(auth_client, changes):
    assert auth_client.post("/tracks", data=form(**changes)).status_code == 400


def test_edit(auth_client, track, monkeypatch):
    page = auth_client.get("/tracks/1/edit").get_data(as_text=True)
    assert f"/vi/{VIDEO}/" in page  # starts with the current video's preview
    assert "Edit track" in page and 'hx-put="/tracks/1"' in page and WATCH_URL in page

    # Same video: keeps its title without asking YouTube
    set_title(monkeypatch, b'{"title": "New title"}')
    row = auth_client.put("/tracks/1", data=form(format="m4a", bitrate="256")).get_data(as_text=True)
    assert 'data-format="m4a"' in row and 'data-bitrate="256"' in row and "data-autostart" in row
    assert "New title" not in row

    row = auth_client.put("/tracks/1", data=form(url=f"https://youtu.be/{OTHER}")).get_data(as_text=True)
    assert "New title" in row and f"/vi/{OTHER}/" in row


def test_edit_bad_url(auth_client, track):
    resp = auth_client.put("/tracks/1", data=form(url="nope"))
    assert resp.headers["HX-Retarget"] == "#dialog" and b'hx-put="/tracks/1"' in resp.data
    assert WATCH_URL.encode() in auth_client.get("/tracks").data


def test_size(auth_client, track):
    resp = auth_client.put("/tracks/1/size", data={"size": "5033165"})
    assert resp.data == b"4.8 MB" and resp.mimetype == "text/plain"
    assert auth_client.get("/tracks").get_data(as_text=True).count("4.8 MB") == 2  # desktop, mobile
    # Kept when nothing changed, cleared when the next file will differ
    assert b"4.8 MB" in auth_client.put("/tracks/1", data=form()).data
    assert b"4.8 MB" not in auth_client.put("/tracks/1", data=form(bitrate="64")).data


@pytest.mark.parametrize("size", ["", "x", "0", "-1", str(2**70)])
def test_bad_size(auth_client, track, size):
    assert auth_client.put("/tracks/1/size", data={"size": size}).status_code == 400


def test_filesize(app):
    filesize = app.jinja_env.filters["filesize"]
    assert [filesize(n) for n in (1023, 1536, 1024**2, 3 * 1024**3)] == [
        "1023 B", "1.5 KB", "1.0 MB", "3.0 GB"]


def test_delete(auth_client, track):
    resp = auth_client.delete("/tracks/1")
    assert resp.status_code == 200 and resp.data == b""
    assert b'id="track-1"' not in auth_client.get("/tracks").data


def test_unknown_track(auth_client):
    assert auth_client.get("/tracks/9/edit").status_code == 404
    assert auth_client.put("/tracks/9", data=form()).status_code == 404
    assert auth_client.get("/tracks/9/source").status_code == 404


def test_source(auth_client, track, fake_yt_dlp):
    fake_yt_dlp(probe="print(json.dumps({'filesize': 5, 'url': sys.argv[-1]}))",
                stream="assert 'watch' in info['url']; print('audio', end='')")
    resp = auth_client.get("/tracks/1/source")
    assert resp.data == b"audio"
    assert resp.headers["Content-Length"] == "5"
    assert resp.mimetype == "application/octet-stream"


def test_source_unknown_size(auth_client, track, fake_yt_dlp):
    fake_yt_dlp(stream="print('audio', end='')")
    resp = auth_client.get("/tracks/1/source")
    assert "Content-Length" not in resp.headers and resp.data == b"audio"


@pytest.mark.parametrize("probe, message", [
    ("sys.exit('warning\\nERROR: [youtube] abc: Video unavailable')", b"Video unavailable"),
    ("sys.exit(1)", b"yt-dlp failed."),
    ("print(json.dumps({'is_live': True}))", b"live stream"),
])
def test_source_errors(auth_client, track, fake_yt_dlp, probe, message):
    fake_yt_dlp(probe=probe)
    resp = auth_client.get("/tracks/1/source")
    assert resp.status_code == 502 and message in resp.data and resp.mimetype == "text/plain"
    assert b"ERROR" not in resp.data


def test_source_timeout(auth_client, track, fake_yt_dlp, monkeypatch):
    fake_yt_dlp(probe="time.sleep(30)")
    monkeypatch.setattr(youtube, "PROBE_TIMEOUT", 0.2)
    assert b"too long" in auth_client.get("/tracks/1/source").data


def test_stream_failure_raises(fake_yt_dlp):
    fake_yt_dlp(stream="print('au', end=''); sys.exit(1)")
    chunks = youtube.stream(json.dumps({}).encode())
    assert next(chunks) == b"au"
    with pytest.raises(RuntimeError, match="status 1"):
        next(chunks)


def test_stream_stops_when_browser_leaves(fake_yt_dlp, monkeypatch):
    fake_yt_dlp(stream="print('au', end='', flush=True); time.sleep(30)")
    monkeypatch.setattr(youtube, "CHUNK_SIZE", 2)
    chunks = youtube.stream(b"{}")
    assert next(chunks) == b"au"
    chunks.close()  # would hang for 30s if yt-dlp weren't killed
