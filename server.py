#!/usr/bin/env python3
"""Server for the Toshqin dashboard (Python standard library only).

    python server.py --pack /path/to/uzspace_ch1_sardoba_flood_pack     # static + live API
    python server.py                                                     # static only

Routes
  /                       web/ (dashboard)
  /data/...               outputs/web/ (layers, GeoJSON, JSON) — see FRONTEND_CONTRACT.md
  /outputs/...            outputs/ (submission files)
  GET  /api/health
  GET  /api/point?lat=&lon=
  POST /api/aoi           body: GeoJSON Feature/Polygon (EPSG:4326)
  POST /api/run           body: {"dvv_drop_db": -2, "post_vv_water_db": -15, "mmu_px": 50, "lee_size": 5}
  GET  /api/cache/<file>  overlays produced by /api/run
  GET  /api/export/<name> priority.csv | priority.geojson | summary.csv | validation.csv |
                          roads_by_class.csv | flood.geojson   (download)
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import traceback
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "outputs"
EXPORTS = {
    "priority.csv": OUT / "priority_locations.csv",
    "priority.geojson": OUT / "priority_locations.geojson",
    "summary.csv": OUT / "summary_metrics.csv",
    "validation.csv": OUT / "validation_results.csv",
    "roads_by_class.csv": OUT / "exposed_roads_by_class.csv",
    "flood.geojson": OUT / "web" / "flood.geojson",
}
mimetypes.add_type("application/geo+json", ".geojson")

ENGINE = None
CACHE = ROOT / "cache"


class Handler(SimpleHTTPRequestHandler):
    server_version = "Toshqin"

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT / "web"), **kw)

    # ---- helpers ---------------------------------------------------------------
    def _json(self, obj, status=HTTPStatus.OK):
        body = json.dumps(obj, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _file(self, path: Path, download: bool = False, max_age: int = 3600):
        path = path.resolve()
        if not path.is_file():
            return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        # Outputs are frozen per release tag; what-if overlays are keyed by a parameter hash.
        self.send_header("Cache-Control", f"public, max-age={max_age}")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="toshqin_{path.name}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _safe(self, base: Path, rel: str) -> Path | None:
        p = (base / rel).resolve()
        return p if p.is_relative_to(base.resolve()) else None

    def _need_engine(self) -> bool:
        if ENGINE is None:
            self._json({"error": "live API disabled — start with: python server.py --pack <PACK_DIR>"},
                       HTTPStatus.SERVICE_UNAVAILABLE)
            return False
        return True

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(n) or b"{}")

    # ---- routing ---------------------------------------------------------------
    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        try:
            if u.path.startswith("/data/"):
                p = self._safe(OUT / "web", u.path[len("/data/"):])
                return self._file(p) if p else self._json({"error": "bad path"}, HTTPStatus.BAD_REQUEST)
            if u.path.startswith("/outputs/"):
                p = self._safe(OUT, u.path[len("/outputs/"):])
                return self._file(p, download=True) if p else self._json({"error": "bad path"}, HTTPStatus.BAD_REQUEST)
            if u.path == "/api/health":
                return self._json(ENGINE.health() if ENGINE else {"status": "ok", "live": False})
            if u.path.startswith("/api/export/"):
                name = u.path.rsplit("/", 1)[-1]
                return self._file(EXPORTS[name], download=True, max_age=86400) if name in EXPORTS else \
                    self._json({"error": f"unknown export, choose from {sorted(EXPORTS)}"}, HTTPStatus.NOT_FOUND)
            if u.path.startswith("/api/cache/"):
                p = self._safe(CACHE, u.path.rsplit("/", 1)[-1])
                return self._file(p, max_age=86400) if p else self._json({"error": "bad path"}, HTTPStatus.BAD_REQUEST)
            if u.path == "/api/point":
                if not self._need_engine():
                    return
                q = parse_qs(u.query)
                return self._json(ENGINE.point(float(q["lat"][0]), float(q["lon"][0])))
            if u.path.startswith("/api/"):
                return self._json({"error": "unknown endpoint"}, HTTPStatus.NOT_FOUND)
            return super().do_HEAD() if self.command == "HEAD" else super().do_GET()
        except (KeyError, ValueError) as e:
            return self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
        except Exception:  # pragma: no cover
            traceback.print_exc()
            return self._json({"error": "internal error"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_HEAD(self):  # same routing and headers as GET, no body
        self.do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        if not self._need_engine():
            return
        try:
            if u.path == "/api/aoi":
                return self._json(ENGINE.aoi(self._body()))
            if u.path == "/api/run":
                return self._json(ENGINE.run(self._body()))
            return self._json({"error": "unknown endpoint"}, HTTPStatus.NOT_FOUND)
        except (KeyError, ValueError, TypeError) as e:
            return self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
        except Exception:  # pragma: no cover
            traceback.print_exc()
            return self._json({"error": "internal error"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def send_error(self, code, message=None, explain=None):  # JSON instead of the default HTML page
        try:
            self._json({"error": message or HTTPStatus(code).phrase.lower()}, code)
        except Exception:  # pragma: no cover - connection already broken
            pass

    def list_directory(self, path):  # never expose directory listings
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        return None

    def log_message(self, fmt, *args):
        if args and "/api/" in str(args[0]):
            sys.stderr.write("  %s\n" % (fmt % args))


def main() -> int:
    global ENGINE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", type=Path, help="data pack directory (enables the live API)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    if not (OUT / "web" / "meta.json").exists():
        print("outputs/web is missing — run: python run_pack.py --pack <PACK_DIR> --web", file=sys.stderr)
    if a.pack:
        from hydro.live import LiveEngine
        print("Loading data pack for the live API ...", flush=True)
        ENGINE = LiveEngine(a.pack, CACHE)
        print(f"  live API ready (frozen flood {ENGINE.frozen.area_ha:,.1f} ha)")
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"Toshqin dashboard: http://{a.host}:{a.port}   (Ctrl+C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
