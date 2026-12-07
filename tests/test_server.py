import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = tempfile.mkdtemp()
        cls.libdir = tempfile.mkdtemp()
        os.environ["PROTOSHARE_CONFIG_DIR"] = cls.cfg
        from protoshare.server import AppState, make_server
        cls.state = AppState()
        cls.server = make_server(cls.state, 0)
        cls.port = cls.server.server_address[1]
        cls.base = "http://127.0.0.1:%d" % cls.port
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.cfg, ignore_errors=True)
        shutil.rmtree(cls.libdir, ignore_errors=True)
        os.environ.pop("PROTOSHARE_CONFIG_DIR", None)

    def call(self, method, path, body=None, token=True, headers=None, raw=False):
        data = None
        h = dict(headers or {})
        if token:
            h["X-ProtoShare-Token"] = self.state.token
        if isinstance(body, bytes):
            data = body
        elif body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                content = r.read()
                return r.status, (content if raw else json.loads(content or b"null")), r.headers
        except urllib.error.HTTPError as e:
            content = e.read()
            return e.code, (content if raw else json.loads(content or b"null")), e.headers

    def test_full_flow(self):
        status, page, _ = self.call("GET", "/", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(self.state.token.encode(), page)

        # setup
        status, st, _ = self.call("GET", "/api/state")
        self.assertIsNone(st["library"])
        status, err, _ = self.call("POST", "/api/settings",
                                   {"user_name": "Ana", "library_path": self.libdir})
        self.assertEqual(status, 400)  # not a library yet
        status, st, _ = self.call("POST", "/api/settings", {
            "user_name": "Ana", "library_path": '"%s"' % self.libdir, "create": True,
            "library_name": "NadeemLab"})
        self.assertEqual(status, 200, st)
        self.assertEqual(st["library"]["name"], "NadeemLab")

        # create / read / update
        status, p, _ = self.call("POST", "/api/protocols", {"title": "Cell passaging",
                                                            "body": "1. Aspirate", "status": "active"})
        self.assertEqual(status, 201)
        pid = p["meta"]["id"]
        status, lst, _ = self.call("GET", "/api/protocols?q=aspirate")
        self.assertEqual([x["id"] for x in lst["protocols"]], [pid])
        status, p2, _ = self.call("PUT", "/api/protocols/" + pid,
                                  {"title": "Cell passaging", "body": "1. Aspirate media",
                                   "base_revision": 1})
        self.assertEqual(p2["meta"]["revision"], 2)
        status, c, _ = self.call("PUT", "/api/protocols/" + pid,
                                 {"title": "x", "body": "y", "base_revision": 1})
        self.assertEqual(status, 409)
        self.assertEqual(c["current"]["meta"]["revision"], 2)

        # attachments
        status, a, _ = self.call("POST", "/api/protocols/%s/attachments" % pid, b"<script>",
                                 headers={"X-Filename": "evil%20page.html"})
        self.assertEqual(status, 201)
        self.assertEqual(a["name"], "evil page.html")
        status, data, hdrs = self.call("GET", "/api/protocols/%s/attachments/evil%%20page.html" % pid,
                                       raw=True)
        self.assertEqual(data, b"<script>")
        self.assertEqual(hdrs["Content-Type"], "application/octet-stream")
        self.assertTrue(hdrs["Content-Disposition"].startswith("attachment"))

        # comments, history, export
        status, _, _ = self.call("POST", "/api/protocols/%s/comments" % pid, {"text": "Use 37 C"})
        self.assertEqual(status, 201)
        status, h, _ = self.call("GET", "/api/protocols/%s/history" % pid)
        self.assertEqual(len(h["history"]), 2)
        status, md, hdrs = self.call("GET", "/api/protocols/%s/export" % pid, raw=True)
        self.assertIn(b"# Cell passaging", md)

        # delete
        status, _, _ = self.call("DELETE", "/api/protocols/" + pid)
        self.assertEqual(status, 200)
        status, _, _ = self.call("GET", "/api/protocols/" + pid)
        self.assertEqual(status, 404)

    def test_token_required_for_changes(self):
        status, body, _ = self.call("POST", "/api/protocols", {"title": "x"}, token=False)
        self.assertEqual(status, 403)

    def test_bad_host_rejected(self):
        status, _, _ = self.call("GET", "/api/state", headers={"Host": "evil.example:%d" % self.port})
        self.assertEqual(status, 403)

    def test_static_traversal(self):
        status, _, _ = self.call("GET", "/..%2fserver.py", raw=True)
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
