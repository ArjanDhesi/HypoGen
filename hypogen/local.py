"""Local folders/files the user points HypoGen at.

Roles
  instructions  read in full every round and followed (lab rules, house style, standing guidance)
  context       background material; a digest of every file is shown each round
  reference     a private library: full-text searchable and citable as `local:` keys
  data          the user's own datasets; inventory + READMEs/headers so hypotheses can target them

Text is extracted once and cached in SQLite (FTS5), re-extracted only when a file's size or
mtime changes. Everything stays in the local, git-ignored database.
"""
from __future__ import annotations

import csv
import fnmatch
import html
import io
import json
import logging
import os
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from . import db
from .models import Paper

ROLES = ("instructions", "context", "reference", "data")
ROLE_HELP = {
    "instructions": "read in full every round and followed",
    "context": "background; a digest is shown every round",
    "reference": "searchable private library, citable as local: keys",
    "data": "the user's own data; hypotheses can propose analyses of it",
}
TEXT_EXT = {
    ".txt", ".md", ".markdown", ".rst", ".tex", ".bib", ".org", ".py", ".r", ".m", ".jl",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".log", ".sh", ".ps1", ".sql",
    ".cs", ".js", ".ts", ".c", ".h", ".cpp", ".hpp", ".java", ".proto", ".xml",
}
ARCHIVE_EXT = {".zip"}       # members are indexed like files in a folder (not recursively)
SKIP_EXT = {".meta", ".pdb"}  # tool metadata (e.g. Unity .meta files) is noise for the agent
TABLE_EXT = {".csv", ".tsv"}
RICH_EXT = {".pdf", ".docx", ".ipynb", ".html", ".htm"}
SKIP_DIRS = {".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv", "env",
             ".ipynb_checkpoints", ".idea", ".vscode", ".mypy_cache", ".pytest_cache"}
MAX_FILES = 5000           # per source
MAX_BYTES = 60_000_000     # don't extract text from larger files (still listed)
MAX_CHARS = 400_000        # stored text per file
MAX_PDF_PAGES = 400
logging.getLogger("pypdf").setLevel(logging.ERROR)  # malformed PDFs are reported per file instead


# ---------------------------------------------------------------- extraction
def _first_line_title(text: str) -> str:
    for line in text.splitlines():
        s = line.strip().lstrip("#").strip()
        if len(s) > 3:
            return s[:150]
    return ""


def _strip_html(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?s)<br\s*/?>|</(p|div|h\d|li|tr)>", "\n", s)
    return html.unescape(re.sub(r"<[^>]+>", " ", s))


def extract(path: Path) -> tuple[str, str, str]:
    """Return (title, author, text) for a file on disk. Raises on unreadable files."""
    return extract_bytes(path.name, path.read_bytes())


