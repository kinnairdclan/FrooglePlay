import re

import mutagen
import pytest
from conftest import GARBAGE, HELD, LONG, MISSING, SHORT, TITLES, UNSIZED
from playwright.sync_api import expect

from app.db import get_db

TAG_KEYS = {
    "mp3": ("TIT2", "TPE1", "TALB", "TCON"),
    "m4a": ("\xa9nam", "\xa9ART", "\xa9alb", "\xa9gen"),
    "opus": ("title", "artist", "album", "genre"),
    "ogg": ("title", "artist", "album", "genre"),
}


def fill_and_save(page, video, **fields):
    dialog = page.locator("dialog")
    if video:
        dialog.get_by_label("YouTube URL").fill(f"https://youtu.be/{video}")
    for name, value in fields.items():
        field = dialog.locator(f"[name={name}]")
        (field.select_option if name in ("format", "bitrate") else field.fill)(value)
    dialog.get_by_role("button", name="Save and download").click()
    expect(dialog).to_be_hidden()


def new_track(page, video, **fields):
    page.get_by_role("button", name="New track").click()
    fill_and_save(page, video, **fields)
    return page.locator("tr.track").first


def row(page, video):
    return page.locator("tr.track", has_text=TITLES[video])


def status(track):
    return track.get_by_role("status")


def held_request(page, waiting):
    """The request a route put in `waiting`, which may come after the status changes."""
    for _ in range(750):  # up to 15 seconds
        if waiting:
            return waiting[0]
        page.wait_for_timeout(20)
    pytest.fail("The request was never made")


@pytest.fixture
def downloads(page):
    names = []
    page.on("download", lambda download: names.append(download.suggested_filename))
    return names


@pytest.fixture
def seed(app, page):
    """Add tracks named "Track 01", "Track 02"... straight to the database, newest first."""
    def add(count):
        with app.app_context():
            get_db().executemany(
                "INSERT INTO tracks (user_id, url, title, thumbnail_url, format, bitrate, created_at) VALUES"
                f" (1, 'https://www.youtube.com/watch?v={SHORT}', ?, 'https://i.ytimg.com/x', 'mp3', 64,"
                " '2026-12-22T00:00:00+00:00')",
                [(f"Track {n:02}",) for n in range(count, 0, -1)],
            )
            get_db().commit()
        page.reload()
    return add


def visible(page):
    return page.locator("tr.track:visible .track-title").all_inner_texts()


@pytest.mark.parametrize("extension", TAG_KEYS)
def test_download(page, tmp_path, extension):
    tags = ['Título: a "b" = c', "Björk", "Rock & Roll", "Jazz"]
    with page.expect_download() as download:
        track = new_track(page, SHORT, format=extension, bitrate="128", custom_title=tags[0],
                          artist=tags[1], album=tags[2], genre=tags[3])
    path = tmp_path / f"file.{extension}"
    download.value.save_as(path)
    assert download.value.suggested_filename.endswith(f".{extension}")
    file = mutagen.File(path)
    assert file.info.length == pytest.approx(3, abs=0.2)
    assert [str(file.tags[key][0] if extension != "mp3" else file.tags[key]) for key in TAG_KEYS[extension]] == tags
    if extension == "mp3":
        assert file.info.bitrate == pytest.approx(128_000, abs=100)

    expect(status(track)).to_have_text("Downloaded")
    size = track.locator("td.size")
    expect(size).to_have_text(f"{path.stat().st_size / 1024:.1f} KB")
    page.reload()
    expect(size).to_have_text(f"{path.stat().st_size / 1024:.1f} KB")
    expect(status(track)).to_be_hidden()  # not downloaded again


def test_unknown_size_and_youtube_title(page):
    with page.expect_download() as download:
        new_track(page, UNSIZED)
    assert download.value.suggested_filename == "Unsized song.mp3"


def test_saved_file_is_released(page):
    """The page lets go of a finished file's memory after a minute."""
    page.clock.install()
    page.reload()
    page.evaluate("""() => {
        window.released = 0;
        const revoke = URL.revokeObjectURL;
        URL.revokeObjectURL = (url) => { window.released++; revoke.call(URL, url); };
    }""")
    expect(status(new_track(page, SHORT))).to_have_text("Downloaded")
    assert page.evaluate("released") == 0
    page.clock.fast_forward(60_000)
    assert page.evaluate("released") == 1


