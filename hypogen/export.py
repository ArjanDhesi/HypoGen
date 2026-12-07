"""Markdown rendering of hypotheses (used by the export endpoint and the agent CLI)."""
from __future__ import annotations

DESIGN_LABELS = [
    ("paradigm", "Paradigm"), ("subjects", "Subjects / model"), ("manipulations", "Manipulations"),
    ("recordings", "Recordings"), ("analysis", "Analysis"), ("controls", "Controls"),
    ("expected_results", "Expected results"), ("falsification", "Falsified if"),
]


def cite_str(p: dict) -> str:
    if p.get("source") == "local":
        s = f"Your file: {p.get('title', '')} [{p.get('key', '')}]"
        return s + (f" — {p['relevance']}" if p.get("relevance") else "")
    authors = p.get("authors") or []
    first = authors[0].split()[-1] if authors else "Anon"
    etal = " et al." if len(authors) > 1 else ""
    year = p.get("year") or "n.d."
    link = p.get("url") or (f"https://doi.org/{p['doi']}" if p.get("doi") else "")
    s = f"{first}{etal} ({year}). {p.get('title', '')}"
    if link:
        s += f" <{link}>"
    if p.get("relevance"):
        s += f" — {p['relevance']}"
    return s


def feedback_md(h: dict) -> list[str]:
    out = []
    for f in h.get("feedback", []):
        r = {1: "👍", -1: "👎"}.get(f.get("rating"), "")
        txt = f.get("text") or "(no comment)"
        out.append(f"- {r} {txt}".rstrip())
    return out


def hypothesis_md(h: dict, full: bool = True) -> str:
    head = f"### #{h['id']} {h['title']}  \n*{h['kind']} · status: {h['status']}"
    if h.get("tags"):
        head += " · tags: " + ", ".join(h["tags"])
    if h.get("parent_id"):
        head += f" · refines #{h['parent_id']}"
    head += "*"
    lines = [head, "", f"**Hypothesis.** {h['statement']}"]
    if full:
        if h.get("rationale"):
            lines += ["", f"**Rationale.** {h['rationale']}"]
        if h.get("predictions"):
            lines += ["", "**Predictions.**"] + [f"- {p}" for p in h["predictions"]]
        d = h.get("experimental_design") or {}
        design = [f"- *{label}:* {d[k]}" for k, label in DESIGN_LABELS if d.get(k)]
        if design:
            lines += ["", "**Experimental design.**"] + design
        for key, label in (("computational_angle", "Computational angle"),
                           ("novelty_check", "Novelty check"), ("risks", "Risks")):
            if h.get(key):
                lines += ["", f"**{label}.** {h[key]}"]
        if h.get("citations"):
            lines += ["", "**References.**"] + [f"- {cite_str(p)}" for p in h["citations"]]
    fb = feedback_md(h)
    if fb:
        lines += ["", "**User feedback.**"] + fb
    return "\n".join(lines)


def to_markdown(hyps: list[dict], rounds: list[dict]) -> str:
    out = ["# HypoGen export", ""]
    by_round: dict = {}
    for h in hyps:
        by_round.setdefault(h.get("round_id"), []).append(h)
    rinfo = {r["id"]: r for r in rounds}
    for rid in sorted(by_round, key=lambda x: -(x or 0)):
        r = rinfo.get(rid)
        out.append(f"## Round {rid}" if rid else "## Unassigned")
        if r and r.get("note"):
            out.append(f"*Request note:* {r['note']}")
        if r and r.get("agent_summary"):
            out += ["", r["agent_summary"]]
        out.append("")
        for h in by_round[rid]:
            out += [hypothesis_md(h), ""]
    return "\n".join(out)