def extract_bytes(name: str, data: bytes) -> tuple[str, str, str]:
    """Return (title, author, text) from a file's name and raw bytes (disk or archive member)."""
    ext = Path(name).suffix.lower()
    stem = Path(name).stem
    title = author = ""
    if ext == ".pdf":
        from pypdf import PdfReader

        r = PdfReader(io.BytesIO(data))
        if r.is_encrypted:
            r.decrypt("")
        meta = r.metadata or {}
        title = str(meta.get("/Title") or "").strip()
        author = str(meta.get("/Author") or "").strip()
        parts = []
        for i, page in enumerate(r.pages[:MAX_PDF_PAGES], 1):
            parts.append(f"[page {i}]\n{page.extract_text() or ''}")
            if sum(map(len, parts)) > MAX_CHARS:
                break
        text = "\n".join(parts)
        body_title = _first_line_title(re.sub(r"\[page \d+\]", "", text))
        # PDF metadata titles are often junk ("Microsoft Word - draft3.docx", "untitled")
        if not title or re.search(r"(?i)untitled|microsoft word|\.docx?$|\.tex$", title) or len(title) < 6:
            title = body_title
    elif ext == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
            try:
                core = z.read("docProps/core.xml").decode("utf-8", "replace")
                m = re.search(r"<dc:title>(.*?)</dc:title>", core, re.S)
                title = html.unescape(m.group(1)).strip() if m else ""
                m = re.search(r"<dc:creator>(.*?)</dc:creator>", core, re.S)
                author = html.unescape(m.group(1)).strip() if m else ""
            except KeyError:
                pass
        xml = re.sub(r"</w:p>", "\n", xml)
        xml = re.sub(r"<w:tab/>", "\t", xml)
        text = html.unescape(re.sub(r"<[^>]+>", "", xml))
    elif ext == ".ipynb":
        nb = json.loads(data.decode("utf-8-sig", errors="replace"))
        cells = []
        for cell in nb.get("cells", []):
            src = "".join(cell.get("source", []))
            if src.strip():
                cells.append(src if cell.get("cell_type") == "markdown" else f"```\n{src}\n```")
        text = "\n\n".join(cells)
    elif ext in (".html", ".htm"):
        raw = data.decode("utf-8-sig", errors="replace")
        m = re.search(r"(?is)<title>(.*?)</title>", raw)
        title = html.unescape(m.group(1)).strip() if m else ""
        text = _strip_html(raw)
    elif ext in TABLE_EXT:
        lines = data.decode("utf-8-sig", errors="replace").splitlines(keepends=True)
        head = lines[:30]
        dialect = "excel-tab" if ext == ".tsv" else "excel"
        rows = list(csv.reader(io.StringIO("".join(head)), dialect=dialect))
        cols = rows[0] if rows else []
        text = (f"Table with ~{len(lines)} rows and {len(cols)} columns.\nColumns: {', '.join(cols)}\n"
                f"First rows:\n" + "".join(head[:12]))
    else:  # plain text family
        text = data.decode("utf-8-sig", errors="replace")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_CHARS]
    if not title:
        title = _first_line_title(text) if ext in TEXT_EXT | {".docx", ".ipynb"} else ""
    return (title or stem.replace("_", " "))[:200], author[:300], text


def extractable(ext: str) -> bool:
    return ext in TEXT_EXT or ext in TABLE_EXT or ext in RICH_EXT


# ---------------------------------------------------------------- sources CRUD
def list_sources(active_only: bool = False) -> list[dict]:
    q = "SELECT * FROM sources" + (" WHERE active = 1" if active_only else "") + " ORDER BY id"
    with db.tx() as c:
        return [db._row(r) for r in c.execute(q).fetchall()]


def get_source(sid: int) -> Optional[dict]:
    with db.tx() as c:
        return db._row(c.execute("SELECT * FROM sources WHERE id = ?", (sid,)).fetchone())


def add_source(path: str, role: str, note: str = "", glob: str = "") -> dict:
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    p = Path(os.path.expandvars(path.strip().strip('"'))).expanduser()
    if not p.exists():
        raise ValueError(f"Path not found: {p}")
    p = p.resolve()
    with db.tx() as c:
        dup = c.execute("SELECT id FROM sources WHERE path = ? AND role = ?", (str(p), role)).fetchone()
        if dup:
            raise ValueError(f"Already added as source #{dup[0]}")
        cur = c.execute("INSERT INTO sources (path, role, note, glob, created_at) VALUES (?, ?, ?, ?, ?)",
                        (str(p), role, note, glob, db.now()))
        sid = cur.lastrowid
    return get_source(sid)


def update_source(sid: int, **fields) -> Optional[dict]:
    fields = {k: v for k, v in fields.items() if v is not None}
    if "role" in fields and fields["role"] not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    if "active" in fields:
        fields["active"] = int(fields["active"])
    with db.tx() as c:
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            c.execute(f"UPDATE sources SET {sets} WHERE id = ?", (*fields.values(), sid))
    return get_source(sid)


