"""Start ProtoShare: run the local server and open the browser."""

import argparse
import json
import os
import socket
import sys
import threading
import urllib.request
import webbrowser

from . import __version__
from .config import config_dir
from .server import AppState, make_server

DEFAULT_PORT = 8765


def _instance_file():
    return os.path.join(config_dir(), "instance.json")


def _running_instance():
    """If ProtoShare is already running on this computer, return its URL."""
    try:
        with open(_instance_file(), "r", encoding="utf-8") as f:
            port = int(json.load(f)["port"])
        url = "http://127.0.0.1:%d/" % port
        with urllib.request.urlopen(url + "api/ping", timeout=1.5) as r:
            if json.load(r).get("app") == "ProtoShare":
                return url
    except Exception:
        pass
    return None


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
        _say("ProtoShare is already running: %s" % existing)
        if not args.no_browser:
            webbrowser.open(existing)
        return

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
