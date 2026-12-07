"""File-based protocol library.

A library is an ordinary folder (typically one that every lab member syncs
with OneDrive/SharePoint, Dropbox, Box or a network drive).  Everything is
stored as small JSON / Markdown files so that

* sync clients only have to move small files,
* simultaneous edits by different people rarely touch the same file
  (comments and history entries are one file each), and
* the content stays readable without this software.

Layout::

    <library>/
        protoshare-library.json          marker + library name
        protocols/<id>/protocol.json     metadata (title, tags, revision, ...)
        protocols/<id>/protocol.md       the protocol text (Markdown)
        protocols/<id>/attachments/      PDFs, images, spreadsheets, ...
        protocols/<id>/history/          one JSON snapshot per saved revision
        protocols/<id>/comments/         one JSON file per comment
        protocols/<id>/lock.json         "X is editing" marker (advisory)
        trash/                           deleted protocols (recoverable)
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

FORMAT_VERSION = 1
LIBRARY_MARKER = "protoshare-library.json"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
COMMENT_ID_RE = re.compile(r"^[0-9TZ_a-f-]{8,80}$")
LOCK_TTL_SECONDS = 30 * 60
MAX_BODY_CHARS = 5 * 1024 * 1024
MAX_ATTACHMENT_BYTES = 200 * 1024 * 1024
STATUSES = ("draft", "active", "archived")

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
    return user[:80]


# --------------------------------------------------------------------------
# library
# --------------------------------------------------------------------------

class Library:
    def __init__(self, root):
        root = os.path.abspath(os.path.expanduser(root))
        if not Library.is_library(root):
            raise NotFound("No protocol library found in this folder.")
        self.root = root
        self.protocols_dir = os.path.join(root, "protocols")
        self.trash_dir = os.path.join(root, "trash")
        os.makedirs(self.protocols_dir, exist_ok=True)
        os.makedirs(self.trash_dir, exist_ok=True)

    # ---- library level ---------------------------------------------------

    @staticmethod
    def is_library(root):
        return os.path.isfile(os.path.join(root, LIBRARY_MARKER))

    @staticmethod
    def create_library(root, name):
        root = os.path.abspath(os.path.expanduser(root))
        if not os.path.isdir(root):
            raise LibraryError("The folder does not exist: %s" % root)
        if not Library.is_library(root):
            write_json(os.path.join(root, LIBRARY_MARKER), {
                "app": "ProtoShare",
                "format": FORMAT_VERSION,
                "name": _clean_str(name, 100, "name") or "Lab protocols",
                "created": now_iso(),
            })
        return Library(root)

    def info(self):
        try:
            data = read_json(os.path.join(self.root, LIBRARY_MARKER))
        except (OSError, ValueError):
            data = {}
        return {"name": data.get("name") or "Lab protocols", "path": self.root,
                "format": data.get("format", FORMAT_VERSION)}

    # ---- paths -----------------------------------------------------------

    def _pdir(self, pid, must_exist=True):
        if not isinstance(pid, str) or not ID_RE.match(pid):
            raise NotFound("Protocol not found.")
        path = os.path.join(self.protocols_dir, pid)
        if must_exist and not os.path.isfile(os.path.join(path, "protocol.json")):
            raise NotFound("Protocol not found.")
        return path

    def _new_id(self, title):
        base = slugify(title)
        while True:
            pid = "%s-%s" % (base, secrets.token_hex(2))
            if not os.path.exists(os.path.join(self.protocols_dir, pid)):
                return pid

    # ---- read ------------------------------------------------------------

    def _read(self, pid):
        pdir = self._pdir(pid)
        meta = read_json(os.path.join(pdir, "protocol.json"))
        body_path = os.path.join(pdir, "protocol.md")
        body = read_text(body_path) if os.path.isfile(body_path) else ""
        meta["id"] = pid
        return meta, body

    def list_protocols(self, query=None):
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
            item = {k: meta.get(k) for k in (
                "id", "title", "category", "tags", "status", "summary", "revision",
                "created", "created_by", "updated", "updated_by")}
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
        pdir = self._pdir(pid)
        return {
            "meta": meta,
            "body": body,
            "attachments": self.list_attachments(pid),
            "comments": self.list_comments(pid),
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

    def facets(self):
        categories, tags = {}, {}
        for p in self.list_protocols():
            c = p.get("category")
            if c:
                categories[c] = categories.get(c, 0) + 1
            for t in p.get("tags") or []:
                tags[t] = tags.get(t, 0) + 1
        return {
            "categories": sorted(categories, key=str.lower),
            "tags": sorted(tags, key=lambda t: (-tags[t], t)),
        }

    # ---- write -----------------------------------------------------------

    def _normalize(self, data):
        if not isinstance(data, dict):
            raise LibraryError("Invalid request.")
        title = _clean_str(data.get("title"), 200, "title")
        if not title:
            raise LibraryError("A protocol needs a title.")
        status = data.get("status") or "draft"
        if status not in STATUSES:
            raise LibraryError("Unknown status.")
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

    def create(self, data, user):
        user = _user(user)
        fields, body = self._normalize(data)
        pid = self._new_id(fields["title"])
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
        atomic_write_text(os.path.join(pdir, "protocol.md"), body)
        write_json(os.path.join(pdir, "protocol.json"), meta)
        self._snapshot(pdir, meta, body)
        return self.get(pid)

    def update(self, pid, data, user, base_revision, client_id=None):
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
        if user not in contributors:
            contributors.append(user)
        meta.update({
            "revision": int(current.get("revision", 0)) + 1,
            "updated": now_iso(), "updated_by": user, "contributors": contributors,
            "change_note": fields["change_note"],
        })
        atomic_write_text(os.path.join(pdir, "protocol.md"), body)
        write_json(os.path.join(pdir, "protocol.json"), meta)
        self._snapshot(pdir, meta, body)
        if client_id:
            self.release_lock(pid, client_id)
        return self.get(pid)

    def delete(self, pid, user):
        _user(user)
        pdir = self._pdir(pid)
        dest = os.path.join(self.trash_dir, "%s_%s" % (pid, _stamp()))
        _retry(lambda: shutil.move(pdir, dest))

    def duplicate(self, pid, user):
        meta, body = self._read(pid)
        data = {k: meta.get(k) for k in ("category", "tags", "summary")}
        data.update({"title": (meta.get("title") or "") + " (copy)", "status": "draft",
                     "body": body, "change_note": "Copied from '%s' (rev %s)"
                     % (meta.get("title"), meta.get("revision"))})
        new = self.create(data, user)
        src = os.path.join(self._pdir(pid), "attachments")
        dst = os.path.join(self._pdir(new["meta"]["id"]), "attachments")
        if os.path.isdir(src):
            for name in os.listdir(src):
                if not name.startswith("."):
                    shutil.copy2(os.path.join(src, name), os.path.join(dst, name))
        return self.get(new["meta"]["id"])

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
        os.makedirs(d, exist_ok=True)
        return d

    def list_attachments(self, pid):
        d = self._att_dir(pid)
        out = []
        for name in sorted(os.listdir(d), key=str.lower):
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

    # ---- comments --------------------------------------------------------

    def list_comments(self, pid):
        d = os.path.join(self._pdir(pid), "comments")
        if not os.path.isdir(d):
            return []
        out = []
        for name in sorted(os.listdir(d)):
            if not name.endswith(".json") or name.startswith("."):
                continue
            try:
                c = read_json(os.path.join(d, name))
            except (OSError, ValueError):
                continue
            c["id"] = name[:-5]
            out.append(c)
        return out

    def add_comment(self, pid, text, user):
        user = _user(user)
        text = _clean_str(text, 5000, "comment")
        if not text:
            raise LibraryError("The comment is empty.")
        d = os.path.join(self._pdir(pid), "comments")
        os.makedirs(d, exist_ok=True)
        cid = "%s_%s" % (_stamp(), secrets.token_hex(4))
        write_json(os.path.join(d, cid + ".json"),
                   {"author": user, "created": now_iso(), "text": text})
        return cid

    def delete_comment(self, pid, cid, user):
        user = _user(user)
        if not COMMENT_ID_RE.match(cid or ""):
            raise NotFound("Comment not found.")
        path = os.path.join(self._pdir(pid), "comments", cid + ".json")
        if not os.path.isfile(path):
            raise NotFound("Comment not found.")
        if read_json(path).get("author") != user:
            raise LibraryError("You can only delete your own comments.")
        _retry(lambda: os.remove(path))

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


def _snippet(body, term, width=80):
    low = body.lower()
    i = low.find(term)
    if i < 0:
        return ""
    start = max(0, i - width // 2)
    text = body[start:start + width].replace("\n", " ")
    return ("..." if start else "") + text + "..."
