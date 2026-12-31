#!/usr/bin/env python3
"""Build the ArtCraft-on-phone GitHub Pages site from official web releases.

For each Crafting App with a web build, this script:
  1. queries the GitHub API for the latest release of storytold/<app>,
  2. downloads the official ``<app>-web-<version>.zip`` release asset,
  3. verifies it against the release's ``SHA256SUMS.txt`` asset when present,
  4. unzips it safely (zip-slip protected) into ``<out>/<app>/``,
  5. post-processes each app page for phones (PWA metas/manifest, viewport
     fitting, Arabic loading overlay + control bar, service worker),
  6. generates site-root icons + launcher manifest, writes
     ``<out>/versions.json``, copies ``index.html`` next to this script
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
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import zlib
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

# Apps with an official web build, in website display order.
# StencilCraft is desktop-only (no web build) and intentionally absent.
# FilmCraft ships an official filmcraft-web-*.zip release asset.
APPS = [
    "photocraft",
    "vectorcraft",
    "filmcraft",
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

    try:
        post_process_app(app, dest, version)
    except Exception as exc:  # wrapper must never fail an otherwise good app
        warn(f"{app}: phone wrapper post-processing failed ({exc}); app left as-is")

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


# ---------------------------------------------------------------------------
# Phone wrapper: injected into each app's index.html at build time.
#
# The upstream web builds are desktop-first: on a phone in portrait the UI
# is wider than the screen and gets clipped, first load is a long dark
# screen with little feedback, and there is no home-screen/PWA behaviour.
# We cannot change the apps, so each app page gets a small self-contained
# wrapper (no external dependencies) that:
#   * fits the full desktop UI into portrait width (viewport width=1152)
#     and uses the real device width in landscape, with a user toggle;
#   * shows an Arabic loading overlay until the app's own loading element
#     goes away (with hard fallbacks so it can never trap the user);
#   * adds a small collapsible Arabic control bar (home / fullscreen /
#     fit-vs-actual size);
#   * registers a conservative cache-first service worker so repeat loads
#     do not re-download tens of MB of WebAssembly.
# ---------------------------------------------------------------------------

APP_DISPLAY_NAMES = {
    "photocraft": "PhotoCraft",
    "filmcraft": "FilmCraft",
    "vectorcraft": "VectorCraft",
    "lightcraft": "LightCraft",
    "pdfcraft": "PdfCraft",
    "effectcraft": "EffectCraft",
    "anicraft": "AniCraft",
    "designcraft": "DesignCraft",
    "figcraft": "FigCraft",
    "texturecraft": "TextureCraft",
    "materialcraft": "MaterialCraft",
    "soundcraft": "SoundCraft",
    "wordcraft": "WordCraft",
    "deckcraft": "DeckCraft",
    "cadcraft": "CADCraft",
    "gridcraft": "GridCraft",
    "craft-anything": "Craft Anything",
}

WRAPPER_MARKER = "<!-- artcraft-phone-wrapper:v1 -->"

# __AC_APP_NAME__ is replaced with the app display name at build time.
WRAPPER_HTML = r"""
<!-- artcraft-phone-wrapper:v1 -->
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="__AC_APP_NAME__">
<meta name="theme-color" content="#111318">
<link rel="apple-touch-icon" href="../apple-touch-icon.png">
<link rel="manifest" href="./manifest.webmanifest">
<style>
  #ac-wait{position:fixed;inset:0;z-index:2147483000;display:flex;flex-direction:column;
    align-items:center;justify-content:center;gap:calc(14px*var(--ac-u,1));
    background:rgba(13,14,18,.88);color:#f4f1ea;text-align:center;
    font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Tahoma,Arial,sans-serif;
    padding:calc(24px*var(--ac-u,1));pointer-events:none;transition:opacity .35s ease}
  #ac-wait.ac-hide{opacity:0}
  #ac-wait .ac-spin{width:calc(46px*var(--ac-u,1));height:calc(46px*var(--ac-u,1));
    border-radius:50%;border:calc(4px*var(--ac-u,1)) solid rgba(232,179,75,.25);
    border-top-color:#e8b34b;animation:ac-rot 1s linear infinite}
  @keyframes ac-rot{to{transform:rotate(360deg)}}
  #ac-wait p{margin:0;font-size:calc(17px*var(--ac-u,1));line-height:1.6;max-width:34em}
  #ac-wait .ac-sub{color:#b9b4a8;font-size:calc(14px*var(--ac-u,1))}
  #ac-wait button{pointer-events:auto;background:rgba(255,255,255,.08);color:#f4f1ea;
    border:1px solid rgba(255,255,255,.35);border-radius:999px;cursor:pointer;
    font-size:calc(14px*var(--ac-u,1));padding:calc(7px*var(--ac-u,1)) calc(18px*var(--ac-u,1))}
  #ac-bar{position:fixed;left:50%;transform:translateX(-50%);z-index:2147483001;
    bottom:calc(env(safe-area-inset-bottom,0px) + 10px*var(--ac-u,1));
    display:flex;align-items:center;gap:calc(6px*var(--ac-u,1));direction:rtl;
    background:rgba(17,19,24,.72);border:1px solid rgba(255,255,255,.18);
    border-radius:999px;padding:calc(5px*var(--ac-u,1)) calc(8px*var(--ac-u,1));
    font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Tahoma,Arial,sans-serif;
    backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);
    opacity:.92;transition:opacity .4s ease;max-width:96vw}
  #ac-bar.ac-dim{opacity:.38}
  #ac-bar a,#ac-bar button{color:#f4f1ea;text-decoration:none;background:transparent;
    border:0;cursor:pointer;white-space:nowrap;border-radius:999px;
    font-size:calc(13.5px*var(--ac-u,1));line-height:1.3;
    padding:calc(6px*var(--ac-u,1)) calc(10px*var(--ac-u,1))}
  #ac-bar a:active,#ac-bar button:active{background:rgba(232,179,75,.35)}
  #ac-bar .ac-handle{color:#e8b34b;font-weight:700;padding-inline:calc(6px*var(--ac-u,1))}
  #ac-bar.ac-collapsed a,#ac-bar.ac-collapsed .ac-opt{display:none}
