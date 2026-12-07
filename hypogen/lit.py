"""Literature search clients. All free, keyless APIs; results normalised to `Paper`.

Sources
  s2         Semantic Scholar Graph API (set S2_API_KEY for higher rate limits)
  openalex   OpenAlex works search
  arxiv      arXiv Atom API (optionally restricted to categories, e.g. q-bio.NC)
  europepmc  Europe PMC (journals + preprints)
  biorxiv    bioRxiv preprints via Europe PMC's preprint index
  pubmed     NCBI E-utilities (esearch + efetch)
"""
from __future__ import annotations

import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from typing import Optional

import httpx

from .models import Paper

UA = "HypoGen/0.1 (local research assistant)"
TIMEOUT = 30.0
S2 = "https://api.semanticscholar.org/graph/v1"
S2_FIELDS = "title,authors,year,venue,abstract,externalIds,url,citationCount"

_client: Optional[httpx.Client] = None


def client() -> httpx.Client:
    global _client
    if _client is None:
        headers = {"User-Agent": UA}
        if os.environ.get("S2_API_KEY"):
            headers["x-api-key"] = os.environ["S2_API_KEY"]
        _client = httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=True)
    return _client


def _get(url: str, params: Optional[dict] = None, retries: int = 4) -> httpx.Response:
    delay = 2.0
    for attempt in range(retries + 1):
        r = client().get(url, params=params)
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            time.sleep(float(r.headers.get("Retry-After", delay)))
            delay *= 2
            continue
        r.raise_for_status()
        return r
    raise RuntimeError("unreachable")


def _years(years: str) -> tuple[Optional[int], Optional[int]]:
    """'2018-' -> (2018, None); '2015-2020' -> (2015, 2020); '2020' -> (2020, 2020)."""
    if not years:
        return None, None
    m = re.fullmatch(r"(\d{4})?\s*(-)?\s*(\d{4})?", years.strip())
    if not m:
        raise ValueError(f"Bad --years value: {years!r}")
    a, dash, b = m.groups()
    lo = int(a) if a else None
    hi = int(b) if b else (None if dash else lo)
    return lo, hi


# ---------------------------------------------------------------- Semantic Scholar
def _s2_paper(d: dict) -> Paper:
    ext = d.get("externalIds") or {}
    doi = ext.get("DOI")
    key = f"doi:{doi.lower()}" if doi else (f"arxiv:{ext['ArXiv']}" if ext.get("ArXiv") else f"s2:{d.get('paperId')}")
    return Paper(key=key, doi=doi, title=d.get("title") or "(untitled)",
                 authors=[a.get("name", "") for a in d.get("authors") or []],
                 year=d.get("year"), venue=d.get("venue") or None, abstract=d.get("abstract"),
                 url=d.get("url"), source="s2", cited_by=d.get("citationCount"))


def s2_search(query: str, n: int = 10, years: str = "") -> list[Paper]:
    params = {"query": query, "limit": min(n, 100), "fields": S2_FIELDS}
    if years:
        params["year"] = years
    data = _get(f"{S2}/paper/search", params).json()
    return [_s2_paper(d) for d in data.get("data") or []]


def _s2_id(pid: str) -> str:
    pid = pid.strip()
    if pid.lower().startswith("doi:"):
        return "DOI:" + pid[4:]
    if pid.lower().startswith("arxiv:"):
        return "ARXIV:" + pid[6:]
    if pid.lower().startswith("s2:"):
        return pid[3:]
    if pid.startswith("10."):
        return "DOI:" + pid
    return pid


def s2_paper(pid: str) -> Paper:
    return _s2_paper(_get(f"{S2}/paper/{_s2_id(pid)}", {"fields": S2_FIELDS}).json())


def s2_links(pid: str, direction: str = "references", n: int = 30) -> list[Paper]:
    """direction: 'references' (what it cites) or 'citations' (who cites it)."""
    data = _get(f"{S2}/paper/{_s2_id(pid)}/{direction}",
                {"fields": S2_FIELDS, "limit": min(n, 1000)}).json()
    node = "citedPaper" if direction == "references" else "citingPaper"
    out = [_s2_paper(d[node]) for d in data.get("data") or [] if d.get(node) and d[node].get("title")]
    return out


# ---------------------------------------------------------------- OpenAlex
def _oa_abstract(inv: Optional[dict]) -> Optional[str]:
    if not inv:
        return None
    pos = sorted((i, w) for w, idx in inv.items() for i in idx)
    return " ".join(w for _, w in pos)


