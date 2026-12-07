"""SQLite storage shared by the web server and the agent CLI."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from .models import HypothesisBatch, Paper

PKG = Path(__file__).resolve().parent
ROOT = PKG.parent
SEED_BRIEF = PKG / "seed_brief.md"


def _default_db() -> Path:
    """HYPOGEN_DB if set; else data/ in the source checkout; else ~/.hypogen (non-editable install)."""
    if os.environ.get("HYPOGEN_DB"):
        return Path(os.environ["HYPOGEN_DB"]).expanduser()
    if (ROOT / "pyproject.toml").exists():
        return ROOT / "data" / "hypogen.db"
    return Path.home() / ".hypogen" / "hypogen.db"


DB_PATH = _default_db()

SCHEMA = """
CREATE TABLE IF NOT EXISTS brief (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    text TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS steering (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    linked_hypothesis_id INTEGER REFERENCES hypotheses(id) ON DELETE SET NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL DEFAULT 'requested',
    note TEXT NOT NULL DEFAULT '',
    n_requested INTEGER NOT NULL DEFAULT 5,
    exploratory_fraction REAL NOT NULL DEFAULT 0.3,
    agent_summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS hypotheses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id INTEGER REFERENCES rounds(id) ON DELETE SET NULL,
    parent_id INTEGER REFERENCES hypotheses(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    statement TEXT NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    predictions TEXT NOT NULL DEFAULT '[]',
    experimental_design TEXT NOT NULL DEFAULT '{}',
    computational_angle TEXT NOT NULL DEFAULT '',
    novelty_check TEXT NOT NULL DEFAULT '',
    risks TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    confidence REAL,
    kind TEXT NOT NULL DEFAULT 'core',
    status TEXT NOT NULL DEFAULT 'new',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hypothesis_id INTEGER NOT NULL REFERENCES hypotheses(id) ON DELETE CASCADE,
    rating INTEGER,
    text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS papers (
    key TEXT PRIMARY KEY,
    doi TEXT,
    title TEXT NOT NULL,
    authors TEXT NOT NULL DEFAULT '[]',
    year INTEGER,
    venue TEXT,
    abstract TEXT,
    url TEXT,
    source TEXT,
    first_seen_round INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hypothesis_papers (
    hypothesis_id INTEGER NOT NULL REFERENCES hypotheses(id) ON DELETE CASCADE,
    paper_key TEXT NOT NULL REFERENCES papers(key) ON DELETE CASCADE,
    relevance TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (hypothesis_id, paper_key)
);
-- User-provided local folders/files (see local.py)
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    role TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    glob TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'new',
    message TEXT NOT NULL DEFAULT '',
    n_files INTEGER NOT NULL DEFAULT 0,
    n_text INTEGER NOT NULL DEFAULT 0,
    indexed_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    relpath TEXT NOT NULL,
    ext TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    mtime REAL NOT NULL DEFAULT 0,
    title TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    n_chars INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    UNIQUE (source_id, relpath)
);
CREATE VIRTUAL TABLE IF NOT EXISTS source_text USING fts5(
    title, body, file_id UNINDEXED, tokenize = 'porter unicode61'
);
"""

JSON_FIELDS = ("predictions", "experimental_design", "tags")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# Columns added after the first release: (table, column, definition). Applied idempotently.
MIGRATIONS = [
    ("rounds", "progress", "INTEGER NOT NULL DEFAULT 0"),
    ("rounds", "stage", "TEXT NOT NULL DEFAULT ''"),
    ("rounds", "stage_message", "TEXT NOT NULL DEFAULT ''"),
    ("rounds", "progress_at", "TEXT"),
    ("source_files", "archive_rel", "TEXT NOT NULL DEFAULT ''"),
    ("source_files", "member", "TEXT NOT NULL DEFAULT ''"),
]


def init_db() -> None:
    with tx() as c:
        c.executescript(SCHEMA)
        for table, col, ddl in MIGRATIONS:
            cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        if c.execute("SELECT 1 FROM brief WHERE id = 1").fetchone() is None:
            text = SEED_BRIEF.read_text(encoding="utf-8") if SEED_BRIEF.exists() else ""
            c.execute("INSERT INTO brief (id, text, updated_at) VALUES (1, ?, ?)", (text, now()))


def _row(r: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    if r is None:
        return None
    d = dict(r)
    for f in JSON_FIELDS + ("authors",):
        if f in d and isinstance(d[f], str):
            try:
                d[f] = json.loads(d[f])
            except json.JSONDecodeError:
                pass
    if "active" in d:
        d["active"] = bool(d["active"])
    return d


def _rows(rs) -> list[dict[str, Any]]:
    return [_row(r) for r in rs]


# ---------------------------------------------------------------- brief
def get_brief() -> dict:
    with tx() as c:
        return _row(c.execute("SELECT * FROM brief WHERE id = 1").fetchone())


def set_brief(text: str) -> dict:
    with tx() as c:
        c.execute("UPDATE brief SET text = ?, updated_at = ? WHERE id = 1", (text, now()))
    return get_brief()


# ---------------------------------------------------------------- steering
def list_steering(active_only: bool = False) -> list[dict]:
    q = "SELECT * FROM steering"
    if active_only:
        q += " WHERE active = 1"
    with tx() as c:
        return _rows(c.execute(q + " ORDER BY id DESC").fetchall())


def add_steering(kind: str, text: str, linked_hypothesis_id: Optional[int] = None) -> dict:
    with tx() as c:
        cur = c.execute(
            "INSERT INTO steering (kind, text, linked_hypothesis_id, created_at) VALUES (?, ?, ?, ?)",
            (kind, text, linked_hypothesis_id, now()),
        )
        return _row(c.execute("SELECT * FROM steering WHERE id = ?", (cur.lastrowid,)).fetchone())


def update_steering(sid: int, **fields) -> Optional[dict]:
    fields = {k: v for k, v in fields.items() if v is not None}
    with tx() as c:
        if fields:
            if "active" in fields:
                fields["active"] = int(fields["active"])
            sets = ", ".join(f"{k} = ?" for k in fields)
            c.execute(f"UPDATE steering SET {sets} WHERE id = ?", (*fields.values(), sid))
        return _row(c.execute("SELECT * FROM steering WHERE id = ?", (sid,)).fetchone())


def delete_steering(sid: int) -> bool:
    with tx() as c:
        return c.execute("DELETE FROM steering WHERE id = ?", (sid,)).rowcount > 0


# ---------------------------------------------------------------- rounds
def list_rounds() -> list[dict]:
    with tx() as c:
        rs = c.execute(
            """SELECT r.*, (SELECT COUNT(*) FROM hypotheses h WHERE h.round_id = r.id) AS n_hypotheses
               FROM rounds r ORDER BY r.id DESC"""
        ).fetchall()
        return _rows(rs)


def get_round(rid: int) -> Optional[dict]:
    with tx() as c:
        return _row(c.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone())


def request_round(n_requested: int = 5, note: str = "", exploratory_fraction: float = 0.3) -> dict:
    with tx() as c:
        cur = c.execute(
            "INSERT INTO rounds (n_requested, note, exploratory_fraction, created_at) VALUES (?, ?, ?, ?)",
            (n_requested, note, exploratory_fraction, now()),
        )
        return _row(c.execute("SELECT * FROM rounds WHERE id = ?", (cur.lastrowid,)).fetchone())


def set_round_progress(rid: int, progress: Optional[int] = None, stage: Optional[str] = None,
                       message: Optional[str] = None) -> Optional[dict]:
    """Agent-reported progress for a running round (shown as a progress bar in the UI)."""
    with tx() as c:
        sets, args = ["progress_at = ?"], [now()]
        if progress is not None:
            sets.append("progress = ?")
            args.append(max(0, min(100, int(progress))))
        if stage is not None:
            sets.append("stage = ?")
            args.append(stage)
        if message is not None:
            sets.append("stage_message = ?")
            args.append(message)
        c.execute(f"UPDATE rounds SET {', '.join(sets)} WHERE id = ?", (*args, rid))
        return _row(c.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone())


def next_round() -> dict:
    """Oldest running/requested round, or a new default request if none is pending."""
    with tx() as c:
        r = c.execute(
            "SELECT * FROM rounds WHERE status IN ('running', 'requested') "
            "ORDER BY CASE status WHEN 'running' THEN 0 ELSE 1 END, id LIMIT 1"
        ).fetchone()
    return _row(r) if r else request_round()


def set_round_status(rid: int, status: str, summary: Optional[str] = None) -> Optional[dict]:
    with tx() as c:
        if status == "running":
            c.execute("""UPDATE rounds SET status = ?, started_at = ?, progress = 5, stage = 'Starting',
                         stage_message = 'Reading your feedback and steering', progress_at = ?
                         WHERE id = ?""", (status, now(), now(), rid))
        elif status in ("done", "failed"):
            c.execute("""UPDATE rounds SET status = ?, finished_at = ?, progress_at = ?,
                         progress = CASE WHEN ? = 'done' THEN 100 ELSE progress END,
                         stage = CASE WHEN ? = 'done' THEN 'Done' ELSE 'Failed' END
                         WHERE id = ?""", (status, now(), now(), status, status, rid))
        else:
            c.execute("UPDATE rounds SET status = ? WHERE id = ?", (status, rid))
        if summary is not None:
            c.execute("UPDATE rounds SET agent_summary = ? WHERE id = ?", (summary, rid))
        return _row(c.execute("SELECT * FROM rounds WHERE id = ?", (rid,)).fetchone())


# ---------------------------------------------------------------- papers
def paper_key(p: Paper) -> str:
    if p.key:
        return p.key
    if p.doi:
        return "doi:" + p.doi.lower().removeprefix("https://doi.org/")
    return "title:" + re.sub(r"[^a-z0-9]+", "-", p.title.lower()).strip("-")[:120]


def upsert_paper(c: sqlite3.Connection, p: Paper, round_id: Optional[int] = None) -> str:
    key = paper_key(p)
    existing = c.execute("SELECT key FROM papers WHERE key = ?", (key,)).fetchone()
    if existing is None:
        c.execute(
            """INSERT INTO papers (key, doi, title, authors, year, venue, abstract, url, source,
                                   first_seen_round, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (key, p.doi, p.title, json.dumps(p.authors), p.year, p.venue, p.abstract, p.url,
             p.source, round_id, now()),
        )
    else:  # fill in blanks only
        c.execute(
            """UPDATE papers SET doi = COALESCE(doi, ?), abstract = COALESCE(abstract, ?),
                                 url = COALESCE(url, ?), venue = COALESCE(venue, ?),
                                 year = COALESCE(year, ?) WHERE key = ?""",
            (p.doi, p.abstract, p.url, p.venue, p.year, key),
        )
    return key


def list_papers(q: str = "", limit: int = 500) -> list[dict]:
    sql = """SELECT p.*, (SELECT COUNT(*) FROM hypothesis_papers hp WHERE hp.paper_key = p.key) AS n_cited
             FROM papers p"""
    args: list[Any] = []
    if q:
        sql += " WHERE p.title LIKE ? OR p.authors LIKE ? OR p.abstract LIKE ?"
        args = [f"%{q}%"] * 3
    sql += " ORDER BY n_cited DESC, p.year DESC LIMIT ?"
    with tx() as c:
        return _rows(c.execute(sql, (*args, limit)).fetchall())


# ---------------------------------------------------------------- hypotheses
def add_batch(batch: HypothesisBatch) -> list[int]:
    ids: list[int] = []
    with tx() as c:
        for p in batch.papers_consulted:
            upsert_paper(c, p, batch.round_id)
        for h in batch.hypotheses:
            cur = c.execute(
                """INSERT INTO hypotheses (round_id, parent_id, title, statement, rationale, predictions,
                       experimental_design, computational_angle, novelty_check, risks, tags, confidence,
                       kind, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (batch.round_id, h.parent_id, h.title, h.statement, h.rationale,
                 json.dumps(h.predictions), h.experimental_design.model_dump_json(),
                 h.computational_angle, h.novelty_check, h.risks, json.dumps(h.tags),
                 h.confidence, h.kind, now()),
            )
            hid = cur.lastrowid
            ids.append(hid)
            for p in h.citations:
                key = upsert_paper(c, p, batch.round_id)
                c.execute(
                    "INSERT OR REPLACE INTO hypothesis_papers (hypothesis_id, paper_key, relevance) VALUES (?, ?, ?)",
                    (hid, key, p.relevance or ""),
                )
    return ids


def _attach(c: sqlite3.Connection, h: dict) -> dict:
    h["feedback"] = _rows(c.execute(
        "SELECT * FROM feedback WHERE hypothesis_id = ? ORDER BY id", (h["id"],)).fetchall())
    h["citations"] = _rows(c.execute(
        """SELECT p.*, hp.relevance FROM hypothesis_papers hp JOIN papers p ON p.key = hp.paper_key
           WHERE hp.hypothesis_id = ? ORDER BY p.year DESC""", (h["id"],)).fetchall())
    h["children"] = [r[0] for r in c.execute(
        "SELECT id FROM hypotheses WHERE parent_id = ?", (h["id"],)).fetchall()]
    return h


def list_hypotheses(status: str = "", round_id: Optional[int] = None, tag: str = "",
                    q: str = "") -> list[dict]:
    sql, args = "SELECT * FROM hypotheses WHERE 1=1", []
    if status:
        sql += " AND status = ?"
        args.append(status)
    if round_id is not None:
        sql += " AND round_id = ?"
        args.append(round_id)
    if tag:
        sql += " AND tags LIKE ?"
        args.append(f'%"{tag}"%')
    if q:
        sql += " AND (title LIKE ? OR statement LIKE ? OR rationale LIKE ?)"
        args += [f"%{q}%"] * 3
    sql += " ORDER BY id DESC"
    with tx() as c:
        return [_attach(c, _row(r)) for r in c.execute(sql, args).fetchall()]


def get_hypothesis(hid: int) -> Optional[dict]:
    with tx() as c:
        r = _row(c.execute("SELECT * FROM hypotheses WHERE id = ?", (hid,)).fetchone())
        return _attach(c, r) if r else None


def set_hypothesis_status(hid: int, status: str) -> Optional[dict]:
    with tx() as c:
        c.execute("UPDATE hypotheses SET status = ? WHERE id = ?", (status, hid))
    return get_hypothesis(hid)


def add_feedback(hid: int, rating: Optional[int], text: str) -> Optional[dict]:
    with tx() as c:
        if c.execute("SELECT 1 FROM hypotheses WHERE id = ?", (hid,)).fetchone() is None:
            return None
        c.execute("INSERT INTO feedback (hypothesis_id, rating, text, created_at) VALUES (?, ?, ?, ?)",
                  (hid, rating, text, now()))
        if rating is not None:
            c.execute("UPDATE hypotheses SET status = ? WHERE id = ?",
                      ("liked" if rating > 0 else "disliked", hid))
    return get_hypothesis(hid)


def all_tags() -> list[str]:
    with tx() as c:
        tags: set[str] = set()
        for (t,) in c.execute("SELECT tags FROM hypotheses").fetchall():
            tags.update(json.loads(t))
        return sorted(tags)


def stats() -> dict:
    with tx() as c:
        s = {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM hypotheses GROUP BY status")}
        pending = c.execute("SELECT COUNT(*) FROM rounds WHERE status IN ('requested','running')").fetchone()[0]
        papers = c.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
        last = c.execute("SELECT MAX(id) FROM hypotheses").fetchone()[0]
        fb = c.execute("SELECT MAX(id) FROM feedback").fetchone()[0]
        rsig = c.execute(
            "SELECT group_concat(id || ':' || status || ':' || length(agent_summary) || ':' || progress"
            " || ':' || IFNULL(progress_at, ''), ',') FROM rounds"
        ).fetchone()[0]
        ssig = c.execute("SELECT group_concat(id || ':' || active, ',') FROM steering").fetchone()[0]
        srcsig = c.execute(
            "SELECT group_concat(id || ':' || status || ':' || active || ':' || n_files, ',') FROM sources"
        ).fetchone()[0]
    return {"by_status": s, "pending_rounds": pending, "papers": papers,
            "last_hypothesis_id": last or 0, "last_feedback_id": fb or 0,
            "rounds_sig": rsig or "", "steering_sig": ssig or "", "sources_sig": srcsig or ""}
