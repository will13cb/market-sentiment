"""The multi-agent LangGraph pipeline for one snapshot time.

prepare (code)
  -> one subgraph per source type: news | filing | social
       each runs its feature specialists (LLM) in parallel, then validate (code)
  -> plan_grouping (code): one block per symbol, with known same-story pairs (shared
     event IDs, identical text); split only above a size limit, as a cost guard
  -> group_stories (LLM, both orders) per block: which documents form each story
  -> build_stories (code): stories from the agreed grouping
  -> relate (LLM, both orders) for documents in the same story
  -> build_snapshots (code): features, fact-vs-perception gap, change over time, coverage
  -> read (LLM, both orders) per symbol
  -> finalize (code)

The graph does no file I/O. LLM calls go through the injected AgentModel.
"""

import hashlib
import operator
from datetime import datetime, timedelta
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from . import analytics, rules
from .llm import AgentModel, quote_in_text
from .models import Document, KnownEvent
from .prompts import PROMPT_VERSION
from .schemas import (
    SOURCE_FEATURES,
    AgentSnapshot,
    GroupingDecision,
    Measurement,
    Reading,
    Relation,
    Story,
)


class GraphState(TypedDict, total=False):
    documents: list[dict]
    events: list[dict]
    as_of: datetime
    window_hours: int
    symbols: list[str]
    history: list[AgentSnapshot]
    eligible: list[Document]
    known_events: list[KnownEvent]
    measurements: Annotated[list[Measurement], operator.add]
    blocks: list[tuple[str, list[str], list[tuple[str, str]]]]
    groupings: Annotated[list[GroupingDecision], operator.add]
    hard: dict
    stories: list[Story]
    relations: Annotated[list[Relation], operator.add]
    snapshots: list[AgentSnapshot]
    readings: Annotated[list[dict], operator.add]
    results: list[AgentSnapshot]


class SourceState(TypedDict, total=False):
    document: Document
    symbol: str
    event: object
    fact: object
    crowd: object
    relevance: object
    integrity: object
    measurements: Annotated[list[Measurement], operator.add]


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def build_source_subgraph(source_type: str, model: AgentModel):
    """Feature specialists for one source type, in parallel, then deterministic validation."""
    features = SOURCE_FEATURES[source_type]

    def specialist(feature: str):
        def run(state: SourceState):
            return {feature: model.extract(feature, state["document"], state["symbol"])}

        return run

    def validate(state: SourceState):
        document, symbol = state["document"], state["symbol"]
        outputs = {feature: state.get(feature) for feature in features}
        for feature, output in outputs.items():
            if output is None:
                raise ValueError(f"{feature} missing for {document.document_id}")
            if output.quote is not None and not quote_in_text(output.quote, document.text):
                raise ValueError(f"{feature} quote not found in {document.document_id}")
        event = outputs["event"]
        return {
            "measurements": [
                Measurement(
                    document_id=document.document_id,
                    symbol=symbol,
                    source=document.source,
                    source_type=document.source_type,
                    credibility=rules.credibility(document.source_type, document.source),
                    available_at=document.available_at,
                    text_sha256=_sha256(document.text),
                    event_ids=document.event_ids,
                    engagement=document.engagement,
                    flags=rules.flags(
                        document.text,
                        outputs["integrity"].manipulation if outputs.get("integrity") else None,
                    ),
                    model=model.name,
                    prompt_version=PROMPT_VERSION,
                    event=event,
                    fact=outputs["fact"],
                    crowd=outputs.get("crowd"),
                    integrity=outputs.get("integrity"),
                    relevance=outputs["relevance"],
                    tone=rules.tone(event.direction, event.magnitude),
                )
            ]
        }

    graph = StateGraph(SourceState)
    for feature in features:
        graph.add_node(feature, specialist(feature))
        graph.add_edge(START, feature)
    graph.add_node("validate", validate)
    graph.add_edge(list(features), "validate")
    graph.add_edge("validate", END)
    return graph.compile()


