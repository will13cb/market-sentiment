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


def test_weighted_kappa_penalises_far_disagreements_more():
    levels = ("small", "medium", "large")
    truth = ["small", "medium", "large", "small", "large", "medium"]
    near = ["medium", "medium", "large", "small", "large", "medium"]
    far = ["large", "medium", "large", "small", "large", "medium"]
    assert ce.weighted_kappa(truth, truth, levels) == 1.0
    assert ce.weighted_kappa(truth, near, levels) > ce.weighted_kappa(truth, far, levels)
    assert ce.cohen_kappa(truth, near) == ce.cohen_kappa(truth, far)  # unweighted can't tell
    assert ce.weighted_kappa(["small"], ["huge"], levels) is None


def test_offset_samples_make_new_calls():
    calls = []

    class Base:
        name = "fake"

        def extract(self, feature, document, symbol, sample=0):
            calls.append(sample)

    shifted = ce.OffsetSamples(Base(), 3)
    for i in range(3):
        shifted.extract("event", None, "AAPL", sample=i)
    assert calls == [3, 4, 5] and shifted.name == "fake:offset-3"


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
    assert "fields" not in m["conditions"]["full"]  # never compared with itself
    assert ce.breakdown(rows, "publisher")["p"]["headline"] == {"n": 2, "agreement": 0.5}
    # A full-text answer that failed validation (no event labels) is skipped, not a crash.
    broken = row("c", "full", "positive") | {"labels": {}}
    assert ce.breakdown([*rows, broken, row("c", "headline", "positive")],
                        "publisher")["p"]["headline"]["n"] == 2


def test_excess_disagreement_is_measured_against_the_noise_floor():
    # Article a: the rerun of the same text already disagrees, so the headline's
    # disagreement there is noise, not context. Article b: only the headline disagrees.
    rows = [row("a", "full", "positive"), row("a", "full_rerun", "negative"),
            row("a", "headline", "negative"),
            row("b", "full", "positive"), row("b", "full_rerun", "positive"),
            row("b", "headline", "negative")]
    m = ce.compare(rows)
    floor = m["conditions"]["full_rerun"]
    assert floor["fields"]["event.direction"]["agreement"] == 0.5
    assert "excess_disagreement" not in floor["fields"]["event.direction"]
    head = m["conditions"]["headline"]
    assert head["fields"]["event.direction"]["agreement"] == 0.0
    excess = head["fields"]["event.direction"]["excess_disagreement"]
    assert excess["n"] == 2 and excess["mean"] == 0.5  # (0 + 1) / 2
    assert head["excess_direction_flips"]["mean"] == 0.5
    assert m["primary"] == ["event.direction", "event.magnitude"]


def test_runs_without_a_noise_floor_report_no_excess():
    rows = [row("a", "full", "positive"), row("a", "headline", "negative")]
    head = ce.compare(rows)["conditions"]["headline"]
    assert head["fields"]["event.direction"]["excess_disagreement"] is None
    assert head["excess_direction_flips"] is None
