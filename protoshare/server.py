"""Small local web server: the user interface runs in the default browser,
but only this computer can reach it (it listens on 127.0.0.1).

Roles: names listed as reviewers in the library can edit and publish
protocols; everyone else writes drafts in the workspace and submits them for
review.  The app enforces this in its interface and API; the sync service's
folder permissions (view-only library for students) enforce it for real."""

import json
import mimetypes
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import __version__, drives
from .config import clean_path, load_config, save_config
from .storage import (NEW_PROTOCOL_TEMPLATE, Conflict, Forbidden, Library, LibraryError,
                      NotFound, SharedFiles, Workspace, publish_draft, safe_filename,
                      EMAIL_RE)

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
        self.workspace = None
        self.library_error = ""
        self.workspace_error = ""
        self.email_error = ""
        self.open_library()
        self.server = None

    def open_library(self):
        self.library, self.workspace = None, None
        self.library_error, self.workspace_error, self.email_error = "", "", ""
        path = self.config.get("library_path")
        if not path:
            return
        try:
            self.library = Library(path)
        except LibraryError as e:
            self.library_error = str(e)
            return
        except OSError as e:
            self.library_error = "Cannot open the library folder: %s" % e
            return
        ws_path = self.config.get("workspace_path") or ""
        if not Workspace.is_store(ws_path):
            ws_path = self.library.default_workspace_path()
        if Workspace.is_store(ws_path):
            try:
                self.workspace = Workspace(ws_path)
            except (LibraryError, OSError) as e:
                self.workspace_error = "Cannot open the Workspace folder: %s" % e
        if self.user and not self.library.is_reviewer(self.user) and \
                not self.library.email_allowed(self.user):
            self.email_error = (
                "This library only accepts email addresses ending in %s. Enter your "
                "university email address in Settings." % ", ".join(
                    "@" + d for d in self.library.allowed_domains()))
        if self.workspace and self.user and not self.email_error:
            try:
                self.workspace.register_person(self.user, self.display_name)
            except OSError:
                pass
        if not self.workspace and not self.workspace_error and self.library.info()["reviewers"]:
            self.workspace_error = (
                "The Workspace folder (“%s”) was not found next to the library. "
                "Make sure it is shared with you and synced to this computer, or enter its "
                "location in Settings." % self.library.info()["workspace_name"])

    @property
    def user(self):
        """The user's identity: their email address."""
        return (self.config.get("user_email") or "").strip().lower()

    @property
    def display_name(self):
        return self.config.get("user_name", "")

    @property
    def is_reviewer(self):
        return bool(self.library) and self.library.is_reviewer(self.user)

    # ---- permission helpers --------------------------------------------------

    def need_library(self):
        if not self.library:
            raise LibraryError("No protocol library is open. Choose one in Settings.")
        if not self.user:
            raise LibraryError("Enter your email address in Settings first.")
        if self.email_error:
            raise Forbidden(self.email_error)
        return self.library

    def need_workspace(self):
        self.need_library()
        if not self.workspace:
            raise LibraryError(self.workspace_error or "The Workspace folder is not set up.")
        return self.workspace

    def need_reviewer(self):
        self.need_library()
        if not self.is_reviewer:
            raise Forbidden("Only reviewers can change finalized protocols. "
                            "Use “Suggest changes” to propose an edit.")

    def can_see_draft(self, meta):
        return self.is_reviewer or Workspace.owns(meta, self.user)

    def draft(self, pid):
        ws = self.need_workspace()
        if not self.can_see_draft(ws.read_meta(pid)):
            raise NotFound("Protocol not found.")
        return ws

    def store(self, kind, pid, write=False):
        """The store holding <pid>, after checking the user may use it."""
        if kind == "drafts":
            return self.draft(pid)
        if write:
            self.need_reviewer()
        return self.need_library()


ROUTES = []


def route(method, pattern):
    regex = re.compile("^" + pattern + "$")

    def deco(fn):
        ROUTES.append((method, regex, fn))
        return fn
    return deco


PID = r"(?P<pid>[a-z0-9][a-z0-9-]{0,80})"
KIND = r"(?P<kind>protocols|drafts)"
ITEM = r"/api/" + KIND + r"/" + PID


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
                except PermissionError:
                    return self._error(403, "You don't have permission to change files in this "
                                            "folder. Ask the library's reviewer for access.")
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


# ---- app & settings ----------------------------------------------------------

