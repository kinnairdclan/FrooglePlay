FROM python:3-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

# Install dependencies into a venv rather than the system site-packages. It stays
# owned by root, so the app user can use it but not change it. Putting it first
# on PATH makes `python`, `pip` and `gunicorn` resolve to the venv.
ENV VIRTUAL_ENV=/opt/venv PATH=/opt/venv/bin:$PATH
RUN python -m venv "$VIRTUAL_ENV" \
 && python -m pip install --no-cache-dir --upgrade pip
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ffmpeg.wasm for the browser. Before the rest of the app, so that editing the
# app doesn't download it again.
COPY app/fetch_ffmpeg.py ./app/
RUN python app/fetch_ffmpeg.py

# Unprivileged user with no login shell or home. The app code stays owned by
# root, so the running process cannot modify it; only /app/instance is writable.
RUN groupadd --gid 1000 app \
 && useradd --uid 1000 --gid 1000 --no-create-home --shell /usr/sbin/nologin app \
 && mkdir -p /app/instance && chown app:app /app/instance
COPY app ./app

# yt-dlp and its JavaScript runtime (deno) keep caches under $HOME, and /tmp is
# the only writable place on a read-only filesystem
ENV HOME=/tmp

# Numeric so runtimes can verify non-root (e.g. Kubernetes runAsNonRoot)
USER 1000:1000

EXPOSE 8000
# Threaded workers: sync workers are killed mid-stream after 30s, truncating long
# downloads, and two slow downloads would occupy every worker. Full path so the
# venv's gunicorn is used even if the runtime overrides PATH. No control socket:
# it's only for the gunicornc admin tool.
CMD ["/opt/venv/bin/gunicorn", "-w", "2", "--worker-class", "gthread", "--threads", "8", "-b", "0.0.0.0:8000", "--worker-tmp-dir", "/tmp", "--no-control-socket", "--access-logfile", "-", "app:create_app()"]
