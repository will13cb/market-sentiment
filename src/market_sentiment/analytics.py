"""Deterministic analytics: grouping support, snapshot features, coverage.

No LLM calls and no I/O. Inputs are validated measurements; every threshold comes from
`rules.py`.
"""

import hashlib
import math
import re
from collections import Counter
from datetime import datetime, timedelta
from statistics import mean, pstdev

from . import rules
from .models import KnownEvent
from .schemas import (
    AgentSnapshot,
    Coverage,
    GroupingDecision,
    HardLink,
    MacroMeasurement,
    MacroSnapshot,
    Measurement,
    Relation,
    Story,
)

PROFESSIONAL_SOURCES = {"news", "filing", "transcript"}


def _r(value: float | None) -> float | None:
    return None if value is None else round(value, 6)


def scored(measurements: list[Measurement]) -> list[Measurement]:
    """Measurements that count toward tone, stories and coverage.

    Excludes passing mentions and documents with an excluding flag (prompt injection).
    """
    return [
        m for m in measurements
        if m.relevance.relevance not in rules.EXCLUDED_RELEVANCE
        and not set(m.flags) & rules.EXCLUDING_FLAGS
    ]


# --- Story grouping ----------------------------------------------------------------
# The grouping agent decides which documents form a story. Code supplies the facts it
# must respect (hard links), a cost guard for very large windows, and the merge of the
# two orderings' answers.


def _by_symbol(measurements: list[Measurement]) -> dict[str, list[Measurement]]:
    groups: dict[str, list[Measurement]] = {}
    for m in scored(measurements):
        groups.setdefault(m.symbol, []).append(m)
    return {k: sorted(v, key=lambda m: m.document_id) for k, v in sorted(groups.items())}


def _components(ids: list[str], pairs: list[tuple[str, str]]) -> list[list[str]]:
    """Union-find over pairs; returns the components as sorted id lists."""
    parent = {i: i for i in ids}

    def find(i: str) -> str:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in pairs:
        parent[find(b)] = find(a)
    groups: dict[str, list[str]] = {}
    for i in ids:
        groups.setdefault(find(i), []).append(i)
    return sorted(sorted(g) for g in groups.values())


def hard_links(measurements: list[Measurement]) -> dict[str, list[HardLink]]:
    """Per symbol: pairs that are one story without judgement (shared event ID, same text)."""
    links: dict[str, list[HardLink]] = {}
    for symbol, items in _by_symbol(measurements).items():
        for i, a in enumerate(items):
            for b in items[i + 1 :]:
                method = (
                    "shared_event_id" if set(a.event_ids) & set(b.event_ids)
                    else "identical_text" if a.text_sha256 == b.text_sha256
                    else None
                )
                if method:
                    links.setdefault(symbol, []).append(
                        HardLink(document_a=a.document_id, document_b=b.document_id,
                                 method=method)
                    )
    return links


_DISTINCTIVE = re.compile(r"\$?\d[\d.,]*%?|\b[A-Z][a-zA-Z]{2,}\b")


def grouping_blocks(
    measurements: list[Measurement], texts: dict[str, str]
) -> list[tuple[str, list[str], list[tuple[str, str]]]]:
    """Units of work for the grouping agent: (symbol, document ids, known pairs).

    Normally one block per symbol. Above GROUP_MAX_DOCUMENTS (cost guard only), documents
    are split into blocks of documents sharing a distinctive token or a hard link, packed
    up to the limit; documents in different blocks can't be grouped together.
    """
    hard = hard_links(measurements)
    blocks = []
    for symbol, items in _by_symbol(measurements).items():
        ids = [m.document_id for m in items]
        pairs = [(h.document_a, h.document_b) for h in hard.get(symbol, [])]
        if len(ids) <= rules.GROUP_MAX_DOCUMENTS:
            blocks.append((symbol, ids, pairs))
            continue
        tokens = {i: set(_DISTINCTIVE.findall(texts[i])) for i in ids}
        linked = pairs + [
            (a, b) for n, a in enumerate(ids) for b in ids[n + 1 :] if tokens[a] & tokens[b]
        ]
        packed: list[list[str]] = [[]]
        for component in _components(ids, linked):
            for start in range(0, len(component), rules.GROUP_MAX_DOCUMENTS):
                chunk = component[start : start + rules.GROUP_MAX_DOCUMENTS]
                if len(packed[-1]) + len(chunk) > rules.GROUP_MAX_DOCUMENTS:
                    packed.append([])
                packed[-1].extend(chunk)
        for block in packed:
            inside = set(block)
            blocks.append(
                (symbol, block, [(a, b) for a, b in pairs if a in inside and b in inside])
            )
    return blocks


