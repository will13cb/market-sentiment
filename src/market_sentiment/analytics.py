"""Deterministic analytics: link proposals and clustering, snapshot features, coverage.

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
from .schemas import AgentSnapshot, Coverage, LinkDecision, Measurement, Relation, Story

PROFESSIONAL_SOURCES = {"news", "filing"}


def _r(value: float | None) -> float | None:
    return None if value is None else round(value, 6)


def _trigrams(text: str) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9%$.]+", text.lower())
    return {tuple(words[i : i + 3]) for i in range(max(len(words) - 2, 1))}


def jaccard(a: str, b: str) -> float:
    left, right = _trigrams(a), _trigrams(b)
    return len(left & right) / len(left | right) if left | right else 0.0


def scored(measurements: list[Measurement]) -> list[Measurement]:
    """Measurements that count toward tone, stories and coverage.

    Excludes passing mentions and flagged documents (for example prompt injection).
    """
    return [
        m for m in measurements
        if m.relevance.relevance not in rules.EXCLUDED_RELEVANCE and not m.flags
    ]


# --- Story linking -----------------------------------------------------------------
# Code proposes, the same-story agent decides, code clusters.


def _by_symbol(measurements: list[Measurement]) -> dict[str, list[Measurement]]:
    groups: dict[str, list[Measurement]] = {}
    for m in scored(measurements):
        groups.setdefault(m.symbol, []).append(m)
    return {k: sorted(v, key=lambda m: m.document_id) for k, v in sorted(groups.items())}


def _components(ids: list[str], pairs: list[tuple[str, str]]) -> dict[str, str]:
    """Union-find: map each id to its component root."""
    parent = {i: i for i in ids}

    def find(i: str) -> str:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in pairs:
        parent[find(b)] = find(a)
    return {i: find(i) for i in ids}


def hard_links(measurements: list[Measurement]) -> list[LinkDecision]:
    """Links that need no judgement: a shared event ID or identical text."""
    links = []
    for symbol, items in _by_symbol(measurements).items():
        for i, a in enumerate(items):
            for b in items[i + 1 :]:
                method = (
                    "shared_event_id" if set(a.event_ids) & set(b.event_ids)
                    else "identical_text" if a.text_sha256 == b.text_sha256
                    else None
                )
                if method:
                    links.append(LinkDecision(symbol=symbol, document_a=a.document_id,
                                              document_b=b.document_id, method=method,
                                              same_story=True))
    return links


def candidate_pairs(
    measurements: list[Measurement], texts: dict[str, str], hard: list[LinkDecision]
) -> list[tuple[str, str, str]]:
    """Pairs worth asking the same-story agent about: (symbol, document_a, document_b).

    Skips pairs already joined by hard links. Keeps pairs close in time with the same
    event type or similar wording, most similar first, at most LINK_MAX_CANDIDATES per
    symbol.
    """
    out = []
    for symbol, items in _by_symbol(measurements).items():
        roots = _components(
            [m.document_id for m in items],
            [(link.document_a, link.document_b) for link in hard if link.symbol == symbol],
        )
        scored_pairs = []
        for i, a in enumerate(items):
            for b in items[i + 1 :]:
                if roots[a.document_id] == roots[b.document_id]:
                    continue
                if abs(a.available_at - b.available_at) > timedelta(
                    hours=rules.LINK_CANDIDATE_HOURS
                ):
                    continue
                similarity = jaccard(texts[a.document_id], texts[b.document_id])
                if (a.event.event_type == b.event.event_type
                        or similarity >= rules.LINK_CANDIDATE_JACCARD):
                    scored_pairs.append((-similarity, a.document_id, b.document_id))
        for _, a_id, b_id in sorted(scored_pairs)[: rules.LINK_MAX_CANDIDATES]:
            out.append((symbol, a_id, b_id))
    return out


def link_stories(measurements: list[Measurement], links: list[LinkDecision]) -> list[Story]:
    """Cluster scored documents into stories using only confirmed links."""
    stories: list[Story] = []
    for symbol, items in _by_symbol(measurements).items():
        roots = _components(
            [m.document_id for m in items],
            [(link.document_a, link.document_b) for link in links
             if link.symbol == symbol and link.same_story],
        )
        groups: dict[str, list[Measurement]] = {}
        for m in items:
            groups.setdefault(roots[m.document_id], []).append(m)
        for members in groups.values():
            members.sort(key=lambda m: (m.available_at, m.document_id))
            ids = sorted(m.document_id for m in members)
            types = Counter(m.event.event_type for m in members)
            top = max(types.values())
            stories.append(
                Story(
                    story_id=f"story:{symbol}:"
                    + hashlib.sha1(",".join(ids).encode()).hexdigest()[:10],
                    symbol=symbol,
                    document_ids=ids,
                    anchor_id=members[0].document_id,
                    first_available_at=members[0].available_at,
                    event_ids=sorted({e for m in members for e in m.event_ids}),
                    event_type=sorted(t for t, n in types.items() if n == top)[0],
                    source_types=sorted({m.source_type for m in members}),
                    tone_mean=_r(mean(m.tone for m in members)),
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
) -> AgentSnapshot:
    all_mine = [m for m in measurements if m.symbol == symbol]
    mine = scored(all_mine)
    tones = [m.tone for m in mine]
    social = [m for m in mine if m.source_type == "social"]

    by_type: dict[str, list[float]] = {}
    for m in mine:
        by_type.setdefault(m.event.event_type, []).append(m.tone)

    factual = [m.tone for m in mine if rules.is_factual(m.source_type, m.fact.claim_status)]
    perceived = [
        m.tone for m in mine if not rules.is_factual(m.source_type, m.fact.claim_status)
    ]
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
    tone_mean = mean(tones) if tones else None
    engagement = sum(m.engagement or 0 for m in social)

    return AgentSnapshot(
        symbol=symbol,
        as_of=as_of,
        window_hours=window_hours,
        model=model,
        document_count=len(mine),
        mention_only_count=len([m for m in all_mine if not m.flags
                                and m.relevance.relevance in rules.EXCLUDED_RELEVANCE]),
        flagged_count=len([m for m in all_mine if m.flags]),
        story_count=len([s for s in stories if s.symbol == symbol]),
        tone_mean=_r(tone_mean),
        tone_std=_r(pstdev(tones)) if tones else None,
        event_type_counts={k: len(v) for k, v in sorted(by_type.items())},
        event_type_tone={k: _r(mean(v)) for k, v in sorted(by_type.items())},
        claim_status_shares={
            k: _r(v / len(mine))
            for k, v in sorted(Counter(m.fact.claim_status for m in mine).items())
        },
        heavy_hedging_share=_share(mine, lambda m: m.fact.hedging == "heavy"),
        social_document_count=len(social),
        social_engagement=engagement,
        crowd_emotion_counts=dict(sorted(Counter(c.emotion for c in crowd).items())),
        crowd_intensity_mean=_r(mean(rules.INTENSITY_SCORE[c.intensity] for c in crowd))
        if crowd
        else None,
        sarcasm_share=_share(crowd, lambda c: c.sarcasm),
        stance_agreement=_r(max(stances.values()) / len(social)) if social else None,
        factual_tone=_r(factual_tone),
        perceived_tone=_r(perceived_tone),
        fact_perception_gap=_r(gap),
        fact_perception_divergent=None if gap is None else abs(gap) >= rules.DIVERGENCE_THRESHOLD,
        previous_as_of=previous.as_of if previous else None,
        tone_change=_r(tone_mean - previous.tone_mean)
        if previous and tone_mean is not None and previous.tone_mean is not None
        else None,
        document_count_change=len(mine) - previous.document_count if previous else None,
        attention_change=engagement - previous.social_engagement if previous else None,
        new_event_types=sorted(set(by_type) - set(previous.event_type_counts))
        if previous
        else None,
        coverage=coverage(symbol, stories, measurements, known_events, as_of, window_hours),
        reading=None,
        reading_order_stable=None,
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
        "perceived_tone", "fact_perception_gap", "tone_change",
    )
    return {
        "snapshot": {f: getattr(snap, f) for f in fields},
        "coverage": snap.coverage.model_dump(
            include={"known_event_coverage", "story_coverage_estimate", "source_breadth",
                     "sufficient"}
        ),
        "stories": items,
    }
