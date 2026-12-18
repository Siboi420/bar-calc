"""Download the browser runtime once, so the page loads locally (fast, offline).

Pyodide and its packages normally come from jsDelivr on every first load
(~12.5 MB, tens of seconds on a slow link). This puts them in web/vendor/,
which serve.py serves like any other file; web/worker.js then uses it when it
is present and falls back to the CDN otherwise.

Run with:  .venv/bin/python vendor.py
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

PYODIDE_VERSION = "0.28.2"
CDN = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE_VERSION}/full/"
VENDOR = Path(__file__).parent / "web" / "vendor"
# the runtime files the page needs before any package is loaded
RUNTIME = ["pyodide.mjs", "pyodide.asm.js", "pyodide.asm.wasm",
           "python_stdlib.zip", "pyodide-lock.json"]
# packages the worker imports (and openpyxl for the XLSX export)
PACKAGES = ["shapely", "numpy", "micropip", "packaging"]
# pure-Python wheels from PyPI for the XLSX export (micropip installs these)
PYPI_PACKAGES = [("et_xmlfile", "2.0.0"), ("openpyxl", "3.1.5")]


def _pypi_wheel(name: str, version: str) -> str:
    """Download URL of a package's pure-Python wheel (PyPI hashes the paths)."""
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            meta = json.loads(response.read())
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"PyPI lookup failed for {name} {version}: {exc}") from exc
    for entry in meta.get("urls", []):
        if entry.get("filename", "").endswith(("-py3-none-any.whl",
                                              "-py2.py3-none-any.whl")):
            return str(entry["url"])
    raise SystemExit(f"no pure-Python wheel for {name} {version}")


def _download(url: str, target: Path) -> int:
    if target.exists() and target.stat().st_size:
        return 0
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
    except OSError as exc:
        raise SystemExit(f"download failed: {url}: {exc}") from exc
    target.write_bytes(data)
    return len(data)


def main() -> None:
    VENDOR.mkdir(parents=True, exist_ok=True)
    lock_url = CDN + "pyodide-lock.json"
    lock_path = VENDOR / "pyodide-lock.json"
    _download(lock_url, lock_path)
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"could not read {lock_path}: {exc}") from exc

    files = list(RUNTIME) + [lock["packages"][name]["file_name"] for name in PACKAGES]
    total = 0
    for name in files:
        target = VENDOR / name
        size = _download(CDN + name, target)
        status = "cached" if size == 0 else f"{size / 1e6:.1f} MB"
        print(f"  {name:60} {status}")
        total += size
    for name, version in PYPI_PACKAGES:
        url = _pypi_wheel(name, version)
        target = VENDOR / url.rsplit("/", 1)[-1]
        size = _download(url, target)
        print(f"  {target.name:60} {'cached' if size == 0 else f'{size / 1e6:.1f} MB'}")
        total += size
    print(f"vendored into {VENDOR} ({total / 1e6:.1f} MB downloaded now)")


if __name__ == "__main__":
    sys.exit(main())