def collapse_units(documents, pairs: list[tuple[str, str]]):
    """Documents known to be one story (hard links) become one unit for the grouping agent.

    Returns (units, members): one representative document per unit, its text prefixed with
    how many linked documents it stands for, and unit id -> member ids. The agent then sorts
    units, not 11 near-identical call sections, which is cheaper and more stable.
    """
    by_id = {d.document_id: d for d in documents}
    units, members = [], {}
    for component in _components(sorted(by_id), pairs):
        rep = by_id[component[0]]
        members[rep.document_id] = component
        if len(component) > 1:
            note = (f"[Stands for {len(component)} documents known to be the same story, "
                    f"e.g. sections of one filing or call.]\n")
            rep = rep.model_copy(update={"text": note + rep.text})
        units.append(rep)
    return units, members


def expand_units(groups: list[list[str]], members: dict[str, list[str]]) -> list[list[str]]:
    return normalise_grouping([[m for unit in g for m in members[unit]] for g in groups])


def repair_grouping(groups: list[list[str]], ids: list[str]) -> tuple[list[list[str]], bool]:
    """Add ids the agent left out as single-document stories. Unknown or repeated ids still
    fail the check; a mere omission shouldn't throw away a whole grouping."""
    seen = {i for g in groups for i in g}
    missing = [i for i in ids if i not in seen]
    return normalise_grouping([*groups, *[[i] for i in missing]]), bool(missing)


def intersect_groupings(first: list[list[str]], second: list[list[str]]) -> list[list[str]]:
    """Documents stay together only where both groupings put them together."""
    where = {doc_id: i for i, group in enumerate(second) for doc_id in group}
    out: dict[tuple[int, int], list[str]] = {}
    for i, group in enumerate(first):
        for doc_id in group:
            out.setdefault((i, where[doc_id]), []).append(doc_id)
    return sorted(sorted(g) for g in out.values())


def normalise_grouping(groups: list[list[str]]) -> list[list[str]]:
    return sorted(sorted(g) for g in groups)


def stories_from_groups(
    measurements: list[Measurement], groupings: list[GroupingDecision]
) -> list[Story]:
    by_key = {(m.symbol, m.document_id): m for m in scored(measurements)}
    stories: list[Story] = []
    for decision in groupings:
        for group in decision.final:
            members = sorted(
                (by_key[(decision.symbol, d)] for d in group),
                key=lambda m: (m.available_at, m.document_id),
            )
            ids = sorted(group)
            types = Counter(m.event.event_type for m in members)
            top = max(types.values())
            stories.append(
                Story(
                    story_id=f"story:{decision.symbol}:"
                    + hashlib.sha1(",".join(ids).encode()).hexdigest()[:10],
                    symbol=decision.symbol,
                    document_ids=ids,
                    anchor_id=members[0].document_id,
                    first_available_at=members[0].available_at,
                    event_ids=sorted({e for m in members for e in m.event_ids}),
                    event_type=sorted(t for t, n in types.items() if n == top)[0],
                    source_types=sorted({m.source_type for m in members}),
                    tone_mean=_r(mean(m.tone for m in members if rules.scores_tone(m)))
                    if any(rules.scores_tone(m) for m in members) else None,
                )
            )
    return sorted(stories, key=lambda s: (s.symbol, s.first_available_at, s.story_id))