def openalex_search(query: str, n: int = 10, years: str = "") -> list[Paper]:
    params = {"search": query, "per-page": min(n, 200)}
    lo, hi = _years(years)
    filt = []
    if lo:
        filt.append(f"from_publication_date:{lo}-01-01")
    if hi:
        filt.append(f"to_publication_date:{hi}-12-31")
    if filt:
        params["filter"] = ",".join(filt)
    return _oa_papers(_get("https://api.openalex.org/works", params).json())


def resolve(keys: list[str]) -> list[Paper]:
    """Full records for paper keys (doi:..., arxiv:..., openalex:W...) via OpenAlex, batched.

    Returned papers keep the caller's key so citations stay consistent with search output.
    """
    dois, oa_ids, back = [], [], {}
    for k in keys:
        k = k.strip()
        low = k.lower()
        if low.startswith("doi:") or low.startswith("10."):
            d = low.removeprefix("doi:")
            dois.append(d)
            back[("doi", d)] = k
        elif low.startswith("arxiv:"):
            d = "10.48550/arxiv." + low.removeprefix("arxiv:")
            dois.append(d)
            back[("doi", d)] = k
        elif low.startswith("openalex:"):
            w = k.split(":", 1)[1]
            oa_ids.append(w)
            back[("oa", w.upper())] = k
    out: list[Paper] = []
    for field, vals in (("doi", dois), ("openalex_id", oa_ids)):
        for i in range(0, len(vals), 50):
            chunk = vals[i:i + 50]
            data = _get("https://api.openalex.org/works",
                        {"filter": f"{field}:" + "|".join(chunk), "per-page": 50}).json()
            for p, w in zip(_oa_papers(data), data.get("results") or []):
                wid = w["id"].rsplit("/", 1)[-1].upper()
                d = (w.get("doi") or "").lower().removeprefix("https://doi.org/")
                p.key = back.get(("doi", d)) or back.get(("oa", wid)) or p.key
                out.append(p)
    found = {p.key for p in out}
    missing = [k for k in keys if k.strip() not in found]
    if missing:
        print("# not resolved: " + ", ".join(missing), file=sys.stderr)
    return out


def _oa_papers(data: dict) -> list[Paper]:
    out = []
    for w in data.get("results") or []:
        doi = (w.get("doi") or "").removeprefix("https://doi.org/") or None
        src = ((w.get("primary_location") or {}).get("source") or {}).get("display_name")
        out.append(Paper(key=f"doi:{doi.lower()}" if doi else f"openalex:{w['id'].rsplit('/', 1)[-1]}",
                         doi=doi, title=w.get("title") or "(untitled)",
                         authors=[a["author"]["display_name"] for a in w.get("authorships") or []],
                         year=w.get("publication_year"), venue=src, cited_by=w.get("cited_by_count"),
                         abstract=_oa_abstract(w.get("abstract_inverted_index")),
                         url=w.get("doi") or w.get("id"), source="openalex"))
    return out


# ---------------------------------------------------------------- arXiv
ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def arxiv_search(query: str, n: int = 10, years: str = "", cats: str = "") -> list[Paper]:
    terms = re.findall(r'"[^"]+"|\S+', query)
    q = " AND ".join(f"all:{t}" for t in terms)
    if cats:
        q = f"({q}) AND (" + " OR ".join(f"cat:{c.strip()}" for c in cats.split(",")) + ")"
    lo, hi = _years(years)
    if lo or hi:
        q += f" AND submittedDate:[{lo or 1990}01010000 TO {hi or 2100}12312359]"
    r = _get("https://export.arxiv.org/api/query",
             {"search_query": q, "max_results": n, "sortBy": "relevance"})
    root = ET.fromstring(r.text)
    out = []
    for e in root.findall("a:entry", ATOM):
        aid = e.findtext("a:id", "", ATOM).rsplit("/abs/", 1)[-1]
        aid_nov = re.sub(r"v\d+$", "", aid)
        doi = e.findtext("arxiv:doi", None, ATOM)
        cat = e.find("arxiv:primary_category", ATOM)
        out.append(Paper(key=f"arxiv:{aid_nov}", doi=doi,
                         title=" ".join(e.findtext("a:title", "", ATOM).split()),
                         authors=[a.findtext("a:name", "", ATOM) for a in e.findall("a:author", ATOM)],
                         year=int(e.findtext("a:published", "0000", ATOM)[:4]),
                         venue="arXiv " + (cat.get("term") if cat is not None else ""),
                         abstract=" ".join(e.findtext("a:summary", "", ATOM).split()),
                         url=f"https://arxiv.org/abs/{aid_nov}", source="arxiv"))
    return out