def test_rows_return_to_their_height(page):
    track = new_track(page, SHORT)
    expect(status(track)).to_have_text("Downloaded")
    after = track.bounding_box()["height"]
    page.reload()
    assert after == track.bounding_box()["height"]


def test_preview(page):
    page.get_by_role("button", name="New track").click()
    url, preview = page.get_by_label("YouTube URL"), page.locator("#preview")
    expect(preview).to_be_hidden()
    waiting = []
    page.route("**/tracks/preview*", waiting.append, times=1)
    url.fill(f"https://youtu.be/{SHORT}")
    expect(page.locator("#preview-loading")).to_be_visible()
    held_request(page, waiting).continue_()
    expect(preview).to_have_text("Short song")
    expect(preview.locator("img")).to_have_attribute("src", re.compile(f"/vi/{SHORT}/"))
    expect(page.locator("#preview-loading")).to_be_hidden()
    url.fill("https://example.com/")
    expect(preview).to_contain_text("doesn't look like a link")


def test_closing_the_dialog(page):
    dialog = page.locator("dialog")
    for close in (
        lambda: dialog.get_by_role("button", name="Cancel").click(),
        lambda: page.keyboard.press("Escape"),
        lambda: page.mouse.click(5, 5),
    ):
        page.get_by_role("button", name="New track").click()
        expect(dialog).to_be_visible()
        dialog.get_by_label("YouTube URL").click()  # clicks inside don't close it
        expect(dialog).to_be_visible()
        close()
        expect(dialog).to_be_hidden()


def test_bad_url_keeps_the_dialog_open(page):
    page.get_by_role("button", name="New track").click()
    page.get_by_label("YouTube URL").fill("https://example.com/")
    page.get_by_label("Artist").fill("Someone")
    page.get_by_role("button", name="Save and download").click()
    expect(page.locator("dialog .error")).to_be_visible()
    expect(page.get_by_label("Artist")).to_have_value("Someone")
    expect(page.locator("tr.track")).to_have_count(0)


def test_delete_while_fetching(page, release, downloads):
    held = new_track(page, HELD)
    expect(status(held)).to_have_text("Downloading…")
    new_track(page, SHORT)
    expect(status(row(page, SHORT))).to_have_text("Waiting…")
    row(page, HELD).get_by_role("button", name="Delete").click()
    expect(row(page, HELD)).to_have_count(0)
    release()
    expect(status(row(page, SHORT))).to_have_text("Downloaded")
    assert downloads == ["Short song.mp3"]


def test_edit_while_converting(page, downloads):
    new_track(page, LONG, bitrate="320")
    expect(status(row(page, LONG))).to_have_text("Converting…")
    row(page, LONG).get_by_role("button", name="Edit").click()
    expect(page.locator("#preview")).to_have_text("Long song")
    fill_and_save(page, SHORT, format="ogg")
    expect(status(row(page, SHORT))).to_have_text("Downloaded")
    assert downloads == ["Short song.ogg"]


def test_delete_while_waiting(page, release, downloads):
    new_track(page, HELD)
    new_track(page, SHORT)
    row(page, SHORT).get_by_role("button", name="Delete").click()
    expect(row(page, SHORT)).to_have_count(0)
    release()
    expect(status(row(page, HELD))).to_have_text("Downloaded")
    assert downloads == ["Held song.mp3"]


def test_delete_while_loading_converter(page, downloads):
    waiting = []
    page.route("**/ffmpeg-core.wasm", waiting.append, times=1)
    new_track(page, SHORT)
    expect(status(row(page, SHORT))).to_have_text("Loading converter…")
    held = held_request(page, waiting)
    row(page, SHORT).get_by_role("button", name="Delete").click()
    expect(row(page, SHORT)).to_have_count(0)
    held.continue_()
    expect(status(new_track(page, UNSIZED))).to_have_text("Downloaded")
    assert downloads == ["Unsized song.mp3"]


def test_delete_as_the_fetch_fails(page, downloads):
    waiting = []
    page.route("**/source", waiting.append, times=1)
    new_track(page, SHORT)
    expect(status(row(page, SHORT))).to_have_text("Contacting YouTube…")
    held = held_request(page, waiting)
    row(page, SHORT).get_by_role("button", name="Delete").click()
    expect(row(page, SHORT)).to_have_count(0)
    held.abort()
    expect(status(new_track(page, UNSIZED))).to_have_text("Downloaded")


