import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request


class Client:
    def __init__(self, state, server):
        self.state = state
        self.port = server.server_address[1]
        self.base = "http://127.0.0.1:%d" % self.port

    def __call__(self, method, path, body=None, token=True, headers=None, raw=False):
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


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.libdir = os.path.join(cls.tmp, "NadeemLab Protocols")
        os.makedirs(cls.libdir)
        os.environ["PROTOSHARE_CONFIG_DIR"] = os.path.join(cls.tmp, "cfg")
        from protoshare.server import AppState, make_server
        cls.servers = []

        def start():
            state = AppState()
            server = make_server(state, 0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            cls.servers.append(server)
            return Client(state, server)

        cls.pi = start()
        cls.stu = start()

    @classmethod
    def tearDownClass(cls):
        for s in cls.servers:
            s.shutdown()
            s.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        os.environ.pop("PROTOSHARE_CONFIG_DIR", None)

    def as_student(self, name):
        st = self.stu.state
        email = name if "@" in name else name.lower() + "@umu.se"
        st.config.update({"user_name": name.split("@")[0], "user_email": email,
                          "library_path": self.libdir, "workspace_path": ""})
        st.open_library()

    def test_full_review_flow(self):
        pi, stu = self.pi, self.stu
        status, page, _ = pi("GET", "/", raw=True)
        self.assertIn(pi.state.token.encode(), page)

        # PI creates the library (+ workspace) and is its reviewer
        status, err, _ = pi("POST", "/api/settings", {"user_name": "PI", "user_email": "pi@umu",
                                                     "library_path": self.libdir, "create": True})
        self.assertEqual(status, 400)
        self.assertIn("valid email", err["error"])
        status, err, _ = pi("POST", "/api/settings", {"user_name": "PI", "user_email": "PI@umu.se",
                                                     "library_path": self.libdir})
        self.assertEqual(status, 400)
        status, st, _ = pi("POST", "/api/settings", {
            "user_name": "PI", "user_email": "PI@umu.se",
            "library_path": '"%s"' % self.libdir, "create": True,
            "library_name": "NadeemLab"})
        self.assertEqual(status, 200, st)
        self.assertTrue(st["is_reviewer"])
        self.assertEqual(st["user"], "pi@umu.se")
        self.assertEqual(st["library"]["reviewers"], ["pi@umu.se"])
        self.assertTrue(st["workspace"]["path"].endswith("NadeemLab Protocols - Workspace"))

        # a student finds the workspace automatically and is not a reviewer
        self.as_student("Stu")
        status, st, _ = stu("GET", "/api/state")
        self.assertFalse(st["is_reviewer"])
        self.assertIsNotNone(st["workspace"])

        # student writes a draft; only they and the PI can see it
        status, d, _ = stu("POST", "/api/drafts", {"title": "Cell passaging", "body": "1. Aspirate"})
        self.assertEqual(status, 201)
        did = d["meta"]["id"]
        self.assertEqual([p["id"] for p in pi("GET", "/api/protocols")[1]["protocols"]], [did])
        self.as_student("Other")
        self.assertEqual(stu("GET", "/api/protocols")[1]["protocols"], [])
        self.assertEqual(stu("GET", "/api/drafts/" + did)[0], 404)
        self.assertEqual(stu("PUT", "/api/drafts/" + did, {"title": "x"})[0], 404)
        self.as_student("Stu")

        # student cannot publish; submits; PI requests changes; student fixes; PI publishes
        self.assertEqual(stu("POST", "/api/drafts/%s/publish" % did, {})[0], 403)
        self.assertEqual(stu("POST", "/api/drafts/%s/submit" % did, {})[1]["meta"]["stage"], "submitted")
        status, d, _ = pi("POST", "/api/drafts/%s/request-changes" % did, {"text": "Add volumes"})
        self.assertEqual(d["meta"]["stage"], "changes_requested")
        self.assertEqual(d["comments"][-1]["text"], "Add volumes")
        status, d, _ = stu("PUT", "/api/drafts/" + did, {"title": "Cell passaging",
                                                        "body": "1. Aspirate 10 mL", "base_revision": 1})
        self.assertEqual(status, 200, d)
        stu("POST", "/api/drafts/%s/submit" % did, {})
        status, pub, _ = pi("POST", "/api/drafts/%s/publish" % did, {"change_note": "Approved"})
        self.assertEqual(status, 200, pub)
        pid = pub["meta"]["id"]
        self.assertEqual(pub["meta"]["kind"], "published")

        # everyone sees the published protocol; students can't edit it
        status, p, _ = stu("GET", "/api/protocols/" + pid)
        self.assertEqual(p["body"], "1. Aspirate 10 mL")
        self.assertFalse(p["can_edit"])
        self.assertEqual([c["text"] for c in p["comments"]], ["Add volumes"])
        self.assertEqual(stu("PUT", "/api/protocols/" + pid, {"title": "hack"})[0], 403)
        self.assertEqual(stu("DELETE", "/api/protocols/" + pid)[0], 403)
        self.assertEqual(stu("POST", "/api/protocols/%s/attachments" % pid, b"x",
                             headers={"X-Filename": "a.txt"})[0], 403)
        self.assertEqual(stu("POST", "/api/protocols/%s/comments" % pid, {"text": "Thanks"})[0], 201)

        # suggest changes to the published protocol
        status, s, _ = stu("POST", "/api/protocols/%s/suggest" % pid)
        self.assertEqual(status, 201)
        sid = s["meta"]["id"]
        self.assertEqual(stu("POST", "/api/protocols/%s/suggest" % pid)[1]["meta"]["id"], sid)
        stu("PUT", "/api/drafts/" + sid, {"title": "Cell passaging", "body": "1. Aspirate 12 mL",
                                         "base_revision": 1})
        self.assertEqual(pi("GET", "/api/protocols/" + pid)[1]["pending_drafts"][0]["id"], sid)
        status, pub, _ = pi("POST", "/api/drafts/%s/publish" % sid, {})
        self.assertEqual(pub["meta"]["id"], pid)
        self.assertEqual(pub["body"], "1. Aspirate 12 mL")

        # reviewer edits directly; export; attachments; reviewers list
        status, p, _ = pi("PUT", "/api/protocols/" + pid, {"title": "Cell passaging", "body": "x",
                                                          "base_revision": pub["meta"]["revision"]})
        self.assertEqual(status, 200)
        status, md, _ = stu("GET", "/api/protocols/%s/export" % pid, raw=True)
        self.assertIn(b"# Cell passaging", md)
        status, a, _ = pi("POST", "/api/protocols/%s/attachments" % pid, b"<script>",
                          headers={"X-Filename": "evil%20page.html"})
        status, data, hdrs = stu("GET", "/api/protocols/%s/attachments/evil%%20page.html" % pid,
                                 raw=True)
        self.assertEqual(hdrs["Content-Type"], "application/octet-stream")
        self.assertEqual(stu("POST", "/api/reviewers", {"reviewers": ["stu@umu.se"]})[0], 403)
        self.assertEqual(pi("POST", "/api/reviewers", {"reviewers": ["Postdoc"]})[0], 400)
        status, st, _ = pi("POST", "/api/reviewers", {"reviewers": ["pi@umu.se", "Postdoc@umu.se"]})
        self.assertEqual(st["library"]["reviewers"], ["pi@umu.se", "postdoc@umu.se"])
        self.assertIn("stu@umu.se", st["people"])  # everyone who used the app is listed
        status, ppl, _ = pi("GET", "/api/people")
        self.assertEqual(sorted(p["email"] for p in ppl["people"]),
                         ["other@umu.se", "pi@umu.se", "stu@umu.se"])
        self.assertEqual(stu("GET", "/api/people")[0], 403)

        # only university addresses may use the library
        status, st, _ = pi("POST", "/api/reviewers", {"allowed_domains": ["@umu.se"]})
        self.assertEqual(st["library"]["allowed_domains"], ["umu.se"])
        self.as_student("someone@gmail.com")
        self.assertTrue(stu("GET", "/api/state")[1]["email_error"])
        self.assertEqual(stu("GET", "/api/protocols")[0], 403)
        self.as_student("Stu")
        self.assertEqual(stu("GET", "/api/protocols")[0], 200)
        pi("POST", "/api/reviewers", {"allowed_domains": []})

    def test_shared_files_and_locking(self):
        pi, stu = self.pi, self.stu
        if not pi.state.library:
            pi("POST", "/api/settings", {"user_name": "PI", "user_email": "pi@umu.se",
                                         "library_path": self.libdir, "create": True})
        self.as_student("Stu")
        status, f, _ = stu("POST", "/api/files", b"PK fake xlsx",
                           headers={"X-Filename": "plate%20layout.xlsx",
                                    "X-Description": "96-well%20layout", "X-Category": "Data"})
        self.assertEqual(status, 201, f)
        fid = f["id"]
        self.assertEqual((f["name"], f["uploaded_by"], f["locked"]), ("plate layout.xlsx", "stu@umu.se", False))
        status, data, hdrs = pi("GET", "/api/files/%s/content" % fid, raw=True)
        self.assertEqual(data, b"PK fake xlsx")
        self.assertTrue(hdrs["Content-Disposition"].startswith("attachment"))
        self.assertEqual([x["id"] for x in pi("GET", "/api/files?q=layout")[1]["files"]], [fid])

        # another student can't change it; the uploader can
        self.as_student("Other")
        self.assertEqual(stu("DELETE", "/api/files/" + fid)[0], 403)
        self.assertEqual(stu("PUT", "/api/files/" + fid, {"description": "x"})[0], 403)
        self.as_student("Stu")
        self.assertEqual(stu("PUT", "/api/files/" + fid, {"description": "Plate map"})[1]["description"], "Plate map")
        status, f, _ = stu("POST", "/api/files/%s/replace" % fid, b"v2", headers={"X-Filename": "plate%20layout.xlsx"})
        self.assertEqual(len(f["versions"]), 1)
        ver = f["versions"][0]
        self.assertEqual(stu("GET", "/api/files/%s/versions/%s" % (fid, ver.replace(" ", "%20")), raw=True)[1], b"PK fake xlsx")

        # the reviewer locks it: now nobody can edit or delete until unlocked
        self.assertEqual(stu("POST", "/api/files/%s/lock" % fid)[0], 403)
        status, f, _ = pi("POST", "/api/files/%s/lock" % fid)
        self.assertTrue(f["locked"])
        self.assertTrue(os.path.isdir(os.path.join(self.libdir, "files", fid)))
        self.assertEqual(stu("DELETE", "/api/files/" + fid)[0], 403)
        self.assertEqual(stu("POST", "/api/files/%s/replace" % fid, b"v3", headers={"X-Filename": "a.xlsx"})[0], 403)
        self.assertEqual(pi("DELETE", "/api/files/" + fid)[0], 403)  # unlock first
        self.assertEqual(stu("GET", "/api/files/%s/content" % fid, raw=True)[1], b"v2")
        status, f, _ = pi("POST", "/api/files/%s/unlock" % fid)
        self.assertFalse(f["locked"])
        self.assertEqual(stu("DELETE", "/api/files/" + fid)[0], 200)

    def test_settings_survive_restart(self):
        from protoshare.config import load_config, save_config
        save_config({"user_name": "A", "user_email": "a@umu.se", "library_path": self.libdir})
        cfg = load_config()
        self.assertEqual((cfg["user_name"], cfg["user_email"]), ("A", "a@umu.se"))

    def test_connect_storage_endpoints(self):
        pi = self.pi
        base = os.path.join(self.tmp, "drive")
        os.makedirs(base, exist_ok=True)
        status, r, _ = pi("POST", "/api/mkdir", {"path": base, "name": "Lab Protocols"})
        self.assertEqual(status, 200, r)
        self.assertEqual(r["kind"], "")
        self.assertEqual(pi("POST", "/api/mkdir", {"path": base, "name": "Lab Protocols"})[0], 400)
        self.assertEqual(pi("POST", "/api/mkdir", {"path": base, "name": "CON"})[0], 400)
        status, r, _ = pi("GET", "/api/browse?path=" + urllib.request.quote(base))
        self.assertEqual([f["name"] for f in r["folders"]], ["Lab Protocols"])
        self.assertEqual(pi("GET", "/api/browse?path=" + urllib.request.quote(base + "/nope"))[0], 400)
        status, r, _ = pi("GET", "/api/drives")
        self.assertIn("drives", r)
        status, r, _ = pi("GET", "/api/find-libraries")
        self.assertIn("libraries", r)

    def test_token_and_host_checks(self):
        self.assertEqual(self.pi("POST", "/api/drafts", {"title": "x"}, token=False)[0], 403)
        self.assertEqual(self.pi("GET", "/api/state",
                                 headers={"Host": "evil.example:%d" % self.pi.port})[0], 403)
        self.assertEqual(self.pi("GET", "/..%2fserver.py", raw=True)[0], 404)


if __name__ == "__main__":
    unittest.main()
