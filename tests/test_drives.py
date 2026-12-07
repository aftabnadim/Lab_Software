import os
import shutil
import tempfile
import unittest
from unittest import mock

from protoshare import drives
from protoshare.storage import Library


class DrivesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        drives._cache["drives"] = None

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        drives._cache["drives"] = None

    def test_list_folders_marks_libraries(self):
        lib = os.path.join(self.tmp, "Lab", "Protocols")
        os.makedirs(lib)
        os.makedirs(os.path.join(self.tmp, ".hidden"))
        Library.create_library(lib, "Lab", "pi@umu.se")
        top = drives.list_folders(self.tmp)
        self.assertEqual([f["name"] for f in top["folders"]], ["Lab"])
        inner = drives.list_folders(os.path.join(self.tmp, "Lab"))
        kinds = {f["name"]: f["kind"] for f in inner["folders"]}
        self.assertEqual(kinds, {"Protocols": "library", "Protocols - Workspace": "workspace"})
        self.assertEqual(inner["parent"], self.tmp)

    def test_find_libraries(self):
        deep = os.path.join(self.tmp, "a", "b", "NadeemLab Protocols")
        os.makedirs(deep)
        Library.create_library(deep, "Lab", "pi@umu.se")
        self.assertEqual(drives.find_libraries([self.tmp]), [deep])
        self.assertEqual(drives.find_libraries([self.tmp], max_depth=1), [])

    def test_detects_onedrive_and_google_folders(self):
        od = os.path.join(self.tmp, "OneDrive - Umea universitet")
        os.makedirs(od)
        env = {"OneDriveCommercial": od, "OneDrive": od, "OneDriveConsumer": ""}
        with mock.patch.dict(os.environ, env):
            if os.name == "nt":
                found = drives._find_drives()
                self.assertEqual(found[0]["provider"], "onedrive")
                self.assertEqual(os.path.normcase(found[0]["path"]), os.path.normcase(od))
        out = []
        g = os.path.join(self.tmp, "GoogleDrive-me@umu.se")
        os.makedirs(os.path.join(g, "My Drive"))
        os.makedirs(os.path.join(g, "Shared drives", "Nadeem Lab"))
        drives._google_roots(out, g, "Google Drive")
        self.assertEqual([d["label"] for d in out],
                         ["Google Drive – My Drive", "Google shared drive – Nadeem Lab"])
        self.assertTrue(all(d["provider"] == "googledrive" for d in out))


if __name__ == "__main__":
    unittest.main()