# ---------------------------------------------------------------- Europe PMC / bioRxiv
def europepmc_search(query: str, n: int = 10, years: str = "", preprints_only: bool = False,
                     biorxiv_only: bool = False) -> list[Paper]:
    q = f"({query})"
    lo, hi = _years(years)
    if lo or hi:
        q += f" AND (PUB_YEAR:[{lo or 1900} TO {hi or 2100}])"
    if biorxiv_only:
        q += ' AND (SRC:PPR) AND (PUBLISHER:"bioRxiv")'
    elif preprints_only:
        q += " AND (SRC:PPR)"
    data = _get("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                {"query": q, "format": "json", "resultType": "core", "pageSize": min(n, 100)}).json()
    out = []
    for d in (data.get("resultList") or {}).get("result") or []:
        doi = d.get("doi")
        authors = [a.get("fullName", "") for a in (d.get("authorList") or {}).get("author", [])]
        venue = ((d.get("journalInfo") or {}).get("journal") or {}).get("title") \
            or (d.get("bookOrReportDetails") or {}).get("publisher") or d.get("source")
        url = f"https://doi.org/{doi}" if doi else f"https://europepmc.org/article/{d.get('source')}/{d.get('id')}"
        out.append(Paper(key=f"doi:{doi.lower()}" if doi else f"epmc:{d.get('source')}:{d.get('id')}",
                         doi=doi, title=(d.get("title") or "(untitled)").rstrip("."), authors=authors,
                         year=int(d["pubYear"]) if d.get("pubYear") else None, venue=venue,
                         cited_by=d.get("citedByCount"),
                         abstract=re.sub(r"<[^>]+>", "", d.get("abstractText") or "") or None,
                         url=url, source="biorxiv" if biorxiv_only else "europepmc"))
    return out


# ---------------------------------------------------------------- PubMed
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def pubmed_search(query: str, n: int = 10, years: str = "") -> list[Paper]:
    params = {"db": "pubmed", "term": query, "retmax": n, "retmode": "json", "sort": "relevance"}
    lo, hi = _years(years)
    if lo or hi:
        params.update(datetype="pdat", mindate=str(lo or 1900), maxdate=str(hi or 2100))
    ids = _get(f"{EUTILS}/esearch.fcgi", params).json()["esearchresult"]["idlist"]
    if not ids:
        return []
    root = ET.fromstring(_get(f"{EUTILS}/efetch.fcgi",
                              {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"}).text)
    out = []
    for art in root.findall(".//PubmedArticle"):
        pmid = art.findtext(".//PMID")
        title = "".join(art.find(".//ArticleTitle").itertext()) if art.find(".//ArticleTitle") is not None else ""
        abstract = " ".join("".join(x.itertext()) for x in art.findall(".//Abstract/AbstractText"))
        authors = [f"{a.findtext('ForeName', '')} {a.findtext('LastName', '')}".strip()
                   for a in art.findall(".//AuthorList/Author") if a.findtext("LastName")]
        year = art.findtext(".//JournalIssue/PubDate/Year") or (art.findtext(".//JournalIssue/PubDate/MedlineDate") or "")[:4]
        # Only the article's own ids: references carry ArticleIdLists too.
        doi = next((el.text for el in art.findall("./PubmedData/ArticleIdList/ArticleId")
                    if el.get("IdType") == "doi"), None)             or next((el.text for el in art.findall(".//Article/ELocationID")
                     if el.get("EIdType") == "doi"), None)
        out.append(Paper(key=f"doi:{doi.lower()}" if doi else f"pmid:{pmid}", doi=doi,
                         title=title.rstrip(".") or "(untitled)", authors=authors,
                         year=int(year) if year and year.isdigit() else None,
                         venue=art.findtext(".//Journal/Title"), abstract=abstract or None,
                         url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", source="pubmed"))
    return out


SOURCES = {
    "s2": s2_search,
    "openalex": openalex_search,
    "arxiv": arxiv_search,
    "europepmc": europepmc_search,
    "biorxiv": lambda q, n=10, years="": europepmc_search(q, n, years, biorxiv_only=True),
    "preprints": lambda q, n=10, years="": europepmc_search(q, n, years, preprints_only=True),
    "pubmed": pubmed_search,
}


def search(source: str, query: str, n: int = 10, years: str = "", cats: str = "") -> list[Paper]:
    if source == "arxiv":
        return arxiv_search(query, n, years, cats)
    if source not in SOURCES:
        raise ValueError(f"Unknown source {source!r}; choose from {', '.join(SOURCES)}")
    return SOURCES[source](query, n, years)
