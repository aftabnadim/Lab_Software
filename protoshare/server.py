"""Small local web server: the user interface runs in the default browser,
but only this computer can reach it (it listens on 127.0.0.1)."""

import json
import mimetypes
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import __version__
from .config import clean_path, load_config, save_config
from .storage import (NEW_PROTOCOL_TEMPLATE, STATUSES, Conflict, Library, LibraryError,
                      NotFound)

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
MAX_JSON_BYTES = 10 * 1024 * 1024
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
INLINE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf",
                "text/plain")
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self'; object-src 'none'; frame-src 'self'; frame-ancestors 'self'; "
       "base-uri 'none'; form-action 'none'")


class AppState:
    def __init__(self, library_override=None):
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.config = load_config()
        if library_override:
            self.config["library_path"] = clean_path(library_override)
        self.library = None
        self.library_error = ""
        self.open_library()
        self.server = None

    def open_library(self):
        self.library, self.library_error = None, ""
        path = self.config.get("library_path")
        if not path:
            return
        try:
            self.library = Library(path)
        except LibraryError as e:
            self.library_error = str(e)
        except OSError as e:
            self.library_error = "Cannot open the library folder: %s" % e

    def require_library(self):
        if not self.library:
            raise LibraryError("No protocol library is open. Choose one in Settings.")
        return self.library

    @property
    def user(self):
        return self.config.get("user_name", "")


ROUTES = []


def route(method, pattern):
    regex = re.compile("^" + pattern + "$")

    def deco(fn):
        ROUTES.append((method, regex, fn))
        return fn
    return deco


PID = r"(?P<pid>[a-z0-9][a-z0-9-]{0,80})"