def build_graph(model: AgentModel):
    def prepare(state: GraphState):
        as_of = state["as_of"]
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must include a timezone")
        hours = state["window_hours"]
        if hours <= 0:
            raise ValueError("window_hours must be positive")
        universe = sorted({s.strip().upper() for s in state["symbols"]})
        if not universe or not all(universe):
            raise ValueError("provide at least one nonempty symbol")
        seen: dict[str, Document] = {}
        for item in state["documents"]:
            document = Document.model_validate(item)
            prior = seen.get(document.document_id)
            if prior is not None and prior != document:
                raise ValueError(f"conflicting document_id: {document.document_id}")
            seen[document.document_id] = document
        start = as_of - timedelta(hours=hours)
        eligible = sorted(
            (d for d in seen.values() if start < d.available_at <= as_of),
            key=lambda d: d.document_id,
        )
        events = [KnownEvent.model_validate(e) for e in state.get("events", [])]
        return {
            "eligible": eligible,
            "symbols": universe,
            "known_events": [e for e in events if e.available_at <= as_of],
        }

    def dispatch_sources(state: GraphState):
        sends = [
            Send(document.source_type, {"document": document, "symbol": symbol})
            for document in state["eligible"]
            for symbol in sorted(set(document.symbols) & set(state["symbols"]))
        ]
        return sends or ["plan_grouping"]

    def plan_grouping(state: GraphState):
        measurements = sorted(
            state.get("measurements", []), key=lambda m: (m.symbol, m.document_id)
        )
        texts = {d.document_id: d.text for d in state["eligible"]}
        blocks = analytics.grouping_blocks(measurements, texts)
        hard = analytics.hard_links(measurements)
        # A single document needs no agent: record it directly.
        singles = [
            GroupingDecision(symbol=symbol, document_ids=ids, hard_links=[],
                             method="single_document", forward=None, backward=None,
                             stable=None, final=[ids])
            for symbol, ids, _ in blocks if len(ids) == 1
        ]
        multi = [b for b in blocks if len(b[1]) > 1]
        return {"blocks": multi, "groupings": singles, "hard": hard}

    def dispatch_grouping(state: GraphState):
        docs = {d.document_id: d for d in state["eligible"]}
        sends = [
            Send("group_stories", {
                "symbol": symbol,
                "documents": [docs[i] for i in ids],
                "together": pairs,
                "hard": [h for h in state["hard"].get(symbol, [])
                         if h.document_a in ids and h.document_b in ids],
            })
            for symbol, ids, pairs in state.get("blocks", [])
        ]
        return sends or ["build_stories"]

    def group_stories(payload: dict):
        symbol, documents, together = payload["symbol"], payload["documents"], payload["together"]
        ordered = sorted(documents, key=lambda d: d.document_id)
        forward = analytics.normalise_grouping(model.group(symbol, ordered, together).stories)
        backward = analytics.normalise_grouping(
            model.group(symbol, list(reversed(ordered)), together).stories
        )
        stable = forward == backward
        return {
            "groupings": [
                GroupingDecision(
                    symbol=symbol,
                    document_ids=[d.document_id for d in ordered],
                    hard_links=payload["hard"],
                    method="llm_both_orders",
                    forward=forward,
                    backward=backward,
                    stable=stable,
                    final=forward if stable else analytics.intersect_groupings(forward, backward),
                )
            ]
        }

    def build_stories(state: GraphState):
        measurements = sorted(
            state.get("measurements", []), key=lambda m: (m.symbol, m.document_id)
        )
        groupings = sorted(state.get("groupings", []), key=lambda g: (g.symbol, g.document_ids))
        stories = analytics.stories_from_groups(measurements, groupings)
        by_id = {(m.symbol, m.document_id): m for m in measurements}
        identical = []
        for story in stories:
            members = sorted(
                (by_id[(story.symbol, d)] for d in story.document_ids),
                key=lambda m: (m.available_at, m.document_id),
            )
            first_with_text: dict[str, str] = {}
            for m in members:
                original = first_with_text.setdefault(m.text_sha256, m.document_id)
                if original != m.document_id:  # a copy of an earlier member: no LLM needed
                    identical.append(
                        Relation(story_id=story.story_id, anchor_id=original,
                                 other_id=m.document_id, relation="repeats",
                                 method="identical_text")
                    )
        return {"stories": stories, "relations": identical}

    def dispatch_relations(state: GraphState):
        docs = {d.document_id: d for d in state["eligible"]}
        done = {(r.story_id, r.other_id) for r in state.get("relations", [])}
        sends = [
            Send("relate", {"story": story, "earlier": docs[story.anchor_id], "later": docs[other]})
            for story in state["stories"]
            for other in story.document_ids
            if other != story.anchor_id and (story.story_id, other) not in done
        ]
        return sends or ["build_snapshots"]

    def relate(payload: dict):
        story, earlier, later = payload["story"], payload["earlier"], payload["later"]
        first = model.relate(story.symbol, earlier, later, later_first=False).relation
        second = model.relate(story.symbol, earlier, later, later_first=True).relation
        return {
            "relations": [
                Relation(
                    story_id=story.story_id,
                    anchor_id=earlier.document_id,
                    other_id=later.document_id,
                    relation=first if first == second else "uncertain",
                    method="llm_both_orders",
                )
            ]
        }

    def build_snapshots(state: GraphState):
        measurements = sorted(state.get("measurements", []), key=lambda m: (m.symbol, m.document_id))
        return {
            "snapshots": [
                analytics.snapshot(
                    symbol, state["as_of"], state["window_hours"], model.name, measurements,
                    state["stories"], state["known_events"], state.get("history", []),
                )
                for symbol in state["symbols"]
            ]
        }

    def dispatch_readings(state: GraphState):
        relations = sorted(state.get("relations", []), key=lambda r: (r.story_id, r.other_id))
        sends = [
            Send("read", {"snapshot": snap, "stories": state["stories"], "relations": relations})
            for snap in state["snapshots"]
            if snap.story_count > 0
        ]
        return sends or ["finalize"]

    def read(payload: dict):
        snap = payload["snapshot"]
        mine = [s for s in payload["stories"] if s.symbol == snap.symbol]
        ids = {s.story_id for s in mine}
        forward, backward = (
            model.read(
                snap.symbol,
                analytics.reading_payload(snap, mine, payload["relations"], reverse=reverse),
                ids,
            )
            for reverse in (False, True)
        )
        stable = forward.direction == backward.direction and forward.confidence == backward.confidence
        reading: Reading | None = forward if stable else None
        return {"readings": [{"symbol": snap.symbol, "reading": reading, "stable": stable}]}

    def finalize(state: GraphState):
        readings = {r["symbol"]: r for r in state.get("readings", [])}
        results = []
        for snap in state["snapshots"]:
            found = readings.get(snap.symbol)
            results.append(
                snap.model_copy(
                    update={
                        "reading": found["reading"] if found else None,
                        "reading_order_stable": found["stable"] if found else None,
                    }
                )
            )
        return {"results": sorted(results, key=lambda s: s.symbol)}

    graph = StateGraph(GraphState)
    graph.add_node("prepare", prepare)
    for source_type in SOURCE_FEATURES:
        graph.add_node(source_type, build_source_subgraph(source_type, model))
        graph.add_edge(source_type, "plan_grouping")
    graph.add_node("plan_grouping", plan_grouping)
    graph.add_node("group_stories", group_stories)
    graph.add_node("build_stories", build_stories)
    graph.add_node("relate", relate)
    graph.add_node("build_snapshots", build_snapshots)
    graph.add_node("read", read)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "prepare")
    graph.add_conditional_edges("prepare", dispatch_sources, [*SOURCE_FEATURES, "plan_grouping"])
    graph.add_conditional_edges(
        "plan_grouping", dispatch_grouping, ["group_stories", "build_stories"]
    )
    graph.add_edge("group_stories", "build_stories")
    graph.add_conditional_edges("build_stories", dispatch_relations, ["relate", "build_snapshots"])
    graph.add_edge("relate", "build_snapshots")
    graph.add_conditional_edges("build_snapshots", dispatch_readings, ["read", "finalize"])
    graph.add_edge("read", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()