# --- Coverage ----------------------------------------------------------------------


def capture_recapture(n1: int, n2: int, m: int, observed: int):
    """Chapman estimate of total distinct stories from two capture sources.

    Returns (estimate, low, high) with a normal-approximation 95% range, or Nones when
    either source captured nothing. Assumes the two sources capture stories
    independently, which social media (often reacting to news) violates: treat the
    result as a rough upper-bound-style check, not a measurement.
    """
    if n1 == 0 or n2 == 0:
        return None, None, None
    estimate = (n1 + 1) * (n2 + 1) / (m + 1) - 1
    variance = (n1 + 1) * (n2 + 1) * (n1 - m) * (n2 - m) / ((m + 1) ** 2 * (m + 2))
    spread = 1.96 * math.sqrt(variance)
    estimate = max(estimate, observed)
    return estimate, max(observed, estimate - spread), estimate + spread


def coverage(
    symbol: str,
    stories: list[Story],
    measurements: list[Measurement],
    known_events: list[KnownEvent],
    as_of: datetime,
    window_hours: int,
) -> Coverage:
    start = as_of - timedelta(hours=window_hours)
    in_window = [
        e for e in known_events if e.symbol == symbol and start < e.available_at <= as_of
    ]
    linked_ids = {e for m in scored(measurements) if m.symbol == symbol for e in m.event_ids}
    known_cov = (
        sum(e.event_id in linked_ids for e in in_window) / len(in_window) if in_window else None
    )

    mine = [s for s in stories if s.symbol == symbol]
    professional = {s.story_id for s in mine if PROFESSIONAL_SOURCES & set(s.source_types)}
    social = {s.story_id for s in mine if "social" in s.source_types}
    estimate, low, high = capture_recapture(
        len(professional), len(social), len(professional & social), len(mine)
    )
    story_cov = min(1.0, len(mine) / estimate) if estimate else None

    breadth = (
        mean(
            len(set(s.source_types) & rules.EXPECTED_SOURCES[s.event_type])
            / len(rules.EXPECTED_SOURCES[s.event_type])
            for s in mine
        )
        if mine
        else None
    )

    docs = len([m for m in scored(measurements) if m.symbol == symbol])
    thresholds = rules.SUFFICIENCY
    reasons = []
    if docs < thresholds["min_documents"]:
        reasons.append(f"documents {docs} < {thresholds['min_documents']}")
    for label, value, key in (
        ("known_event_coverage", known_cov, "min_known_event_coverage"),
        ("story_coverage_estimate", story_cov, "min_story_coverage"),
        ("source_breadth", breadth, "min_source_breadth"),
    ):
        if value is not None and value < thresholds[key]:
            reasons.append(f"{label} {value:.2f} < {thresholds[key]}")

    return Coverage(
        known_events_in_window=len(in_window),
        known_event_coverage=_r(known_cov),
        observed_stories=len(mine),
        estimated_total_stories=_r(estimate),
        estimated_total_low=_r(low),
        estimated_total_high=_r(high),
        story_coverage_estimate=_r(story_cov),
        source_breadth=_r(breadth),
        sufficient=not reasons,
        insufficient_reasons=reasons,
        rules_version=rules.RULES_VERSION,
    )


# --- Snapshot ------------------------------------------------------------------------


def _share(items, predicate) -> float | None:
    return _r(sum(map(predicate, items)) / len(items)) if items else None