</style>
<script>
(function(){
  'use strict';
  var FIT_WIDTH = 1152;
  var startTime = Date.now();
  var loadTime = null;
  window.addEventListener('load', function(){ loadTime = Date.now(); });

  function phoneLike(){
    try{
      if(window.matchMedia && window.matchMedia('(pointer:coarse)').matches) return true;
    }catch(e){}
    return Math.min(window.screen.width||9999, window.screen.height||9999) < 820;
  }
  if(!phoneLike()) return; /* desktop: leave the app exactly as upstream made it */

  /* ---- viewport fitting ----------------------------------------------- */
  var meta = document.querySelector('meta[name="viewport"]');
  if(!meta){
    meta = document.createElement('meta');
    meta.setAttribute('name','viewport');
    document.head.appendChild(meta);
  }
  var storeKey = 'ac-viewport-mode:' + location.pathname;
  var mode = null; /* 'fit' | 'actual' | null = automatic by orientation */
  try{ mode = sessionStorage.getItem(storeKey); }catch(e){}
  if(mode !== 'fit' && mode !== 'actual') mode = null;

  function isPortrait(){
    return window.innerHeight >= window.innerWidth;
  }
  function effectiveFit(){
    if(mode === 'fit') return true;
    if(mode === 'actual') return false;
    return isPortrait();
  }
  function applyViewport(){
    var fit = effectiveFit();
    meta.setAttribute('content', fit
      ? 'width=' + FIT_WIDTH + ', viewport-fit=cover'
      : 'width=device-width, initial-scale=1, viewport-fit=cover');
    /* In fit mode the layout viewport is FIT_WIDTH wide but shown on a
       ~390px screen, so wrapper UI would render at ~1/3 size. Scale its
       fonts/padding back up via --ac-u. */
    var screenW = Math.min(window.screen.width||390, window.screen.height||390);
    var u = fit ? Math.min(3.2, Math.max(1, FIT_WIDTH / Math.max(300, screenW))) : 1;
    document.documentElement.style.setProperty('--ac-u', String(u));
    var toggle = document.getElementById('ac-fit-toggle');
    if(toggle) toggle.textContent = fit ? 'حجم فعلي' : 'ملاءمة الشاشة';
  }
  applyViewport();

  var resizeTimer = null, lastPortrait = isPortrait();
  function onGeometryChange(){
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function(){
      var p = isPortrait();
      if(p !== lastPortrait){ lastPortrait = p; applyViewport(); }
    }, 180);
  }
  window.addEventListener('orientationchange', onGeometryChange);
  window.addEventListener('resize', onGeometryChange);

  /* ---- loading overlay + control bar ----------------------------------- */
  var overlay = null, overlayGone = false, pollTimer = null, observer = null;
  function hideOverlay(){
    if(overlayGone) return;
    overlayGone = true;
    if(pollTimer) clearInterval(pollTimer);
    if(observer) observer.disconnect();
    if(overlay){
      overlay.classList.add('ac-hide');
      setTimeout(function(){ if(overlay && overlay.parentNode) overlay.parentNode.removeChild(overlay); }, 420);
    }
  }
  function loadingElements(){
    return Array.prototype.slice.call(document.querySelectorAll('[id*="loading" i]'))
      .filter(function(el){ return el.id !== 'ac-wait'; });
  }
  function elementVisible(el){
    try{
      var s = window.getComputedStyle(el);
      if(s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) return false;
      return el.getClientRects().length > 0;
    }catch(e){ return false; }
  }
  var sawLoading = false;
  function checkOverlay(){
    if(overlayGone) return;
    var els = loadingElements();
    if(els.length) sawLoading = true;
    var now = Date.now();
    if(sawLoading && !els.some(elementVisible)){ hideOverlay(); return; }
    if(loadTime && document.querySelector('canvas') && now - loadTime >= 12000){
      hideOverlay(); return;
    }
    if(now - startTime >= 90000) hideOverlay();
  }

  function buildUi(){
    if(!document.body) return;
    overlay = document.createElement('div');
    overlay.id = 'ac-wait';
    overlay.setAttribute('dir','rtl');
    overlay.setAttribute('lang','ar');
    overlay.innerHTML =
      '<div class="ac-spin" aria-hidden="true"></div>' +
      '<p>جارٍ تحميل التطبيق…</p>' +
      '<p class="ac-sub">أول مرة قد يستغرق التحميل وقتًا (عشرات الميغابايتات). ' +
      'يُفضّل الوضع الأفقي، واحفظ عملك وصدّره قبل الإغلاق.</p>' +
      '<button type="button" id="ac-wait-hide">إخفاء</button>';
    document.body.appendChild(overlay);
    document.getElementById('ac-wait-hide').addEventListener('click', hideOverlay);

    var bar = document.createElement('nav');
    bar.id = 'ac-bar';
    bar.setAttribute('dir','rtl');
    bar.setAttribute('lang','ar');
    bar.setAttribute('aria-label','أدوات الهاتف');
    var fsSupported = !!(document.fullscreenEnabled || document.webkitFullscreenEnabled);
    bar.innerHTML =
      '<button type="button" class="ac-handle" id="ac-bar-handle" aria-label="طي أو إظهار الشريط">☰</button>' +
      '<a href="../">الرئيسية</a>' +
      (fsSupported ? '<button type="button" class="ac-opt" id="ac-fs">ملء الشاشة</button>' : '') +
      '<button type="button" class="ac-opt" id="ac-fit-toggle"></button>';
    document.body.appendChild(bar);
    applyViewport(); /* sets toggle label + --ac-u now that the bar exists */

    var dimTimer = null;
    function wake(){
      bar.classList.remove('ac-dim');
      clearTimeout(dimTimer);
      dimTimer = setTimeout(function(){ bar.classList.add('ac-dim'); }, 4000);
    }
    bar.addEventListener('pointerdown', wake);
    wake();

    document.getElementById('ac-bar-handle').addEventListener('click', function(){
      bar.classList.toggle('ac-collapsed');
      wake();
    });
    var fsBtn = document.getElementById('ac-fs');
    if(fsBtn){
      fsBtn.addEventListener('click', function(){
        try{
          if(document.fullscreenElement || document.webkitFullscreenElement){
            (document.exitFullscreen || document.webkitExitFullscreen).call(document);
          }else{
            var el = document.documentElement;
            (el.requestFullscreen || el.webkitRequestFullscreen).call(el);
          }
        }catch(e){}
        wake();
      });
    }
    document.getElementById('ac-fit-toggle').addEventListener('click', function(){
      mode = effectiveFit() ? 'actual' : 'fit';
      try{ sessionStorage.setItem(storeKey, mode); }catch(e){}
      lastPortrait = isPortrait();
      applyViewport();
      wake();
    });

    pollTimer = setInterval(checkOverlay, 500);
    if(window.MutationObserver){
      observer = new MutationObserver(checkOverlay);
      observer.observe(document.body, {childList:true, subtree:true,
        attributes:true, attributeFilter:['style','class','hidden']});
    }
    setTimeout(hideOverlay, 90000); /* hard fallback: never trap the user */
    checkOverlay();
  }
  if(document.readyState === 'loading'){
    document.addEventListener('DOMContentLoaded', buildUi);
  }else{
    buildUi();
  }

  /* ---- service worker (repeat-load cache) ------------------------------ */
  if('serviceWorker' in navigator){
    window.addEventListener('load', function(){
      try{
        navigator.serviceWorker.register('./sw.js', {scope:'./', updateViaCache:'none'})
          .catch(function(){});
      }catch(e){}
    });
  }
})();
</script>
"""

SERVICE_WORKER_JS = r"""/* ArtCraft phone wrapper service worker for __AC_APP_ID__ (__AC_VERSION__).
   Cache-first for same-origin GETs under this app's path, so repeat loads
   do not re-download the WebAssembly build. The cache name carries the app
   version, so a weekly rebuild invalidates the old cache on activate.
   Conservative by design: anything unexpected falls back to the network. */
