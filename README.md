# HypoGen: human-in-the-loop hypothesis generation for spatial memory

A local website where Claude Code proposes **theoretical hypotheses and experimental designs**
about spatial memory systems, drawn from the literature. You steer it with 👍/👎, written
feedback, and research directives.

```
Browser UI  ──>  FastAPI + SQLite (data/hypogen.db)  <──  hg launcher CLI  <──  Claude Code (/hypothesis-round)
                                                                                └─ Semantic Scholar, OpenAlex, arXiv,
                                                                                   Europe PMC / bioRxiv, PubMed, web
```
The website makes no LLM calls itself. Generation happens when you ask Claude Code to run a round,
using your own Claude Code login. Every install starts with an empty database. Your hypotheses,
ratings and brief stay local in `data/`, which is git-ignored.

## Requirements
- Python 3.10+ (conda/Anaconda or plain venv)
- [Claude Code](https://claude.com/claude-code)
- Internet access for the literature APIs. No API keys needed.

## Setup (once)
Clone, then create an environment and run `setup` **from inside that environment**. `setup` records
which Python to use, so the launchers and Claude Code work later without activating anything.

**With conda** (Windows: Anaconda Prompt; macOS/Linux: terminal):
```
conda env create -f environment.yml
conda activate hypogen
python -m hypogen.cli setup
```

**With venv:**
```
python -m venv .venv
.venv/bin/pip install -e .          # Windows: .venv\Scripts\pip install -e .
.venv/bin/python -m hypogen.cli setup   # Windows: .venv\Scripts\python -m hypogen.cli setup
```

On macOS/Linux, if needed: `chmod +x hg`.

## Daily loop
1. **Start the UI:** `./hg serve` (macOS/Linux) or `.\hg.cmd serve` (Windows), then open
   http://127.0.0.1:8765. In the Claude desktop app, Claude can also open it in its browser pane:
   it's the `hypogen` entry in `.claude/launch.json`, written by `setup`.
2. **Set direction** in the sidebar. Edit the **research brief**: fill in the *Constraints* section
   with your methods, preferences and topics to avoid. Then add **steering directives**:
   - 🧭 *explore*: pursue this direction
   - ⛔ *avoid*: steer away from this
   - 📌 *pin*: keep this in focus every round
   - 🔬 *method*: prefer this method
   - Optionally, add **local sources**: folders or files on your PC (see below).
3. **Request a round:** choose the number of hypotheses, the exploratory share, and an optional note.
4. **Run it:** open this folder in Claude Code and type **`/hypothesis-round`**. Claude reads your
   feedback, searches the literature with parallel research subagents, runs novelty checks, and
   writes hypotheses. Citations are checked against the literature APIs, so none are invented.
   While it runs, a progress bar at the top of the UI shows the current stage, elapsed time and
   what the agent is doing. It warns you if updates stop. Cards appear as they are written.
5. **Review:** 👍/👎, comment, **Explore further** (queues a refinement for the next round), or
   **Archive**. Then repeat.

Use the **Export .md / .json** links in the header to export everything.

## Local sources: your own folders as context
Under **Local sources** in the sidebar (or `local add PATH --role …` on the CLI), point HypoGen at
folders or single files on your PC, and give each one a role:

| Role | What Claude does with it | Typical contents |
|---|---|---|
| 📋 **Instructions** | Reads it in full every round and follows it | Lab guidelines, available methods, house style, standing rules |
| 🗒️ **Context** | Sees a digest of every file each round, and reads the relevant ones in full | Your notes, idea logs, past proposals, grant drafts |
| 📚 **Reference** | Searches it like a private literature database, and can cite files as `local:` keys | PDFs of papers, reviews, reading notes |
| 📊 **Data** | Sees the file inventory, READMEs and CSV headers, and proposes analyses of your data | Datasets, codebooks, data dictionaries |

**Supported formats**
- Text is extracted from PDF, Word (.docx), Markdown/text/LaTeX/BibTeX, Jupyter notebooks, HTML,
  CSV/TSV and code files.
- Other files (images, .mat, .nwb, …) are listed but not read.
- Files are re-indexed automatically when they change.
- **Local files** (in the header) searches inside everything you've added and opens files in the browser.

**Optional settings when adding a folder**
- A glob such as `*.pdf, notes/*.md` limits which files are included.
- A note tells Claude how to use the folder.

**Privacy:** extracted text is stored only in your local `data/` database. Claude reads it while
running a round, and the round procedure tells it never to paste your files' text into web or
literature searches.

## CLI (`./hg …` or `.\hg.cmd …`)
| Command | Purpose |
|---|---|
| `serve [--port 8765]` | Start the web UI |
| `setup` | One-time setup: record the Python interpreter, write `.claude/launch.json`, create the database |
| `context [--full]` | Digest of brief, directives, feedback and past hypotheses (what Claude reads) |
| `round next --start` / `round finish ID --summary f.md` / `round fail ID` | Round lifecycle |
| `round progress ID --pct N --stage S --message M` | Update the progress bar shown in the UI |
| `add file.json [--papers p.json]` | Insert a validated hypothesis batch (`schema` prints the JSON schema) |
| `show ID` | One hypothesis as Markdown |
| `lit search -s SOURCE "query" [-n 10] [--years 2018-] [--cats q-bio.NC] [--json]` | Sources: `s2`, `openalex`, `arxiv`, `europepmc`, `biorxiv`, `preprints`, `pubmed` |
| `lit paper KEY`, `lit refs KEY`, `lit cites KEY` | Paper details and citation trail (Semantic Scholar) |
| `lit resolve "KEY KEY …" [--json]` | Full records for DOIs / arXiv IDs via OpenAlex |
| `local add PATH --role instructions\|context\|reference\|data [--note ..] [--glob ..]` | Register a local folder or file |
| `local list` / `local index [ID]` / `local enable\|disable\|rm ID` | Manage local sources |
| `local files [--source ID]`, `local search "query" [--role ..]`, `local read KEY` | Browse, search and read your local files |

**Environment variables:**
- `S2_API_KEY`: higher Semantic Scholar rate limits.
- `HYPOGEN_DB`: use a different database file.

## Customising
- `.claude/skills/hypothesis-round/SKILL.md`: the round procedure Claude follows. Edit it to change
  how hypotheses are generated, critiqued and cited.
- `hypogen/seed_brief.md`: the default research brief for new databases. Change it to use HypoGen
  for another research area.

## Files
- `hypogen/`: `db.py` (SQLite), `models.py` (schemas), `server.py` (API), `cli.py`, `lit.py`
  (literature APIs), `local.py` (local sources: extraction, index, search), `export.py`,
  `static/` (the single-page UI, no build step)
- `hg`, `hg.cmd`: launchers that work without activating the environment
- `tests/`: smoke test (`python -m unittest discover tests`) and a sample fixture
- `data/`: your local database and Claude's working files for each round (git-ignored)
