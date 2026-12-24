from datetime import datetime, timezone

from flask import (
    Blueprint, Response, abort, g, redirect, render_template, render_template_string, request, session,
    url_for,
)

from . import youtube
from .auth import login_required
from .db import get_db

bp = Blueprint("tracks", __name__)

# File extension -> (label, ffmpeg encoder). The browser does the encoding.
FORMATS = {
    "mp3": ("MP3", "libmp3lame"),
    "m4a": ("M4A (AAC)", "aac"),
    "opus": ("Opus", "libopus"),
    "ogg": ("Ogg Vorbis", "libvorbis"),
}
BITRATES = (64, 96, 128, 160, 192, 256, 320)  # kbps
MAX_SIZE = 2**40  # 1 TB: only there to refuse nonsense
MAX_TAG = 200  # characters
DEFAULTS = {"url": "", "format": "mp3", "bitrate": 192,
            "custom_title": "", "artist": "", "album": "", "genre": ""}


@bp.app_context_processor
def choices():
    return {"formats": FORMATS, "bitrates": BITRATES, "max_tag": MAX_TAG}


def get_track(track_id):
    """One of the logged-in user's tracks; anyone else's is a 404, as if it didn't exist."""
    row = get_db().execute(
        "SELECT * FROM tracks WHERE id = ? AND user_id = ?", (track_id, g.user["id"])
    ).fetchone()
    if row is None:
        abort(404)
    return row


def read_form():
    """(values, video ID); the ID is None if the URL isn't a YouTube video."""
    values = {
        "url": request.form.get("url", "").strip(),
        "format": request.form.get("format"),
        "bitrate": request.form.get("bitrate", type=int),
        "custom_title": request.form.get("custom_title", "").strip(),
        "artist": request.form.get("artist", "").strip(),
        "album": request.form.get("album", "").strip(),
        "genre": request.form.get("genre", "").strip(),
    }
    # The form itself prevents all of these, so they aren't mistakes worth explaining
    if any(len(values[tag]) > MAX_TAG for tag in ("custom_title", "artist", "album", "genre")):
        abort(400)
    if values["format"] not in FORMATS or values["bitrate"] not in BITRATES:
        abort(400)
    return values, youtube.video_id(values["url"])


def form_error(values, track_id=None):
    """Show the form again, in the dialog rather than the form's usual target."""
    html = render_template(
        "partials/_track_dialog.html", track=values, track_id=track_id,
        error="That doesn't look like a link to a YouTube video.",
    )
    return html, {"HX-Retarget": "#dialog", "HX-Reswap": "innerHTML"}


def saved_row(track_id):
    # autostart: the page downloads the track as soon as its row appears
    return render_template("partials/_track_row.html", track=get_track(track_id), autostart=True)


@bp.get("/")
@login_required
def index():
    return redirect(url_for("tracks.list_tracks"))


@bp.get("/tracks")
@login_required
def list_tracks():
    session.modified = True  # resends the cookie, so each visit extends the login
    rows = get_db().execute(
        "SELECT * FROM tracks WHERE user_id = ? ORDER BY id DESC", (g.user["id"],)
    ).fetchall()
    return render_template("tracks.html", tracks=rows)


@bp.get("/tracks/new")
@login_required
def new():
    return render_template("partials/_track_dialog.html", track=DEFAULTS, track_id=None)


@bp.get("/tracks/preview")
@login_required
def preview():
    """The title and thumbnail for a URL being typed into the dialog."""
    url = request.args.get("url", "").strip()
    vid = youtube.video_id(url)
    video = vid and {"title": youtube.fetch_title(vid), "thumbnail_url": youtube.thumbnail_url(vid)}
    return render_template("partials/_preview.html", video=video, invalid=bool(url))


@bp.post("/tracks")
@login_required
def create():
    values, vid = read_form()
    if vid is None:
        return form_error(values)
    db = get_db()
    cursor = db.execute(
        "INSERT INTO tracks (user_id, url, title, thumbnail_url, format, bitrate, custom_title, artist,"
        " album, genre, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            g.user["id"], youtube.watch_url(vid), youtube.fetch_title(vid) or vid, youtube.thumbnail_url(vid),
            values["format"], values["bitrate"],
            values["custom_title"], values["artist"], values["album"], values["genre"],
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    db.commit()
    return saved_row(cursor.lastrowid)


@bp.get("/tracks/<int:track_id>/edit")
@login_required
def edit(track_id):
    return render_template(
        "partials/_track_dialog.html", track=get_track(track_id), track_id=track_id
    )


@bp.put("/tracks/<int:track_id>")
@login_required
def update(track_id):
    track = get_track(track_id)
    values, vid = read_form()
    if vid is None:
        return form_error(values, track_id)
    url = youtube.watch_url(vid)
    title = track["title"] if url == track["url"] else youtube.fetch_title(vid) or vid
    # A recorded size only describes the file these settings produced
    unchanged = all(track[key] == value for key, value in {**values, "url": url}.items())
    db = get_db()
    db.execute(
        "UPDATE tracks SET url = ?, title = ?, thumbnail_url = ?, format = ?, bitrate = ?,"
        " custom_title = ?, artist = ?, album = ?, genre = ?, size = ? WHERE id = ? AND user_id = ?",
        (url, title, youtube.thumbnail_url(vid), values["format"], values["bitrate"],
         values["custom_title"], values["artist"], values["album"], values["genre"],
         track["size"] if unchanged else None, track_id, g.user["id"]),
    )
    db.commit()
    return saved_row(track_id)


@bp.delete("/tracks/<int:track_id>")
@login_required
def delete(track_id):
    db = get_db()
    db.execute("DELETE FROM tracks WHERE id = ? AND user_id = ?", (track_id, g.user["id"]))
    db.commit()
    return ""  # HTMX swaps the row out with nothing


@bp.put("/tracks/<int:track_id>/size")
@login_required
def record_size(track_id):
    """Store the converted file's size, which only the browser knows; returns it formatted."""
    get_track(track_id)
    size = request.form.get("size", type=int)
    if size is None or not 0 < size <= MAX_SIZE:
        abort(400)
    db = get_db()
    db.execute("UPDATE tracks SET size = ? WHERE id = ? AND user_id = ?", (size, track_id, g.user["id"]))
    db.commit()
    return render_template_string("{{ size|filesize }}", size=size), {"Content-Type": "text/plain"}


@bp.get("/tracks/<int:track_id>/source")
@login_required
def source(track_id):
    """The track's original audio, streamed from YouTube for the browser to convert."""
    try:
        info, size = youtube.probe(get_track(track_id)["url"])
    except youtube.SourceError as err:
        return Response(str(err), status=502, mimetype="text/plain")
    resp = Response(youtube.stream(info), mimetype="application/octet-stream")
    resp.headers["Cache-Control"] = "no-store"
    if size:
        resp.content_length = size
    return resp
