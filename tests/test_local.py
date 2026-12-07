"""Local sources: extraction, indexing, search, context digest, citations, file serving. Offline."""
import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("HYPOGEN_DB", str(Path(tempfile.mkdtemp()) / "test.db"))

from fastapi.testclient import TestClient  # noqa: E402

from hypogen import cli, local  # noqa: E402
from hypogen.server import app  # noqa: E402


def make_folder() -> Path:
    root = Path(tempfile.mkdtemp())
    (root / "instr").mkdir()
    (root / "instr" / "rules.md").write_text("# Lab rules\nOnly head-fixed mice with 2-photon imaging.\n")
    (root / "refs" / ".git").mkdir(parents=True)
    (root / "refs" / ".git" / "config").write_text("should be skipped")
    with zipfile.ZipFile(root / "refs" / "notes.docx", "w") as z:
        z.writestr("word/document.xml", "<w:document><w:body><w:p><w:t>Theta sequences predict "
                                        "upcoming goals</w:t></w:p></w:body></w:document>")
    (root / "refs" / "bad.pdf").write_bytes(b"not a pdf")
    (root / "data").mkdir()
    (root / "data" / "cells.csv").write_text("mouse,day,field_cm\nm1,1,40\nm1,2,43\n")
    (root / "data" / "raw.bin").write_bytes(b"\x00\x01")
    return root


class LocalSourcesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.root = make_folder()

    @classmethod
    def tearDownClass(cls):
        for s in local.list_sources():
            local.delete_source(s["id"])
        cls.client.__exit__(None, None, None)

    def add(self, sub, role):
        r = self.client.post("/api/sources", json={"path": str(self.root / sub), "role": role})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]  # TestClient runs the background indexing before returning

    def test_local_sources(self):
        c = self.client
        sid_i, sid_r, sid_d = self.add("instr", "instructions"), self.add("refs", "reference"), self.add("data", "data")
        self.assertEqual(c.post("/api/sources", json={"path": str(self.root / "nope"), "role": "data"}).status_code, 400)

        refs = {f["relpath"]: f for f in local.list_files(sid_r)}
        self.assertEqual(set(refs), {"notes.docx", "bad.pdf"})  # .git skipped
        self.assertTrue(refs["bad.pdf"]["error"])
        self.assertGreater(refs["notes.docx"]["n_chars"], 0)

        hits = c.get("/api/local/search", params={"q": "theta goals"}).json()
        self.assertEqual(hits[0]["key"], f"local:{sid_r}/notes.docx")

        # an edit is picked up by the context digest (auto re-index)
        time.sleep(0.05)
        (self.root / "instr" / "rules.md").write_text("# Lab rules\nAlways include a power analysis.\n")
        md = local.context_md()
        self.assertIn("Always include a power analysis", md)
        self.assertIn("Columns: mouse, day, field_cm", md)
        self.assertIn("raw.bin", md)

        # local citations resolve; unknown ones abort
        data = {"hypotheses": [{"title": "t", "statement": "s", "cite": {f"local:{sid_r}/notes.docx": "own"}}]}
        cli._expand_cites(data, [])
        self.assertEqual(data["hypotheses"][0]["citations"][0]["source"], "local")
        with self.assertRaises(SystemExit):
            cli._expand_cites({"hypotheses": [{"title": "t", "statement": "s", "cite": {"local:999/x": "?"}}]}, [])

        # file serving: indexed files only
        ok = c.get("/api/local/file", params={"key": f"local:{sid_d}/cells.csv"})
        self.assertEqual(ok.status_code, 200)
        for bad in (f"local:{sid_d}/../instr/rules.md", "C:/Windows/win.ini", f"local:{sid_r}/.git/config"):
            self.assertEqual(c.get("/api/local/file", params={"key": bad}).status_code, 404, bad)

        # zip archives: members indexed (junk skipped), searchable, servable; glob ignored for a single archive
        zpath = self.root / "rig.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("rig/README.md", "# Rig\nHead-fixed wheel with morphable rooms.\n")
            z.writestr("rig/Assets/thing.cs.meta", "guid: 123")
            z.writestr("rig/.git/HEAD", "ref")
            z.writestr("rig/levels/base.json", '{"Settings": {"MapTileSize": 10}}')
        r = c.post("/api/sources", json={"path": str(zpath), "role": "context", "glob": ".zip"})
        sid_z = r.json()["id"]
        zfiles = {f["relpath"] for f in local.list_files(sid_z)}
        self.assertEqual(zfiles, {"rig/README.md", "rig/levels/base.json"})
        self.assertEqual(local.search("morphable")[0]["key"], f"local:{sid_z}/rig/README.md")
        served = c.get("/api/local/file", params={"key": f"local:{sid_z}/rig/README.md"})
        self.assertEqual(served.status_code, 200)
        self.assertIn("morphable rooms", served.text)

        # disable hides from search; delete removes index rows
        c.patch(f"/api/sources/{sid_r}", json={"active": False})
        self.assertEqual(local.search("theta"), [])
        c.delete(f"/api/sources/{sid_r}")
        self.assertEqual(local.list_files(sid_r), [])
        self.assertEqual(local.search("theta", active_only=False), [])


if __name__ == "__main__":
    unittest.main()