def snapshot(
    symbol: str,
    as_of: datetime,
    window_hours: int,
    model: str,
    measurements: list[Measurement],
    stories: list[Story],
    known_events: list[KnownEvent],
    history: list[AgentSnapshot],
    news_available: int | None = None,
) -> AgentSnapshot:
    all_mine = [m for m in measurements if m.symbol == symbol]
    mine = scored(all_mine)
    # Narrative features read only full text without a later-edit flag (rules.scores_tone);
    # summaries still count for events, relevance, stories and coverage.
    toned = [m for m in mine if rules.scores_tone(m)]
    tones = [m.tone for m in toned]
    social = [m for m in mine if m.source_type == "social"]
    story_tones = [s.tone_mean for s in stories
                   if s.symbol == symbol and s.tone_mean is not None]

    by_type: dict[str, list[float]] = {}
    for m in mine:
        by_type.setdefault(m.event.event_type, [])
        if rules.scores_tone(m):
            by_type[m.event.event_type].append(m.tone)

    def factual_m(m):
        return rules.is_factual(m.source_type, m.fact.claim_status, m.section)

    factual = [m.tone for m in toned if factual_m(m)]
    perceived = [m.tone for m in toned if not factual_m(m)]

    def source_key(m):
        return f"call_{m.section or 'prepared'}" if m.source_type == "transcript" else m.source_type

    by_source: dict[str, list[float]] = {}
    for m in toned:
        by_source.setdefault(source_key(m), []).append(m.tone)
    news_fact = [m.tone for m in toned if m.source_type == "news" and factual_m(m)]
    news_frame = [m.tone for m in toned if m.source_type == "news" and not factual_m(m)]
    with_fact = [m for m in mine if m.fact is not None]
    factual_tone = mean(factual) if factual else None
    perceived_tone = mean(perceived) if perceived else None
    gap = perceived_tone - factual_tone if factual and perceived else None

    stances = Counter(m.relevance.stance for m in social)
    crowd = [m.crowd for m in social if m.crowd is not None]

    previous = max(
        (h for h in history if h.symbol == symbol and h.as_of < as_of),
        key=lambda h: h.as_of,
        default=None,
    )
    tone_mean = mean(story_tones) if story_tones else None
    engagement = sum(m.engagement or 0 for m in social)

    unflagged = [m for m in all_mine if not set(m.flags) & rules.EXCLUDING_FLAGS]
    news_all = [m for m in unflagged if m.source_type == "news"]
    transcripts = [m for m in mine if m.source_type == "transcript"]
    management = [m.management for m in transcripts if m.management is not None]
    pressure = [m.qa_pressure for m in transcripts if m.qa_pressure is not None]
    news_tones = [m.tone for m in toned if m.source_type == "news"]
    social_tones = [m.tone for m in social if rules.scores_tone(m)]

    return AgentSnapshot(
        symbol=symbol,
        as_of=as_of,
        window_hours=window_hours,
        model=model,
        document_count=len(mine),
        mention_only_count=len([m for m in unflagged if m.relevance.relevance == "mention"]),
        summary_document_count=len([m for m in mine if m.text_kind == "summary"]),
        later_edit_flagged_count=len([m for m in mine if "possible_later_edit" in m.flags]),
        news_available_count=news_available,
        peer_count=len([m for m in unflagged if m.relevance.relevance == "peer"]),
        roundup_count=len([m for m in unflagged if m.relevance.relevance == "roundup"]),
        off_target_news_share=_share(
            news_all, lambda m: m.relevance.relevance in rules.EXCLUDED_RELEVANCE),
        flagged_count=len([m for m in all_mine if set(m.flags) & rules.EXCLUDING_FLAGS]),
        promotion_flagged_count=len([m for m in mine if "promotion_spam" in m.flags]),
        story_count=len([s for s in stories if s.symbol == symbol]),
        tone_mean=_r(tone_mean),
        tone_std=_r(pstdev(story_tones)) if story_tones else None,
        tone_mean_documents=_r(mean(tones)) if tones else None,
        source_tone={k: _r(mean(v)) for k, v in sorted(by_source.items())},
        event_type_counts=dict(sorted(Counter(m.event.event_type for m in mine).items())),
        event_type_tone={k: _r(mean(v)) for k, v in sorted(by_type.items()) if v},
        claim_status_shares={
            k: _r(v / len(with_fact))
            for k, v in sorted(Counter(m.fact.claim_status for m in with_fact).items())
        },
        heavy_hedging_share=_share(with_fact, lambda m: m.fact.hedging == "heavy"),
        social_document_count=len(social),
        social_engagement=engagement,
        crowd_emotion_counts=dict(sorted(Counter(c.emotion for c in crowd).items())),
        crowd_intensity_mean=_r(mean(rules.INTENSITY_SCORE[c.intensity] for c in crowd))
        if crowd
        else None,
        sarcasm_share=_share(crowd, lambda c: c.sarcasm),
        stance_agreement=_r(max(stances.values()) / len(social)) if social else None,
        transcript_document_count=len(transcripts),
        management_tone_counts=dict(sorted(Counter(x.tone for x in management).items())),
        management_guidance_counts=dict(sorted(Counter(x.guidance for x in management).items())),
        management_tone_mean=_r(mean(rules.MANAGEMENT_TONE_SCORE[x.tone] for x in management))
        if management else None,
        qa_pressure_mean=_r(mean(rules.SKEPTICISM_SCORE[x.skepticism] for x in pressure))
        if pressure else None,
        qa_topic_counts=dict(sorted(Counter(x.topic for x in pressure).items())),
        retail_news_gap=_r(mean(social_tones) - mean(news_tones))
        if social_tones and news_tones else None,
        factual_tone=_r(factual_tone),
        perceived_tone=_r(perceived_tone),
        fact_perception_gap=_r(gap),
        fact_perception_divergent=None if gap is None else abs(gap) >= rules.DIVERGENCE_THRESHOLD,
        news_fact_framing_gap=_r(mean(news_frame) - mean(news_fact))
        if news_fact and news_frame else None,
        call_prepared_qa_gap=_r(mean(by_source["call_qa"]) - mean(by_source["call_prepared"]))
        if "call_qa" in by_source and "call_prepared" in by_source else None,
        previous_as_of=previous.as_of if previous else None,
        tone_change=_r(tone_mean - previous.tone_mean)
        if previous and tone_mean is not None and previous.tone_mean is not None
        else None,
        document_count_change=len(mine) - previous.document_count if previous else None,
        attention_change=engagement - previous.social_engagement if previous else None,
        new_event_types=sorted(set(by_type) - set(previous.event_type_counts))
        if previous
        else None,
        quarantined_count=0,  # set by the graph's finalize step, which sees every stage
        replay_share=_share(mine, lambda m: m.collection == "replay"),
        label_agreement_mean=_r(mean(v for m in mine for v in m.agreement.values()))
        if any(m.agreement for m in mine)
        else None,
        low_agreement_share=_share(
            mine, lambda m: any(v < rules.LOW_AGREEMENT for v in m.agreement.values())
        ),
        coverage=coverage(symbol, stories, measurements, known_events, as_of, window_hours),
        reading=None,
        reading_order_stable=None,
    )


