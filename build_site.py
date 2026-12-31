#!/usr/bin/env python3
"""Build the ArtCraft-on-phone GitHub Pages site from official web releases.

For each Crafting App with a web build, this script:
  1. queries the GitHub API for the latest release of storytold/<app>,
  2. downloads the official ``<app>-web-<version>.zip`` release asset,
  3. verifies it against the release's ``SHA256SUMS.txt`` asset when present,
  4. unzips it safely (zip-slip protected) into ``<out>/<app>/``,
  5. writes ``<out>/versions.json``, copies ``index.html`` next to this script
     into ``<out>/`` and creates ``<out>/.nojekyll``.

Standard library only, so it runs the same locally and in GitHub Actions.
Set ``GITHUB_TOKEN`` in the environment to raise GitHub API rate limits
(the workflow passes the built-in Actions token).

A missing/failed app is skipped with a warning; the build only fails if
zero apps succeed.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

# Apps with an official web build, in website display order.
# FilmCraft and StencilCraft are desktop-only and intentionally absent.
APPS = [
    "photocraft",
    "vectorcraft",
    "lightcraft",
    "pdfcraft",
    "effectcraft",
    "anicraft",
    "designcraft",
    "figcraft",
    "texturecraft",
    "materialcraft",
    "soundcraft",
    "wordcraft",
    "deckcraft",
    "cadcraft",
    "gridcraft",
    "craft-anything",
]

OWNER = "storytold"
API_ROOT = "https://api.github.com"
USER_AGENT = "artcraft-mobile-pages-builder/1.0 (+https://github.com/storytold)"


def log(msg: str) -> None:
    print(msg, flush=True)


def warn(msg: str) -> None:
    print(f"WARNING: {msg}", file=sys.stderr, flush=True)


def http_get_json(url: str) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download(url: str, dest: Path) -> str:
    """Download url to dest, returning the sha256 hex digest."""
    headers = {"User-Agent": USER_AGENT}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    # Only send the token to GitHub hosts, never to a redirected third party
    # (urllib strips Authorization on cross-host redirects for us, but be safe).
    if token and ("github.com" in url or "githubusercontent.com" in url):
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    digest = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=300) as resp, open(dest, "wb") as fh:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            fh.write(chunk)
    return digest.hexdigest()


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse a SHA256SUMS.txt body into {filename: sha256}."""
    sums: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts
        name = name.strip().lstrip("*").strip()
        # Entries may carry a path prefix; key by basename too.
        sums[name] = digest.lower()
        sums[PurePosixPath(name).name] = digest.lower()
    return sums


