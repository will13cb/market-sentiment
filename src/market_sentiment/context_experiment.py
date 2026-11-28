"""Context-sensitivity experiment: how much of an article do the agents need?

The same news article is measured by the same specialists (same prompts, model,
temperature and samples) under four inputs:

- `headline`: the headline only;
- `summary`: headline + the vendor's summary;
- `lead1500`: headline + the first 1,500 characters of the article;
- `full`: the full cleaned text, as the pipeline reads it (up to AGENT_TEXT_CHARS);
- `full_rerun`: the same full text again, through an independent set of samples (new
  sample numbers, so new calls rather than cached answers). This is the noise floor: how
  often a label changes when the input does not change at all.

Labels under each other input are compared with the full-text labels: agreement, Cohen's
kappa (quadratic-weighted for ordered labels), direction flips, tone difference and
relevance changes, with bootstrap intervals over articles, and the samples' own agreement
within each condition. Each shorter input is then judged by its *excess* disagreement over
the noise floor, with a paired bootstrap interval (ADR 0021 fixes this analysis plan).
Without hand labels this measures *sensitivity* (how much a label depends on context), not
which input is right. Variants are built in memory and never written into the corpus
archive.
"""

import random
from collections import Counter
from statistics import mean

from . import rules
from .models import Document

CONDITIONS = ("headline", "summary", "lead1500", "full", "full_rerun")
SHORTER = ("headline", "summary", "lead1500")
FEATURES = ("event", "fact", "crowd", "relevance")
LEAD_CHARS = 1500
COMPARED_FIELDS = {
    "event": ("event_type", "direction", "magnitude", "orientation"),
    "fact": ("claim_status", "hedging"),
    "crowd": ("emotion", "intensity", "sarcasm"),
    "relevance": ("relevance", "stance"),
}
# Labels with a natural order get a quadratic-weighted kappa as well (small vs large is a
# bigger disagreement than small vs medium).
ORDINAL = {
    "event.magnitude": ("small", "medium", "large"),
    "fact.hedging": ("none", "some", "heavy"),
    "crowd.intensity": ("low", "medium", "high"),
}
# Primary outcomes (ADR 0021); every other field and breakdown is exploratory.
PRIMARY = ("event.direction", "event.magnitude")


class OffsetSamples:
    """A base AgentModel whose sample numbers start at `offset`, so a second SampledModel
    over it makes new calls (sample numbers are part of the cache key) instead of
    replaying the first run's answers. Used for the `full_rerun` noise floor."""

    def __init__(self, base, offset: int):
        self.base, self.offset = base, offset
        self.name = f"{base.name}:offset-{offset}"

    def extract(self, feature, document, symbol, sample: int = 0):
        return self.base.extract(feature, document, symbol, sample=sample + self.offset)


def variants(document: Document, summary: str) -> dict[str, Document]:
    """The four inputs for one full-text article (the stored text is "headline\\n\\nbody")."""
    headline, _, body = document.text.partition("\n\n")
    texts = {
        "headline": headline.strip(),
        "summary": "\n\n".join(p for p in (headline.strip(), (summary or "").strip()) if p),
        "lead1500": f"{headline.strip()}\n\n{body[:LEAD_CHARS].strip()}",
        "full": document.text,
    }
    return {
        condition: document.model_copy(update={
            # Derived IDs keep cache entries apart; text_kind stays "full" so every condition
            # goes through the same news route and specialists.
            "document_id": document.document_id if condition == "full"
            else f"{document.document_id}#{condition}",
            "text": text, "text_kind": "full"})
        for condition, text in texts.items()
    }


def cohen_kappa(a: list, b: list) -> float | None:
    """Agreement beyond chance between two label lists (None if undefined)."""
    if not a or len(a) != len(b):
        return None
    observed = sum(x == y for x, y in zip(a, b)) / len(a)
    ca, cb = Counter(a), Counter(b)
    expected = sum(ca[k] * cb[k] for k in ca) / (len(a) ** 2)
    return None if expected == 1 else (observed - expected) / (1 - expected)


def weighted_kappa(a: list, b: list, levels: tuple) -> float | None:
    """Quadratic-weighted kappa for ordered labels (None if undefined or a label is
    outside `levels`)."""
    if not a or len(a) != len(b) or not set(a) | set(b) <= set(levels):
        return None
    index = {v: i for i, v in enumerate(levels)}
    k, n = len(levels), len(a)
    x, y = [index[v] for v in a], [index[v] for v in b]

    def w(i, j):
        return (i - j) ** 2 / (k - 1) ** 2

    observed = sum(w(i, j) for i, j in zip(x, y)) / n
    cx, cy = Counter(x), Counter(y)
    expected = sum(cx[i] * cy[j] * w(i, j) for i in cx for j in cy) / n**2
    return None if expected == 0 else 1 - observed / expected


