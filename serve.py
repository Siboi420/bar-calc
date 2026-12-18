"""Serve the browser app: static files from web/ plus the Python core modules.

The calculation runs *in the browser* (Pyodide loads the same calc.py), so this
is only a static server with a few extra routes for the .py files. No API, no
dependencies.

Run with:  .venv/bin/python serve.py   then open http://127.0.0.1:8000
"""
from __future__ import annotations

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent
WEB_DIR = ROOT / "web"
# modules Pyodide imports inside the browser (bare-name imports, flat layout)
CORE_MODULES = ("calc.py", "model.py", "units.py", "shapes.py", "project_io.py",
                "export.py", "ifc_lite.py", "cli.py", "web_api.py")


# Pyodide needs these served with their real types (a wrong wasm type makes
# WebAssembly.instantiateStreaming fail).
MIME_TYPES = {
    ".wasm": "application/wasm",
    ".mjs": "text/javascript",
    ".whl": "application/octet-stream",
    ".zip": "application/zip",
    ".json": "application/json",
}


class Handler(SimpleHTTPRequestHandler):
    """web/ as the document root; /core/<module>.py serves the Python core."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def guess_type(self, path) -> str:
        suffix = Path(str(path)).suffix.lower()
        return MIME_TYPES.get(suffix) or super().guess_type(path)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path.startswith("/core/"):
            self._send_core(path[len("/core/"):])
            return
        super().do_GET()

    def _send_core(self, name: str) -> None:
        if name not in CORE_MODULES:
            self.send_error(404, "unknown core module")
            return
        body = (ROOT / name).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        pass  # keep the console quiet; the page reports its own errors


def make_server(port: int = 8000, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    server = make_server()
    host, port = server.server_address[:2]
    print(f"bar-calc web: http://{host}:{port}  (Ctrl+C to stop)")
    if not (WEB_DIR / "vendor" / "pyodide-lock.json").exists():
        print("  no local runtime: the page will download Pyodide from the CDN")
        print("  run `.venv/bin/python vendor.py` once for fast, offline loads")
    print("  WebGPU needs chromium's --enable-unsafe-webgpu flag on this machine;")
    print("  without it the 3D view uses the WebGL2 fallback")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
