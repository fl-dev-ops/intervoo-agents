"""Look-up tool over a coach's own documents (first use: Prathosh's handwritten class notes, transcribed page by page).

The pages ship with the agent as data/notes/<name>.json: a list of {doc, title, page, text}. A profile turns the tool on
with "notes": "<name>" in config/agents.json. Search is plain BM25 over words and LaTeX command names, so it needs no
outside service, and the tool returns the best pages word for word with their page numbers so the twin can quote them.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

from livekit.agents import function_tool

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "notes"
TOP_K = 3
MAX_CHARS_PER_PAGE = 2500
MAX_PAGES = 9
_TOKEN = re.compile(r"[a-z0-9]+")

DESCRIPTIONS = {
    "prathosh": (
        "Read Prathosh's own handwritten class notes: 'math-ml' (Mathematical Foundations of ML) and 'genai-iitm' "
        "(Deep Generative Models, GenAI IITM). Pass the key terms of the question as query, and the pages you picked "
        "from NOTES CONTENTS as pages (for example ['genai-iitm:84', 'math-ml:49']). Returns those pages, the pages "
        "either side of them and the best keyword matches, word for word, with document and page number."
    ),
    "douglas-hannah": (
        "Read Douglas Hannah's own words: his MBA lecture videos, 'e1' (Entrepreneurship I: Laying the Foundation) and "
        "'e2' (Entrepreneurship II: Preparing for Launch), and 'about' (his talks, interview, LinkedIn posts, CV and class "
        "handouts), split into pages. Pass the key terms of the question as query, and the pages you picked from COURSE "
        "CONTENTS as pages (for example ['e1:80', 'about:60']). Returns those pages, the pages either side of them and "
        "the best keyword matches, with the source title and page number."
    ),
    "werner-hess": (
        "Read Werner Hess's written work: 'playbooks' (The Catalyst Coach Playbook and The Relationship Centered Selling "
        "Playbook), 'books' (The A-Z of Sales Success, The Science of Selling chapter 4), 'papers' (his papers on sales "
        "effectiveness) and 'carpedia' (his firm Carpedia's workshops, case studies and white papers), split into pages. "
        "Pass the key terms of the question as query, and the pages you picked from CONTENTS as pages (for example "
        "['books:45', 'playbooks:2']). Returns those pages, the pages either side of them and the best keyword matches, "
        "with the source title and page number."
    ),
}


def _tokens(text: str) -> list[str]:
    # \theta -> theta, x_{t-1} -> x t 1; keeps formulas searchable by the names people say out loud
    return _TOKEN.findall(text.lower().replace("\\", " "))


class NotesIndex:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self.pages = pages
        self.docs = [Counter(_tokens(f"{p.get('title', '')} {p.get('text', '')}")) for p in pages]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 1.0
        df: Counter[str] = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(pages)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def search(self, query: str, k: int = TOP_K, doc: str = "") -> list[dict[str, Any]]:
        q = [t for t in _tokens(query) if t in self.idf]
        if not q:
            return []
        k1, b = 1.4, 0.75
        scored = []
        for i, d in enumerate(self.docs):
            if doc and self.pages[i]["doc"] != doc:
                continue
            s = 0.0
            for t in q:
                f = d.get(t, 0)
                if f:
                    s += self.idf[t] * f * (k1 + 1) / (f + k1 * (1 - b + b * self.lens[i] / self.avg))
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        return [self.pages[i] for _, i in scored[:k]]


@lru_cache(maxsize=8)
def load_index(name: str) -> NotesIndex:
    path = DATA_DIR / f"{name}.json"
    pages = json.loads(path.read_text(encoding="utf-8"))
    logger.info("notes_loaded name=%s pages=%d", name, len(pages))
    return NotesIndex(pages)


def build_notes_tools(name: str) -> list[Any]:
    index = load_index(name)

    @function_tool(name="look_up_notes", description=DESCRIPTIONS.get(name, DESCRIPTIONS["prathosh"]))
    async def look_up_notes(query: str = "", pages: list[str] | None = None) -> dict[str, object]:
        wanted: list[tuple[str, int]] = []
        for ref in pages or []:
            doc, _, num = str(ref).replace(" ", "").partition(":")
            if num.isdigit():
                for n in (int(num), int(num) - 1, int(num) + 1):
                    if (doc, n) not in wanted:
                        wanted.append((doc, n))
        by_key = {(p["doc"], p["page"]): p for p in index.pages}
        hits = [by_key[k] for k in wanted if k in by_key]
        for h in index.search(query) if query else []:
            if h not in hits:
                hits.append(h)
        hits = hits[:MAX_PAGES]
        logger.info("notes_lookup query=%r pages=%s returned=%s", query[:120], pages, [(h["doc"], h["page"]) for h in hits])
        if not hits:
            return {"found": False, "note": "No page in the notes matches. Say it isn't in these notes; do not answer from memory as if it were."}
        return {
            "found": True,
            "pages": [
                {"document": h["title"], "ref": f"{h['doc']}:{h['page']}", "page": h["page"], "text": h["text"][:MAX_CHARS_PER_PAGE]}
                for h in hits
            ],
        }

    return [look_up_notes]
