"""Ablation: is the specialist decomposition worth its cost?

Compares, per label field, against hand labels (eval/README.md format):

- `specialists`: the pipeline as built (one call per feature, `--samples` each);
- `combined`: one call per document returning every field at once (same model, samples,
  temperature, cache and quote check);
- `lm`: the Loughran–McDonald finance sentiment word lists (direction only), from a CSV you
  download yourself (the dictionary is free for academic use and is never committed);
- `finbert`: ProsusAI/finbert (direction only), if `transformers` is installed.

Reports accuracy and macro-F1 per field, and LLM calls and cost per document. It needs
hand labels: without them it has nothing to measure and refuses to run.
"""

import csv
import json
import re
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .prompts import _RULES, FEATURE_FIELDS, SOURCE_GUIDANCE
from .rules import agent_text, route
from .schemas import CrowdFeatures, EventFeatures, FactFeatures, RelevanceFeatures

FIELDS = {
    "event": ("event_type", "direction", "magnitude", "orientation"),
    "fact": ("claim_status", "hedging"),
    "crowd": ("emotion", "intensity", "sarcasm"),
    "relevance": ("relevance", "stance"),
}


class CombinedFeatures(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: EventFeatures
    fact: FactFeatures
    crowd: CrowdFeatures
    relevance: RelevanceFeatures


def combined_prompt(document, symbol: str) -> str:
    sections = "\n".join(f'"{feature}": an object with\n{FEATURE_FIELDS[feature]}\n'
                         f'- "quote": the exact supporting text.' for feature in FIELDS)
    return (
        "You are a stock market sentiment measurement system. You read "
        f"{SOURCE_GUIDANCE[route(document)]}\n\n"
        f"Measure everything below for the stock {symbol} in one answer.\n\n{_RULES}\n\n"
        f"Return one JSON object with exactly these four keys:\n{sections}\n\n"
        "DATA:\n" + json.dumps({"symbol": symbol, "source": document.source,
                                "text": agent_text(document.text)})
    )


def combined(bedrock, document, symbol: str, samples: int) -> dict:
    """Majority labels over `samples` combined calls (the same quote check per feature)."""
    from .llm import quote_in_text

    def check(result):
        for feature in FIELDS:
            if not quote_in_text(getattr(result, feature).quote, agent_text(document.text)):
                raise ValueError(f"{feature} quote not found")

    answers = [bedrock._json("ablation:combined", combined_prompt(document, symbol),
                             CombinedFeatures, check, sample) for sample in range(samples)]
    out = {}
    for feature, names in FIELDS.items():
        out[feature] = {name: Counter(getattr(getattr(a, feature), name) for a in answers)
                        .most_common(1)[0][0] for name in names}
    return out


# --- dictionary and FinBERT baselines (direction only) ---------------------------------

_WORD = re.compile(r"[A-Za-z]+")


def load_lm(path: Path) -> tuple[set[str], set[str]]:
    """Positive and negative words from the Loughran–McDonald Master Dictionary CSV
    (columns Word, Positive, Negative; a non-zero year means the word is in the list)."""
    positive, negative = set(), set()
    with path.open(newline="", encoding="utf-8", errors="replace") as handle:
        for row in csv.DictReader(handle):
            word = (row.get("Word") or "").upper()
            if row.get("Positive", "0") not in ("0", ""):
                positive.add(word)
            if row.get("Negative", "0") not in ("0", ""):
                negative.add(word)
    return positive, negative


def lm_direction(text: str, lists: tuple[set[str], set[str]], threshold: float = 0.1) -> str:
    positive, negative = lists
    words = [w.upper() for w in _WORD.findall(text)]
    pos, neg = sum(w in positive for w in words), sum(w in negative for w in words)
    if pos + neg == 0:
        return "neutral"
    score = (pos - neg) / (pos + neg)
    return "positive" if score > threshold else "negative" if score < -threshold else "mixed"


def finbert_direction(texts: list[str]) -> list[str]:
    from transformers import pipeline  # optional: pip install transformers torch

    classify = pipeline("text-classification", model="ProsusAI/finbert", truncation=True)
    return [r["label"].lower() for r in classify(texts)]


# --- scoring -----------------------------------------------------------------------------


def macro_f1(pairs: list[tuple[str, str]]) -> float | None:
    if not pairs:
        return None
    classes = sorted({t for t, _ in pairs})
    f1s = []
    for c in classes:
        tp = sum(t == c and p == c for t, p in pairs)
        fp = sum(t != c and p == c for t, p in pairs)
        fn = sum(t == c and p != c for t, p in pairs)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    return sum(f1s) / len(f1s)


def score(labels: list[dict], predictions: dict[str, dict]) -> dict:
    """labels: eval rows; predictions: {"document_id|symbol": {feature: {field: value}}}."""
    out = {}
    for feature, names in FIELDS.items():
        for name in names:
            pairs = []
            for row in labels:
                truth = row["labels"].get(name)
                got = (predictions.get(f"{row['document_id']}|{row['symbol']}") or {}).get(feature)
                if truth is not None and got and got.get(name) is not None:
                    pairs.append((str(truth), str(got[name])))
            if pairs:
                out[f"{feature}.{name}"] = {
                    "n": len(pairs),
                    "accuracy": round(sum(t == p for t, p in pairs) / len(pairs), 3),
                    "macro_f1": round(macro_f1(pairs), 3),
                }
    return out