def bootstrap(values: list[float], *, n: int = 1000, seed: int = 7) -> tuple[float, float] | None:
    """95% interval of the mean, resampling articles."""
    if not values:
        return None
    rng = random.Random(seed)
    means = sorted(mean(rng.choices(values, k=len(values))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def tone(labels: dict) -> float | None:
    event = labels.get("event")
    return None if not event else rules.tone(event["direction"], event["magnitude"])


def _same(a: dict, b: dict, feature: str, name: str) -> float | None:
    if feature not in a["labels"] or feature not in b["labels"]:
        return None
    return float(a["labels"][feature][name] == b["labels"][feature][name])


def _flip(a: dict, b: dict) -> float | None:
    if "event" not in a["labels"] or "event" not in b["labels"]:
        return None
    return float({a["labels"]["event"]["direction"], b["labels"]["event"]["direction"]}
                 == {"positive", "negative"})


def _tone_diff(a: dict, b: dict) -> float | None:
    x, y = tone(a["labels"]), tone(b["labels"])
    return None if x is None or y is None else abs(x - y)


def _summary(values: list[float]) -> dict:
    return {"mean": round(mean(values), 3) if values else None,
            "ci": [round(v, 3) for v in bootstrap(values)] if values else None,
            "n": len(values)}


def _excess(complete: dict, condition: str, measure, worse_is_higher: bool) -> dict | None:
    """Paired, per article: how much worse `condition` vs full is than full_rerun vs full.
    Positive means the shorter input changes labels more than rerunning the same input."""
    diffs = []
    for c in complete.values():
        if condition not in c or "full_rerun" not in c:
            continue
        got, floor = measure(c[condition], c["full"]), measure(c["full_rerun"], c["full"])
        if got is None or floor is None:
            continue
        diffs.append(got - floor if worse_is_higher else floor - got)
    return _summary(diffs) if diffs else None


def compare(rows: list[dict]) -> dict:
    """rows: {"article", "condition", "publisher", "length", "labels": {feature: {...}},
    "agreement": {"feature.field": share}}. Returns metrics per condition vs full, the
    noise floor (full_rerun vs full) and each shorter input's excess over it."""
    by_article: dict[str, dict[str, dict]] = {}
    for row in rows:
        by_article.setdefault(row["article"], {})[row["condition"]] = row
    complete = {a: c for a, c in by_article.items() if "full" in c}
    out = {"articles": len(complete), "primary": list(PRIMARY), "conditions": {}}
    for condition in CONDITIONS:
        pairs = [(c[condition], c["full"]) for c in complete.values() if condition in c]
        if not pairs:
            continue
        self_agreement = [mean(p[0]["agreement"].values()) for p in pairs if p[0]["agreement"]]
        result = {"pairs": len(pairs),
                  "self_agreement": round(mean(self_agreement), 3) if self_agreement else None}
        if condition == "full":  # compared with itself it would agree trivially
            out["conditions"][condition] = result
            continue
        fields = {}
        for feature, names in COMPARED_FIELDS.items():
            for name in names:
                key = f"{feature}.{name}"
                got = [(p[0]["labels"][feature][name], p[1]["labels"][feature][name])
                       for p in pairs if feature in p[0]["labels"] and feature in p[1]["labels"]]
                if not got:
                    continue
                same = [float(x == y) for x, y in got]
                a, b = map(list, zip(*got))
                k = cohen_kappa(a, b)
                field = {"agreement": round(mean(same), 3),
                         "agreement_ci": [round(v, 3) for v in bootstrap(same)],
                         "kappa": None if k is None else round(k, 3)}
                if key in ORDINAL:
                    wk = weighted_kappa(a, b, ORDINAL[key])
                    field["weighted_kappa"] = None if wk is None else round(wk, 3)
                if condition in SHORTER:
                    field["excess_disagreement"] = _excess(
                        complete, condition, lambda x, y, f=feature, n=name: _same(x, y, f, n),
                        worse_is_higher=False)
                fields[key] = field
        flips = [v for p in pairs if (v := _flip(*p)) is not None]
        diffs = [v for p in pairs if (v := _tone_diff(*p)) is not None]
        result |= {
            "fields": fields,
            "direction_flip_share": round(mean(flips), 3) if flips else None,
            "direction_flip_ci": [round(v, 3) for v in bootstrap(flips)] if flips else None,
            "mean_abs_tone_diff": round(mean(diffs), 3) if diffs else None,
            "mean_abs_tone_diff_ci": [round(v, 3) for v in bootstrap(diffs)] if diffs else None,
        }
        if condition in SHORTER:
            result["excess_direction_flips"] = _excess(complete, condition, _flip, True)
            result["excess_abs_tone_diff"] = _excess(complete, condition, _tone_diff, True)
        out["conditions"][condition] = result
    return out


def breakdown(rows: list[dict], key: str, field: str = "event.direction") -> dict:
    """Agreement of one field with full text, per condition, split by a row attribute."""
    feature, name = field.split(".")
    full = {r["article"]: r for r in rows if r["condition"] == "full"}
    out: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        f = full.get(r["article"])
        if r["condition"] == "full" or not f or feature not in r["labels"] \
                or feature not in f["labels"]:
            continue
        same = float(r["labels"][feature][name] == f["labels"][feature][name])
        out.setdefault(str(r[key]), {}).setdefault(r["condition"], []).append(same)
    return {group: {c: {"n": len(v), "agreement": round(mean(v), 3)} for c, v in conds.items()}
            for group, conds in sorted(out.items())}


def length_bucket(chars: int) -> str:
    return "short (<2k)" if chars < 2000 else "medium (2k-5k)" if chars < 5000 else "long (5k+)"
