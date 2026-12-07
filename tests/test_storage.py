import os
import shutil
import tempfile
import unittest

from protoshare.storage import (Conflict, Library, LibraryError, NotFound, safe_filename,
                                slugify)


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.lib = Library.create_library(self.tmp, "Test lab")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, title="Western blot", user="Ana", **kw):
        data = {"title": title, "body": "1. Step one\n2. Step two", "tags": "Protein, WB , protein"}
        data.update(kw)
        return self.lib.create(data, user)

    def test_create_and_read(self):
        p = self.make()
        m = p["meta"]
        self.assertTrue(m["id"].startswith("western-blot-"))
        self.assertEqual(m["revision"], 1)
        self.assertEqual(m["tags"], ["protein", "wb"])
        self.assertEqual(m["created_by"], "Ana")
        self.assertEqual(self.lib.get(m["id"])["body"], "1. Step one\n2. Step two")
        self.assertEqual(self.lib.info()["name"], "Test lab")

    def test_requires_user_and_title(self):
        with self.assertRaises(LibraryError):
            self.lib.create({"title": "x"}, "")
        with self.assertRaises(LibraryError):
            self.lib.create({"title": "  "}, "Ana")

    def test_update_history_and_conflict(self):
        pid = self.make()["meta"]["id"]
        p = self.lib.update(pid, {"title": "Western blot v2", "body": "new"}, "Ben", 1)
        self.assertEqual(p["meta"]["revision"], 2)
        self.assertEqual(p["meta"]["contributors"], ["Ana", "Ben"])
        with self.assertRaises(Conflict):
            self.lib.update(pid, {"title": "stale", "body": "x"}, "Ana", 1)
        hist = self.lib.history(pid)
        self.assertEqual([h["revision"] for h in hist], [2, 1])
        self.assertEqual(self.lib.get_revision(pid, 1)["body"], "1. Step one\n2. Step two")
        p = self.lib.restore(pid, 1, "Ana")
        self.assertEqual(p["meta"]["revision"], 3)
        self.assertEqual(p["body"], "1. Step one\n2. Step two")
        self.assertEqual(p["meta"]["title"], "Western blot")

    def test_search(self):
        self.make("Western blot")
        self.make("PCR setup", body="Taq polymerase mastermix", tags="dna")
        self.assertEqual(len(self.lib.list_protocols()), 2)
        hits = self.lib.list_protocols("taq")
        self.assertEqual([h["title"] for h in hits], ["PCR setup"])
        self.assertIn("Taq", hits[0]["snippet"])
        self.assertEqual(len(self.lib.list_protocols("dna pcr")), 1)
        self.assertEqual(len(self.lib.list_protocols("nothing-here")), 0)
        f = self.lib.facets()
        self.assertIn("dna", f["tags"])

    def test_attachments(self):
        pid = self.make()["meta"]["id"]
        n1 = self.lib.add_attachment(pid, "C:\\fake\\gel image.png", b"123", "Ana")
        n2 = self.lib.add_attachment(pid, "gel image.png", b"456", "Ana")
        self.assertEqual(n1, "gel image.png")
        self.assertEqual(n2, "gel image (2).png")
        self.assertEqual(len(self.lib.list_attachments(pid)), 2)
        with self.assertRaises(NotFound):
            self.lib.attachment_path(pid, "../protocol.json")
        self.lib.delete_attachment(pid, n1, "Ana")
        self.assertEqual([a["name"] for a in self.lib.list_attachments(pid)], [n2])

    def test_comments(self):
        pid = self.make()["meta"]["id"]
        cid = self.lib.add_comment(pid, "Works well at 4 C", "Ben")
        self.assertEqual(self.lib.get(pid)["comments"][0]["author"], "Ben")
        with self.assertRaises(LibraryError):
            self.lib.delete_comment(pid, cid, "Ana")
        self.lib.delete_comment(pid, cid, "Ben")
        self.assertEqual(self.lib.get(pid)["comments"], [])

    def test_locks(self):
        pid = self.make()["meta"]["id"]
        self.assertIsNone(self.lib.acquire_lock(pid, "Ana", "c1"))
        other = self.lib.acquire_lock(pid, "Ben", "c2")
        self.assertEqual(other["user"], "Ana")
        self.lib.release_lock(pid, "c2")  # not Ben's lock: nothing happens
        self.assertIsNotNone(self.lib.get_lock(pid))
        self.lib.release_lock(pid, "c1")
        self.assertIsNone(self.lib.get_lock(pid))

    def test_delete_duplicate_and_conflict_files(self):
        p = self.make()
        pid = p["meta"]["id"]
        self.lib.add_attachment(pid, "a.pdf", b"%PDF", "Ana")
        copy = self.lib.duplicate(pid, "Ben")
        self.assertEqual(copy["meta"]["title"], "Western blot (copy)")
        self.assertEqual([a["name"] for a in copy["attachments"]], ["a.pdf"])
        open(os.path.join(self.tmp, "protocols", pid, "protocol-LAPTOP.json"), "w").close()
        self.assertEqual(self.lib.get(pid)["sync_conflicts"], ["protocol-LAPTOP.json"])
        self.lib.delete(pid, "Ana")
        with self.assertRaises(NotFound):
            self.lib.get(pid)
        self.assertEqual(len(os.listdir(os.path.join(self.tmp, "trash"))), 1)

    def test_invalid_ids(self):
        for bad in ("../x", "A", "", "x/y"):
            with self.assertRaises(NotFound):
                self.lib.get(bad)

    def test_helpers(self):
        self.assertEqual(slugify("Ünïcode Gel / Prep!"), "unicode-gel-prep")
        self.assertEqual(slugify("!!!"), "protocol")
        self.assertEqual(safe_filename('a<b>:c?.txt'), "a_b__c_.txt")
        for bad in ("CON.txt", "", "...", "lpt1"):
            with self.assertRaises(LibraryError):
                safe_filename(bad)

    def test_open_non_library(self):
        with self.assertRaises(NotFound):
            Library(tempfile.gettempdir())


if __name__ == "__main__":
    unittest.main()
