"""Everything that talks to YouTube.

Browsers can't fetch YouTube's media themselves (it sends no CORS headers), so
yt-dlp runs here and its output is passed straight through. Nothing is written
to disk, and converting the audio is left to the browser.
"""
import json
import re
import subprocess
import sys
import urllib.request
from urllib.parse import parse_qs, urlencode, urlsplit

YT_DLP = [
    sys.executable, "-m", "yt_dlp", "--ignore-config", "--quiet", "--no-warnings",
    # Prefer a plain HTTPS file: its exact size is known, so progress can be shown
    "--format", "bestaudio[protocol=https]/bestaudio/best",
]
PROBE_TIMEOUT = 90
CHUNK_SIZE = 64 * 1024

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}


class SourceError(Exception):
    """The audio can't be fetched; the message is fit to show the user."""


def video_id(url):
    """The video ID in any common form of YouTube URL, or None."""
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    path = parts.path.strip("/").split("/")
    if host == "youtu.be":
        candidate = path[0]
    elif host not in HOSTS:
        return None
    elif path == ["watch"]:
        candidate = parse_qs(parts.query).get("v", [""])[0]
    elif len(path) >= 2 and path[0] in ("shorts", "live", "embed"):
        candidate = path[1]
    else:
        return None
    return candidate if VIDEO_ID.fullmatch(candidate) else None


def watch_url(vid):
    return f"https://www.youtube.com/watch?v={vid}"


def thumbnail_url(vid):
    return f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"


def fetch_title(vid):
    """The video's title, or None if YouTube won't say (e.g. embedding is disabled)."""
    query = urlencode({"format": "json", "url": watch_url(vid)})
    try:
        with urllib.request.urlopen(f"https://www.youtube.com/oembed?{query}", timeout=5) as resp:
            return json.load(resp)["title"] or None
    except (OSError, ValueError, KeyError):
        return None


def probe(url):
    """(info, size): yt-dlp's JSON for `url`, and the audio's size in bytes if known."""
    try:
        proc = subprocess.run(
            [*YT_DLP, "--dump-single-json", "--", url],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=PROBE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise SourceError("YouTube took too long to respond.") from None
    if proc.returncode:
        lines = proc.stderr.decode(errors="replace").strip().splitlines()
        # "ERROR: [youtube] <id>: Video unavailable" -> "Video unavailable"
        raise SourceError(re.sub(r"^ERROR: (\[\S+\] \S+: )?", "", lines[-1]) if lines else "yt-dlp failed.")
    info = json.loads(proc.stdout)
    if info.get("is_live"):
        raise SourceError("This is a live stream. Try again once it has ended.")
    return proc.stdout, info.get("filesize")


def stream(info):
    """Yield the audio described by probe()'s `info`, without looking it up again."""
    with subprocess.Popen(
        [*YT_DLP, "--load-info-json", "-", "--output", "-"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    ) as proc:
        try:
            proc.stdin.write(info)
            proc.stdin.close()
            while chunk := proc.stdout.read(CHUNK_SIZE):
                yield chunk
            if proc.wait():
                # Headers are long gone; raising drops the connection, so the
                # browser sees a failed download rather than a short file
                raise RuntimeError(f"yt-dlp exited with status {proc.returncode}")
        finally:
            proc.kill()  # no-op if finished; otherwise the browser went away