@route("GET", r"/api/ping")
def ping(h):
    h._json({"app": "ProtoShare", "version": __version__})


@route("GET", r"/api/state")
def get_state(h):
    s = h.state
    info = s.library.info() if s.library else None
    h._json({
        "version": __version__,
        "user": s.user,
        "user_name": s.display_name,
        "user_email": s.user,
        "email_error": s.email_error,
        "people": {p["email"]: p.get("name") or p["email"]
                   for p in (s.workspace.people() if s.workspace else [])},
        "library_path": s.config.get("library_path", ""),
        "workspace_path": s.workspace.root if s.workspace else s.config.get("workspace_path", ""),
        "recent_libraries": s.config.get("recent_libraries", []),
        "library": info,
        "storage": storage_of(s.library.root) if s.library else None,
        "library_error": s.library_error,
        "workspace": s.workspace.info() if s.workspace else None,
        "workspace_error": s.workspace_error,
        "needs_review_setup": bool(info) and not info["reviewers"],
        "is_reviewer": s.is_reviewer,
        "statuses": list(Library.STATUSES),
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
        if "user_email" in data:
            email = str(data.get("user_email") or "").strip().lower()
            if not EMAIL_RE.match(email):
                raise LibraryError("Please enter a valid email address, e.g. name@umu.se.")
            s.config["user_email"] = email
        if "workspace_path" in data:
            ws = clean_path(data.get("workspace_path"))
            if ws and not Workspace.is_store(ws):
                raise LibraryError("This folder is not a ProtoShare Workspace: %s" % ws)
            s.config["workspace_path"] = ws
        if "library_path" in data:
            path = clean_path(data.get("library_path"))
            if not path:
                raise LibraryError("Please enter the library folder.")
            if data.get("create"):
                if not s.user or not s.display_name:
                    raise LibraryError("Please enter your name and email address.")
                if not os.path.isdir(path):
                    try:
                        os.makedirs(path)
                    except OSError as e:
                        raise LibraryError("Cannot create folder: %s" % e)
                Library.create_library(path, data.get("library_name") or "", s.user)
            elif not os.path.isdir(path):
                raise LibraryError("The folder does not exist: %s" % path)
            elif not Library.is_library(path):
                hint = ""
                if Workspace.is_store(path):
                    hint = (" This is the Workspace folder; choose the library folder "
                            "(the one without “- Workspace”) instead.")
                raise LibraryError(
                    "This folder is not a ProtoShare library." + (hint or
                    " Use “Create a new library” if you want to start one here."))
            if path != s.config.get("library_path"):
                s.config["workspace_path"] = ""
            s.config["library_path"] = path
            recent = [p for p in s.config.get("recent_libraries", []) if p != path]
            s.config["recent_libraries"] = ([path] + recent)[:5]
        save_config(s.config)
        s.open_library()
    get_state(h)


# ---- connecting storage (OneDrive / Google Drive / any folder) -----------------

def storage_of(path):
    """Which cloud drive a folder is on, e.g. {'provider': 'onedrive', ...}."""
    if not path:
        return None
    norm = os.path.normcase(os.path.abspath(path))
    best = None
    for d in drives.find_drives():
        root = os.path.normcase(d["path"])
        if norm == root or norm.startswith(root.rstrip("\\/") + os.sep):
            if not best or len(root) > len(os.path.normcase(best["path"])):
                best = d
    return best or {"provider": drives.OTHER, "label": "Folder on this computer or network",
                    "path": os.path.dirname(path)}


@route("GET", r"/api/drives")
def list_drives(h):
    h._json({"drives": drives.find_drives(), "home": os.path.expanduser("~")})


@route("GET", r"/api/browse")
def browse(h):
    path = clean_path((h.query.get("path") or [""])[0]) or os.path.expanduser("~")
    try:
        h._json(drives.list_folders(path))
    except OSError:
        raise LibraryError("Cannot open this folder: %s" % path)


@route("GET", r"/api/find-libraries")
def find_libraries(h):
    roots = [d["path"] for d in drives.find_drives()]
    found = drives.find_libraries(roots)
    for p in h.state.config.get("recent_libraries", []):
        if Library.is_library(p) and p not in found:
            found.append(p)
    out = []
    for p in found:
        try:
            info = Library(p).info()
        except (LibraryError, OSError):
            continue
        out.append({"path": p, "name": info["name"], "storage": storage_of(p)})
    h._json({"libraries": out})


@route("POST", r"/api/mkdir")
def make_folder(h):
    data = h.json_body()
    parent = clean_path(data.get("path"))
    if not parent or not os.path.isdir(parent):
        raise LibraryError("The folder does not exist.")
    name = safe_filename(data.get("name") or "")
    full = os.path.join(parent, name)
    if os.path.exists(full):
        raise LibraryError("A folder called “%s” already exists here." % name)
    try:
        os.makedirs(full)
    except OSError as e:
        raise LibraryError("Cannot create the folder: %s" % e)
    h._json(drives.list_folders(full))


@route("POST", r"/api/setup-review")
def setup_review(h):
    """Upgrade a library made by ProtoShare 1.0 (no reviewers, no workspace)."""
    s = h.state
    lib = s.need_library()
    if lib.info()["reviewers"] and not s.is_reviewer:
        raise Forbidden("Only reviewers can do this.")
    with s.lock:
        lib.setup_review(s.user)
        s.config["workspace_path"] = ""
        save_config(s.config)
        s.open_library()
    get_state(h)


@route("POST", r"/api/reviewers")
def set_reviewers(h):
    s = h.state
    data = h.json_body()
    lib = s.need_library()
    if "reviewers" in data:
        emails = [str(e).strip().lower() for e in data.get("reviewers") or []]
        bad = [e for e in emails if not EMAIL_RE.match(e)]
        if bad:
            raise LibraryError("Not a valid email address: %s" % bad[0])
        lib.set_reviewers(emails, s.user)
    if "allowed_domains" in data:
        lib.set_allowed_domains(data.get("allowed_domains"), s.user)
    s.open_library()
    get_state(h)


@route("GET", r"/api/people")
def people(h):
    s = h.state
    s.need_reviewer()
    lib = s.need_library()
    rows = s.workspace.people() if s.workspace else []
    for p in rows:
        p["reviewer"] = lib.is_reviewer(p["email"])
        p["allowed"] = p["reviewer"] or lib.email_allowed(p["email"])
    h._json({"people": rows})


# ---- lists -------------------------------------------------------------------

def _visible_drafts(s, query=None):
    if not s.workspace:
        return []
    return s.workspace.list_protocols(query, visible=s.can_see_draft)


@route("GET", r"/api/protocols")
def list_protocols(h):
    s = h.state
    q = (h.query.get("q") or [""])[0]
    h._json({"protocols": s.need_library().list_protocols(q) + _visible_drafts(s, q)})


@route("GET", r"/api/facets")
def facets(h):
    s = h.state
    cats, tags = s.need_library().facets()
    if s.workspace:
        c2, t2 = s.workspace.facets(visible=s.can_see_draft)
        for c, n in c2.items():
            cats[c] = cats.get(c, 0) + n
        for t, n in t2.items():
            tags[t] = tags.get(t, 0) + n
    h._json({"categories": sorted(cats, key=str.lower),
             "tags": sorted(tags, key=lambda t: (-tags[t], t))})


# ---- creating drafts ---------------------------------------------------------

@route("POST", r"/api/drafts")
def create_draft(h):
    s = h.state
    h._json(s.need_workspace().new_draft(h.json_body(), s.user, s.need_library()), 201)


@route("POST", r"/api/protocols/" + PID + r"/suggest")
def suggest_changes(h, pid):
    s = h.state
    ws = s.need_workspace()
    mine = [d for d in _visible_drafts(s) if d.get("revision_of") == pid
            and Workspace.owns(d, s.user)]
    if mine:  # continue the draft you already started
        return h._json(ws.get(mine[0]["id"]))
    h._json(ws.draft_from_published(s.need_library(), pid, s.user, as_revision=True), 201)


@route("POST", r"/api/protocols/" + PID + r"/template")
def use_as_template(h, pid):
    s = h.state
    h._json(s.need_workspace().draft_from_published(s.need_library(), pid, s.user,
                                                    as_revision=False), 201)


# ---- reading / editing a protocol or draft -------------------------------------

def _detail(s, kind, pid):
    if kind == "drafts":
        data = s.draft(pid).get(pid)
        orig = data["meta"].get("revision_of")
        if orig and s.library.exists(orig):
            m = s.library.read_meta(orig)
            data["original"] = {"id": orig, "title": m.get("title"), "revision": m.get("revision")}
        return data
    data = s.need_library().get(pid)
    data["comments"] = s.workspace.list_discussion(pid) if s.workspace else []
    data["pending_drafts"] = [
        {k: d.get(k) for k in ("id", "title", "created_by", "stage", "updated")}
        for d in _visible_drafts(s) if d.get("revision_of") == pid]
    return data


def _with_flags(s, data):
    data["can_edit"] = s.is_reviewer or data["meta"].get("kind") == "draft"
    return data


@route("GET", ITEM)
def get_item(h, kind, pid):
    h._json(_with_flags(h.state, _detail(h.state, kind, pid)))


@route("PUT", ITEM)
def update_item(h, kind, pid):
    s = h.state
    data = h.json_body()
    store = s.store(kind, pid, write=True)
    with s.lock:
        store.update(pid, data, s.user, data.get("base_revision"), data.get("client_id"))
    h._json(_with_flags(s, _detail(s, kind, pid)))


@route("DELETE", ITEM)
def delete_item(h, kind, pid):
    s = h.state
    s.store(kind, pid, write=True).delete(pid, s.user)
    h._json({"ok": True})


@route("GET", ITEM + r"/history")
def history(h, kind, pid):
    h._json({"history": h.state.store(kind, pid).history(pid)})


@route("GET", ITEM + r"/history/(?P<rev>\d{1,6})")
def get_revision(h, kind, pid, rev):
    h._json(h.state.store(kind, pid).get_revision(pid, int(rev)))


@route("POST", ITEM + r"/history/(?P<rev>\d{1,6})/restore")
def restore_revision(h, kind, pid, rev):
    s = h.state
    store = s.store(kind, pid, write=True)
    with s.lock:
        store.restore(pid, int(rev), s.user)
    h._json(_with_flags(s, _detail(s, kind, pid)))


@route("GET", ITEM + r"/export")
def export_markdown(h, kind, pid):
    p = h.state.store(kind, pid).get(pid)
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


# ---- attachments -------------------------------------------------------------

@route("POST", ITEM + r"/attachments")
def upload_attachment(h, kind, pid):
    s = h.state
    store = s.store(kind, pid, write=True)
    filename = unquote(h.headers.get("X-Filename") or "")
    data = h._raw_body(MAX_UPLOAD_BYTES)
    h._json({"name": store.add_attachment(pid, filename, data, s.user)}, 201)


@route("GET", ITEM + r"/attachments/(?P<name>[^/]+)")
def get_attachment(h, kind, pid, name):
    path = h.state.store(kind, pid).attachment_path(pid, name)
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        data = f.read()
    download = (h.query.get("download") or ["0"])[0] == "1"
    disp = "inline" if (ctype in INLINE_TYPES and not download) else "attachment"
    if ctype not in INLINE_TYPES:
        ctype = "application/octet-stream"  # never let the browser run e.g. HTML/SVG
    h._send(200, data, ctype,
            {"Content-Disposition": "%s; filename*=UTF-8''%s" % (disp, quote(name))})


@route("DELETE", ITEM + r"/attachments/(?P<name>[^/]+)")
def delete_attachment(h, kind, pid, name):
    s = h.state
    s.store(kind, pid, write=True).delete_attachment(pid, name, s.user)
    h._json({"ok": True})


# ---- comments (published protocols: kept in the workspace) ---------------------

@route("POST", ITEM + r"/comments")
def add_comment(h, kind, pid):
    s = h.state
    text = h.json_body().get("text")
    if kind == "drafts":
        cid = s.draft(pid).add_comment(pid, text, s.user)
    else:
        s.need_library()._pdir(pid)
        cid = s.need_workspace().add_discussion(pid, text, s.user)
    h._json({"id": cid}, 201)


@route("DELETE", ITEM + r"/comments/(?P<cid>[0-9TZ_a-f-]+)")
def delete_comment(h, kind, pid, cid):
    s = h.state
    if kind == "drafts":
        s.draft(pid).delete_comment(pid, cid, s.user, moderator=s.is_reviewer)
    else:
        s.need_workspace().delete_discussion(pid, cid, s.user, moderator=s.is_reviewer)
    h._json({"ok": True})


# ---- edit locks --------------------------------------------------------------

@route("POST", ITEM + r"/lock")
def acquire_lock(h, kind, pid):
    s = h.state
    other = s.store(kind, pid, write=True).acquire_lock(
        pid, s.user, str(h.json_body().get("client_id") or "")[:64])
    h._json({"other": other})


@route("POST", ITEM + r"/unlock")
def release_lock(h, kind, pid):
    s = h.state
    try:
        s.store(kind, pid, write=True).release_lock(
            pid, str(h.json_body().get("client_id") or "")[:64])
    except LibraryError:
        pass
    h._json({"ok": True})


# ---- review workflow ---------------------------------------------------------

@route("POST", r"/api/drafts/" + PID + r"/submit")
def submit_draft(h, pid):
    s = h.state
    ws = s.draft(pid)
    ws.set_stage(pid, "submitted", s.user)
    note = (h.json_body().get("note") or "").strip()
    if note:
        ws.add_comment(pid, "Submitted for review: " + note, s.user)
    h._json(_with_flags(s, _detail(s, "drafts", pid)))


@route("POST", r"/api/drafts/" + PID + r"/withdraw")
def withdraw_draft(h, pid):
    s = h.state
    s.draft(pid).set_stage(pid, "draft", s.user)
    h._json(_with_flags(s, _detail(s, "drafts", pid)))


@route("POST", r"/api/drafts/" + PID + r"/request-changes")
def request_changes(h, pid):
    s = h.state
    s.need_reviewer()
    text = (h.json_body().get("text") or "").strip()
    if not text:
        raise LibraryError("Please explain what should be changed.")
    ws = s.draft(pid)
    ws.add_comment(pid, text, s.user)
    ws.set_stage(pid, "changes_requested", s.user)
    h._json(_with_flags(s, _detail(s, "drafts", pid)))


@route("POST", r"/api/drafts/" + PID + r"/publish")
def publish(h, pid):
    s = h.state
    s.need_reviewer()
    data = h.json_body()
    with s.lock:
        result = publish_draft(s.need_library(), s.draft(pid), pid, s.user,
                               data.get("change_note") or "", bool(data.get("force")))
    h._json(_with_flags(s, _detail(s, "protocols", result["meta"]["id"])))


# ---- shared files (any format) -------------------------------------------------

FID = r"(?P<fid>[a-z0-9][a-z0-9-]{0,90})"


def _files(s):
    return SharedFiles(s.need_library(), s.workspace)


def _hdr(h, name):
    return unquote(h.headers.get(name) or "")


@route("GET", r"/api/files")
def list_files(h):
    q = (h.query.get("q") or [""])[0]
    h._json({"files": _files(h.state).list(q)})


@route("POST", r"/api/files")
def upload_file(h):
    s = h.state
    s.need_workspace()
    data = h._raw_body(MAX_UPLOAD_BYTES)
    h._json(_files(s).add(_hdr(h, "X-Filename"), data, s.user,
                          _hdr(h, "X-Description"), _hdr(h, "X-Category")), 201)


def _send_file(h, path, name):
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        data = f.read()
    download = (h.query.get("download") or ["0"])[0] == "1"
    disp = "inline" if (ctype in INLINE_TYPES and not download) else "attachment"
    if ctype not in INLINE_TYPES:
        ctype = "application/octet-stream"  # never let the browser run e.g. HTML/SVG
    h._send(200, data, ctype,
            {"Content-Disposition": "%s; filename*=UTF-8''%s" % (disp, quote(name))})


@route("GET", r"/api/files/" + FID + r"/content")
def file_content(h, fid):
    path, name = _files(h.state).path(fid)
    _send_file(h, path, name)


@route("GET", r"/api/files/" + FID + r"/versions/(?P<version>[^/]+)")
def file_version(h, fid, version):
    path, name = _files(h.state).path(fid, version)
    _send_file(h, path, name)


@route("PUT", r"/api/files/" + FID)
def update_file(h, fid):
    s = h.state
    h._json(_files(s).update(fid, h.json_body(), s.user, s.is_reviewer))


@route("POST", r"/api/files/" + FID + r"/replace")
def replace_file(h, fid):
    s = h.state
    data = h._raw_body(MAX_UPLOAD_BYTES)
    h._json(_files(s).replace(fid, _hdr(h, "X-Filename"), data, s.user, s.is_reviewer))


@route("DELETE", r"/api/files/" + FID)
def delete_file(h, fid):
    s = h.state
    _files(s).delete(fid, s.user, s.is_reviewer)
    h._json({"ok": True})


@route("POST", r"/api/files/" + FID + r"/lock")
def lock_file(h, fid):
    s = h.state
    with s.lock:
        h._json(_files(s).lock(fid, s.user))


@route("POST", r"/api/files/" + FID + r"/unlock")
def unlock_file(h, fid):
    s = h.state
    s.need_workspace()
    with s.lock:
        h._json(_files(s).unlock(fid, s.user))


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
