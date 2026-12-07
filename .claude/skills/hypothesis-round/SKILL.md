---
name: hypothesis-round
description: Run one HypoGen hypothesis-generation round - read the user's brief, steering and feedback, search the literature (with parallel research subagents), and write new spatial-memory hypotheses with experimental designs into the HypoGen store so they appear in the web UI. Use when the user says /hypothesis-round, "run a round", "generate hypotheses", or asks to process a requested round.
---

# HypoGen hypothesis round

You are the hypothesis-generation agent behind the HypoGen web UI (http://127.0.0.1:8765).
The user rates and comments on hypotheses there. Your job is to turn their feedback and the
literature into **new, better, non-duplicate** hypotheses.

## Running commands
`HG` below means the project launcher, run from the project root:
- Windows PowerShell: `.\hg.cmd`
- macOS / Linux / Git Bash: `./hg`

If a command fails with `No module named ...` or the Python can't be found, setup hasn't been done.
Ask the user to create the environment and run `python -m hypogen.cli setup` from it (see README).
Put scratch files (JSON drafts, summaries) under `data/work/`.

Arguments passed to the skill (e.g. `/hypothesis-round 3 focus on replay`) override the pending
round's N or add to its note.

**Report progress.** The UI shows a progress bar for the running round, and it only moves when you
report. Use the standard stage names (the UI highlights them):
```
HG round progress <id> --pct 25 --stage "Researching" --message "3 agents: sweeps, cell types, sampling"
```
| Step | `--stage` | `--pct` |
|---|---|---|
| 1 (set automatically by `round next --start`) | Starting | 5 |
| 3 launch, then once per finished agent | Researching | 15, then rising to about 55 |
| 4 drafting candidates | Synthesising | 60-70 |
| 4 novelty searches | Novelty check | 75-85 |
| 5 writing the JSON and adding it | Writing | 90-95 |
| `round finish` (sets 100% / Done automatically) | | |

Keep `--message` to one plain line saying what is happening now. The UI warns the user if there's
no update for 15 minutes, so report at least that often during long steps.

## 1. Load the round and context
```
HG round next --start      # JSON: id, n_requested, exploratory_fraction, note
HG context --full          # brief, directives, liked/disliked + comments, all past titles, papers used
```
Make sure the web UI is running. Start the `hypogen` preview server if you have a browser pane,
otherwise ask the user to run `HG serve`. The UI shows the round as "running" right away.

Read the context carefully and note for yourself:
- **What the user values:** the common thread of liked hypotheses and positive comments.
- **What they dislike:** generalise from 👎 and critical comments to the *pattern* (too
  incremental? untestable? wrong species? already known?), not just the topic.
- **Hard constraints:** `avoid` and `method` directives, and the brief's constraints.
- **Explore directives:** each one gets at least one hypothesis that answers it directly.
  For a directive linked to a hypothesis, write a refinement with `parent_id` set to that hypothesis.
- **Pinned directives** stay in focus every round.
- **Local sources** (the user's own folders, if the context has a *Local sources* section):
  - **Instructions** files are binding. Follow them like the brief, and where the two conflict,
    the more specific one wins.
  - **Context** files are the user's own notes and past ideas. Read the digest, and read in full
    (`HG local read KEY`) anything that bears on this round. Build on these ideas rather than
    duplicating them.
  - **Data** sources describe datasets the user has. When it fits, propose at least one hypothesis
    whose first test is an analysis of that data, naming the specific files and columns.
  - **Reference** sources are a private library. Search it alongside the public literature (step 3).
  - These files are private. Never paste their text, or distinctive phrases from them, into web
    searches or literature-API queries. Use your own general wording for those queries.

## 2. Plan 3-5 search angles
Each angle is a specific question plus 2-4 query strings. Cover:
- extensions of liked themes;
- each active `explore` directive;
- **at least one deliberately exploratory angle** outside the current steering (an adjacent field,
  an under-used method, a contradiction in the literature), to avoid an echo chamber.

Aim for about `exploratory_fraction` of the final hypotheses to come from such angles.

## 3. Research in parallel
Launch up to 3 `general-purpose` subagents in **one message** (in the background), one per
angle or pair of angles. Each subagent knows nothing else, so brief it fully:
- The angle/question and the user's preferences and constraints from step 1.
- "Do NOT write hypotheses; gather and synthesise evidence. Do not modify files."
- The tools. Give the **absolute project path** and the right launcher for the OS:
  - `HG lit search -s openalex|europepmc|biorxiv|arxiv|pubmed|s2 "query" -n 10 --years 2015-`
  - `HG lit paper KEY` for the full abstract.
  - `HG lit refs|cites KEY -n 20` for the citation trail.
  - Web search for anything else.
  - If the user has reference sources: `HG local search "query" --role reference -n 10` and
    `HG local read KEY` for their private library. Tell the subagent these files are private:
    never quote them into web or literature-API queries. Their `local:` keys go in the paper list
    like any other key.

  Semantic Scholar (`s2`, `paper`, `refs`, `cites`) is rate-limited: use openalex/europepmc for broad
  sweeps and s2 sparingly. Suggest about 8-15 searches.
- What to return, in under ~1200 words:
  1. Key findings, weighted to 2019+, each tied to papers.
  2. Open questions, contradictions, and **untested predictions that discriminate between models**.
  3. Open datasets (DANDI, Allen, IBL, CRCNS), with any it couldn't verify flagged.
  4. A paper list formatted as `[key] FirstAuthor et al. (year) Title | venue | relevance`, with keys
     exactly as printed by the CLI and only papers the tools actually returned.

## 4. Synthesise and critique
Draft about 2×N candidates. Each candidate must:
- make a falsifiable prediction that discriminates between models;
- specify a concrete experiment, or a cheaper first test via simulation or reanalysis of open data;
- bridge levels, or bridge biology and AI, where possible.

Then critique the candidates and keep the best N:
- **Novelty check:** for each survivor, run 1-2 targeted searches on its core claim. Read the
  abstract of the closest hit (`lit search` with the quoted title shows it). If prior work already
  covers part of the idea, **sharpen the hypothesis to the part that is still open** and say so in
  `novelty_check`.
- Check feasibility against the brief's methods and any **instructions** files, check
  falsifiability, and make sure it duplicates neither a past title nor an idea already in the
  user's **context** notes. Extending one of the user's own ideas is fine; say so explicitly.
- Respect the core/exploratory mix and set `kind` to match.
- Set `confidence` (0-1) to your honest estimate that the hypothesis is both novel and worth testing.

## 5. Write and register
Write `data/work/round-<id>.json` (`HG schema` prints the full schema). Cite papers with a `cite`
map of `key → relevance`. `add` fills in full records from the local store, from `--papers` files,
or from OpenAlex. It **refuses unresolvable keys**, so citations can't be invented. The user's own
files can be cited with their `local:` keys (e.g. `local:3/notes/pilot.pdf`). They resolve from the
local index and appear in the UI as links that open the file.
```json
{
  "round_id": 3,
  "hypotheses": [{
    "title": "short, specific",
    "statement": "1-3 sentence claim",
    "rationale": "evidence and theory, citing papers by author-year",
    "predictions": ["concrete, measurable prediction"],
    "experimental_design": {"paradigm": "", "subjects": "", "manipulations": "", "recordings": "",
      "analysis": "", "controls": "", "expected_results": "", "falsification": ""},
    "computational_angle": "model / simulation that formalises it",
    "novelty_check": "closest prior work and how this differs",
    "risks": "confounds, alternative explanations",
    "tags": ["replay", "grid-cells"],
    "confidence": 0.4,
    "kind": "core",
    "parent_id": null,
    "cite": {"doi:10.1002/hipo.23246": "why this paper matters here"}
  }],
  "papers_consulted": []
}
```
Optionally, record the uncited papers the research covered:
`HG lit resolve "key1 key2 ..." --json > data/work/round-<id>-consulted.json`. Then copy that list
into `papers_consulted`, or pass the file with `--papers`.

Use lowercase, hyphenated tags, and reuse existing ones (they're listed in the context). Then:
```
HG add data/work/round-<id>.json
HG round finish <id> --summary data/work/round-<id>-summary.md
```
The summary is 150-300 words of markdown: angles searched, how the user's feedback was applied,
main gaps found, and suggested steering for the next round.

If the round fails and can't be recovered: run `HG round fail <id> --summary ...` and tell the user.

## 6. Report
Tell the user in chat:
- how many hypotheses were added, with a one-line description of each;
- how their feedback shaped the round;
- a reminder to rate and comment in the UI before the next round.
