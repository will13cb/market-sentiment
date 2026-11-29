"""Agent tools: point-in-time retrieval over the archive, and reading one document.

Search ranks documents by TF-IDF over their text. It only returns documents available at
or before the cutoff (`rules.available_at`), so an agent can never read the future, and
only those that name the stock. Results carry IDs, source, time and a short snippet;
`read` returns one document's agent excerpt (rules.agent_text).
"""

import math
import re
from collections import Counter
from datetime import datetime

from .. import rules
from ..models import Document

_TOKEN = re.compile(r"[a-z0-9$%.]+")
_NUMBER = re.compile(r"\$?\d[\d,]*(?:\.\d+)?\s?(?:%|percent|billion|million|bn|m)?", re.I)


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


_PART = re.compile(r":(?:prepared|qa|part)-\d+$|:ex-[\w.-]+$")


def source_group(document_id: str) -> str:
    """The call or filing a document belongs to: segments of one earnings call
    (`...:prepared-3`, `...:qa-2`) and the exhibits of one SEC filing (`sec:<acc>:ex-99-1`)
    are one source, so one cannot independently confirm another."""
    return _PART.sub("", document_id)


class ArchiveTools:
    def __init__(self, documents: list[Document], symbol: str, as_of: datetime,
                 window_hours: int | None = None, official_any_age: bool = False):
        """`window_hours` limits how far back documents go. With `official_any_age`, official
        documents (filings, call transcripts) are visible from anything up to the cutoff:
        a claim made today is often checked against a filing from weeks ago."""
        start = None if window_hours is None else as_of.timestamp() - window_hours * 3600
        self.docs = {
            d.document_id: d for d in documents
            if symbol in d.symbols and rules.available_at(d) <= as_of
            and (start is None or rules.available_at(d).timestamp() > start
                 or (official_any_age and d.source_type in {"filing", "transcript"}))
        }
        self.symbol, self.as_of = symbol, as_of
        self._tf = {i: Counter(tokens(d.text)) for i, d in self.docs.items()}
        df = Counter(t for tf in self._tf.values() for t in tf)
        n = max(1, len(self.docs))
        self._idf = {t: math.log((n + 1) / (c + 0.5)) for t, c in df.items()}
        self.read_ids: set[str] = set()
        self.exclude_groups: set[str] = set()  # sources `find` leaves out (a claim's own)

    def search(self, query: str, limit: int = 5) -> list[dict]:
        terms = tokens(query)
        scored = []
        for doc_id, tf in self._tf.items():
            length = sum(tf.values()) or 1
            score = sum(tf[t] / length * self._idf.get(t, 0) for t in terms)
            if score > 0:
                scored.append((score, doc_id))
        out = []
        for score, doc_id in sorted(scored, key=lambda x: (-x[0], x[1]))[:limit]:
            d = self.docs[doc_id]
            out.append({"document_id": doc_id, "source": d.source, "source_type": d.source_type,
                        "available_at": rules.available_at(d).isoformat(),
                        "text_kind": d.text_kind,
                        "snippet": " ".join(d.text.split())[:240]})
        return out

    def read(self, document_id: str) -> dict:
        d = self.docs.get(document_id)
        if d is None:
            return {"error": f"unknown or not yet available document: {document_id}"}
        self.read_ids.add(document_id)
        return {"document_id": document_id, "source": d.source, "source_type": d.source_type,
                "text_kind": d.text_kind, "text": rules.agent_text(d.text, 4000)}

    def text(self, document_id: str) -> str | None:
        d = self.docs.get(document_id)
        return None if d is None else rules.agent_text(d.text)

    FIND_LIMIT = 8  # sentences per find call (the owner's choice), newest documents first

    def find(self, text: str) -> list[dict]:
        """Sentences in official documents (filings, call transcripts, as visible to these
        tools) that match `text`. If it contains numbers, each number is matched in its
        written forms ("114.5" finds "$114.5 billion") and other words are ignored, up to
        FIND_LIMIT sentences per number; otherwise it is a phrase, up to FIND_LIMIT. Each
        hit is quotable as is, and its document counts as read. Documents from
        `exclude_groups` (the claims' own calls and filings) are left out."""
        query = " ".join(str(text).split())
        numbers = list(dict.fromkeys(numbers_in(query)))
        targets = [(n, lambda s, n=n: value_in(n, s)) for n in numbers] or \
            [(query, lambda s: query.lower() in s.lower())]
        ordered = sorted(((i, d) for i, d in self.docs.items()
                          if d.source_type in {"filing", "transcript"}
                          and source_group(i) not in self.exclude_groups),
                         key=lambda kv: (rules.available_at(kv[1]), kv[0]), reverse=True)
        hits = []
        for target, matches in targets:
            count = 0
            for doc_id, d in ordered:
                for sentence in re.split(r"(?<=[.!?])\s+",
                                         " ".join(rules.agent_text(d.text).split())):
                    if count < self.FIND_LIMIT and matches(sentence):
                        hits.append({"match": target, "document_id": doc_id, "source": d.source,
                                     "available_at": rules.available_at(d).date().isoformat(),
                                     "sentence": sentence[:300]})
                        self.read_ids.add(doc_id)
                        count += 1
        return hits

    def official_listing(self) -> list[dict]:
        """Every official document the tools can see (filings and call transcripts up to the
        cutoff), newest first, with its id, source and availability date."""
        rows = [(rules.available_at(d), i, d) for i, d in self.docs.items()
                if d.source_type in {"filing", "transcript"}]
        return [{"document_id": i, "source": d.source, "source_type": d.source_type,
                 "available_at": at.date().isoformat()}
                for at, i, d in sorted(rows, key=lambda r: (r[0], r[1]), reverse=True)]

    def is_official(self, document_id: str) -> bool:
        d = self.docs.get(document_id)
        return d is not None and d.source_type in {"filing", "transcript"}


def numbers_in(text: str) -> list[float]:
    """Numeric values written in a text (commas removed), for code-level claim checks."""
    out = []
    for match in _NUMBER.finditer(text):
        digits = re.sub(r"[^\d.]", "", match.group(0).split()[0].replace(",", ""))
        try:
            out.append(float(digits.rstrip(".")))
        except ValueError:
            continue
    return out


def value_in(value: float, text: str) -> bool:
    """Whether a claimed value appears in a quote (to 3 significant digits)."""
    def close(a: float, b: float) -> bool:
        return abs(a - b) <= max(1e-9, 0.005 * max(abs(a), abs(b)))

    return any(close(value, n) for n in numbers_in(text))
