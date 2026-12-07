"""Find OneDrive and Google Drive folders on this computer.

ProtoShare stores its data in ordinary folders. When the OneDrive or Google
Drive desktop app is installed, its folders are synced with the cloud, so
anything ProtoShare writes there (protocols, drafts, uploaded files) is stored
on the drive and shared with everyone the folder is shared with.
"""

import os
import string
import sys
import time

from .storage import LIBRARY_MARKER, WORKSPACE_MARKER

ONEDRIVE = "onedrive"
GOOGLE = "googledrive"
OTHER = "folder"


def _add(out, provider, label, path, detail=""):
    if not path:
        return
    path = os.path.normpath(path)
    if os.path.isdir(path) and not any(os.path.normcase(d["path"]) == os.path.normcase(path)
                                       for d in out):
        out.append({"provider": provider, "label": label, "path": path, "detail": detail})


def _windows_onedrive(out):
    env = os.environ
    _add(out, ONEDRIVE, "OneDrive – work or school", env.get("OneDriveCommercial"))
    _add(out, ONEDRIVE, "OneDrive – personal", env.get("OneDriveConsumer"))
    _add(out, ONEDRIVE, "OneDrive", env.get("OneDrive"))
    # SharePoint / Teams libraries synced with "Sync" are listed in the registry
    try:
        import winreg
    except ImportError:
        return
    try:
        accounts = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\OneDrive\Accounts")
    except OSError:
        return
    i = 0
    while True:
        try:
            acct = winreg.EnumKey(accounts, i)
        except OSError:
            break
        i += 1
        try:
            key = winreg.OpenKey(accounts, acct)
        except OSError:
            continue
        try:
            folder = winreg.QueryValueEx(key, "UserFolder")[0]
            try:
                org = winreg.QueryValueEx(key, "DisplayName")[0]
            except OSError:
                org = ""
            _add(out, ONEDRIVE, "OneDrive – " + (org or acct), folder)
        except OSError:
            pass
        try:
            tenants = winreg.OpenKey(key, "Tenants")
            j = 0
            while True:
                try:
                    tenant = winreg.EnumKey(tenants, j)
                except OSError:
                    break
                j += 1
                try:
                    tkey = winreg.OpenKey(tenants, tenant)
                    k = 0
                    while True:
                        try:
                            name, _, _ = winreg.EnumValue(tkey, k)
                        except OSError:
                            break
                        k += 1
                        if os.path.isdir(name):
                            _add(out, ONEDRIVE, "SharePoint / Teams – " + os.path.basename(name),
                                 name, tenant)
                except OSError:
                    continue
        except OSError:
            pass


def _windows_google(out):
    # Google Drive for desktop shows up as a drive letter (default G:) with
    # "My Drive" and "Shared drives", or as a mirrored "My Drive" folder.
    letters = [c for c in string.ascii_uppercase if c not in "AB"]
    for letter in letters:
        root = letter + ":\\"
        try:
            if not os.path.isdir(os.path.join(root, "My Drive")):
                continue
        except OSError:
            continue
        _google_roots(out, root, "Google Drive (%s:)" % letter)
    _add(out, GOOGLE, "Google Drive – My Drive", os.path.join(os.path.expanduser("~"), "My Drive"))


def _google_roots(out, root, label):
    _add(out, GOOGLE, label + " – My Drive", os.path.join(root, "My Drive"))
    shared = os.path.join(root, "Shared drives")
    try:
        names = sorted(os.listdir(shared))
    except OSError:
        names = []
    for name in names:
        _add(out, GOOGLE, "Google shared drive – " + name, os.path.join(shared, name))


def _mac(out):
    cloud = os.path.expanduser("~/Library/CloudStorage")
    try:
        names = sorted(os.listdir(cloud))
    except OSError:
        names = []
    for name in names:
        path = os.path.join(cloud, name)
        if name.startswith("OneDrive"):
            org = name.split("-", 1)[1] if "-" in name else ""
            if org == "Personal":
                _add(out, ONEDRIVE, "OneDrive – personal", path)
            else:
                _add(out, ONEDRIVE, "OneDrive – " + (org or "work or school"), path)
        elif name.startswith("GoogleDrive"):
            account = name.split("-", 1)[1] if "-" in name else ""
            _google_roots(out, path, "Google Drive" + (" (%s)" % account if account else ""))
    for name in ("OneDrive", "Google Drive"):
        _add(out, ONEDRIVE if name == "OneDrive" else GOOGLE, name,
             os.path.expanduser("~/" + name))


_cache = {"at": 0.0, "drives": None}


def find_drives(max_age=60):
    """Cloud drive folders on this computer, OneDrive first (cached briefly,
    because probing drive letters can be slow with network drives)."""
    now = time.time()
    if _cache["drives"] is None or now - _cache["at"] > max_age:
        _cache["drives"] = _find_drives()
        _cache["at"] = now
    return [dict(d) for d in _cache["drives"]]


def _find_drives():
    out = []
    if sys.platform.startswith("win"):
        _windows_onedrive(out)
        _windows_google(out)
    elif sys.platform == "darwin":
        _mac(out)
    else:
        for name, provider in (("OneDrive", ONEDRIVE), ("Google Drive", GOOGLE),
                               ("GoogleDrive", GOOGLE)):
            _add(out, provider, name, os.path.expanduser("~/" + name))
    return out


def folder_kind(path):
    if os.path.isfile(os.path.join(path, LIBRARY_MARKER)):
        return "library"
    if os.path.isfile(os.path.join(path, WORKSPACE_MARKER)):
        return "workspace"
    return ""


def list_folders(path):
    """Sub-folders of <path>, marking ProtoShare libraries and workspaces."""
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        raise FileNotFoundError(path)
    folders = []
    for name in sorted(os.listdir(path), key=str.lower):
        full = os.path.join(path, name)
        if name.startswith((".", "$", "~")) or not os.path.isdir(full):
            continue
        folders.append({"name": name, "path": full, "kind": folder_kind(full)})
    parent = os.path.dirname(path)
    return {"path": path, "parent": parent if parent != path else "",
            "kind": folder_kind(path), "folders": folders}


def find_libraries(roots, max_depth=3, max_dirs=4000):
    """Look for ProtoShare libraries below the given folders (breadth first,
    a few levels deep, so it stays quick even on large drives)."""
    found, seen = [], 0
    queue = [(r, 0) for r in roots]
    while queue and seen < max_dirs:
        path, depth = queue.pop(0)
        seen += 1
        if os.path.isfile(os.path.join(path, LIBRARY_MARKER)):
            found.append(path)
            continue
        if depth >= max_depth:
            continue
        try:
            names = os.listdir(path)
        except OSError:
            continue
        for name in sorted(names, key=str.lower):
            if name.startswith((".", "$", "~")):
                continue
            full = os.path.join(path, name)
            if os.path.isdir(full):
                queue.append((full, depth + 1))
    return found
