"""Agent-facing CLI. Claude Code drives rounds through these commands.

  python -m hypogen.cli context [--round ID]          digest of brief, steering, feedback, history
  python -m hypogen.cli round next [--start]          pending round (creates one if none)
  python -m hypogen.cli round start|finish|fail ID [--summary FILE]
  python -m hypogen.cli add FILE.json [--round ID]    insert a validated hypothesis batch
  python -m hypogen.cli show ID                       one hypothesis as markdown
  python -m hypogen.cli schema                        JSON schema for `add`
  python -m hypogen.cli lit search -s SOURCE "query" [-n 10] [--years 2018-] [--cats q-bio.NC]
  python -m hypogen.cli lit paper ID                  details (DOI / arxiv:ID / s2 id)
  python -m hypogen.cli lit refs|cites ID [-n 30]     citation trail via Semantic Scholar
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import db, lit, local
from .export import cite_str, hypothesis_md
from .models import HypothesisBatch, Paper

try:  # Windows consoles default to cp1252
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def _p(*a):
    print(*a)


# ---------------------------------------------------------------- context
def cmd_context(args) -> None:
    db.init_db()
    rnd = db.get_round(args.round) if args.round else None
    if rnd is None:
        pending = [r for r in db.list_rounds() if r["status"] in ("requested", "running")]
        rnd = pending[-1] if pending else None
    hyps = db.list_hypotheses()
    steering = db.list_steering(active_only=True)
    by_id = {h["id"]: h for h in hyps}

    _p("# HypoGen context\n")
    _p("## Research brief\n")
    _p(db.get_brief()["text"].strip(), "\n")

    _p("## Round request\n")
    if rnd:
        _p(f"- Round **{rnd['id']}** ({rnd['status']}): produce **{rnd['n_requested']}** hypotheses, "
           f"~{round(rnd['exploratory_fraction'] * 100)}% exploratory.")
        _p(f"- User note: {rnd['note'] or '(none)'}\n")
    else:
        _p("- No pending round. `round next` will create one with defaults (5 hypotheses, 30% exploratory).\n")

    _p("## Active steering directives\n")
    if not steering:
        _p("(none)\n")
    for s in steering:
        _p(f"- **{s['kind'].upper()}** (#{s['id']}): {s['text']}")
        if s.get("linked_hypothesis_id") and s["linked_hypothesis_id"] in by_id:
            h = by_id[s["linked_hypothesis_id"]]
            _p(f"  - linked hypothesis #{h['id']}: {h['statement']}")
    _p("")

    liked = [h for h in hyps if h["status"] == "liked"]
    disliked = [h for h in hyps if h["status"] == "disliked"]
    commented = [h for h in hyps if h["status"] in ("new", "archived") and any(f["text"] for f in h["feedback"])]

    _p(f"## Liked hypotheses ({len(liked)}): build on what the user values here\n")
    for h in liked:
        _p(hypothesis_md(h, full=args.full), "\n")
    _p(f"## Disliked hypotheses ({len(disliked)}): infer and avoid the underlying pattern\n")
    for h in disliked:
        _p(hypothesis_md(h, full=False), "\n")
    if commented:
        _p(f"## Unrated hypotheses with comments ({len(commented)})\n")
        for h in commented:
            _p(hypothesis_md(h, full=False), "\n")

    local_md = local.context_md()
    if local_md:
        _p(local_md)

    _p(f"## All previous hypotheses ({len(hyps)}): do not duplicate\n")
    for h in hyps:
        _p(f"- #{h['id']} [{h['status']}, {h['kind']}, round {h['round_id']}] {h['title']}")
    _p("")

    papers = db.list_papers(limit=10_000)
    cited = [p for p in papers if p.get("n_cited")]
    _p(f"## Literature already used: {len(papers)} papers recorded, {len(cited)} cited\n")
    for p in cited[:40]:
        _p(f"- [{p['key']}] {cite_str(p)}  (cited by {p['n_cited']})")
    _p("")


# ---------------------------------------------------------------- rounds
def cmd_round(args) -> None:
    db.init_db()
    if args.action == "next":
        r = db.next_round()
        if args.start and r["status"] != "running":
            r = db.set_round_status(r["id"], "running")
        _p(json.dumps(r, indent=2))
        return
    if args.id is None:
        sys.exit("round ID required")
    if db.get_round(args.id) is None:
        sys.exit(f"No round {args.id}")
    if args.action == "progress":
        if args.pct is None and args.stage is None and args.message is None:
            sys.exit("usage: round progress ID [--pct N] [--stage TEXT] [--message TEXT]")
        r = db.set_round_progress(args.id, args.pct, args.stage, args.message)
        _p(f"Round {r['id']}: {r['progress']}% · {r['stage']}" + (f" · {r['stage_message']}" if r["stage_message"] else ""))
        return
    summary = None
    if args.summary:
        summary = Path(args.summary).read_text(encoding="utf-8")
    status = {"start": "running", "finish": "done", "fail": "failed"}[args.action]
    _p(json.dumps(db.set_round_status(args.id, status, summary), indent=2))


# ---------------------------------------------------------------- add / show / schema
def cmd_add(args) -> None:
    db.init_db()
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if isinstance(data, list):
        data = {"hypotheses": data}
    _expand_cites(data, args.papers or [])
    batch = HypothesisBatch.model_validate(data)
    if args.round is not None:
        batch.round_id = args.round
    if batch.round_id is not None and db.get_round(batch.round_id) is None:
        sys.exit(f"No round {batch.round_id}")
    ids = db.add_batch(batch)
    _p(f"Added {len(ids)} hypotheses: {', '.join('#' + str(i) for i in ids)}"
       + (f" to round {batch.round_id}" if batch.round_id else ""))


def _expand_cites(data: dict, paper_files: list[str]) -> None:
    """Turn `"cite": {key: relevance}` on each hypothesis into full `citations` records.

    Lookup order: papers_consulted in the batch, --papers files, the local papers table,
    then OpenAlex (`lit.resolve`). Unresolvable keys abort the add, so citations are never invented.
    """
    hyps = data.get("hypotheses", [])
    wanted = {k for h in hyps for k in (h.get("cite") or {})}
    if not wanted:
        return
    pool: dict[str, dict] = {}
    for p in data.get("papers_consulted", []):
        if p.get("key"):
            pool[p["key"]] = p
    for f in paper_files:
        for p in json.loads(Path(f).read_text(encoding="utf-8")):
            if p.get("key"):
                pool.setdefault(p["key"], p)
    for p in db.list_papers(limit=100_000):
        if p["key"] in wanted and p["key"] not in pool:
            pool[p["key"]] = {k: p[k] for k in ("key", "doi", "title", "authors", "year", "venue",
                                                "abstract", "url", "source")}
    for key in sorted(k for k in wanted - pool.keys() if k.startswith("local:")):
        p = local.paper_for(key)
        if p:
            pool[key] = p.model_dump(exclude_none=True)
    missing = sorted(k for k in wanted - pool.keys() if not k.startswith("local:"))
    if missing:
        for p in lit.resolve(missing):
            pool[p.key] = p.model_dump(exclude_none=True)
    still = sorted(wanted - pool.keys())
    if still:
        sys.exit("Could not resolve cited keys (fix or drop them): " + ", ".join(still))
    for h in hyps:
        for key, relevance in (h.pop("cite", None) or {}).items():
            rec = {k: v for k, v in pool[key].items() if k != "cited_by"}
            h.setdefault("citations", []).append({**rec, "relevance": relevance})


def cmd_show(args) -> None:
    h = db.get_hypothesis(args.id)
    if not h:
        sys.exit(f"No hypothesis {args.id}")
    _p(hypothesis_md(h))


def cmd_schema(_args) -> None:
    _p(json.dumps(HypothesisBatch.model_json_schema(), indent=2))


# ---------------------------------------------------------------- literature
def _print_papers(papers: list[Paper], as_json: bool, abstract_chars: int) -> None:
    if as_json:
        _p(json.dumps([p.model_dump(exclude_none=True) for p in papers], indent=2, ensure_ascii=False))
        return
    if not papers:
        _p("(no results)")
    for i, p in enumerate(papers, 1):
        authors = ", ".join(p.authors[:3]) + (" et al." if len(p.authors) > 3 else "")
        cites = f" · cited {p.cited_by}" if p.cited_by is not None else ""
        _p(f"{i}. [{p.key}] {p.title}\n   {authors} · {p.year or 'n.d.'} · {p.venue or p.source}{cites}"
           + (f"\n   {p.url}" if p.url else ""))
        if abstract_chars and p.abstract:
            ab = p.abstract if len(p.abstract) <= abstract_chars else p.abstract[:abstract_chars] + "…"
            _p(f"   > {ab}")
        _p("")


def cmd_lit(args) -> None:
    try:
        if args.action == "search":
            papers = lit.search(args.source, args.query, args.n, args.years, args.cats)
        elif args.action == "paper":
            papers = [lit.s2_paper(args.query)]
            args.abstract_chars = 0 if args.json else 100_000
        elif args.action == "resolve":
            papers = lit.resolve([k for k in args.query.replace(",", " ").split() if k])
        elif args.action == "refs":
            papers = lit.s2_links(args.query, "references", args.n)
        else:
            papers = lit.s2_links(args.query, "citations", args.n)
    except Exception as e:  # surface API failures briefly instead of a traceback
        sys.exit(f"Literature request failed ({type(e).__name__}): {e}")
    _print_papers(papers, args.json, args.abstract_chars)


def cmd_local(args) -> None:
    db.init_db()
    a, arg = args.action, args.arg
    try:
        if a == "add":
            if not arg:
                sys.exit("usage: local add PATH --role instructions|context|reference|data [--note ..] [--glob ..]")
            s = local.add_source(arg, args.role or "reference", args.note or "", args.glob or "")
            st = local.index_source(s["id"])
            s = local.get_source(s["id"])
            _p(f"Added source #{s['id']} ({s['role']}): {s['path']}\n"
               f"  {s['n_files']} files, {s['n_text']} with extracted text, {st['errors']} unreadable"
               + (f"\n  ⚠ {s['message']}" if s["message"] else ""))
        elif a == "list":
            srcs = local.list_sources()
            if not srcs:
                _p("No local sources. Add one with: local add PATH --role reference")
            for s in srcs:
                _p(f"#{s['id']} [{s['role']}{'' if s['active'] else ', disabled'}] {s['path']}\n"
                   f"   {s['n_files']} files, {s['n_text']} with text · indexed {s['indexed_at'] or 'never'}"
                   + (f" · glob {s['glob']}" if s["glob"] else "") + (f"\n   note: {s['note']}" if s["note"] else "")
                   + (f"\n   ⚠ {s['message']}" if s["message"] else ""))
        elif a in ("rm", "enable", "disable"):
            sid = int(arg)
            if a == "rm":
                ok = local.delete_source(sid)
            else:
                ok = local.update_source(sid, active=(a == "enable")) is not None
            _p(f"{a}: source #{sid}" if ok else f"No source {sid}")
        elif a == "index":
            res = {int(arg): local.index_source(int(arg))} if arg else local.index_all(active_only=False)
            for sid, st in res.items():
                _p(f"#{sid}: {st['seen']} files · {st['extracted']} (re)extracted · {st['unchanged']} unchanged"
                   f" · {st['removed']} removed · {st['errors']} errors")
        elif a == "files":
            for f in local.list_files(args.source):
                flag = f" ⚠ {f['error']}" if f["error"] else ("" if f["n_chars"] else " (no text)")
                _p(f"{f['key']}  [{f['role']}]  {f['title']}  · {f['n_chars']:,} chars{flag}")
        elif a == "search":
            if not arg:
                sys.exit("usage: local search \"query\" [--role reference] [-n 10]")
            hits = local.search(arg, args.role or "", args.n)
            if not hits:
                _p("(no matches)")
            for i, h in enumerate(hits, 1):
                _p(f"{i}. [{h['key']}] ({h['role']}) {h['title']}\n   … {' '.join(h['snippet'].split()).replace(chr(2), '[').replace(chr(3), ']')}\n")
        elif a == "read":
            f, body = local.read(arg, args.offset, args.max_chars)
            _p(f"# {f['title']}\n`{arg}` · {f['n_chars']:,} chars · showing {args.offset:,}–"
               f"{args.offset + len(body):,}\n")
            _p(body if body else "(no extracted text" + (f": {f['error']}" if f["error"] else "") + ")")
            if args.offset + len(body) < f["n_chars"]:
                _p(f"\n… more: local read {arg} --offset {args.offset + len(body)}")
    except ValueError as e:
        sys.exit(str(e))


def cmd_serve(args) -> None:
    from .server import serve  # imported lazily: the rest of the CLI doesn't need FastAPI

    serve(args.host, args.port)


def cmd_setup(args) -> None:
    """Record this interpreter for the ./hg launchers and Claude Code's browser pane, init the DB."""
    root = db.ROOT
    if not (root / "pyproject.toml").exists():
        sys.exit("`setup` must be run from a source checkout of hypogen (pip install -e .).")
    py = Path(sys.executable).resolve()
    (root / ".hypogen-python").write_text(str(py) + "\n", encoding="utf-8")
    launch = {
        "version": "0.0.1",
        "configurations": [{
            "name": "hypogen",
            "runtimeExecutable": str(py),
            "runtimeArgs": ["-m", "hypogen.cli", "serve", "--port", str(args.port)],
            "port": args.port,
        }],
    }
    (root / ".claude").mkdir(exist_ok=True)
    (root / ".claude" / "launch.json").write_text(json.dumps(launch, indent=2) + "\n", encoding="utf-8")
    db.init_db()
    _p(f"Python recorded: {py}")
    _p(f"Database:        {db.DB_PATH}")
    _p("Wrote .hypogen-python and .claude/launch.json (both machine-specific, git-ignored).")
    _p("Next: start the UI with `./hg serve` (macOS/Linux) or `.\\hg.cmd serve` (Windows),")
    _p("then type /hypothesis-round in Claude Code.")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="hypogen", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("setup", help="one-time setup after install")
    sp.add_argument("--port", type=int, default=8765)
    sp.set_defaults(func=cmd_setup)

    sp = sub.add_parser("serve", help="start the web UI")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("init")
    sp.set_defaults(func=lambda a: (db.init_db(), _p(f"DB ready at {db.DB_PATH}")))

    sp = sub.add_parser("context")
    sp.add_argument("--round", type=int)
    sp.add_argument("--full", action="store_true", help="full details for liked hypotheses")
    sp.set_defaults(func=cmd_context)

    sp = sub.add_parser("round")
    sp.add_argument("action", choices=["next", "start", "progress", "finish", "fail"])
    sp.add_argument("id", type=int, nargs="?")
    sp.add_argument("--start", action="store_true", help="with `next`: mark it running")
    sp.add_argument("--summary", help="markdown file with the round summary")
    sp.add_argument("--pct", type=int, help="with `progress`: percent complete (0-100)")
    sp.add_argument("--stage", help="with `progress`: short stage name, e.g. 'Researching'")
    sp.add_argument("--message", help="with `progress`: one-line detail shown under the bar")
    sp.set_defaults(func=cmd_round)

    sp = sub.add_parser("add")
    sp.add_argument("file")
    sp.add_argument("--round", type=int)
    sp.add_argument("--papers", action="append",
                    help="JSON list of Paper records (e.g. from `lit resolve --json`) used to fill `cite`")
    sp.set_defaults(func=cmd_add)

    sp = sub.add_parser("show")
    sp.add_argument("id", type=int)
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("schema")
    sp.set_defaults(func=cmd_schema)

    sp = sub.add_parser("local", help="user-provided local folders (instructions/context/reference/data)")
    sp.add_argument("action", choices=["add", "list", "rm", "enable", "disable", "index", "files",
                                       "search", "read"])
    sp.add_argument("arg", nargs="?", help="PATH for add; source ID; query for search; KEY for read")
    sp.add_argument("--role", choices=list(local.ROLES))
    sp.add_argument("--note")
    sp.add_argument("--glob", help='filename patterns, e.g. "*.pdf, notes/*.md"')
    sp.add_argument("--source", type=int, help="limit `files` to one source")
    sp.add_argument("-n", type=int, default=10)
    sp.add_argument("--offset", type=int, default=0)
    sp.add_argument("--max-chars", type=int, default=20_000)
    sp.set_defaults(func=cmd_local)

    sp = sub.add_parser("lit")
    sp.add_argument("action", choices=["search", "paper", "refs", "cites", "resolve"])
    sp.add_argument("query", help="search query; paper id for paper/refs/cites; "
                                  "space/comma-separated keys for resolve")
    sp.add_argument("-s", "--source", default="s2", choices=sorted(lit.SOURCES))
    sp.add_argument("-n", type=int, default=10)
    sp.add_argument("--years", default="", help="e.g. 2018-, 2015-2020")
    sp.add_argument("--cats", default="", help="arXiv categories, e.g. q-bio.NC,cs.LG")
    sp.add_argument("--json", action="store_true", help="emit Paper JSON (paste into citations)")
    sp.add_argument("--abstract-chars", type=int, default=500)
    sp.set_defaults(func=cmd_lit)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
