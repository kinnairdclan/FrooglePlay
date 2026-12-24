"""Runs the real app in Chromium, with a local audio file in place of YouTube.

Also measures how much of app.js the tests run, using V8's own coverage.
"""
import io
import math
import sys
import textwrap
import threading
import wave
from pathlib import Path

import pytest
from playwright.sync_api import Error, expect, sync_playwright
from werkzeug.serving import make_server

import app as app_package
from app import create_app, fetch_ffmpeg, users, youtube

USERNAME = "admin"
PASSWORD = "longenough"
APP_JS = Path(app_package.__file__).parent / "static" / "app.js"

# Video IDs (always 11 characters) the stand-in for yt-dlp treats differently
SHORT = "short______"
LONG = "long_______"  # long enough to interrupt while converting
HELD = "held_______"  # stops halfway until released
UNSIZED = "unsized____"
GARBAGE = "garbage____"
MISSING = "missing____"
TITLES = {SHORT: "Short song", LONG: "Long song", HELD: "Held song", UNSIZED: "Unsized song",
          GARBAGE: "Garbage song"}

YT_DLP = """
    import json, os, sys, time
    folder = os.path.dirname(os.path.abspath(__file__))
    if "--dump-single-json" in sys.argv:
        video = sys.argv[-1].rsplit("=", 1)[1]
        if video == "missing____":
            sys.exit("ERROR: [youtube] missing____: Video unavailable")
        name = "long.wav" if video == "long_______" else "short.wav"
        size = os.path.getsize(os.path.join(folder, name))
        info = {"video": video, "name": name, "filesize": size}
        if video in ("unsized____", "garbage____"):
            del info["filesize"]
        print(json.dumps(info))
    else:
        info = json.load(sys.stdin)
        out = sys.stdout.buffer
        if info["video"] == "garbage____":
            out.write(b"this is not audio")
            sys.exit()
        with open(os.path.join(folder, info["name"]), "rb") as audio:
            if info["video"] == "held_______":
                out.write(audio.read(200_000))
                out.flush()
                while not os.path.exists(os.path.join(folder, "release")):
                    time.sleep(0.02)
            out.write(audio.read())
"""


def wav(path, seconds, rate, channels):
    """A quiet tone. One second of it is worked out, then repeated."""
    second = b"".join(
        int(3000 * math.sin(2 * math.pi * 440 * n / rate)).to_bytes(2, "little", signed=True) * channels
        for n in range(rate)
    )
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(second * seconds)


@pytest.fixture(scope="session")
def fake_youtube(tmp_path_factory):
    folder = tmp_path_factory.mktemp("youtube")
    wav(folder / "short.wav", 3, 44100, 2)
    wav(folder / "long.wav", 1200, 8000, 1)
    (folder / "yt_dlp.py").write_text(textwrap.dedent(YT_DLP))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(youtube, "YT_DLP", [sys.executable, str(folder / "yt_dlp.py")])
        patch.setattr(youtube, "fetch_title", TITLES.get)
        yield folder


@pytest.fixture
def release(fake_youtube):
    """Call this to let the HELD video finish."""
    gate = fake_youtube / "release"
    gate.unlink(missing_ok=True)
    yield gate.touch
    gate.touch()  # don't leave a process waiting


@pytest.fixture
def app(tmp_path, fake_youtube):
    if not (fetch_ffmpeg.DEST / "ffmpeg-core.wasm").exists():
        pytest.exit("Run this first: python -m app.fetch_ffmpeg", returncode=1)
    app = create_app({"SECRET_KEY": "k" * 32, "DATABASE": str(tmp_path / "tracks.db")})
    with app.app_context():
        users.set_password(users.insert(USERNAME), PASSWORD)
    return app


@pytest.fixture
def url(app):
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, args=(0.05,))
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def new_page(browser, url, request):
    """Open a page in its own browser session; fails the test if its scripts throw."""
    opened, errors = [], []

    def save_coverage(profiler):
        for script in profiler.send("Profiler.takePreciseCoverage")["result"]:
            if script["url"].endswith("/static/app.js"):
                request.config.stash[COVERED].append(script["functions"])

    def make():
        context = browser.new_context(base_url=url)
        context.set_default_timeout(15_000)
        context.route("https://i.ytimg.com/**", lambda route: route.fulfill(
            content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg"/>'))
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        profiler = context.new_cdp_session(page)
        profiler.send("Profiler.enable")
        profiler.send("Profiler.startPreciseCoverage", {"callCount": False, "detailed": True})

        def before_leaving(_event):
            save_coverage(profiler)
            try:
                profiler.send("Debugger.resume")
            except Error:
                pass  # the page had already gone

        # Coverage is lost with the page, so stop each page as it's left to save it
        profiler.send("Debugger.enable")
        profiler.on("Debugger.paused", before_leaving)
        page.add_init_script("addEventListener('beforeunload', () => { debugger; })")
        opened.append((context, profiler))
        return page

    yield make
    for context, profiler in opened:
        save_coverage(profiler)
        context.close()
    assert errors == []


@pytest.fixture
def page(new_page):
    """A page logged in as the admin, on the Tracks page."""
    page = new_page()
    log_in(page)
    return page


def log_in(page, username=USERNAME, password=PASSWORD):
    page.goto("/")
    page.get_by_label("Username").fill(username)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Log in").click()
    expect(page.get_by_role("heading", name="Tracks")).to_be_visible()


# ---- app.js coverage -------------------------------------------------------

COVERED = pytest.StashKey()


def pytest_addoption(parser):
    parser.addoption("--js-fail-under", type=float, default=0, metavar="PERCENT",
                     help="fail if the tests run less of app.js than this")


def pytest_configure(config):
    config.stash[COVERED] = []


def _js_coverage(runs):
    """(percentage of lines, uncovered line numbers) over every page load recorded."""
    source = APP_JS.read_text()
    covered = bytearray(len(source))
    for functions in runs:
        this_run = bytearray(len(source))
        # Outer blocks come before the ones inside them, which are more specific
        for function in functions:
            for block in function["ranges"]:
                start, end = block["startOffset"], block["endOffset"]
                this_run[start:end] = bytes([block["count"] > 0]) * (end - start)
        covered = bytearray(a | b for a, b in zip(covered, this_run))
    missed, total, offset = [], 0, 0
    for number, line in enumerate(io.StringIO(source), 1):
        code = line.strip()
        if code and not code.startswith("//"):
            total += 1
            if any(not covered[offset + i] for i, char in enumerate(line) if not char.isspace()):
                missed.append(number)
        offset += len(line)
    return 100 * (total - len(missed)) / total, missed


def pytest_sessionfinish(session):
    config = session.config
    if session.exitstatus == 0 and config.stash[COVERED]:
        percent, _ = _js_coverage(config.stash[COVERED])
        if percent < config.option.js_fail_under:
            session.exitstatus = 1


def pytest_terminal_summary(terminalreporter, config):
    if config.stash[COVERED]:
        percent, missed = _js_coverage(config.stash[COVERED])
        terminalreporter.write_line(f"app.js: {percent:.1f}% of lines covered"
                                    + (f", missing {', '.join(map(str, missed))}" if missed else ""))
        if percent < config.option.js_fail_under:
            terminalreporter.write_line(f"FAIL: under {config.option.js_fail_under:g}%", red=True)