def delete_source(sid: int) -> bool:
    with db.tx() as c:
        c.execute("DELETE FROM source_text WHERE file_id IN (SELECT id FROM source_files WHERE source_id = ?)",
                  (sid,))
        return c.execute("DELETE FROM sources WHERE id = ?", (sid,)).rowcount > 0


# ---------------------------------------------------------------- indexing
def _patterns(glob: str) -> list[str]:
    """Split a glob list; a bare extension like ".pdf" or "pdf" means "*.pdf"."""
    out = []
    for g in re.split(r"[,;]", glob or ""):
        g = g.strip()
        if not g:
            continue
        if not any(ch in g for ch in "*?[/\\") and (g.startswith(".") or "." not in g):
            g = "*." + g.lstrip(".")
        out.append(g)
    return out


@dataclass
class _Entry:
    rel: str            # path shown to users and used in local: keys
    name: str           # file name (for extension / title)
    size: int
    mtime: float
    read: Callable[[], bytes]
    archive_rel: str = ""  # for archive members: the archive's path relative to the root ("" = root itself)
    member: str = ""       # for archive members: the member name inside the archive


def _skip_name(name: str) -> bool:
    return name.startswith(".") or name.startswith("~$") or Path(name).suffix.lower() in SKIP_EXT


def _matches(pats: list[str], name: str, rel: str) -> bool:
    return not pats or any(fnmatch.fnmatch(name.lower(), p.lower()) or fnmatch.fnmatch(rel.lower(), p.lower())
                           for p in pats)


def _zip_entries(zpath: Path, archive_rel: str, prefix: str, pats: list[str], zips: dict):
    """Members of a zip archive as entries; rel paths are `prefix/member`."""
    try:
        z = zips.get(zpath) or zips.setdefault(zpath, zipfile.ZipFile(zpath))
    except (zipfile.BadZipFile, OSError):
        return
    mtime = zpath.stat().st_mtime
    for info in sorted(z.infolist(), key=lambda i: i.filename):
        if info.is_dir():
            continue
        parts = info.filename.split("/")
        if any(p in SKIP_DIRS or p.startswith(".") for p in parts[:-1]) or _skip_name(parts[-1]):
            continue
        rel = f"{prefix}/{info.filename}" if prefix else info.filename
        if not _matches(pats, parts[-1], rel):
            continue
        # mtime folds in the CRC so changed members re-index even inside an unchanged-size archive
        yield _Entry(rel, parts[-1], info.file_size, mtime + (info.CRC % 997) * 1e-3,
                     (lambda z=z, n=info.filename: z.read(n)), archive_rel, info.filename)


def _iter_files(root: Path, glob: str, zips: dict):
    pats = _patterns(glob)
    if root.is_file():  # the user picked this exact file/archive: the glob doesn't apply
        if root.suffix.lower() in ARCHIVE_EXT:
            yield from _zip_entries(root, "", "", [], zips)
        else:
            st = root.stat()
            yield _Entry(root.name, root.name, st.st_size, st.st_mtime, root.read_bytes)
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            if _skip_name(fn):
                continue
            full = Path(dirpath) / fn
            rel = full.relative_to(root).as_posix()
            if full.suffix.lower() in ARCHIVE_EXT:
                # an archive inside a folder: index its members under "<archive path>/...".
                # If the glob selects the archive itself, take all of it; else filter members.
                yield from _zip_entries(full, rel, rel, [] if _matches(pats, fn, rel) else pats, zips)
                continue
            if not _matches(pats, fn, rel):
                continue
            try:
                st = full.stat()
            except OSError:
                continue
            yield _Entry(rel, fn, st.st_size, st.st_mtime, full.read_bytes)