class Handler(BaseHTTPRequestHandler):
    server_version = "ProtoShare"
    protocol_version = "HTTP/1.1"
    state = None  # set by make_server

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    # ---- plumbing ----------------------------------------------------------

    def _host_ok(self):
        host = (self.headers.get("Host") or "").lower()
        port = self.server.server_address[1]
        return host in ("127.0.0.1:%d" % port, "localhost:%d" % port)

    def _send(self, status, body=b"", ctype="application/json; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _error(self, status, message, extra=None):
        payload = {"error": message}
        payload.update(extra or {})
        self._json(payload, status)

    def _raw_body(self, limit):
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise LibraryError("Upload is too large.")
        return self.rfile.read(length) if length else b""

    def json_body(self):
        raw = self._raw_body(MAX_JSON_BYTES)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise LibraryError("Invalid JSON.")
        return data if isinstance(data, dict) else {}

    def _dispatch(self, method):
        if not self._host_ok():
            return self._error(403, "Forbidden host.")
        parsed = urlparse(self.path)
        path = parsed.path
        self.query = parse_qs(parsed.query)
        if not path.startswith("/api/"):
            if method not in ("GET", "HEAD"):
                return self._error(405, "Method not allowed.")
            return self._static(path)
        if method not in ("GET", "HEAD") and \
                self.headers.get("X-ProtoShare-Token") != self.state.token:
            return self._error(403, "Missing or invalid session token. Reload the page.")
        for m, regex, fn in ROUTES:
            if m != method:
                continue
            match = regex.match(path)
            if match:
                try:
                    kwargs = {k: unquote(v) for k, v in match.groupdict().items()}
                    return fn(self, **kwargs)
                except Conflict as e:
                    return self._error(409, str(e), {"current": e.current})
                except LibraryError as e:
                    return self._error(e.status, str(e))
                except OSError as e:
                    return self._error(500, "File error: %s" % e)
        return self._error(404, "Not found.")

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    # ---- static files ------------------------------------------------------

    def _static(self, path):
        if path == "/":
            path = "/index.html"
        name = path.lstrip("/")
        if not re.match(r"^[a-zA-Z0-9_.-]+$", name) or name.startswith("."):
            return self._error(404, "Not found.")
        full = os.path.join(STATIC_DIR, name)
        if not os.path.isfile(full):
            return self._error(404, "Not found.")
        with open(full, "rb") as f:
            data = f.read()
        if name == "index.html":
            data = data.replace(b"{{TOKEN}}", self.state.token.encode())
            data = data.replace(b"{{VERSION}}", __version__.encode())
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self._send(200, data, ctype)


# ---- API -------------------------------------------------------------------

@route("GET", r"/api/ping")
def ping(h):
    h._json({"app": "ProtoShare", "version": __version__})


@route("GET", r"/api/state")
def get_state(h):
    s = h.state
    h._json({
        "version": __version__,
        "user_name": s.user,
        "library_path": s.config.get("library_path", ""),
        "recent_libraries": s.config.get("recent_libraries", []),
        "library": s.library.info() if s.library else None,
        "library_error": s.library_error,
        "statuses": list(STATUSES),
        "template": NEW_PROTOCOL_TEMPLATE,
    })


@route("POST", r"/api/settings")
def post_settings(h):
    s = h.state
    data = h.json_body()
    with s.lock:
        if "user_name" in data:
            name = str(data.get("user_name") or "").strip()[:80]
            if not name:
                raise LibraryError("Please enter your name.")
            s.config["user_name"] = name
        if "library_path" in data:
            path = clean_path(data.get("library_path"))
            if not path:
                raise LibraryError("Please enter the library folder.")
            if data.get("create"):
                if not os.path.isdir(path):
                    try:
                        os.makedirs(path)
                    except OSError as e:
                        raise LibraryError("Cannot create folder: %s" % e)
                Library.create_library(path, data.get("library_name") or "")
            elif not os.path.isdir(path):
                raise LibraryError("The folder does not exist: %s" % path)
            elif not Library.is_library(path):
                raise LibraryError(
                    "This folder is not a ProtoShare library yet. Use 'Create a new "
                    "library' if you want to start one here.")
            s.config["library_path"] = path
            recent = [p for p in s.config.get("recent_libraries", []) if p != path]
            s.config["recent_libraries"] = ([path] + recent)[:5]
        save_config(s.config)
        s.open_library()
    get_state(h)


@route("GET", r"/api/protocols")
def list_protocols(h):
    q = (h.query.get("q") or [""])[0]
    h._json({"protocols": h.state.require_library().list_protocols(q)})


@route("GET", r"/api/facets")
def facets(h):
    h._json(h.state.require_library().facets())


@route("POST", r"/api/protocols")
def create_protocol(h):
    h._json(h.state.require_library().create(h.json_body(), h.state.user), 201)


@route("GET", r"/api/protocols/" + PID)
def get_protocol(h, pid):
    h._json(h.state.require_library().get(pid))


@route("PUT", r"/api/protocols/" + PID)
def update_protocol(h, pid):
    data = h.json_body()
    lib = h.state.require_library()
    with h.state.lock:
        h._json(lib.update(pid, data, h.state.user, data.get("base_revision"),
                           data.get("client_id")))


@route("DELETE", r"/api/protocols/" + PID)
def delete_protocol(h, pid):
    h.state.require_library().delete(pid, h.state.user)
    h._json({"ok": True})


@route("POST", r"/api/protocols/" + PID + r"/duplicate")
def duplicate_protocol(h, pid):
    h._json(h.state.require_library().duplicate(pid, h.state.user), 201)


@route("GET", r"/api/protocols/" + PID + r"/history")
def history(h, pid):
    h._json({"history": h.state.require_library().history(pid)})


@route("GET", r"/api/protocols/" + PID + r"/history/(?P<rev>\d{1,6})")
def get_revision(h, pid, rev):
    h._json(h.state.require_library().get_revision(pid, int(rev)))


@route("POST", r"/api/protocols/" + PID + r"/history/(?P<rev>\d{1,6})/restore")
def restore_revision(h, pid, rev):
    with h.state.lock:
        h._json(h.state.require_library().restore(pid, int(rev), h.state.user))


@route("GET", r"/api/protocols/" + PID + r"/export")
def export_markdown(h, pid):
    p = h.state.require_library().get(pid)
    m = p["meta"]
    lines = ["# %s" % m.get("title", ""), ""]
    for label, key in (("Category", "category"), ("Status", "status"),
                       ("Revision", "revision"), ("Last updated", "updated"),
                       ("Updated by", "updated_by"), ("Created by", "created_by")):
        if m.get(key):
            lines.append("- **%s:** %s" % (label, m[key]))
    if m.get("tags"):
        lines.append("- **Tags:** %s" % ", ".join(m["tags"]))
    if m.get("summary"):
        lines += ["", "> %s" % m["summary"]]
    lines += ["", p["body"]]
    data = "\n".join(lines).encode("utf-8")
    fname = re.sub(r"[^A-Za-z0-9._-]+", "_", m.get("title") or pid)[:80] + ".md"
    h._send(200, data, "text/markdown; charset=utf-8",
            {"Content-Disposition": "attachment; filename=\"%s\"" % fname})


@route("POST", r"/api/protocols/" + PID + r"/attachments")
def upload_attachment(h, pid):
    filename = unquote(h.headers.get("X-Filename") or "")
    data = h._raw_body(MAX_UPLOAD_BYTES)
    name = h.state.require_library().add_attachment(pid, filename, data, h.state.user)
    h._json({"name": name}, 201)


@route("GET", r"/api/protocols/" + PID + r"/attachments/(?P<name>[^/]+)")
def get_attachment(h, pid, name):
    path = h.state.require_library().attachment_path(pid, name)
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        data = f.read()
    download = (h.query.get("download") or ["0"])[0] == "1"
    disp = "inline" if (ctype in INLINE_TYPES and not download) else "attachment"
    if ctype not in INLINE_TYPES:
        ctype = "application/octet-stream"  # never let the browser run e.g. HTML/SVG
    h._send(200, data, ctype,
            {"Content-Disposition": "%s; filename*=UTF-8''%s" % (disp, quote(name))})


@route("DELETE", r"/api/protocols/" + PID + r"/attachments/(?P<name>[^/]+)")
def delete_attachment(h, pid, name):
    h.state.require_library().delete_attachment(pid, name, h.state.user)
    h._json({"ok": True})


@route("POST", r"/api/protocols/" + PID + r"/comments")
def add_comment(h, pid):
    cid = h.state.require_library().add_comment(pid, h.json_body().get("text"), h.state.user)
    h._json({"id": cid}, 201)


@route("DELETE", r"/api/protocols/" + PID + r"/comments/(?P<cid>[0-9TZ_a-f-]+)")
def delete_comment(h, pid, cid):
    h.state.require_library().delete_comment(pid, cid, h.state.user)
    h._json({"ok": True})


@route("POST", r"/api/protocols/" + PID + r"/lock")
def acquire_lock(h, pid):
    other = h.state.require_library().acquire_lock(
        pid, h.state.user, str(h.json_body().get("client_id") or "")[:64])
    h._json({"other": other})


@route("POST", r"/api/protocols/" + PID + r"/unlock")
def release_lock(h, pid):
    h.state.require_library().release_lock(pid, str(h.json_body().get("client_id") or "")[:64])
    h._json({"ok": True})


@route("POST", r"/api/shutdown")
def shutdown(h):
    h._json({"ok": True})
    threading.Thread(target=h.state.server.shutdown, daemon=True).start()


def make_server(state, port):
    handler = type("BoundHandler", (Handler,), {"state": state})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    state.server = server
    return server
