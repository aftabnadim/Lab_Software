import os
import shutil
import tempfile
import unittest

from protoshare.storage import (LIBRARY_MARKER, Conflict, Forbidden, Library, LibraryError,
                                NotFound, Workspace, publish_draft, safe_filename, slugify,
                                write_json)


class StoreTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.libdir = os.path.join(self.tmp, "Lab Protocols")
        os.makedirs(self.libdir)
        self.lib = Library.create_library(self.libdir, "Test lab", "PI")
        self.ws = Workspace(self.lib.default_workspace_path())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class LibraryTest(StoreTestBase):
    def make(self, title="Western blot", user="PI", **kw):
        data = {"title": title, "body": "1. Step one\n2. Step two", "tags": "Protein, WB , protein"}
        data.update(kw)
        return self.lib.create(data, user)

    def test_library_and_workspace_created(self):
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, "Lab Protocols - Workspace")))
        info = self.lib.info()
        self.assertEqual(info["name"], "Test lab")
        self.assertEqual(info["reviewers"], ["PI"])
        self.assertEqual(self.ws.info()["library_id"], info["id"])
        self.assertTrue(self.lib.is_reviewer("pi "))
        self.assertFalse(self.lib.is_reviewer("Student"))

    def test_create_and_read(self):
        m = self.make()["meta"]
        self.assertTrue(m["id"].startswith("western-blot-"))
        self.assertEqual(m["revision"], 1)
        self.assertEqual(m["status"], "active")
        self.assertEqual(m["tags"], ["protein", "wb"])
        self.assertEqual(self.lib.get(m["id"])["body"], "1. Step one\n2. Step two")

    def test_requires_user_and_title(self):
        with self.assertRaises(LibraryError):
            self.lib.create({"title": "x"}, "")
        with self.assertRaises(LibraryError):
            self.lib.create({"title": "  "}, "PI")

    def test_update_history_and_conflict(self):
        pid = self.make()["meta"]["id"]
        p = self.lib.update(pid, {"title": "Western blot v2", "body": "new"}, "Ben", 1)
        self.assertEqual(p["meta"]["revision"], 2)
        self.assertEqual(p["meta"]["contributors"], ["PI", "Ben"])
        with self.assertRaises(Conflict):
            self.lib.update(pid, {"title": "stale", "body": "x"}, "PI", 1)
        self.assertEqual([h["revision"] for h in self.lib.history(pid)], [2, 1])
        p = self.lib.restore(pid, 1, "PI")
        self.assertEqual(p["meta"]["revision"], 3)
        self.assertEqual(p["body"], "1. Step one\n2. Step two")
        self.assertEqual(p["meta"]["title"], "Western blot")

    def test_search_and_facets(self):
        self.make("Western blot")
        self.make("PCR setup", body="Taq polymerase mastermix", tags="dna")
        hits = self.lib.list_protocols("taq")
        self.assertEqual([h["title"] for h in hits], ["PCR setup"])
        self.assertIn("Taq", hits[0]["snippet"])
        self.assertEqual(hits[0]["kind"], "published")
        self.assertEqual(len(self.lib.list_protocols("dna pcr")), 1)
        cats, tags = self.lib.facets()
        self.assertIn("dna", tags)

    def test_attachments(self):
        pid = self.make()["meta"]["id"]
        n1 = self.lib.add_attachment(pid, "C:\\fake\\gel image.png", b"123", "PI")
        n2 = self.lib.add_attachment(pid, "gel image.png", b"456", "PI")
        self.assertEqual((n1, n2), ("gel image.png", "gel image (2).png"))
        with self.assertRaises(NotFound):
            self.lib.attachment_path(pid, "../protocol.json")
        self.lib.delete_attachment(pid, n1, "PI")
        self.assertEqual([a["name"] for a in self.lib.list_attachments(pid)], [n2])

    def test_locks(self):
        pid = self.make()["meta"]["id"]
        self.assertIsNone(self.lib.acquire_lock(pid, "PI", "c1"))
        self.assertEqual(self.lib.acquire_lock(pid, "Ben", "c2")["user"], "PI")
        self.lib.release_lock(pid, "c2")
        self.assertIsNotNone(self.lib.get_lock(pid))
        self.lib.release_lock(pid, "c1")
        self.assertIsNone(self.lib.get_lock(pid))

    def test_delete_and_conflict_files(self):
        pid = self.make()["meta"]["id"]
        open(os.path.join(self.libdir, "protocols", pid, "protocol-LAPTOP.json"), "w").close()
        self.assertEqual(self.lib.get(pid)["sync_conflicts"], ["protocol-LAPTOP.json"])
        self.lib.delete(pid, "PI")
        with self.assertRaises(NotFound):
            self.lib.get(pid)
        self.assertEqual(len(os.listdir(os.path.join(self.libdir, "trash"))), 1)

    def test_invalid_ids(self):
        for bad in ("../x", "A", "", "x/y"):
            with self.assertRaises(NotFound):
                self.lib.get(bad)

    def test_reviewers(self):
        with self.assertRaises(Forbidden):
            self.lib.set_reviewers(["Student"], "Student")
        self.assertEqual(self.lib.set_reviewers(["PI", "Postdoc", "pi"], "PI"), ["PI", "Postdoc"])
        with self.assertRaises(LibraryError):
            self.lib.set_reviewers([], "PI")

    def test_upgrade_old_library(self):
        old = os.path.join(self.tmp, "Old")
        os.makedirs(old)
        write_json(os.path.join(old, LIBRARY_MARKER), {"app": "ProtoShare", "format": 1, "name": "Old"})
        lib = Library(old)
        self.assertEqual(lib.info()["reviewers"], [])
        ws_path = lib.setup_review("PI")
        self.assertEqual(lib.info()["reviewers"], ["PI"])
        self.assertTrue(Workspace.is_store(ws_path))
        self.assertTrue(ws_path.endswith("Old - Workspace"))

    def test_helpers(self):
        self.assertEqual(slugify("Ünïcode Gel / Prep!"), "unicode-gel-prep")
        self.assertEqual(slugify("!!!"), "protocol")
        self.assertEqual(safe_filename('a<b>:c?.txt'), "a_b__c_.txt")
        for bad in ("CON.txt", "", "...", "lpt1"):
            with self.assertRaises(LibraryError):
                safe_filename(bad)
        with self.assertRaises(NotFound):
            Library(self.tmp)