def index_source(sid: int) -> dict:
    """Incrementally (re)index one source. Returns counts."""
    src = get_source(sid)
    if src is None:
        raise ValueError(f"No source {sid}")
    root = Path(src["path"])
    stats = {"seen": 0, "extracted": 0, "unchanged": 0, "removed": 0, "errors": 0, "truncated": False}
    if not root.exists():
        update_source(sid, status="error", message=f"Path not found: {root}")
        return stats
    update_source(sid, status="indexing", message="")
    conn = db.connect()
    zips: dict = {}
    try:
        known = {r["relpath"]: r for r in conn.execute(
            "SELECT id, relpath, size, mtime FROM source_files WHERE source_id = ?", (sid,))}
        seen: set[str] = set()
        for e in _iter_files(root, src["glob"], zips):
            if len(seen) >= MAX_FILES:
                stats["truncated"] = True
                break
            rel = e.rel
            seen.add(rel)
            stats["seen"] += 1
            old = known.get(rel)
            if old and old["size"] == e.size and abs(old["mtime"] - e.mtime) < 1e-6:
                stats["unchanged"] += 1
                continue
            ext = Path(e.name).suffix.lower()
            title, author, text, err = Path(e.name).stem.replace("_", " "), "", "", ""
            if extractable(ext) and e.size <= MAX_BYTES:
                try:
                    title, author, text = extract_bytes(e.name, e.read())
                    stats["extracted"] += 1
                except Exception as ex:  # corrupt/encrypted/odd files: keep them listed
                    err = f"{type(ex).__name__}: {ex}"[:300]
                    stats["errors"] += 1
            elif extractable(ext):
                err = "too large to extract"
            conn.execute(
                """INSERT INTO source_files (source_id, relpath, ext, size, mtime, title, author, n_chars, error,
                                             archive_rel, member)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source_id, relpath) DO UPDATE SET ext=excluded.ext, size=excluded.size,
                     mtime=excluded.mtime, title=excluded.title, author=excluded.author,
                     n_chars=excluded.n_chars, error=excluded.error, archive_rel=excluded.archive_rel,
                     member=excluded.member""",
                (sid, rel, ext, e.size, e.mtime, title, author, len(text), err, e.archive_rel, e.member))
            fid = conn.execute("SELECT id FROM source_files WHERE source_id = ? AND relpath = ?",
                               (sid, rel)).fetchone()[0]
            conn.execute("DELETE FROM source_text WHERE file_id = ?", (fid,))
            if text:
                conn.execute("INSERT INTO source_text (title, body, file_id) VALUES (?, ?, ?)",
                             (title, text, fid))
            if stats["extracted"] % 25 == 0:
                conn.commit()
        for rel, r in known.items():
            if rel not in seen:
                conn.execute("DELETE FROM source_text WHERE file_id = ?", (r["id"],))
                conn.execute("DELETE FROM source_files WHERE id = ?", (r["id"],))
                stats["removed"] += 1
        n_files, n_text = conn.execute(
            "SELECT COUNT(*), SUM(n_chars > 0) FROM source_files WHERE source_id = ?", (sid,)).fetchone()
        msg = f"{stats['errors']} file(s) could not be read" if stats["errors"] else ""
        if stats["truncated"]:
            msg = (msg + "; " if msg else "") + f"stopped at {MAX_FILES} files (narrow it with a glob)"
        conn.execute("UPDATE sources SET status='ok', message=?, n_files=?, n_text=?, indexed_at=? WHERE id=?",
                     (msg, n_files, n_text or 0, db.now(), sid))
        conn.commit()
    except Exception as e:
        conn.rollback()
        update_source(sid, status="error", message=f"{type(e).__name__}: {e}"[:300])
        raise
    finally:
        conn.close()
        for z in zips.values():
            z.close()
    return stats


def index_all(active_only: bool = True) -> dict[int, dict]:
    return {s["id"]: index_source(s["id"]) for s in list_sources(active_only)}


# ---------------------------------------------------------------- keys, search, read
def key_for(sid: int, relpath: str) -> str:
    return f"local:{sid}/{relpath}"