def news_available(index: list[dict] | None, symbol: str, as_of: datetime,
                   window_hours: int) -> int | None:
    """Vendor news items for the symbol published in the window: attention measured on the
    vendor's full list, not on the capped sample that was collected. None without an index."""
    if not index:
        return None
    start = as_of - timedelta(hours=window_hours)
    return sum(
        1 for row in index if row["symbol"] == symbol
        and start < datetime.fromisoformat(str(row["published_at"]).replace("Z", "+00:00")) <= as_of
    )


def reading_payload(
    snap: AgentSnapshot, stories: list[Story], relations: list[Relation], reverse: bool
) -> dict:
    """Structured input for the reading agent: numbers and labels only, no text."""
    counts: dict[str, Counter] = {}
    for rel in relations:
        counts.setdefault(rel.story_id, Counter())[rel.relation] += 1
    items = [
        {
            "story_id": s.story_id,
            "event_type": s.event_type,
            "tone_mean": s.tone_mean,
            "source_types": s.source_types,
            "documents": len(s.document_ids),
            "relations": dict(sorted(counts.get(s.story_id, Counter()).items())),
        }
        for s in stories
        if s.symbol == snap.symbol
    ]
    items.sort(key=lambda item: item["story_id"], reverse=reverse)
    fields = (
        "document_count", "tone_mean", "tone_std", "event_type_counts", "claim_status_shares",
        "social_document_count", "crowd_emotion_counts", "stance_agreement", "factual_tone",
        "perceived_tone", "fact_perception_gap", "tone_change", "transcript_document_count",
        "source_tone", "news_fact_framing_gap", "call_prepared_qa_gap", "summary_document_count",
        "management_tone_counts", "management_guidance_counts", "qa_pressure_mean",
        "qa_topic_counts", "retail_news_gap",
    )
    return {
        "snapshot": {f: getattr(snap, f) for f in fields},
        "coverage": snap.coverage.model_dump(
            include={"known_event_coverage", "story_coverage_estimate", "source_breadth",
                     "sufficient"}
        ),
        "stories": items,
    }


