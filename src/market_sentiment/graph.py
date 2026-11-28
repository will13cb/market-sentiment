"""The multi-agent LangGraph pipeline for one snapshot time.

prepare (code)
  -> one subgraph per route: news | filing | social | transcript_prepared | transcript_qa
     | fed. Each runs its feature specialists (LLM) in parallel, then validate (code).
     Fed documents become macro measurements for the separate FED macro snapshot; they
     skip stories and relations.
  -> plan_grouping (code): one block per symbol, with known same-story pairs (shared
     event IDs, identical text); split only above a size limit, as a cost guard
  -> group_stories (LLM, both orders) per block: which documents form each story
  -> build_stories (code): stories from the agreed grouping
  -> relate (LLM, both orders) for documents in the same story
  -> build_snapshots (code): features, fact-vs-perception gap, change over time, coverage
  -> read (LLM, both orders) per symbol
  -> finalize (code)

The graph does no file I/O. LLM calls go through the injected AgentModel, wrapped in a
SampledModel (repeated samples, majority labels, both-orders checks). A step with no valid
answer after retries is quarantined and the run continues, unless `strict` is set.
"""

import hashlib
import operator
from datetime import datetime, timedelta
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from . import analytics, rules
from .llm import AgentModel, SampledModel, quote_in_text
from .models import Document, KnownEvent
from .prompts import PROMPT_VERSION
from .schemas import (
    MACRO_SUBGRAPHS,
    SOURCE_FEATURES,
    AgentSnapshot,
    GroupingDecision,
    MacroMeasurement,
    MacroSnapshot,
    Measurement,
    Quarantine,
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
    macro_history: list[MacroSnapshot]
    eligible: list[Document]
    known_events: list[KnownEvent]
    news_index: list[dict]  # vendor news items (symbol, published_at), for attention counts
    measurements: Annotated[list[Measurement], operator.add]
    macro_measurements: Annotated[list[MacroMeasurement], operator.add]
    macro_snapshots: list[MacroSnapshot]
    blocks: list[tuple[str, list[str], list[tuple[str, str]]]]
    groupings: Annotated[list[GroupingDecision], operator.add]
    hard: dict
    stories: list[Story]
    relations: Annotated[list[Relation], operator.add]
    snapshots: list[AgentSnapshot]
    readings: Annotated[list[dict], operator.add]
    quarantined: Annotated[list[Quarantine], operator.add]
    results: list[AgentSnapshot]


class SourceState(TypedDict, total=False):
    document: Document
    symbol: str
    outputs: Annotated[list[tuple], operator.add]  # (feature, labels, agreement)
    errors: Annotated[list[tuple], operator.add]  # (feature, message)
    measurements: Annotated[list[Measurement], operator.add]
    macro_measurements: Annotated[list[MacroMeasurement], operator.add]
    quarantined: Annotated[list[Quarantine], operator.add]


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _error(exc: Exception) -> str:
    return str(exc)[:500]


def build_source_subgraph(route: str, model: SampledModel, strict: bool = False):
    """Feature specialists for one route, in parallel, then deterministic validation."""
    features = SOURCE_FEATURES[route]

    def specialist(feature: str):
        def run(state: SourceState):
            try:
                labelled = model.extract(feature, state["document"], state["symbol"])
            except ValueError as exc:
                if strict:
                    raise
                return {"errors": [(feature, _error(exc))]}
            return {"outputs": [(feature, labelled.value, labelled.agreement)]}

        return run

    def validate(state: SourceState):
        document, symbol = state["document"], state["symbol"]
        outputs = {feature: value for feature, value, _ in state.get("outputs", [])}
        agreement = {k: v for _, _, a in state.get("outputs", []) for k, v in a.items()}
        errors = list(state.get("errors", []))
        stage = "extract" if errors else "validate"
        for feature in features:
            output = outputs.get(feature)
            if output is None and not any(f == feature for f, _ in errors):
                errors.append((feature, "missing output"))
            elif output is not None and output.quote is not None and not quote_in_text(
                output.quote, rules.agent_text(document.text)
            ):
                errors.append((feature, "quote not found in the text"))
        if errors:
            if strict:
                raise ValueError(f"{document.document_id}: {errors}")
            return {
                "quarantined": [
                    Quarantine(
                        stage=stage, symbol=symbol, document_ids=[document.document_id],
                        feature=",".join(sorted({f for f, _ in errors})),
                        error="; ".join(f"{f}: {m}" for f, m in sorted(errors)),
                    )
                ]
            }
        if route in MACRO_SUBGRAPHS:
            stance = outputs["policy_stance"]
            return {
                "macro_measurements": [
                    MacroMeasurement(
                        document_id=document.document_id, symbol=symbol,
                        kind=rules.fed_kind(document.document_id), source=document.source,
                        available_at=rules.available_at(document),
                        text_sha256=_sha256(document.text),
                        event_ids=document.event_ids, collection=document.collection,
                        model=model.name, prompt_version=PROMPT_VERSION,
                        policy_stance=stance, policy_focus=outputs["policy_focus"],
                        policy_guidance=outputs["policy_guidance"],
                        stance_score=rules.stance_score(stance.stance, stance.magnitude),
                        agreement=dict(sorted(agreement.items())),
                    )
                ]
            }
        event = outputs["event"]
        return {
            "measurements": [
                Measurement(
                    document_id=document.document_id,
                    symbol=symbol,
                    source=document.source,
                    source_type=document.source_type,
                    section=rules.transcript_section(document)
                    if document.source_type == "transcript" else None,
                    credibility=rules.credibility(document.source_type, document.source),
                    available_at=rules.available_at(document),
                    text_sha256=_sha256(document.text),
                    event_ids=document.event_ids,
                    engagement=document.engagement,
                    collection=document.collection,
                    text_kind=document.text_kind,
                    flags=rules.flags(
                        document.text,
                        outputs["integrity"].manipulation if outputs.get("integrity") else None,
                        document.published_at,
                    ),
                    model=model.name,
                    prompt_version=PROMPT_VERSION,
                    event=event,
                    fact=outputs.get("fact"),
                    crowd=outputs.get("crowd"),
                    integrity=outputs.get("integrity"),
                    relevance=outputs["relevance"],
                    management=outputs.get("management"),
                    qa_pressure=outputs.get("qa_pressure"),
                    tone=rules.tone(event.direction, event.magnitude),
                    agreement=dict(sorted(agreement.items())),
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


def build_graph(base_model: AgentModel, samples: int = 1, strict: bool = False):
    model = SampledModel(base_model, samples)

    def prepare(state: GraphState):
        as_of = state["as_of"]
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must include a timezone")
        hours = state["window_hours"]
        if hours <= 0:
            raise ValueError("window_hours must be positive")
        # FED is not a stock: its documents always go to the macro branch.
        universe = sorted({s.strip().upper() for s in state["symbols"]} - {rules.FED_SYMBOL})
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
            (d for d in seen.values() if start < rules.available_at(d) <= as_of),
            key=lambda d: d.document_id,
        )
        events = [KnownEvent.model_validate(e) for e in state.get("events", [])]
        return {
            "eligible": eligible,
            "symbols": universe,
            "known_events": [e for e in events if e.available_at <= as_of],
        }

    def dispatch_sources(state: GraphState):
        sends = []
        for document in state["eligible"]:
            route = rules.route(document)
            if route in MACRO_SUBGRAPHS:
                sends.append(Send(route, {"document": document, "symbol": rules.FED_SYMBOL}))
                continue
            sends += [Send(route, {"document": document, "symbol": symbol})
                      for symbol in sorted(set(document.symbols) & set(state["symbols"]))]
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
        ids = sorted(d.document_id for d in documents)
        # Known same-story documents are one unit: the agent sorts units, code expands them.
        units, members = analytics.collapse_units(documents, together)
        try:
            if len(units) == 1:
                forward = backward = [[units[0].document_id]]
                check, repaired = "stable", False
            else:
                forward, backward, check, repaired = model.group_both(symbol, units, [])
            forward = analytics.expand_units(forward, members)
            backward = analytics.expand_units(backward, members)
        except ValueError as exc:
            if strict:
                raise
            return {
                "groupings": [
                    GroupingDecision(
                        symbol=symbol, document_ids=ids, hard_links=payload["hard"],
                        method="failed", forward=None, backward=None, stable=None,
                        final=[[i] for i in ids],
                    )
                ],
                "quarantined": [Quarantine(stage="group", symbol=symbol, document_ids=ids,
                                           error=_error(exc))],
            }
        stable = check == "stable"
        return {
            "groupings": [
                GroupingDecision(
                    symbol=symbol,
                    document_ids=ids,
                    hard_links=payload["hard"],
                    method="llm_both_orders",
                    forward=forward,
                    backward=backward,
                    stable=stable,
                    order_check=check,
                    units=len(units),
                    repaired=repaired,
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
        base = {"story_id": story.story_id, "anchor_id": earlier.document_id,
                "other_id": later.document_id}
        try:
            relation, check = model.relate_both(story.symbol, earlier, later)
        except ValueError as exc:
            if strict:
                raise
            return {
                "relations": [Relation(**base, relation="uncertain", method="failed")],
                "quarantined": [Quarantine(stage="relate", symbol=story.symbol,
                                           document_ids=[earlier.document_id, later.document_id],
                                           error=_error(exc))],
            }
        return {
            "relations": [
                Relation(**base, relation=relation, method="llm_both_orders", order_check=check)
            ]
        }

    def build_snapshots(state: GraphState):
        measurements = sorted(state.get("measurements", []), key=lambda m: (m.symbol, m.document_id))
        macro = sorted(state.get("macro_measurements", []), key=lambda m: m.document_id)
        fed_in_window = any(rules.route(d) in MACRO_SUBGRAPHS for d in state["eligible"])
        return {
            "macro_snapshots": [
                analytics.macro_snapshot(rules.FED_SYMBOL, state["as_of"], state["window_hours"],
                                         model.name, macro, state.get("macro_history", []))
            ] if fed_in_window else [],
            "snapshots": [
                analytics.snapshot(
                    symbol, state["as_of"], state["window_hours"], model.name, measurements,
                    state["stories"], state["known_events"], state.get("history", []),
                    news_available=analytics.news_available(
                        state.get("news_index"), symbol, state["as_of"], state["window_hours"]),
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
        payloads = tuple(
            analytics.reading_payload(snap, mine, payload["relations"], reverse=reverse)
            for reverse in (False, True)
        )
        try:
            reading, check = model.read_both(snap.symbol, payloads, ids)
        except ValueError as exc:
            if strict:
                raise
            return {
                "readings": [{"symbol": snap.symbol, "reading": None, "stable": None,
                              "check": None}],
                "quarantined": [Quarantine(stage="read", symbol=snap.symbol,
                                           document_ids=sorted(ids), error=_error(exc))],
            }
        return {"readings": [{"symbol": snap.symbol, "reading": reading,
                              "stable": check == "stable", "check": check}]}

    def finalize(state: GraphState):
        readings = {r["symbol"]: r for r in state.get("readings", [])}
        quarantined = state.get("quarantined", [])
        results = []
        for snap in state["snapshots"]:
            found = readings.get(snap.symbol)
            results.append(
                snap.model_copy(
                    update={
                        "reading": found["reading"] if found else None,
                        "reading_order_stable": found["stable"] if found else None,
                        "reading_order_check": found["check"] if found else None,
                        "quarantined_count": sum(q.symbol == snap.symbol for q in quarantined),
                    }
                )
            )
        macro = [
            m.model_copy(update={"quarantined_count": sum(q.symbol == m.symbol
                                                          for q in quarantined)})
            for m in state.get("macro_snapshots", [])
        ]
        return {"results": sorted(results, key=lambda s: s.symbol), "macro_snapshots": macro}

    graph = StateGraph(GraphState)
    graph.add_node("prepare", prepare)
    for source_type in SOURCE_FEATURES:
        graph.add_node(source_type, build_source_subgraph(source_type, model, strict))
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