def _file_by_key(key: str) -> Optional[dict]:
    m = re.fullmatch(r"local:(\d+)/(.+)", key.strip())
    if not m:
        return None
    with db.tx() as c:
        r = c.execute(
            """SELECT f.*, s.path AS root, s.role, s.note AS source_note FROM source_files f
               JOIN sources s ON s.id = f.source_id WHERE f.source_id = ? AND f.relpath = ?""",
            (int(m.group(1)), m.group(2))).fetchone()
    return db._row(r)


def file_path(key: str) -> Optional[Path]:
    """Disk path of an indexed file (None for unknown keys and for archive members)."""
    f = _file_by_key(key)
    if not f or f.get("member"):
        return None
    root = Path(f["root"])
    return root if root.is_file() else root / f["relpath"]


def member_bytes(key: str) -> Optional[tuple[str, bytes]]:
    """(file name, bytes) for an indexed archive member, else None."""
    f = _file_by_key(key)
    if not f or not f.get("member"):
        return None
    root = Path(f["root"])
    zpath = root if root.is_file() else root / f["archive_rel"]
    with zipfile.ZipFile(zpath) as z:
        return Path(f["member"]).name, z.read(f["member"])


def _fts_query(q: str, op: str) -> str:
    toks = re.findall(r"[\w\-]+", q)
    return f" {op} ".join('"' + t.replace('"', "") + '"' for t in toks)


def search(query: str, role: str = "", n: int = 10, active_only: bool = True) -> list[dict]:
    sql = """SELECT f.source_id, f.relpath, f.title, f.author, f.ext, s.role,
                    snippet(source_text, 1, char(2), char(3), ' … ', 18) AS snippet, bm25(source_text) AS score
             FROM source_text JOIN source_files f ON f.id = source_text.file_id
             JOIN sources s ON s.id = f.source_id
             WHERE source_text MATCH ?"""
    args: list[Any] = []
    if role:
        sql += " AND s.role = ?"
        args.append(role)
    if active_only:
        sql += " AND s.active = 1"
    sql += " ORDER BY score LIMIT ?"
    out: list[dict] = []
    with db.tx() as c:
        for op in ("AND", "OR"):  # all terms first, then any term
            fq = _fts_query(query, op)
            if not fq:
                return []
            out = [dict(r) for r in c.execute(sql, (fq, *args, n)).fetchall()]
            if out:
                break
    for r in out:
        r["key"] = key_for(r["source_id"], r["relpath"])
    return out


def read(key: str, offset: int = 0, max_chars: int = 20_000) -> tuple[dict, str]:
    f = _file_by_key(key)
    if not f:
        raise ValueError(f"Unknown local key {key!r} (see `local files` / `local search`)")
    with db.tx() as c:
        r = c.execute("SELECT body FROM source_text WHERE file_id = ?", (f["id"],)).fetchone()
    body = r[0] if r else ""
    return f, body[offset:offset + max_chars]


def list_files(sid: Optional[int] = None, limit: int = 2000) -> list[dict]:
    sql = """SELECT f.*, s.role FROM source_files f JOIN sources s ON s.id = f.source_id"""
    args: list[Any] = []
    if sid is not None:
        sql += " WHERE f.source_id = ?"
        args.append(sid)
    sql += " ORDER BY f.source_id, f.relpath LIMIT ?"
    with db.tx() as c:
        rows = [db._row(r) for r in c.execute(sql, (*args, limit)).fetchall()]
    for r in rows:
        r["key"] = key_for(r["source_id"], r["relpath"])
    return rows


def paper_for(key: str) -> Optional[Paper]:
    """A citable Paper record for a local file."""
    f = _file_by_key(key)
    if not f:
        return None
    authors = [a.strip() for a in re.split(r";|\band\b", f["author"]) if a.strip()] if f["author"] else []
    from urllib.parse import quote

    return Paper(key=key, title=f["title"] or f["relpath"], authors=authors,
                 venue=f"local {f['role']}: {f['relpath']}", url=f"/api/local/file?key={quote(key)}",
                 source="local")


