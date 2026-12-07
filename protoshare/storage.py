"""File-based protocol storage.

Protocols live in ordinary folders that every lab member syncs with
OneDrive/SharePoint, Dropbox, Box or a network drive.  Two folders are used:

* the **library** holds finalized (published) protocols.  Reviewers (e.g. the
  PI) can edit it; everyone else is given *view* access by the sync service,
  so nobody else can change finalized protocols;
* the **workspace** (a sibling folder called "<library> - Workspace") holds
  drafts and the discussion of published protocols; everyone can edit it.

Everything is stored as small JSON / Markdown files, so sync clients only move
small files, simultaneous edits rarely touch the same file, and the content
stays readable without this software::

    <library>/protoshare-library.json        name, reviewers, workspace name
    <library>/protocols/<id>/protocol.json   metadata (title, tags, revision...)
    <library>/protocols/<id>/protocol.md     the protocol text (Markdown)
    <library>/protocols/<id>/attachments/    PDFs, images, spreadsheets...
    <library>/protocols/<id>/history/        one JSON snapshot per revision
    <library>/trash/                         deleted protocols (recoverable)
    <workspace>/protoshare-workspace.json
    <workspace>/drafts/<id>/...              drafts (same layout as above)
    <workspace>/discussion/<id>/             comments on published protocols
    <workspace>/trash/
"""

import datetime
import json
import os
import re
import secrets
import shutil
import tempfile
import time
import unicodedata

FORMAT_VERSION = 2
LIBRARY_MARKER = "protoshare-library.json"
WORKSPACE_MARKER = "protoshare-workspace.json"
WORKSPACE_SUFFIX = " - Workspace"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
EMAIL_RE = re.compile(r"^[^@\s<>(),;:\"]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
COMMENT_ID_RE = re.compile(r"^[0-9TZ_a-f-]{8,80}$")
LOCK_TTL_SECONDS = 30 * 60
MAX_BODY_CHARS = 5 * 1024 * 1024
MAX_ATTACHMENT_BYTES = 200 * 1024 * 1024

KNOWN_FILES = {"protocol.json", "protocol.md", "lock.json"}
KNOWN_DIRS = {"attachments", "history", "comments"}
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    "%s%d" % (p, i) for p in ("COM", "LPT") for i in range(1, 10)
}

NEW_PROTOCOL_TEMPLATE = """## Purpose

What this protocol is for and when to use it.

## Materials and reagents

- Reagent (supplier, catalogue no.), concentration
- Equipment

## Safety

- PPE, hazards, waste disposal

## Procedure

1. First step
2. Second step
3. Third step

## Notes and troubleshooting

## References
"""


class LibraryError(Exception):
    status = 400


class Forbidden(LibraryError):
    status = 403


class NotFound(LibraryError):
    status = 404


