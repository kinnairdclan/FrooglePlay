# FrooglePlay

A small Flask + HTMX app. Each user logs in and keeps a private list of tracks, each a YouTube
URL plus the audio format and bitrate they want. Saving a track downloads it and
converts it in the browser. The **Download** button does it again any time.
Title, artist, album and genre are optional, and are saved in the file's tags. The
title is YouTube's unless you enter one, and also names the file.
The search box filters by title, artist, album, genre, format and bitrate.

## Run with Docker

```sh
cp .env.example .env          # set SECRET_KEY
docker compose up -d --build
docker compose exec froogleplay python -m app.users add yourname   # the first user is the admin
```

Open the link it prints to set your password.

## Users

The first user is the admin, and has a **Users** page for creating and deleting
users, searchable by username. Creating one shows a link to send them, where they set their password.
The same can be done from the command line:

```sh
docker compose exec froogleplay python -m app.users add alice      # prints a set-password link
docker compose exec froogleplay python -m app.users reset alice    # new link, e.g. forgotten password
docker compose exec froogleplay python -m app.users remove alice   # deletes their tracks too
docker compose exec froogleplay python -m app.users list
```

Users can change their own password with **Password** at the top of the page.

Links work once and expire after 7 days. Anyone holding one can set that
account's password, so send it privately. After a `reset`, the old password keeps
working until the link is used; setting the new one logs out existing sessions.

**Upgrading from the single-login version:** on its first start, the login in
`.env` becomes the first account and gets all existing tracks. After that
`FROOGLEPLAY_USERNAME` and `FROOGLEPLAY_PASSWORD_HASH` are ignored; remove them.

## How a download works

1. The browser asks for `/tracks/<id>/source`. The server runs
   [yt-dlp](https://github.com/yt-dlp/yt-dlp) and streams the original audio
   through, without saving it. Browsers can't do this step themselves: YouTube
   doesn't allow other sites' pages to read its media (no CORS headers).
2. The browser converts it with [ffmpeg.wasm](https://ffmpegwasm.netlify.app)
   and saves the file. The server does no encoding and needs no ffmpeg.
3. The browser reports the file's size, which is shown with the track until its
   details change.

The first download also loads ffmpeg.wasm (about 35 MB, then cached). Tracks
convert one at a time, and leaving the page stops them.

YouTube changes often. If downloads start failing, update `yt-dlp` in
`requirements.txt` first (Dependabot proposes updates weekly).

## Configuration (environment)

| Variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | — (required) | Flask session signing key, at least 32 random characters |
| `PUBLIC_BASE_URL` | request host (`http://localhost:8002` on the command line) | Origin used in set-password links |
| `FROOGLEPLAY_SUBTITLE` | — | Text shown in parentheses after the name in the header |
| `FROOGLEPLAY_TRUST_PROXY` | `0` | Number of reverse proxies to trust for `X-Forwarded-*` |
| `FROOGLEPLAY_SECURE_COOKIES` | `0` | Set `1` when served over HTTPS |
| `DATABASE` | `instance/tracks.db` | SQLite file holding users and tracks |

## Third-party assets

- [ffmpeg.wasm](https://github.com/ffmpegwasm/ffmpeg.wasm) 0.13.0 (wrapper MIT, core
  GPL-2.0-or-later), downloaded by `app/fetch_ffmpeg.py` rather than kept in git.
- Fonts: [Adwaita Sans / Adwaita Mono](https://gitlab.gnome.org/GNOME/adwaita-fonts)
  (SIL OFL 1.1), GNOME's interface fonts, in `app/static/fonts/`, converted to WOFF2.
- [HTMX](https://htmx.org) 4.0.0 (BSD Zero Clause).

## Development

```sh
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m app.fetch_ffmpeg
.venv/bin/pytest
.venv/bin/playwright install --only-shell chromium   # once; add --with-deps on a bare Linux system
.venv/bin/pytest browser_tests      # the real app in Chromium, and app.js coverage, currently 100%
.venv/bin/coverage run -m pytest && .venv/bin/coverage report   # line + branch, currently 100%
```