def test_failures_can_be_retried(page, new_page):
    track = new_track(page, MISSING)
    expect(status(track)).to_have_text("Video unavailable")
    track.get_by_role("button", name="Edit").click()
    fill_and_save(page, GARBAGE)
    track = page.locator("tr.track")
    expect(status(track)).to_contain_text("Conversion failed")
    track.get_by_role("button", name="Edit").click()
    fill_and_save(page, SHORT)
    expect(status(track)).to_have_text("Downloaded")

    page.route("**/source", lambda route: route.fulfill(status=500))
    track.get_by_role("button", name="Download").click()
    expect(status(track)).to_have_text("Download failed (500)")


def test_unrecorded_size_is_not_an_error(page):
    page.route("**/size", lambda route: route.fulfill(status=500))
    with page.expect_download():
        track = new_track(page, SHORT)
    expect(status(track)).to_have_text("Downloaded")
    expect(track.locator("td.size")).to_have_text("")


def test_expired_session(page, seed):
    seed(1)
    page.context.clear_cookies()
    page.locator("tr.track").get_by_role("button", name="Download").click()
    expect(page.get_by_role("heading", name="Log in")).to_be_visible()
    assert page.url.endswith("/login?next=/tracks")


def test_expired_session_in_a_dialog(page):
    """Logging in again leads back to the page, not to the bare dialog."""
    page.context.clear_cookies()
    page.get_by_role("button", name="New track").click()
    expect(page.get_by_role("heading", name="Log in")).to_be_visible()
    assert page.url.endswith("/login?next=/tracks")


def test_search(page, seed):
    seed(3)
    search = page.get_by_role("searchbox")
    search.fill("TRÄCK 02")
    assert visible(page) == ["Track 02"]
    search.fill("mp3 64 03")
    assert visible(page) == ["Track 03"]
    search.fill("nothing")
    expect(page.get_by_text("No tracks match")).to_be_visible()
    new_track(page, SHORT)  # doesn't match, so the search makes way for it
    expect(search).to_have_value("")
    expect(page.get_by_text("No tracks match")).to_be_hidden()
    assert visible(page) == ["Short song", "Track 01", "Track 02", "Track 03"]


def test_no_pages_until_needed(page, seed):
    seed(10)
    expect(page.locator("#pager")).to_be_hidden()
    assert len(visible(page)) == 10


def test_pages(page, seed):
    seed(25)
    shown, following = page.locator("#page-range"), page.get_by_role("button", name="Next")
    previous = page.get_by_role("button", name="Previous")
    expect(shown).to_have_text("1–10 of 25")
    expect(previous).to_be_disabled()
    assert visible(page) == [f"Track {n:02}" for n in range(1, 11)]
    following.click()
    following.click()
    expect(shown).to_have_text("21–25 of 25")
    expect(following).to_be_disabled()
    assert visible(page) == [f"Track {n:02}" for n in range(21, 26)]
    previous.click()
    expect(shown).to_have_text("11–20 of 25")

    # Search looks through every page, and starts from its first
    page.get_by_role("searchbox").fill("track 2")  # 02, 12 and 20-25
    expect(shown).to_have_text("1–8 of 8")
    page.get_by_role("searchbox").fill("nothing")
    expect(shown).to_have_text("0–0 of 0")
    page.get_by_role("searchbox").fill("")

    page.get_by_label("Per page").select_option("100")
    expect(shown).to_have_text("1–25 of 25")
    page.reload()  # remembered
    expect(shown).to_have_text("1–25 of 25")


def test_deleting_the_last_page(page, seed):
    seed(11)
    page.get_by_role("button", name="Next").click()
    page.locator("tr.track:visible").get_by_role("button", name="Delete").click()
    expect(page.locator("#pager")).to_be_hidden()
    assert visible(page) == [f"Track {n:02}" for n in range(1, 11)]


def test_saving_shows_the_right_page(page, seed):
    seed(25)
    page.get_by_role("button", name="Next").click()
    page.locator("tr.track", has_text="Track 15").get_by_role("button", name="Edit").click()
    fill_and_save(page, None, album="Edited")
    expect(page.locator("#page-range")).to_have_text("11–20 of 25")  # stays put
    new_track(page, SHORT)
    expect(page.locator("#page-range")).to_have_text("1–10 of 26")  # goes to it


def test_download_continues_on_another_page(page, seed, release, downloads):
    seed(15)
    held = new_track(page, HELD)
    expect(status(held)).to_have_text("Downloading…")
    page.get_by_role("button", name="Next").click()
    expect(held).to_be_hidden()
    with page.expect_download():
        release()
    assert downloads == ["Held song.mp3"]