'use strict';
var CACHE = 'artcraft-__AC_APP_ID__-__AC_VERSION__';
var PREFIX = 'artcraft-__AC_APP_ID__-';

self.addEventListener('install', function(event){
  event.waitUntil(self.skipWaiting().catch(function(){}));
});

self.addEventListener('activate', function(event){
  event.waitUntil(
    caches.keys().then(function(names){
      return Promise.all(names.map(function(name){
        if(name.indexOf(PREFIX) === 0 && name !== CACHE) return caches.delete(name);
        return null;
      }));
    }).then(function(){ return self.clients.claim(); }).catch(function(){})
  );
});

self.addEventListener('fetch', function(event){
  try{
    var req = event.request;
    if(req.method !== 'GET') return;
    if(req.headers && req.headers.get('range')) return;
    var url = new URL(req.url);
    if(url.origin !== self.location.origin) return;
    var scopePath = new URL(self.registration.scope).pathname;
    if(url.pathname.indexOf(scopePath) !== 0) return;
    event.respondWith(
      caches.match(req, {ignoreSearch:false}).then(function(cached){
        if(cached) return cached;
        return fetch(req).then(function(resp){
          if(resp && resp.ok && resp.status === 200 && resp.type === 'basic'){
            var copy = resp.clone();
            event.waitUntil(
              caches.open(CACHE).then(function(cache){ return cache.put(req, copy); })
                .catch(function(){ /* quota etc.: app still works uncached */ })
            );
          }
          return resp;
        });
      }).catch(function(){ return fetch(req); })
    );
  }catch(e){
    /* Never break the app because of the wrapper. */
  }
});
"""


def _safe_cache_token(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "unknown"


def write_app_manifest(app: str, dest: Path) -> None:
    """Write <app>/manifest.webmanifest, merging any upstream manifest."""
    manifest: dict = {}
    existing = dest / "manifest.webmanifest"
    if existing.exists():
        try:
            parsed = json.loads(existing.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                manifest = parsed
        except (OSError, ValueError):
            manifest = {}
    name = APP_DISPLAY_NAMES.get(app, app)
    manifest.update({
        "name": name,
        "short_name": name,
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "orientation": "landscape",
        "background_color": "#111318",
        "theme_color": "#111318",
    })
    icons = [i for i in manifest.get("icons", []) if isinstance(i, dict)]
    have = {i.get("src") for i in icons}
    for src, sizes in (("../icon-192.png", "192x192"), ("../icon-512.png", "512x512")):
        if src not in have:
            icons.append({"src": src, "sizes": sizes, "type": "image/png", "purpose": "any"})
    manifest["icons"] = icons
    existing.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def post_process_app(app: str, dest: Path, version: str) -> None:
    """Inject the phone wrapper into an unpacked app and add PWA files."""
    index = dest / "index.html"
    if index.exists():
        html = index.read_text(encoding="utf-8", errors="replace")
        if WRAPPER_MARKER not in html:
            snippet = WRAPPER_HTML.replace(
                "__AC_APP_NAME__", APP_DISPLAY_NAMES.get(app, app)
            )
            lowered = html.lower()
            pos = lowered.rfind("</head>")
            if pos == -1:
                pos = lowered.find("<body")
            if pos == -1:
                warn(f"{app}: no </head> or <body> in index.html; wrapper not injected")
            else:
                html = html[:pos] + snippet + html[pos:]
                index.write_text(html, encoding="utf-8")
    write_app_manifest(app, dest)
    sw = (SERVICE_WORKER_JS
          .replace("__AC_APP_ID__", _safe_cache_token(app))
          .replace("__AC_VERSION__", _safe_cache_token(version)))
    (dest / "sw.js").write_text(sw, encoding="utf-8")


def _png_bytes(size: int) -> bytes:
    """Render a dark icon with golden concentric mandala circles (stdlib)."""
    bg = (17, 19, 24)
    gold = (232, 179, 75)
    cream = (244, 241, 234)
    rings = [(0.16, 0.030), (0.32, 0.022), (0.50, 0.030), (0.68, 0.022), (0.86, 0.034)]
    dot_rings = [(0.41, 16, 0.038), (0.59, 24, 0.042), (0.77, 32, 0.036)]
    rows = bytearray()
    for y in range(size):
        rows.append(0)  # PNG filter: none
        dy = (2.0 * (y + 0.5) / size) - 1.0
        for x in range(size):
            dx = (2.0 * (x + 0.5) / size) - 1.0
            r = math.hypot(dx, dy)
            glow = 0.0
            for radius, width in rings:
                glow = max(glow, 1.0 - abs(r - radius) / width)
            if r > 0.02:
                theta = math.atan2(dy, dx)
                for radius, count, dot in dot_rings:
                    step = 2.0 * math.pi / count
                    off = abs((theta % step) - step / 2.0)
                    dist = math.hypot(r - radius, radius * off)
                    glow = max(glow, 1.0 - dist / dot)
            glow = max(0.0, min(1.0, glow))
            if r < 0.085:  # filled centre
                glow = max(glow, min(1.0, (0.085 - r) / 0.02 + 0.6))
            base = cream if r < 0.085 else gold
            rows.extend(
                round(bg[i] + (base[i] - bg[i]) * glow) for i in range(3)
            )

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8-bit RGB
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


def write_root_assets(out_dir: Path) -> None:
    """Site-root icons + launcher manifest (referenced by app wrappers)."""
    for filename, size in (("icon-192.png", 192), ("icon-512.png", 512),
                           ("apple-touch-icon.png", 180)):
        (out_dir / filename).write_bytes(_png_bytes(size))
    manifest = {
        "name": "ArtCraft على الهاتف",
        "short_name": "ArtCraft",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#111318",
        "theme_color": "#111318",
        "icons": [
            {"src": "./icon-192.png", "sizes": "192x192",
             "type": "image/png", "purpose": "any"},
            {"src": "./icon-512.png", "sizes": "512x512",
             "type": "image/png", "purpose": "any"},
        ],
    }
    (out_dir / "manifest.webmanifest").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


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
    try:
        write_root_assets(out_dir)
    except Exception as exc:
        warn(f"site-root icons/manifest failed ({exc}); launcher still works")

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
