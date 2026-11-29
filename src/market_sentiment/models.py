"""Input contract: documents to measure and known events used for coverage."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Nonempty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

EventType = Literal[
    "earnings", "guidance", "m_and_a", "legal_regulatory", "analyst", "product", "macro", "other"
]


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must include a timezone")
    return value


class Document(BaseModel):
    """One piece of text: a news article, a filing excerpt or a social post."""

    model_config = ConfigDict(extra="forbid")

    document_id: Nonempty
    text: Nonempty
    source: Nonempty
    source_type: Literal["news", "filing", "social", "transcript", "fed"]
    published_at: datetime
    observed_at: datetime
    symbols: list[Nonempty] = Field(min_length=1)
    event_ids: list[Nonempty] = Field(default_factory=list)
    url: str | None = None
    # Social posts only: upvotes or the platform's equivalent, as observed.
    engagement: int | None = Field(default=None, ge=0)
    # "live": observed_at is when we really first saw it. "replay": collected later for a
    # past window, so observed_at was set to published_at (see ADR 0016). Never mix them up.
    collection: Literal["live", "replay"] = "live"
    # "summary": only a headline and summary were available (paywall, extraction failed).
    text_kind: Literal["full", "summary"] = "full"
    # Transcripts only: prepared remarks or the analyst Q&A. Routes the document to the
    # matching subgraph; when absent, the ID suffix (":prepared-1", ":qa-2") is used.
    section: Literal["prepared", "qa"] | None = None

    @field_validator("published_at", "observed_at")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        return _aware(value)

    @field_validator("symbols")
    @classmethod
    def unique_symbols(cls, values: list[str]) -> list[str]:
        return sorted({value.upper() for value in values})

    @property
    def available_at(self) -> datetime:
        return max(self.published_at, self.observed_at)


class KnownEvent(BaseModel):
    """An event known from an official record (8-K filing, earnings calendar)."""

    model_config = ConfigDict(extra="forbid")

    event_id: Nonempty
    symbol: Nonempty
    event_type: EventType
    available_at: datetime
    source: Nonempty

    @field_validator("available_at")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        return _aware(value)

    @field_validator("symbol")
    @classmethod
    def upper(cls, value: str) -> str:
        return value.upper()


def latest_documents(records: list) -> list:
    """One record per document ID, the last one given (documents or their JSON dicts).

    The archive is append-only: a corrected document (e.g. a filing re-downloaded because
    the first copy was the EDGAR viewer's placeholder) is a new line with the same ID, in
    a later file. Inputs are read in the order given, so the latest copy wins and keeps
    the first copy's position."""
    def key(r):
        return r["document_id"] if isinstance(r, dict) else r.document_id

    last = {key(r): r for r in records}
    seen, out = set(), []
    for r in records:
        k = key(r)
        if k not in seen:
            seen.add(k)
            out.append(last[k])
    return out
