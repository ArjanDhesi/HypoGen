"""Offline smoke test: fresh DB, fixture import, API round-trip, agent context.

Run from the project root:  python -m unittest discover tests
"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

# Shared by all test modules; must be set before hypogen is imported
os.environ.setdefault("HYPOGEN_DB", str(Path(tempfile.mkdtemp()) / "test.db"))

from fastapi.testclient import TestClient  # noqa: E402

from hypogen import cli, db  # noqa: E402
from hypogen.server import app  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "sample_hypotheses.json"


def run_cli(*argv: str) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.main(list(argv))
    return buf.getvalue()


class SmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()  # runs lifespan -> init_db

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def test_end_to_end(self):
        c = self.client
        self.assertEqual(db.DB_PATH, Path(os.environ["HYPOGEN_DB"]))
        self.assertIn("spatial memory", c.get("/api/brief").json()["text"])
        self.assertEqual(c.get("/").status_code, 200)

        # user requests a round, agent picks it up and adds hypotheses
        rid = c.post("/api/rounds", json={"n_requested": 2, "note": "test"}).json()["id"]
        self.assertIn('"status": "running"', run_cli("round", "next", "--start"))
        self.assertEqual(db.get_round(rid)["stage"], "Starting")
        run_cli("round", "progress", str(rid), "--pct", "140", "--stage", "Researching", "--message", "m")
        r = [x for x in c.get("/api/rounds").json() if x["id"] == rid][0]
        self.assertEqual((r["progress"], r["stage"], r["stage_message"]), (100, "Researching", "m"))  # clamped
        self.assertIn("Added 2 hypotheses", run_cli("add", str(FIXTURE), "--round", str(rid)))

        hyps = c.get(f"/api/hypotheses?round={rid}").json()
        self.assertEqual(len(hyps), 2)
        cited = next(h for h in hyps if h["citations"])
        self.assertEqual(cited["citations"][0]["year"], 2020)

        # user feedback and steering
        hid = cited["id"]
        r = c.post(f"/api/hypotheses/{hid}/feedback", json={"rating": 1, "text": "good one"}).json()
        self.assertEqual(r["status"], "liked")
        c.post(f"/api/hypotheses/{hid}/explore")
        c.post("/api/steering", json={"kind": "avoid", "text": "clinical angles"})

        ctx = run_cli("context", "--full")
        for needle in ("good one", "**AVOID**", "**EXPLORE**", f"linked hypothesis #{hid}",
                       "Liked hypotheses (1)"):
            self.assertIn(needle, ctx)

        run_cli("round", "finish", str(rid))
        done = db.get_round(rid)
        self.assertEqual((done["status"], done["progress"], done["stage"]), ("done", 100, "Done"))
        self.assertIn("good one", c.get("/api/export?fmt=md").text)


if __name__ == "__main__":
    unittest.main()
