"""The context-sensitivity experiment's variant building and metrics (synthetic)."""

from market_sentiment import context_experiment as ce
from market_sentiment.models import Document

from .conftest import doc


def test_variants_keep_ids_apart_and_shorten_the_text():
    body = "Synthetic paragraph. " * 200
    d = Document.model_validate(doc("finnhub:1", text=f"Synthetic headline\n\n{body}"))
    v = ce.variants(d, "Synthetic vendor summary.")
    assert v["full"] is not d and v["full"].document_id == "finnhub:1"
    assert v["headline"].text == "Synthetic headline"
    assert v["summary"].text == "Synthetic headline\n\nSynthetic vendor summary."
    assert len(v["lead1500"].text) <= len("Synthetic headline\n\n") + ce.LEAD_CHARS
    assert {x.document_id for x in v.values()} == {
        "finnhub:1", "finnhub:1#headline", "finnhub:1#summary", "finnhub:1#lead1500"}
    assert all(x.text_kind == "full" for x in v.values())
    assert d.text.startswith("Synthetic headline\n\n")  # the original is untouched


def test_cohen_kappa_and_bootstrap():
    assert ce.cohen_kappa(["a", "b", "a", "b"], ["a", "b", "a", "b"]) == 1.0
    assert ce.cohen_kappa(["a", "a", "b", "b"], ["a", "b", "a", "b"]) == 0.0
    assert ce.cohen_kappa(["a", "a"], ["a", "a"]) is None
    low, high = ce.bootstrap([0.0, 1.0] * 50)
    assert 0.35 < low < 0.5 < high < 0.65


def row(article, condition, direction, relevance="primary", agreement=1.0):
    return {"article": article, "condition": condition, "publisher": "p", "length": "short",
            "chars": 10,
            "labels": {"event": {"event_type": "earnings", "direction": direction,
                                 "magnitude": "large", "orientation": "reported"},
                       "relevance": {"relevance": relevance, "stance": "neutral"}},
            "agreement": {"event.direction": agreement}}


def test_compare_counts_flips_and_tone_differences():
    rows = [row("a", "full", "positive"), row("a", "headline", "negative", agreement=2 / 3),
            row("b", "full", "positive"), row("b", "headline", "positive"),
            row("a", "summary", "positive", relevance="mention"), row("b", "summary", "positive")]
    m = ce.compare(rows)
    head = m["conditions"]["headline"]
    assert head["fields"]["event.direction"]["agreement"] == 0.5
    assert head["direction_flip_share"] == 0.5 and head["mean_abs_tone_diff"] == 1.0
    assert head["self_agreement"] == round((2 / 3 + 1) / 2, 3)
    assert m["conditions"]["summary"]["fields"]["relevance.relevance"]["agreement"] == 0.5
    assert m["conditions"]["full"]["fields"]["event.direction"]["agreement"] == 1.0
    assert ce.breakdown(rows, "publisher")["p"]["headline"] == {"n": 2, "agreement": 0.5}
    # A full-text answer that failed validation (no event labels) is skipped, not a crash.
    broken = row("c", "full", "positive") | {"labels": {}}
    assert ce.breakdown([*rows, broken, row("c", "headline", "positive")],
                        "publisher")["p"]["headline"]["n"] == 2
