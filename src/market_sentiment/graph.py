from datetime import datetime, timedelta
from statistics import mean, pstdev
from typing import TypedDict
from zoneinfo import ZoneInfo

from langgraph.graph import END, START, StateGraph

from .models import Document, FeatureRow, ScoredDocument
from .scorers import Scorer


class State(TypedDict, total=False):
    documents: list[dict]
    as_of: datetime
    window_hours: int
    symbols: list[str]
    eligible: list[Document]
    scored: list[ScoredDocument]
    features: list[FeatureRow]


def build_graph(scorer: Scorer):
    """Validate/deduplicate -> score -> aggregate. No IO inside the graph."""

    def prepare(state: State):
        cutoff = state["as_of"]
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("as_of must include a timezone")
        hours = state["window_hours"]
        if hours <= 0:
            raise ValueError("window_hours must be positive")
        universe = sorted({symbol.strip().upper() for symbol in state["symbols"]})
        if not universe or any(not symbol for symbol in universe):
            raise ValueError("provide at least one nonempty symbol")
        seen: dict[str, Document] = {}
        for item in state["documents"]:
            document = Document.model_validate(item)
            prior = seen.get(document.document_id)
            if prior is not None and prior != document:
                raise ValueError(f"conflicting document_id: {document.document_id}")
            seen[document.document_id] = document
        eligible = [
            doc
            for doc in seen.values()
            if cutoff - timedelta(hours=hours) < doc.available_at <= cutoff
        ]
        return {"eligible": sorted(eligible, key=lambda doc: doc.document_id), "symbols": universe}

    def score(state: State):
        scored = []
        for document in state["eligible"]:
            for symbol in sorted(set(document.symbols) & set(state["symbols"])):
                result = scorer.score(document, symbol)
                scored.append(
                    ScoredDocument(
                        document=document, symbol=symbol, score=result.score, scorer=scorer.name
                    )
                )
        return {"scored": scored}

    def aggregate(state: State):
        features = []
        for symbol in state["symbols"]:
            scores = [item.score for item in state["scored"] if item.symbol == symbol]
            n = len(scores)
            features.append(
                FeatureRow(
                    symbol=symbol,
                    trading_date=state["as_of"]
                    .astimezone(ZoneInfo("America/New_York"))
                    .date()
                    .isoformat(),
                    as_of=state["as_of"],
                    window_hours=state["window_hours"],
                    scorer=scorer.name,
                    sentiment_mean=mean(scores) if n else None,
                    sentiment_std=pstdev(scores) if n else None,
                    sentiment_positive_share=sum(s > 0.05 for s in scores) / n if n else None,
                    sentiment_negative_share=sum(s < -0.05 for s in scores) / n if n else None,
                    sentiment_document_count=n,
                )
            )
        return {"features": features}

    graph = StateGraph(State)
    graph.add_node("prepare", prepare)
    graph.add_node("score", score)
    graph.add_node("aggregate", aggregate)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "score")
    graph.add_edge("score", "aggregate")
    graph.add_edge("aggregate", END)
    return graph.compile()