# --- Macro (Fed) snapshot ------------------------------------------------------------


def macro_snapshot(
    symbol: str,
    as_of: datetime,
    window_hours: int,
    model: str,
    measurements: list[MacroMeasurement],
    history: list[MacroSnapshot],
) -> MacroSnapshot:
    """What the Fed's own texts in the window say. Not mapped onto any stock."""
    mine = [m for m in measurements if m.symbol == symbol]
    scores = [m.stance_score for m in mine]
    by_kind: dict[str, list[float]] = {}
    for m in mine:
        by_kind.setdefault(m.kind, []).append(m.stance_score)
    kind_balance = {k: _r(mean(v)) for k, v in sorted(by_kind.items())}
    # Each kind once: the press conference's many sections don't outvote the statement.
    balance = mean(mean(v) for v in by_kind.values()) if by_kind else None
    previous = max(
        (h for h in history if h.symbol == symbol and h.as_of < as_of),
        key=lambda h: h.as_of,
        default=None,
    )
    return MacroSnapshot(
        symbol=symbol,
        as_of=as_of,
        window_hours=window_hours,
        model=model,
        document_count=len(mine),
        meetings=sorted({e for m in mine for e in m.event_ids}),
        stance_counts=dict(sorted(Counter(m.policy_stance.stance for m in mine).items())),
        stance_balance=_r(balance),
        stance_balance_sections=_r(mean(scores)) if scores else None,
        stance_balance_by_kind=kind_balance,
        # The Chair's words minus the Committee's statement: does the press conference
        # sound more hawkish (+) or more dovish (-) than the statement?
        statement_presser_gap=_r(kind_balance["presconf"] - kind_balance["statement"])
        if "presconf" in kind_balance and "statement" in kind_balance else None,
        focus_counts=dict(sorted(Counter(m.policy_focus.focus for m in mine).items())),
        guidance_counts=dict(sorted(Counter(m.policy_guidance.path for m in mine).items())),
        guidance_certainty_mean=_r(mean(rules.CERTAINTY_SCORE[m.policy_guidance.certainty]
                                        for m in mine)) if mine else None,
        previous_as_of=previous.as_of if previous else None,
        stance_change=_r(balance - previous.stance_balance)
        if previous and balance is not None and previous.stance_balance is not None else None,
        replay_share=_share(mine, lambda m: m.collection == "replay"),
        label_agreement_mean=_r(mean(v for m in mine for v in m.agreement.values()))
        if any(m.agreement for m in mine) else None,
        quarantined_count=0,  # set by the graph's finalize step
        rules_version=rules.RULES_VERSION,
    )