class Conflict(LibraryError):
    status = 409

    def __init__(self, message, current=None):
        super().__init__(message)
        self.current = current


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _stamp():
    """Filesystem-safe, sortable UTC timestamp."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _parse_iso(value):
    try:
        return datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _retry(fn, attempts=5):
    """Sync clients and antivirus sometimes hold files open briefly on Windows."""
    for i in range(attempts):
        try:
            return fn()
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.2 * (i + 1))


def atomic_write_text(path, text):
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        _retry(lambda: os.replace(tmp, path))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def atomic_write_bytes(path, data):
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        _retry(lambda: os.replace(tmp, path))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def write_json(path, obj):
    atomic_write_text(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def read_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def slugify(text, max_len=50):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    text = text[:max_len].strip("-")
    return text or "protocol"


def safe_filename(name):
    """Return a file name that is valid on Windows, macOS and Linux."""
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name)
    name = name.strip().strip(".").strip()
    if len(name) > 120:
        root, ext = os.path.splitext(name)
        name = root[: 120 - len(ext)] + ext
    stem = name.split(".")[0].upper()
    if not name or stem in WINDOWS_RESERVED:
        raise LibraryError("Invalid file name.")
    return name


def _clean_str(value, max_len, field):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise LibraryError("'%s' must be text." % field)
    value = value.strip()
    if len(value) > max_len:
        raise LibraryError("'%s' is too long (max %d characters)." % (field, max_len))
    return value


def _clean_tags(value):
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        raise LibraryError("'tags' must be a list.")
    tags = []
    for t in value:
        if not isinstance(t, str):
            continue
        t = re.sub(r"\s+", " ", t.strip().lower())[:40]
        if t and t not in tags:
            tags.append(t)
    return tags[:30]


def _user(user):
    user = (user or "").strip()
    if not user:
        raise LibraryError("Set your name in Settings before making changes.")
    return user[:254]


# --------------------------------------------------------------------------
# library
# --------------------------------------------------------------------------
# protocol stores
# --------------------------------------------------------------------------

def _same_name(a, b):
    return (a or "").strip().casefold() == (b or "").strip().casefold()


def _list_comments(cdir):
    if not os.path.isdir(cdir):
        return []
    out = []
    for name in sorted(os.listdir(cdir)):
        if not name.endswith(".json") or name.startswith("."):
            continue
        try:
            c = read_json(os.path.join(cdir, name))
        except (OSError, ValueError):
            continue
        c["id"] = name[:-5]
        out.append(c)
    return out


def _add_comment(cdir, text, user):
    user = _user(user)
    text = _clean_str(text, 5000, "comment")
    if not text:
        raise LibraryError("The comment is empty.")
    os.makedirs(cdir, exist_ok=True)
    cid = "%s_%s" % (_stamp(), secrets.token_hex(4))
    write_json(os.path.join(cdir, cid + ".json"),
               {"author": user, "created": now_iso(), "text": text})
    return cid


def _delete_comment(cdir, cid, user, moderator=False):
    user = _user(user)
    if not COMMENT_ID_RE.match(cid or ""):
        raise NotFound("Comment not found.")
    path = os.path.join(cdir, cid + ".json")
    if not os.path.isfile(path):
        raise NotFound("Comment not found.")
    if not moderator and not _same_name(read_json(path).get("author"), user):
        raise LibraryError("You can only delete your own comments.")
    _retry(lambda: os.remove(path))


class ProtocolStore:
    """A folder of protocols (published protocols or drafts)."""

    SUBDIR = "protocols"
    KIND = "published"
    STATUSES = ("active", "archived")
    DEFAULT_STATUS = "active"
    MARKER = None

    def __init__(self, root):
        root = os.path.abspath(os.path.expanduser(root))
        if not os.path.isfile(os.path.join(root, self.MARKER)):
            raise NotFound(self.NOT_FOUND_MESSAGE)
        self.root = root
        self.protocols_dir = os.path.join(root, self.SUBDIR)
        self.trash_dir = os.path.join(root, "trash")
        for d in (self.protocols_dir, self.trash_dir):
            if not os.path.isdir(d):
                try:
                    os.makedirs(d)
                except OSError:
                    pass  # view-only copy of a shared folder

    @classmethod
    def is_store(cls, root):
        return bool(root) and os.path.isfile(os.path.join(root, cls.MARKER))

    def _marker(self):
        try:
            return read_json(os.path.join(self.root, self.MARKER))
        except (OSError, ValueError):
            return {}

    # ---- paths -----------------------------------------------------------

    def _pdir(self, pid, must_exist=True):
        if not isinstance(pid, str) or not ID_RE.match(pid):
            raise NotFound("Protocol not found.")
        path = os.path.join(self.protocols_dir, pid)
        if must_exist and not os.path.isfile(os.path.join(path, "protocol.json")):
            raise NotFound("Protocol not found.")
        return path

    def exists(self, pid):
        try:
            self._pdir(pid)
            return True
        except NotFound:
            return False

    def _new_id(self, title, avoid=None):
        base = slugify(title)
        while True:
            pid = "%s-%s" % (base, secrets.token_hex(2))
            if not os.path.exists(os.path.join(self.protocols_dir, pid)) and \
                    not (avoid and avoid.exists(pid)):
                return pid

    # ---- read ------------------------------------------------------------

    def read_meta(self, pid):
        meta = read_json(os.path.join(self._pdir(pid), "protocol.json"))
        meta["id"] = pid
        return meta

    def _read(self, pid):
        pdir = self._pdir(pid)
        meta = self.read_meta(pid)
        body_path = os.path.join(pdir, "protocol.md")
        body = read_text(body_path) if os.path.isfile(body_path) else ""
        return meta, body

    def list_protocols(self, query=None, visible=None):
        terms = [t for t in (query or "").lower().split() if t]
        results = []
        try:
            names = sorted(os.listdir(self.protocols_dir))
        except OSError:
            names = []
        for pid in names:
            if not ID_RE.match(pid):
                continue
            try:
                meta, body = self._read(pid)
            except (LibraryError, OSError, ValueError):
                continue
            if visible and not visible(meta):
                continue
            item = {k: meta.get(k) for k in (
                "id", "title", "category", "tags", "status", "summary", "revision",
                "created", "created_by", "updated", "updated_by", "stage", "revision_of")}
            item["kind"] = self.KIND
            if terms:
                hay = " ".join([
                    meta.get("title", ""), meta.get("category", ""),
                    meta.get("summary", ""), " ".join(meta.get("tags", [])),
                    " ".join(meta.get("contributors", [])), body,
                ]).lower()
                if not all(t in hay for t in terms):
                    continue
                item["snippet"] = _snippet(body, terms[0])
            results.append(item)
        results.sort(key=lambda m: (m.get("title") or "").lower())
        return results

    def get(self, pid):
        meta, body = self._read(pid)
        meta["kind"] = self.KIND
        pdir = self._pdir(pid)
        return {
            "meta": meta,
            "body": body,
            "attachments": self.list_attachments(pid),
            "comments": _list_comments(os.path.join(pdir, "comments")),
            "lock": self.get_lock(pid),
            "sync_conflicts": self._sync_conflicts(pdir),
        }

    def _sync_conflicts(self, pdir):
        """Files that sync clients create when two people save at once,
        e.g. 'protocol-LAPTOP-123.json' or 'protocol (conflicted copy).md'."""
        odd = []
        try:
            for name in os.listdir(pdir):
                if name in KNOWN_FILES or name in KNOWN_DIRS or name.startswith("."):
                    continue
                odd.append(name)
        except OSError:
            pass
        return sorted(odd)

    def facets(self, visible=None):
        categories, tags = {}, {}
        for p in self.list_protocols(visible=visible):
            c = p.get("category")
            if c:
                categories[c] = categories.get(c, 0) + 1
            for t in p.get("tags") or []:
                tags[t] = tags.get(t, 0) + 1
        return categories, tags

    # ---- write -----------------------------------------------------------

    def _normalize(self, data):
        if not isinstance(data, dict):
            raise LibraryError("Invalid request.")
        title = _clean_str(data.get("title"), 200, "title")
        if not title:
            raise LibraryError("A protocol needs a title.")
        status = data.get("status")
        if status not in self.STATUSES:
            status = self.DEFAULT_STATUS
        body = data.get("body", "")
        if not isinstance(body, str):
            raise LibraryError("'body' must be text.")
        if len(body) > MAX_BODY_CHARS:
            raise LibraryError("The protocol text is too long.")
        return {
            "title": title,
            "category": _clean_str(data.get("category"), 80, "category"),
            "tags": _clean_tags(data.get("tags")),
            "status": status,
            "summary": _clean_str(data.get("summary"), 500, "summary"),
            "change_note": _clean_str(data.get("change_note"), 300, "change note"),
        }, body.replace("\r\n", "\n")

    def _snapshot(self, pdir, meta, body):
        hist = os.path.join(pdir, "history")
        os.makedirs(hist, exist_ok=True)
        name = "%05d_%s.json" % (meta["revision"], _stamp())
        write_json(os.path.join(hist, name), {"meta": meta, "body": body})

    def _write_meta(self, pid, meta):
        meta = dict(meta)
        meta.pop("kind", None)
        meta["id"] = pid
        write_json(os.path.join(self._pdir(pid), "protocol.json"), meta)

    def create(self, data, user, extra_meta=None, avoid=None):
        user = _user(user)
        fields, body = self._normalize(data)
        pid = self._new_id(fields["title"], avoid=avoid)
        pdir = self._pdir(pid, must_exist=False)
        os.makedirs(os.path.join(pdir, "attachments"))
        os.makedirs(os.path.join(pdir, "comments"))
        ts = now_iso()
        meta = dict(fields)
        meta.update({
            "id": pid, "revision": 1, "created": ts, "created_by": user,
            "updated": ts, "updated_by": user, "contributors": [user],
            "change_note": fields["change_note"] or "Created",
        })
        meta.update(extra_meta or {})
        atomic_write_text(os.path.join(pdir, "protocol.md"), body)
        write_json(os.path.join(pdir, "protocol.json"), meta)
        self._snapshot(pdir, meta, body)
        return self.get(pid)

    def update(self, pid, data, user, base_revision, client_id=None, extra_contributors=()):
        user = _user(user)
        current, _ = self._read(pid)
        pdir = self._pdir(pid)
        if base_revision is not None and int(base_revision) != int(current.get("revision", 0)):
            raise Conflict(
                "%s saved a newer version (revision %s) while you were editing."
                % (current.get("updated_by", "Someone"), current.get("revision")),
                current=self.get(pid))
        fields, body = self._normalize(data)
        meta = dict(current)
        meta.update(fields)
        contributors = list(meta.get("contributors") or [])
        for name in list(extra_contributors) + [user]:
            if name and not any(_same_name(name, c) for c in contributors):
                contributors.append(name)
        meta.update({
            "revision": int(current.get("revision", 0)) + 1,
            "updated": now_iso(), "updated_by": user, "contributors": contributors,
            "change_note": fields["change_note"],
        })
        atomic_write_text(os.path.join(pdir, "protocol.md"), body)
        self._write_meta(pid, meta)
        self._snapshot(pdir, meta, body)
        if client_id:
            self.release_lock(pid, client_id)
        return self.get(pid)

    def delete(self, pid, user):
        _user(user)
        pdir = self._pdir(pid)
        dest = os.path.join(self.trash_dir, "%s_%s" % (pid, _stamp()))
        os.makedirs(self.trash_dir, exist_ok=True)
        _retry(lambda: shutil.move(pdir, dest))

    def copy_attachments_from(self, src_store, src_pid, pid, mirror=False):
        """Copy attachments from another protocol; with mirror=True, also
        remove attachments that the source does not have."""
        src = os.path.join(src_store._pdir(src_pid), "attachments")
        dst = self._att_dir(pid)
        names = set()
        if os.path.isdir(src):
            for name in os.listdir(src):
                if name.startswith(".") or not os.path.isfile(os.path.join(src, name)):
                    continue
                names.add(name)
                shutil.copy2(os.path.join(src, name), os.path.join(dst, name))
        if mirror:
            for name in os.listdir(dst):
                if not name.startswith(".") and name not in names:
                    _retry(lambda: os.remove(os.path.join(dst, name)))

    # ---- history ---------------------------------------------------------

    def _history_files(self, pid):
        hist = os.path.join(self._pdir(pid), "history")
        if not os.path.isdir(hist):
            return []
        return sorted((n for n in os.listdir(hist)
                       if re.match(r"^\d{5}_[0-9TZ]+\.json$", n)), reverse=True)

    def history(self, pid):
        out = []
        hist = os.path.join(self._pdir(pid), "history")
        for name in self._history_files(pid):
            try:
                meta = read_json(os.path.join(hist, name)).get("meta", {})
            except (OSError, ValueError):
                continue
            out.append({"revision": meta.get("revision"), "updated": meta.get("updated"),
                        "updated_by": meta.get("updated_by"), "title": meta.get("title"),
                        "change_note": meta.get("change_note", "")})
        return out

    def get_revision(self, pid, revision):
        hist = os.path.join(self._pdir(pid), "history")
        prefix = "%05d_" % int(revision)
        for name in self._history_files(pid):
            if name.startswith(prefix):
                return read_json(os.path.join(hist, name))
        raise NotFound("Revision not found.")

    def restore(self, pid, revision, user):
        snap = self.get_revision(pid, revision)
        current, _ = self._read(pid)
        data = dict(snap["meta"])
        data["body"] = snap["body"]
        data["change_note"] = "Restored revision %s" % revision
        return self.update(pid, data, user, current.get("revision"))

    # ---- attachments -----------------------------------------------------

    def _att_dir(self, pid):
        d = os.path.join(self._pdir(pid), "attachments")
        if not os.path.isdir(d):
            try:
                os.makedirs(d)
            except OSError:
                pass
        return d

    def list_attachments(self, pid):
        d = self._att_dir(pid)
        out = []
        try:
            names = sorted(os.listdir(d), key=str.lower)
        except OSError:
            names = []
        for name in names:
            path = os.path.join(d, name)
            if name.startswith(".") or not os.path.isfile(path):
                continue
            st = os.stat(path)
            out.append({"name": name, "size": st.st_size,
                        "modified": datetime.datetime.fromtimestamp(
                            st.st_mtime, datetime.timezone.utc).replace(microsecond=0).isoformat()})
        return out

    def add_attachment(self, pid, filename, data, user):
        _user(user)
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise LibraryError("File is too large (max 200 MB).")
        name = safe_filename(filename)
        d = self._att_dir(pid)
        root, ext = os.path.splitext(name)
        candidate, n = name, 2
        while os.path.exists(os.path.join(d, candidate)):
            candidate = "%s (%d)%s" % (root, n, ext)
            n += 1
        atomic_write_bytes(os.path.join(d, candidate), data)
        return candidate

    def attachment_path(self, pid, filename):
        name = safe_filename(filename)
        if name != filename:
            raise NotFound("Attachment not found.")
        path = os.path.join(self._att_dir(pid), name)
        if not os.path.isfile(path):
            raise NotFound("Attachment not found.")
        return path

    def delete_attachment(self, pid, filename, user):
        _user(user)
        path = self.attachment_path(pid, filename)
        _retry(lambda: os.remove(path))

    # ---- comments on the protocol itself -----------------------------------

    def list_comments(self, pid):
        return _list_comments(os.path.join(self._pdir(pid), "comments"))

    def add_comment(self, pid, text, user):
        return _add_comment(os.path.join(self._pdir(pid), "comments"), text, user)

    def delete_comment(self, pid, cid, user, moderator=False):
        _delete_comment(os.path.join(self._pdir(pid), "comments"), cid, user, moderator)

    # ---- edit locks (advisory) --------------------------------------------

    def get_lock(self, pid):
        path = os.path.join(self._pdir(pid), "lock.json")
        try:
            lock = read_json(path)
        except (OSError, ValueError):
            return None
        expires = _parse_iso(lock.get("expires"))
        if not expires or expires < datetime.datetime.now(datetime.timezone.utc):
            return None
        return lock

    def acquire_lock(self, pid, user, client_id):
        """Mark the protocol as being edited.  Returns another person's lock
        if there is one (editing is still allowed; the UI shows a warning)."""
        user = _user(user)
        existing = self.get_lock(pid)
        if existing and existing.get("client") != client_id:
            return existing
        expires = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
            seconds=LOCK_TTL_SECONDS)
        write_json(os.path.join(self._pdir(pid), "lock.json"), {
            "user": user, "client": client_id, "since": (existing or {}).get("since", now_iso()),
            "expires": expires.replace(microsecond=0).isoformat()})
        return None

    def release_lock(self, pid, client_id):
        path = os.path.join(self._pdir(pid), "lock.json")
        try:
            lock = read_json(path)
        except (OSError, ValueError):
            return
        if lock.get("client") == client_id:
            try:
                _retry(lambda: os.remove(path))
            except OSError:
                pass


# --------------------------------------------------------------------------
# the published library (reviewers edit, everyone else views)
# --------------------------------------------------------------------------

class Library(ProtocolStore):
    MARKER = LIBRARY_MARKER
    NOT_FOUND_MESSAGE = "No protocol library found in this folder."

    @staticmethod
    def is_library(root):
        return Library.is_store(root)

    @staticmethod
    def create_library(root, name, user):
        """Create a library and, next to it, its Workspace folder."""
        user = _user(user)
        root = os.path.abspath(os.path.expanduser(root))
        if not os.path.isdir(root):
            raise LibraryError("The folder does not exist: %s" % root)
        if not Library.is_library(root):
            write_json(os.path.join(root, LIBRARY_MARKER), {
                "app": "ProtoShare",
                "format": FORMAT_VERSION,
                "id": secrets.token_hex(8),
                "name": _clean_str(name, 100, "name") or "Lab protocols",
                "created": now_iso(),
                "reviewers": [user],
                "workspace_name": os.path.basename(root.rstrip("\\/")) + WORKSPACE_SUFFIX,
            })
        lib = Library(root)
        lib.setup_review(user)
        return lib

    def info(self):
        data = self._marker()
        return {"name": data.get("name") or "Lab protocols", "path": self.root,
                "id": data.get("id", ""), "format": data.get("format", 1),
                "reviewers": list(data.get("reviewers") or []),
                "allowed_domains": list(data.get("allowed_domains") or []),
                "workspace_name": data.get("workspace_name", "")}

    def allowed_domains(self):
        return list(self._marker().get("allowed_domains") or [])

    def email_allowed(self, email):
        domains = self.allowed_domains()
        if not domains:
            return True
        host = (email or "").rsplit("@", 1)[-1].lower()
        return any(host == d or host.endswith("." + d) for d in domains)

    def set_allowed_domains(self, domains, user):
        if not self.is_reviewer(user):
            raise Forbidden("Only reviewers can change who may use the library.")
        clean = []
        for d in domains or []:
            d = str(d).strip().lower().lstrip("@").strip(".")
            if d and not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", d):
                raise LibraryError("Not a valid email domain: %s" % d)
            if d and d not in clean:
                clean.append(d)
        data = self._marker()
        data["allowed_domains"] = clean
        write_json(os.path.join(self.root, LIBRARY_MARKER), data)
        return clean

    def is_reviewer(self, user):
        return bool(user) and any(_same_name(user, r) for r in self.info()["reviewers"])

    def default_workspace_path(self):
        name = self.info()["workspace_name"]
        return os.path.join(os.path.dirname(self.root), name) if name else ""

    def setup_review(self, user):
        """Give an (older) library reviewers and a Workspace folder.
        Returns the workspace path."""
        user = _user(user)
        data = self._marker()
        changed = False
        if not data.get("id"):
            data["id"] = secrets.token_hex(8)
            changed = True
        if not data.get("reviewers"):
            data["reviewers"] = [user]
            changed = True
        if not data.get("workspace_name"):
            data["workspace_name"] = os.path.basename(self.root.rstrip("\\/")) + WORKSPACE_SUFFIX
            changed = True
        if changed:
            data["format"] = FORMAT_VERSION
            write_json(os.path.join(self.root, LIBRARY_MARKER), data)
        ws_path = self.default_workspace_path()
        if not Workspace.is_store(ws_path):
            os.makedirs(ws_path, exist_ok=True)
            Workspace.create_workspace(ws_path, data["id"], data.get("name", ""))
        return ws_path

    def set_reviewers(self, names, user):
        if not self.is_reviewer(user):
            raise Forbidden("Only reviewers can change the list of reviewers.")
        clean = []
        for n in names or []:
            n = _clean_str(n, 80, "name") if isinstance(n, str) else ""
            if n and not any(_same_name(n, c) for c in clean):
                clean.append(n)
        if not clean:
            raise LibraryError("The library needs at least one reviewer.")
        data = self._marker()
        data["reviewers"] = clean
        write_json(os.path.join(self.root, LIBRARY_MARKER), data)
        return clean


# --------------------------------------------------------------------------
# the workspace (everyone edits): drafts + discussion of published protocols
# --------------------------------------------------------------------------

STAGES = ("draft", "submitted", "changes_requested")


class Workspace(ProtocolStore):
    MARKER = WORKSPACE_MARKER
    NOT_FOUND_MESSAGE = "No ProtoShare workspace found in this folder."
    SUBDIR = "drafts"
    KIND = "draft"
    STATUSES = ("draft",)
    DEFAULT_STATUS = "draft"

    @staticmethod
    def create_workspace(root, library_id, name):
        write_json(os.path.join(root, WORKSPACE_MARKER), {
            "app": "ProtoShare", "format": FORMAT_VERSION, "library_id": library_id,
            "name": (name or "Lab protocols") + " – workspace", "created": now_iso()})
        return Workspace(root)

    def info(self):
        data = self._marker()
        return {"path": self.root, "library_id": data.get("library_id", "")}

    # ---- people who use the library (email -> display name) -------------------

    def _people_dir(self):
        return os.path.join(self.root, "people")

    def register_person(self, email, name):
        email = (email or "").strip().lower()
        if not EMAIL_RE.match(email):
            return
        d = self._people_dir()
        path = os.path.join(d, slugify(email.replace("@", "-at-"), 120) + ".json")
        try:
            current = read_json(path)
        except (OSError, ValueError):
            current = {}
        today = now_iso()[:10]
        if current.get("name") == name and current.get("email") == email and                 (current.get("last_seen") or "")[:10] == today:
            return
        os.makedirs(d, exist_ok=True)
        write_json(path, {"email": email, "name": name,
                          "first_seen": current.get("first_seen") or now_iso(),
                          "last_seen": now_iso()})

    def people(self):
        d = self._people_dir()
        out = []
        for n in (sorted(os.listdir(d)) if os.path.isdir(d) else []):
            if n.endswith(".json") and not n.startswith("."):
                try:
                    p = read_json(os.path.join(d, n))
                except (OSError, ValueError):
                    continue
                if EMAIL_RE.match(p.get("email") or ""):
                    out.append(p)
        return out

    @staticmethod
    def owns(meta, user):
        return _same_name(meta.get("created_by"), user)

    def new_draft(self, data, user, library):
        return self.create(data, user, extra_meta={"stage": "draft", "revision_of": None},
                           avoid=library)

    def draft_from_published(self, library, pid, user, as_revision=True):
        """Start a draft from a published protocol: either proposed changes
        to it (as_revision) or a new protocol that uses it as a template."""
        meta, body = library._read(pid)
        data = {k: meta.get(k) for k in ("title", "category", "tags", "summary")}
        data["body"] = body
        if as_revision:
            data["change_note"] = "Started changes to revision %s" % meta.get("revision")
            extra = {"stage": "draft", "revision_of": pid,
                     "base_revision": meta.get("revision")}
        else:
            data["title"] = (meta.get("title") or "") + " (copy)"
            data["change_note"] = "Copied from '%s' (rev %s)" % (meta.get("title"),
                                                               meta.get("revision"))
            extra = {"stage": "draft", "revision_of": None}
        new = self.create(data, user, extra_meta=extra, avoid=library)
        self.copy_attachments_from(library, pid, new["meta"]["id"])
        return self.get(new["meta"]["id"])

    def set_stage(self, pid, stage, user):
        if stage not in STAGES:
            raise LibraryError("Unknown stage.")
        meta = self.read_meta(pid)
        meta["stage"] = stage
        meta["stage_changed"] = now_iso()
        meta["stage_changed_by"] = _user(user)
        self._write_meta(pid, meta)
        return self.get(pid)

    # discussion of published protocols lives here, because students can
    # only view the published library
    def _disc_dir(self, pid):
        if not ID_RE.match(pid or ""):
            raise NotFound("Protocol not found.")
        return os.path.join(self.root, "discussion", pid)

    def list_discussion(self, pid):
        return _list_comments(self._disc_dir(pid))

    def add_discussion(self, pid, text, user):
        return _add_comment(self._disc_dir(pid), text, user)

    def delete_discussion(self, pid, cid, user, moderator=False):
        _delete_comment(self._disc_dir(pid), cid, user, moderator)


def publish_draft(library, workspace, draft_id, reviewer, change_note="", force=False):
    """Finalize a draft: copy it into the published library and remove it
    from the workspace.  Returns the published protocol."""
    reviewer = _user(reviewer)
    if not library.is_reviewer(reviewer):
        raise Forbidden("Only reviewers can publish protocols.")
    draft = workspace.get(draft_id)
    dm = draft["meta"]
    author = dm.get("created_by") or ""
    note = _clean_str(change_note, 300, "change note")
    fields = {k: dm.get(k) for k in ("title", "category", "tags", "summary")}
    fields.update({"status": "active", "body": draft["body"]})
    target = dm.get("revision_of")

    if target and library.exists(target):
        current = library.read_meta(target)
        if not force and int(current.get("revision", 0)) != int(dm.get("base_revision") or 0):
            raise Conflict(
                "The published protocol has changed since %s started this draft "
                "(revision %s, now %s). Compare the two before publishing."
                % (author or "the author", dm.get("base_revision"), current.get("revision")),
                current=library.get(target))
        fields["status"] = current.get("status") or "active"
        fields["change_note"] = ("Changes by %s" % author) + (": " + note if note else "")
        library.update(target, fields, reviewer, current.get("revision"),
                       extra_contributors=dm.get("contributors") or [])
        library.copy_attachments_from(workspace, draft_id, target, mirror=True)
        pid = target
    else:
        pid = draft_id if not library.exists(draft_id) else library._new_id(dm.get("title"))
        src = workspace._pdir(draft_id)
        dst = library._pdir(pid, must_exist=False)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("lock.json", "comments", ".*"))
        os.makedirs(os.path.join(dst, "comments"), exist_ok=True)
        meta = library.read_meta(pid)
        for k in ("stage", "revision_of", "base_revision", "stage_changed", "stage_changed_by"):
            meta.pop(k, None)
        library._write_meta(pid, meta)
        fields["change_note"] = "Published" + (": " + note if note else "")
        library.update(pid, fields, reviewer, meta.get("revision"))
    # keep the review comments with the published protocol's discussion
    for c in workspace.list_comments(draft_id):
        try:
            os.makedirs(workspace._disc_dir(pid), exist_ok=True)
            shutil.copy2(os.path.join(workspace._pdir(draft_id), "comments", c["id"] + ".json"),
                         os.path.join(workspace._disc_dir(pid), c["id"] + ".json"))
        except OSError:
            pass
    workspace.delete(draft_id, reviewer)
    return library.get(pid)


def _snippet(body, term, width=80):
    low = body.lower()
    i = low.find(term)
    if i < 0:
        return ""
    start = max(0, i - width // 2)
    text = body[start:start + width].replace("\n", " ")
    return ("..." if start else "") + text + "..."


# --------------------------------------------------------------------------
# shared files: images, PDFs, spreadsheets ... (any format) that team
# members share with each other.  Unlocked files live in the workspace
# (everyone can edit); a reviewer can lock a file, which moves it into the
# library (view-only for students), so the sync service itself stops anyone
# else from changing or deleting it.
# --------------------------------------------------------------------------

FILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,90}$")
VERSION_RE = re.compile(r"^\d{8}T\d{6}Z_[^/\\]+$")


class SharedFiles:
    def __init__(self, library, workspace):
        self.library = library
        self.workspace = workspace

    # ---- locations ---------------------------------------------------------

    @staticmethod
    def _base(store):
        return os.path.join(store.root, "files")

    def _locate(self, fid):
        """Return (folder, locked) for a file id."""
        if not isinstance(fid, str) or not FILE_ID_RE.match(fid):
            raise NotFound("File not found.")
        for store, locked in ((self.library, True), (self.workspace, False)):
            if store is None:
                continue
            d = os.path.join(self._base(store), fid)
            if os.path.isfile(os.path.join(d, "meta.json")):
                return d, locked
        raise NotFound("File not found.")

    def _read(self, fid):
        d, locked = self._locate(fid)
        meta = read_json(os.path.join(d, "meta.json"))
        meta["id"] = fid
        meta["locked"] = locked
        try:
            meta["size"] = os.path.getsize(os.path.join(d, meta.get("stored_name", "")))
        except OSError:
            meta["size"] = None
        vdir = os.path.join(d, "versions")
        names = os.listdir(vdir) if os.path.isdir(vdir) else []
        meta["versions"] = sorted((v for v in names if VERSION_RE.match(v)), reverse=True)
        return d, meta

    @staticmethod
    def _save_meta(d, meta):
        meta = {k: v for k, v in meta.items() if k not in ("id", "locked", "size", "versions")}
        write_json(os.path.join(d, "meta.json"), meta)

    # ---- read ----------------------------------------------------------------

    def list(self, query=None):
        terms = [t for t in (query or "").lower().split() if t]
        out, seen = [], set()
        for store in (self.library, self.workspace):
            if store is None:
                continue
            base = self._base(store)
            for fid in (sorted(os.listdir(base)) if os.path.isdir(base) else []):
                if not FILE_ID_RE.match(fid) or fid in seen:
                    continue
                try:
                    _, meta = self._read(fid)
                except (LibraryError, OSError, ValueError):
                    continue
                seen.add(fid)
                hay = " ".join([meta.get("name", ""), meta.get("description", ""),
                                meta.get("category", ""), meta.get("uploaded_by", "")]).lower()
                if all(t in hay for t in terms):
                    out.append(meta)
        out.sort(key=lambda m: m.get("uploaded") or "", reverse=True)
        return out

    def get(self, fid):
        return self._read(fid)[1]

    def path(self, fid, version=None):
        d, meta = self._read(fid)
        if version:
            if not VERSION_RE.match(version) or version not in meta["versions"]:
                raise NotFound("Version not found.")
            return os.path.join(d, "versions", version), version.split("_", 1)[1]
        return os.path.join(d, meta["stored_name"]), meta.get("name") or meta["stored_name"]

    # ---- permissions -----------------------------------------------------------

    @staticmethod
    def _check_change(meta, user, is_reviewer):
        if meta["locked"]:
            raise Forbidden("This file is locked by %s. A reviewer must unlock it before it "
                            "can be changed or deleted." % (meta.get("locked_by") or "a reviewer"))
        if not is_reviewer and not _same_name(meta.get("uploaded_by"), user):
            raise Forbidden("Only %s (who uploaded it) or a reviewer can change this file."
                            % meta.get("uploaded_by"))

    # ---- write -----------------------------------------------------------------

    def add(self, filename, data, user, description="", category=""):
        user = _user(user)
        if self.workspace is None:
            raise LibraryError("The Workspace folder is not set up.")
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise LibraryError("File is too large (max 200 MB).")
        name = safe_filename(filename)
        base = self._base(self.workspace)
        while True:
            fid = "%s-%s" % (slugify(os.path.splitext(name)[0], 60), secrets.token_hex(3))
            if not os.path.exists(os.path.join(base, fid)) and \
                    not os.path.exists(os.path.join(self._base(self.library), fid)):
                break
        d = os.path.join(base, fid)
        os.makedirs(d)
        atomic_write_bytes(os.path.join(d, name), data)
        ts = now_iso()
        self._save_meta(d, {
            "name": name, "stored_name": name, "uploaded_by": user, "uploaded": ts,
            "updated": ts, "updated_by": user,
            "description": _clean_str(description, 1000, "description"),
            "category": _clean_str(category, 80, "category"),
        })
        return self.get(fid)

    def update(self, fid, data, user, is_reviewer):
        user = _user(user)
        d, meta = self._read(fid)
        self._check_change(meta, user, is_reviewer)
        if "description" in data:
            meta["description"] = _clean_str(data.get("description"), 1000, "description")
        if "category" in data:
            meta["category"] = _clean_str(data.get("category"), 80, "category")
        if data.get("name"):
            new = safe_filename(data["name"])
            ext = os.path.splitext(meta["name"])[1]
            if os.path.splitext(new)[1].lower() != ext.lower():
                new += ext
            meta["name"] = new
        meta.update({"updated": now_iso(), "updated_by": user})
        self._save_meta(d, meta)
        return self.get(fid)

    def replace(self, fid, filename, data, user, is_reviewer):
        """Upload a new version; the previous one is kept under versions/."""
        user = _user(user)
        d, meta = self._read(fid)
        self._check_change(meta, user, is_reviewer)
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise LibraryError("File is too large (max 200 MB).")
        new_name = safe_filename(filename)
        vdir = os.path.join(d, "versions")
        os.makedirs(vdir, exist_ok=True)
        old = os.path.join(d, meta["stored_name"])
        if os.path.isfile(old):
            target = os.path.join(vdir, "%s_%s" % (_stamp(), meta["stored_name"]))
            _retry(lambda: shutil.move(old, target))
        atomic_write_bytes(os.path.join(d, new_name), data)
        meta.update({"stored_name": new_name, "name": new_name,
                     "updated": now_iso(), "updated_by": user})
        self._save_meta(d, meta)
        return self.get(fid)

    def delete(self, fid, user, is_reviewer):
        user = _user(user)
        d, meta = self._read(fid)
        self._check_change(meta, user, is_reviewer)
        trash = os.path.join(self.workspace.root, "trash")
        os.makedirs(trash, exist_ok=True)
        dest = os.path.join(trash, "file_%s_%s" % (fid, _stamp()))
        _retry(lambda: shutil.move(d, dest))

    def _move(self, fid, user, lock):
        user = _user(user)
        if not self.library.is_reviewer(user):
            raise Forbidden("Only reviewers can lock or unlock files.")
        d, meta = self._read(fid)
        if meta["locked"] == lock:
            return meta
        target_store = self.library if lock else self.workspace
        if target_store is None:
            raise LibraryError("The Workspace folder is not set up.")
        dest = os.path.join(self._base(target_store), fid)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copytree(d, dest)
        if lock:
            meta.update({"locked_by": user, "locked_at": now_iso()})
        else:
            meta.pop("locked_by", None)
            meta.pop("locked_at", None)
            meta.update({"unlocked_by": user, "unlocked_at": now_iso()})
        self._save_meta(dest, meta)
        _retry(lambda: shutil.rmtree(d))
        return self.get(fid)

    def lock(self, fid, user):
        return self._move(fid, user, True)

    def unlock(self, fid, user):
        return self._move(fid, user, False)
