"""Run the dependency-free emulator on a local loopback address."""

import argparse
import csv
import hmac
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import threading
import webbrowser
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .engine import Engine, Problem, token_hash
from .research import COLLECTIONS
from .intelligence import PROFILE_LIMIT, REFERENCE
from .model import Model, reject_constant
from .telemetry import EXPORTS, JSON_FIELDS

ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parents[1]
FRONTEND = PROJECT_ROOT / "frontend"
# Preserve existing public URLs while keeping the frontend outside the backend.
FRONTEND_ASSETS = {
    "index.html": "pages/index.html",
    "security-handset.html": "pages/security-handset.html",
    "register.html": "pages/register.html",
    "register.js": "scripts/register.js",
    "study-dashboard.js": "scripts/study-dashboard.js",
    "researcher.html": "pages/researcher.html",
    "handset.js": "scripts/handset.js",
    "researcher.js": "scripts/researcher.js",
    "intelligence-console.js": "scripts/intelligence-console.js",
    "style.css": "styles/style.css",
    "en.json": "locales/en.json",
    "rw.json": "locales/rw.json",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "USSD-Simulator/1"

    @property
    def engine(self):
        return self.server.engine

    def log_message(self, fmt, *args):
        if not self.command or (self.command in ("GET", "POST") and args[1:2] == ("200",)):
            return
        logging.debug("HTTP request %s", self.command)

    def _send(self, body, content_type, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status=200):
        self._send(json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                   "application/json; charset=utf-8", status)

    def _body(self, limit=16_384):
        if self.headers.get_content_type() != "application/json":
            raise Problem("json_required", 415)
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise Problem("invalid_request") from None
        if not 1 <= size <= limit:
            raise Problem("invalid_request", 413)
        payload = json.loads(self.rfile.read(size), parse_constant=reject_constant)
        if not isinstance(payload, dict):
            raise Problem("invalid_request")
        return payload

    def _researcher(self):
        authorization = self.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            raise Problem("researcher_required", 403)
        token = authorization.removeprefix("Bearer ")
        self.engine.researcher_auth(token)
        return token

    def _static(self, name):
        relative = FRONTEND_ASSETS.get(name)
        if relative is None:
            raise Problem("not_found", 404)
        path = FRONTEND / relative
        if not path.is_file():
            raise Problem("not_found", 404)
        media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self._send(path.read_bytes(), media + "; charset=utf-8")

    def _route(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            raise Problem("local_host_required", 403)
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{host}":
            raise Problem("origin_denied", 403)
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site") and (
            self.command == "POST" or self.path.startswith("/api/")
        ):
            raise Problem("origin_denied", 403)
        url = urlsplit(self.path)
        path = url.path
        device = self.headers.get("X-USSD-Device")
        if self.command == "GET":
            if path in ("/", "/live"):
                return self._static("index.html")
            if path == "/security-handset":
                return self._static("security-handset.html")
            if path == "/register":
                return self._static("register.html")
            if path == "/researcher":
                return self._static("researcher.html")
            static = re.fullmatch(r"/static/([a-z][a-z0-9.-]*\.(?:js|css|json))", path)
            if static:
                return self._static(static[1])
            session = re.fullmatch(r"/api/session/([A-Za-z0-9_-]{24})", path)
            if session:
                return self._json(self.engine.state(session[1], device))
            if path.startswith("/api/researcher/"):
                self._researcher()
                if path == "/api/researcher/study":
                    with self.engine.lock:
                        return self._json(self.engine.research.dashboard())
                if path == "/api/researcher/dashboard":
                    return self._json(self.engine.dashboard())
                if path == "/api/researcher/intelligence":
                    environment = parse_qs(url.query).get("environment", [None])[0]
                    return self._json(self.engine.intelligence_dashboard(environment))
                sections = {"network": "environment", "history": "network_state_history",
                            "observations": "requests", "alerts": "alerts", "configuration": "scenarios",
                            "models": "models", "performance": "performance", "security": "security"}
                section = path.removeprefix("/api/researcher/intelligence/")
                if section in sections:
                    environment = parse_qs(url.query).get("environment", [None])[0]
                    return self._json(self.engine.intelligence_dashboard(environment)[sections[section]])
                detail = re.fullmatch(r"/api/researcher/session/([A-Za-z0-9_-]{24})", path)
                if detail:
                    return self._json(self.engine.detail(detail[1]))
                if path == "/api/researcher/export/consolidated.zip":
                    return self._bundle()
                export = re.fullmatch(r"/api/researcher/export/([a-z_]+)\.(csv|json)", path)
                if export:
                    return self._export(*export.groups())
        if self.command == "POST":
            model_import = path == "/api/researcher/intelligence/import"
            if model_import:
                self._researcher()
            payload = self._body(2 * PROFILE_LIMIT + 1024 if model_import else 16_384)
            if path in ("/api/dial", "/api/live/dial"):
                return self._json(self.engine.dial(device, payload, live=path == "/api/live/dial"))
            if path == "/api/invite":
                return self._json(self.engine.invitation_info(payload.get("launch"), device))
            if path == "/api/study/register":
                with self.engine.lock, self.engine.db:
                    return self._json(self.engine.research.register(payload.get("entry"),token_hash(device),payload))
            feedback = re.fullmatch(r"/api/study/feedback/([A-Za-z0-9_-]{24})",path)
            if feedback:
                with self.engine.lock, self.engine.db:
                    return self._json(self.engine.research.feedback(feedback[1],token_hash(device),payload))
            action = re.fullmatch(r"/api/session/([A-Za-z0-9_-]{24})/(visible|reply|cancel)", path)
            if action:
                return self._json(self.engine.action(action[1], device, action[2], payload))
            if path == "/api/researcher/login":
                password = payload.get("password")
                if not isinstance(password, str) or not hmac.compare_digest(
                    password.encode("utf-8"), self.server.password
                ):
                    raise Problem("invalid_credentials", 403)
                return self._json({"token": self.engine.researcher_login()})
            if path.startswith("/api/researcher/"):
                token = self._researcher()
                if path == "/api/researcher/logout":
                    self.engine.researcher_logout(token)
                    return self._json({"ok": True})
                if path == "/api/researcher/study/entry":
                    with self.engine.lock, self.engine.db:
                        return self._json(self.engine.research.entry(payload))
                if path == "/api/researcher/invite":
                    return self._json(self.engine.invite(payload))
                if model_import:
                    return self._json(self.engine.import_intelligence(payload.get("profile_json")))
                if path == "/api/researcher/intelligence/synthetic":
                    return self._json(self.engine.synthetic_diagnostic(payload))
                drill = re.fullmatch(r"/api/researcher/session/([A-Za-z0-9_-]{24})/exposure", path)
                if drill:
                    return self._json(self.engine.exposure(drill[1], payload.get("mark")))
        raise Problem("not_found", 404)

    @staticmethod
    def _export_content(collection, extension, names, rows):
        filename = (collection if collection in EXPORTS else f"ussd-{collection}") + "." + extension
        if extension == "json":
            rows = [dict(row) for row in rows]
            for row in rows:
                for name in JSON_FIELDS | {"trace"}:
                    if isinstance(row.get(name), str):
                        row[name] = json.loads(row[name])
            body = json.dumps(rows, ensure_ascii=False, indent=2).encode("utf-8")
            return body, "application/json; charset=utf-8", filename
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, names)
        writer.writeheader()
        for row in rows:
            safe = dict(row)
            for key in ("subject", "participant_id"):
                if isinstance(safe.get(key), str) and safe[key].startswith(("-", "=", "+", "@")):
                    safe[key] = "'" + safe[key]
            writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value
                             for key, value in safe.items()})
        return buffer.getvalue().encode("utf-8"), "text/csv; charset=utf-8", filename

    def _export(self, collection, extension):
        body, media, filename = self._export_content(collection, extension, *self.engine.records(collection))
        return self._send(body, media, filename=filename)

    def _bundle(self):
        collections = (*EXPORTS, *COLLECTIONS, "sessions", "events", "operations", "payments", "ledger")
        with self.engine.lock:
            datasets = {name: self.engine.records(name) for name in collections}
        output = io.BytesIO()
        with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, records in datasets.items():
                extension = "json" if name in ("model_provenance", "intelligence_configuration") else "csv"
                body, _, filename = self._export_content(name, extension, *records)
                archive.writestr(filename, body)
        return self._send(output.getvalue(), "application/zip", filename="ussd-research-exports.zip")

    def _handle(self):
        try:
            self._route()
        except Problem as exc:
            self._json({"error": exc.code, "message": str(exc)}, exc.status)
        except (ValueError, UnicodeError) as exc:
            self._json({"error": "invalid_request", "message": str(exc)}, HTTPStatus.BAD_REQUEST)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            logging.exception("USSD request failed")
            self._json({"error": "server_error"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    do_GET = do_POST = _handle


def scheduler(engine, stop):
    while not stop.is_set():
        try:
            engine.tick()
        except Exception:
            logging.exception("Infrastructure scheduler failed")
            stop.wait(0.5)
        stop.wait(0.025)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="data/ussd.sqlite3")
    parser.add_argument("--open", action="store_true", help="Open the live handset in the default browser.")
    parser.add_argument("--profile", type=Path, default=REFERENCE if REFERENCE.is_file() else ROOT / "profiles" / "reference.json",
                        help="Stage 4 JSON, containing directory, or results ZIP")
    args = parser.parse_args()
    password = os.environ.get("USSD_RESEARCHER_PASSWORD")
    if password is not None and len(password) < 12:
        parser.error("USSD_RESEARCHER_PASSWORD must contain at least 12 characters.")
    runtime = Model.load_profile(args.profile)
    engine = Engine(args.db, runtime)
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.engine = engine
        server.password = (password or secrets.token_urlsafe(24)).encode("utf-8")
        live_url = f"http://127.0.0.1:{server.server_port}/live"
        print(f"Live handset {live_url}", flush=True)
        print(f"Practice     http://127.0.0.1:{server.server_port}/", flush=True)
        print(f"Researcher  http://127.0.0.1:{server.server_port}/researcher", flush=True)
        print(f"Reference   {runtime.metadata['status']}", flush=True)
        if password is None:
            print("Researcher password (current run): " + server.password.decode("ascii"), flush=True)
        stop = threading.Event()
        worker = threading.Thread(target=scheduler, args=(engine, stop), daemon=True)
        worker.start()
        if args.open:
            webbrowser.open(live_url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            worker.join()


if __name__ == "__main__":
    main()