# ---------------------------------------------------------------- per-round digest
def _human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def context_md(cmd: str = "HG") -> str:
    """Markdown block for `hypogen context`. Re-indexes changed files first."""
    srcs = list_sources(active_only=True)
    if not srcs:
        return ""
    for s in srcs:
        try:
            index_source(s["id"])
        except Exception:
            pass
    srcs = list_sources(active_only=True)
    out = ["## Local sources (provided by the user, private: never paste their text into web searches)\n"]
    for s in srcs:
        out.append(f"- **#{s['id']} {s['role'].upper()}** `{s['path']}`: {ROLE_HELP[s['role']]}. "
                   f"{s['n_files']} files, {s['n_text']} with text."
                   + (f" Note: {s['note']}" if s["note"] else "")
                   + (f" ⚠ {s['message']}" if s["message"] else ""))
    out.append("")
    by_role = {r: [s for s in srcs if s["role"] == r] for r in ROLES}

    if by_role["instructions"]:
        out.append("### Instructions from the user: follow these\n")
        budget = 40_000
        for s in by_role["instructions"]:
            for f in list_files(s["id"]):
                if not f["n_chars"] or budget <= 0:
                    continue
                _, body = read(f["key"], max_chars=min(15_000, budget))
                budget -= len(body)
                more = f"\n\n*(truncated: `{cmd} local read {f['key']} --offset {len(body)}`)*" \
                    if f["n_chars"] > len(body) else ""
                out.append(f"#### {f['title']} (`{f['key']}`)\n\n{body}{more}\n")
        out.append("")

    if by_role["context"]:
        out.append("### Context material: background to take into account\n")
        shown = 0
        for s in by_role["context"]:
            for f in list_files(s["id"]):
                if shown >= 40:
                    break
                if f["n_chars"]:
                    _, body = read(f["key"], max_chars=600)
                    out.append(f"- **{f['title']}** (`{f['key']}`, {f['n_chars']:,} chars): "
                               + " ".join(body.split())[:600] + "…")
                    shown += 1
        out.append(f"\nRead any of these in full with `{cmd} local read KEY`.\n")

    if by_role["data"]:
        out.append("### The user's own data: hypotheses may propose analyses of it\n")
        for s in by_role["data"]:
            files = list_files(s["id"])
            out.append(f"**Source #{s['id']}** `{s['path']}` ({len(files)} files)")
            for f in files[:60]:
                out.append(f"- `{f['relpath']}` ({_human(f['size'])})")
            if len(files) > 60:
                out.append(f"- … {len(files) - 60} more (`{cmd} local files --source {s['id']}`)")
            docs = [f for f in files if f["n_chars"] and (
                re.search(r"(?i)readme|description|codebook|dictionary|metadata|notes", f["relpath"])
                or f["ext"] in TABLE_EXT)]
            for f in docs[:8]:
                _, body = read(f["key"], max_chars=2500)
                out.append(f"\n`{f['relpath']}`:\n```\n{body}\n```")
            out.append("")

    if by_role["reference"]:
        n = sum(s["n_text"] for s in by_role["reference"])
        out.append(f"### Reference library: {n} searchable documents\n")
        out.append(f"Search with `{cmd} local search \"query\" --role reference`, read with "
                   f"`{cmd} local read KEY`, and cite with the `local:` key in a hypothesis's `cite` map.")
        titles = [f for s in by_role["reference"] for f in list_files(s["id"]) if f["n_chars"]]
        for f in titles[:30]:
            out.append(f"- {f['title']} (`{f['key']}`)")
        if len(titles) > 30:
            out.append(f"- … {len(titles) - 30} more")
        out.append("")
    return "\n".join(out)
