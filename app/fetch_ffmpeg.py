"""Download ffmpeg.wasm into app/static/ffmpeg, where the browser loads it from.

It's 35 MB, too big to keep in git. The Docker build runs this for you.

Usage: python -m app.fetch_ffmpeg
"""
import base64
import hashlib
import io
import tarfile
import urllib.request
from pathlib import Path

DEST = Path(__file__).parent / "static" / "ffmpeg"

# npm tarball -> (its published sha512, {file or folder in it: where it goes in DEST}).
# Keep both packages on the same version. Hashes: npm view @ffmpeg/core dist.integrity
PACKAGES = {
    "https://registry.npmjs.org/@ffmpeg/ffmpeg/-/ffmpeg-0.13.0.tgz": (
        "u/Oni6b2l3MuG11V+ymCrnqfNNyX3XdL5zL3E0/NkrE4wMINiiRipwDp8OroNmI4GqXnATX0gGpTNd0k+/ZcEw==",
        {f"package/dist/esm/{name}.js": f"{name}.js"
         for name in ("index", "classes", "const", "errors", "types", "utils", "worker")},
    ),
    "https://registry.npmjs.org/@ffmpeg/core/-/core-0.13.0.tgz": (
        "X1UxYeEXkfL26KLzw6sRw/fOq42rtNDHGyue1sX8gOTGVe5QHTaEgvD7Tu/fgQdoCqONrVHLaV2DZeK8xGJdPQ==",
        {f"package/dist/esm/{name}": name for name in ("ffmpeg-core.js", "ffmpeg-core.wasm")},
    ),
}


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    for url, (sha512, files) in PACKAGES.items():
        print(f"Fetching {url}")
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = resp.read()
        if base64.b64encode(hashlib.sha512(data).digest()).decode() != sha512:
            raise SystemExit(f"Checksum mismatch for {url}")
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for member, name in files.items():
                (DEST / name).write_bytes(tar.extractfile(member).read())


if __name__ == "__main__":
    main()
