"""Start ProtoShare: run the local server and open the browser."""

import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

from . import __version__
from .config import config_dir
from .server import AppState, make_server

DEFAULT_PORT = 8765


def _instance_file():
    return os.path.join(config_dir(), "instance.json")


def _running_instance():
    """If ProtoShare is already running on this computer, return
    (url, version, pid); otherwise None."""
    try:
        with open(_instance_file(), "r", encoding="utf-8") as f:
            info = json.load(f)
        url = "http://127.0.0.1:%d/" % int(info["port"])
        with urllib.request.urlopen(url + "api/ping", timeout=1.5) as r:
            ping = json.load(r)
        if ping.get("app") == "ProtoShare":
            return url, str(ping.get("version", "")), info.get("pid")
    except Exception:
        pass
    return None


def _stop_process(pid):
    """Stop an older ProtoShare that is still running (e.g. after an update)."""
    try:
        pid = int(pid)
        if pid <= 0 or pid == os.getpid():
            return False
        if sys.platform.startswith("win"):
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
            if not handle:
                return False
            try:
                return bool(ctypes.windll.kernel32.TerminateProcess(handle, 0))
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        import signal
        os.kill(pid, signal.SIGTERM)
        return True
    except Exception:
        return False


def _free_port(preferred):
    for port in [preferred] + list(range(preferred + 1, preferred + 50)) + [0]:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            return s.getsockname()[1]
        except OSError:
            continue
        finally:
            s.close()
    raise RuntimeError("No free network port found.")


def _say(msg):
    # Windowed builds (macOS .app) may have no console to print to.
    try:
        if sys.stdout:
            print(msg)
    except Exception:
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(prog="protoshare",
                                     description="Share lab protocols through a shared folder.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--library", help="open this library folder")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    parser.add_argument("--version", action="version", version="ProtoShare " + __version__)
    args = parser.parse_args(argv)

    existing = _running_instance()
    if existing and not args.library:
        url, version, pid = existing
        if version == __version__:
            _say("ProtoShare is already running: %s" % url)
            if not args.no_browser:
                webbrowser.open(url)
            return
        # A different (usually older) version is still running in the
        # background: stop it so this version's new features are used.
        _say("Stopping ProtoShare %s that is still running..." % (version or "(old)"))
        if _stop_process(pid):
            time.sleep(1.0)

    state = AppState(library_override=args.library)
    port = _free_port(args.port)
    server = make_server(state, port)
    url = "http://127.0.0.1:%d/" % port
    try:
        with open(_instance_file(), "w", encoding="utf-8") as f:
            json.dump({"port": port, "pid": os.getpid()}, f)
    except OSError:
        pass

    _say("ProtoShare %s is running at %s" % (__version__, url))
    _say("Keep this window open while you use ProtoShare. Use 'Quit' in the app to stop it.")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        try:
            os.remove(_instance_file())
        except OSError:
            pass
    sys.exit(0)
