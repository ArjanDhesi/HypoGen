"""FastAPI server: JSON API + static single-page UI.

Run:  python -m hypogen.server  [--port 8765]
"""
from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .export import to_markdown
from .models import BriefIn, FeedbackIn, HypothesisPatch, RoundIn, SteeringIn, SteeringPatch

STATIC = db.PKG / "static"

@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="HypoGen", lifespan=lifespan)


def _404(x, what="Not found"):
    if x is None:
        raise HTTPException(404, what)
    return x


# ---------------------------------------------------------------- brief
@app.get("/api/brief")
def get_brief():
    return db.get_brief()


@app.put("/api/brief")
def put_brief(body: BriefIn):
    return db.set_brief(body.text)


# ---------------------------------------------------------------- steering
@app.get("/api/steering")
def get_steering():
    return db.list_steering()


@app.post("/api/steering")
def post_steering(body: SteeringIn):
    return db.add_steering(body.kind, body.text, body.linked_hypothesis_id)


@app.patch("/api/steering/{sid}")
def patch_steering(sid: int, body: SteeringPatch):
    return _404(db.update_steering(sid, **body.model_dump()))


@app.delete("/api/steering/{sid}")
def delete_steering(sid: int):
    if not db.delete_steering(sid):
        raise HTTPException(404)
    return {"ok": True}


# ---------------------------------------------------------------- rounds
@app.get("/api/rounds")
def get_rounds():
    return db.list_rounds()


@app.post("/api/rounds")
def post_round(body: RoundIn):
    return db.request_round(body.n_requested, body.note, body.exploratory_fraction)


@app.post("/api/rounds/{rid}/cancel")
def cancel_round(rid: int):
    r = _404(db.get_round(rid))
    if r["status"] not in ("requested", "running"):
        raise HTTPException(400, "Round is not pending")
    return db.set_round_status(rid, "cancelled")


# ---------------------------------------------------------------- hypotheses
@app.get("/api/hypotheses")
def get_hypotheses(status: str = "", round: Optional[int] = None, tag: str = "", q: str = ""):
    return db.list_hypotheses(status=status, round_id=round, tag=tag, q=q)


@app.get("/api/hypotheses/{hid}")
def get_hypothesis(hid: int):
    return _404(db.get_hypothesis(hid))


@app.patch("/api/hypotheses/{hid}")
def patch_hypothesis(hid: int, body: HypothesisPatch):
    return _404(db.set_hypothesis_status(hid, body.status))


@app.post("/api/hypotheses/{hid}/feedback")
def post_feedback(hid: int, body: FeedbackIn):
    if body.rating is None and not body.text.strip():
        raise HTTPException(400, "Empty feedback")
    return _404(db.add_feedback(hid, body.rating, body.text.strip()))


@app.post("/api/hypotheses/{hid}/explore")
def explore_hypothesis(hid: int):
    h = _404(db.get_hypothesis(hid))
    return db.add_steering("explore", f"Refine / extend hypothesis #{hid}: {h['title']}", hid)


# ---------------------------------------------------------------- misc
@app.get("/api/tags")
def get_tags():
    return db.all_tags()


@app.get("/api/papers")
def get_papers(q: str = ""):
    return db.list_papers(q)


@app.get("/api/stats")
def get_stats():
    return db.stats()


@app.get("/api/export")
def export(fmt: str = "md"):
    hyps = db.list_hypotheses()
    if fmt == "json":
        return JSONResponse(
            {"brief": db.get_brief(), "steering": db.list_steering(), "rounds": db.list_rounds(),
             "hypotheses": hyps},
            headers={"Content-Disposition": "attachment; filename=hypogen-export.json"})
    return PlainTextResponse(to_markdown(hyps, db.list_rounds()),
                             headers={"Content-Disposition": "attachment; filename=hypogen-export.md"})


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    import uvicorn

    db.init_db()
    print(f"HypoGen UI at http://{host}:{port}  (db: {db.DB_PATH})")
    uvicorn.run(app, host=host, port=port)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    serve(args.host, args.port)


if __name__ == "__main__":
    main()