class ReviewWorkflowTest(StoreTestBase):
    def test_new_protocol_draft_to_published(self):
        d = self.ws.new_draft({"title": "Cell passaging", "body": "1. Aspirate"}, "Stu", self.lib)
        did = d["meta"]["id"]
        self.assertEqual(d["meta"]["stage"], "draft")
        self.assertEqual(d["meta"]["kind"], "draft")
        self.ws.update(did, {"title": "Cell passaging", "body": "1. Aspirate\n2. Wash"}, "Stu", 1)
        self.ws.add_attachment(did, "plate.pdf", b"%PDF", "Stu")
        self.ws.add_comment(did, "Please check step 2", "Stu")
        self.ws.set_stage(did, "submitted", "Stu")
        self.assertEqual(self.ws.read_meta(did)["stage"], "submitted")

        with self.assertRaises(Forbidden):
            publish_draft(self.lib, self.ws, did, "Stu")
        pub = publish_draft(self.lib, self.ws, did, "PI", "Looks good")
        pid = pub["meta"]["id"]
        self.assertEqual(pub["body"], "1. Aspirate\n2. Wash")
        self.assertEqual(pub["meta"]["created_by"], "Stu")
        self.assertEqual(pub["meta"]["status"], "active")
        self.assertNotIn("stage", pub["meta"])
        self.assertEqual(pub["meta"]["revision"], 3)  # drafting history is kept
        self.assertEqual(len(self.lib.history(pid)), 3)
        self.assertEqual([a["name"] for a in pub["attachments"]], ["plate.pdf"])
        self.assertFalse(self.ws.exists(did))
        self.assertEqual(self.ws.list_discussion(pid)[0]["text"], "Please check step 2")

    def test_suggest_changes_to_published(self):
        pid = self.lib.create({"title": "PCR", "body": "old", "status": "active"}, "PI")["meta"]["id"]
        self.lib.add_attachment(pid, "old.pdf", b"1", "PI")
        d = self.ws.draft_from_published(self.lib, pid, "Stu")
        did = d["meta"]["id"]
        self.assertEqual(d["meta"]["revision_of"], pid)
        self.assertEqual(d["meta"]["title"], "PCR")
        self.assertEqual([a["name"] for a in d["attachments"]], ["old.pdf"])
        self.ws.update(did, {"title": "PCR", "body": "new"}, "Stu", 1)
        self.ws.delete_attachment(did, "old.pdf", "Stu")
        self.ws.add_attachment(did, "new.pdf", b"2", "Stu")
        pub = publish_draft(self.lib, self.ws, did, "PI")
        self.assertEqual(pub["meta"]["id"], pid)
        self.assertEqual(pub["meta"]["revision"], 2)
        self.assertEqual(pub["body"], "new")
        self.assertIn("Stu", pub["meta"]["contributors"])
        self.assertIn("Changes by Stu", pub["meta"]["change_note"])
        self.assertEqual([a["name"] for a in pub["attachments"]], ["new.pdf"])

    def test_stale_suggestion_needs_force(self):
        pid = self.lib.create({"title": "PCR", "body": "v1"}, "PI")["meta"]["id"]
        did = self.ws.draft_from_published(self.lib, pid, "Stu")["meta"]["id"]
        self.lib.update(pid, {"title": "PCR", "body": "v2"}, "PI", 1)
        with self.assertRaises(Conflict):
            publish_draft(self.lib, self.ws, did, "PI")
        pub = publish_draft(self.lib, self.ws, did, "PI", force=True)
        self.assertEqual(pub["meta"]["revision"], 3)

    def test_template_copy_is_new_protocol(self):
        pid = self.lib.create({"title": "PCR", "body": "v1"}, "PI")["meta"]["id"]
        d = self.ws.draft_from_published(self.lib, pid, "Stu", as_revision=False)
        self.assertIsNone(d["meta"]["revision_of"])
        pub = publish_draft(self.lib, self.ws, d["meta"]["id"], "PI")
        self.assertNotEqual(pub["meta"]["id"], pid)
        self.assertEqual(pub["meta"]["title"], "PCR (copy)")

    def test_draft_ownership_and_discussion(self):
        d = self.ws.new_draft({"title": "Mine"}, "Stu", self.lib)
        self.assertTrue(Workspace.owns(d["meta"], "stu"))
        self.assertFalse(Workspace.owns(d["meta"], "Other"))
        pid = self.lib.create({"title": "PCR"}, "PI")["meta"]["id"]
        cid = self.ws.add_discussion(pid, "Use fresh primers", "Stu")
        with self.assertRaises(LibraryError):
            self.ws.delete_discussion(pid, cid, "Other")
        self.ws.delete_discussion(pid, cid, "PI", moderator=True)
        self.assertEqual(self.ws.list_discussion(pid), [])


if __name__ == "__main__":
    unittest.main()