def safe_extract(zip_path: Path, dest: Path) -> int:
    """Extract zip_path into dest with zip-slip protection.

    Strips a single top-level folder when the archive has no index.html at
    its root but exactly one top-level directory containing one.
    Returns total unzipped bytes.
    """
    with zipfile.ZipFile(zip_path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        names = [PurePosixPath(i.filename) for i in infos]

        strip_prefix: str | None = None
        if not any(n.as_posix() == "index.html" for n in names):
            top_levels = {n.parts[0] for n in names if len(n.parts) > 1}
            if len(top_levels) == 1:
                candidate = next(iter(top_levels))
                if any(n.as_posix() == f"{candidate}/index.html" for n in names):
                    strip_prefix = candidate

        dest.mkdir(parents=True, exist_ok=True)
        dest_resolved = dest.resolve()
        total = 0
        for info, name in zip(infos, names):
            parts = name.parts
            if strip_prefix and parts and parts[0] == strip_prefix:
                parts = parts[1:]
            if not parts:
                continue
            # Reject absolute paths and traversal before joining.
            if name.is_absolute() or ".." in parts:
                raise ValueError(f"unsafe path in zip: {info.filename!r}")
            target = dest.joinpath(*parts)
            if not str(target.resolve()).startswith(str(dest_resolved) + os.sep):
                raise ValueError(f"zip entry escapes destination: {info.filename!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as fh:
                shutil.copyfileobj(src, fh, length=1024 * 1024)
            total += target.stat().st_size
        return total


def pick_web_asset(app: str, assets: list[dict]) -> dict | None:
    """Pick the official web zip asset for an app from a release's assets."""
    zips = [a for a in assets if a.get("name", "").lower().endswith(".zip")]
    exact = [a for a in zips if a["name"].lower().startswith(f"{app}-web-")]
    if exact:
        return exact[0]
    generic = [a for a in zips if "-web-" in a["name"].lower() or a["name"].lower().endswith("-web.zip")]
    return generic[0] if generic else None


def build_app(app: str, out_dir: Path, tmp_dir: Path) -> dict:
    """Download and unpack one app. Raises on failure (caller warns/skips)."""
    release = http_get_json(f"{API_ROOT}/repos/{OWNER}/{app}/releases/latest")
    version = release.get("tag_name") or release.get("name") or "unknown"
    assets = release.get("assets") or []

    asset = pick_web_asset(app, assets)
    if asset is None:
        raise RuntimeError(f"no *-web-*.zip asset in latest release ({version})")

    zip_path = tmp_dir / asset["name"]
    digest = download(asset["browser_download_url"], zip_path)
    zip_size = zip_path.stat().st_size

    # Verify against SHA256SUMS.txt when the release publishes one.
    verified: bool | None = None
    sums_asset = next(
        (a for a in assets if a.get("name", "").upper() == "SHA256SUMS.TXT"), None
    )
    if sums_asset is not None:
        sums_path = tmp_dir / f"{app}-SHA256SUMS.txt"
        download(sums_asset["browser_download_url"], sums_path)
        expected = parse_sha256sums(sums_path.read_text(encoding="utf-8", errors="replace")).get(asset["name"])
        if expected:
            verified = expected == digest
            if not verified:
                raise RuntimeError(
                    f"SHA256 mismatch for {asset['name']}: expected {expected}, got {digest}"
                )
        else:
            warn(f"{app}: {asset['name']} not listed in SHA256SUMS.txt; skipping verification")

    dest = out_dir / app
    if dest.exists():
        shutil.rmtree(dest)
    unzipped = safe_extract(zip_path, dest)
    zip_path.unlink(missing_ok=True)

    if not (dest / "index.html").exists():
        warn(f"{app}: no index.html at {dest} after unzip; the app may not load from ./{app}/")

    return {
        "version": version,
        "asset": asset["name"],
        "zip_bytes": zip_size,
        "unzipped_bytes": unzipped,
        "sha256": digest,
        "sha256_verified": verified,
        "release_url": release.get("html_url"),
        "has_index_html": (dest / "index.html").exists(),
    }


def dir_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
    return f"{n:.1f} GB"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="site", help="output site directory (default: site)")
    parser.add_argument("--apps", nargs="*", default=None,
                        help="only build these app ids (default: all web apps)")
    parser.add_argument("--jobs", type=int, default=4,
                        help="parallel downloads (default: 4)")
    args = parser.parse_args(argv)

    apps = args.apps or APPS
    unknown = [a for a in apps if a not in APPS]
    if unknown:
        warn(f"unknown app id(s) ignored: {', '.join(unknown)}")
        apps = [a for a in apps if a in APPS]
    if not apps:
        print("ERROR: no valid apps to build", file=sys.stderr)
        return 1

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    results: dict[str, dict] = {}
    failures: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="artcraft-web-") as tmp:
        tmp_dir = Path(tmp)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            futures = {pool.submit(build_app, app, out_dir, tmp_dir): app for app in apps}
            for future in concurrent.futures.as_completed(futures):
                app = futures[future]
                try:
                    results[app] = future.result()
                except Exception as exc:  # per-app failure: warn and continue
                    failures[app] = f"{type(exc).__name__}: {exc}"
                    warn(f"{app}: skipped ({failures[app]})")

    if not results:
        print("ERROR: zero apps built successfully", file=sys.stderr)
        return 1

    # Launcher + Pages plumbing.
    index_src = Path(__file__).resolve().parent / "index.html"
    if index_src.exists():
        shutil.copyfile(index_src, out_dir / "index.html")
    else:
        warn(f"index.html not found next to build script ({index_src}); site has no launcher")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    versions = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": f"https://github.com/{OWNER}",
        "apps": {app: results[app] for app in APPS if app in results},
        "failed": failures,
    }
    (out_dir / "versions.json").write_text(
        json.dumps(versions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    log("")
    log(f"{'app':<16} {'version':<12} {'zip':>10} {'unzipped':>10}  sha256")
    for app in APPS:
        if app in results:
            r = results[app]
            mark = "verified" if r["sha256_verified"] else ("no sums" if r["sha256_verified"] is None else "FAILED")
            log(f"{app:<16} {r['version']:<12} {human(r['zip_bytes']):>10} {human(r['unzipped_bytes']):>10}  {mark}")
        elif app in failures:
            log(f"{app:<16} {'SKIPPED':<12}  {failures[app]}")

    total = dir_size(out_dir)
    log("")
    log(f"Built {len(results)}/{len(apps)} apps into {out_dir}")
    log(f"Total site size: {human(total)} ({total} bytes)")
    if total > 1024**3:
        warn("site exceeds the GitHub Pages 1 GB published-site limit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
