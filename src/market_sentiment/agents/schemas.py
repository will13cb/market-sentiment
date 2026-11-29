"""Closed schemas for the agents' tool actions and outputs. Extra fields are rejected."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchAction(_Strict):
    tool: Literal["search"]
    query: Short


class ReadAction(_Strict):
    tool: Literal["read"]
    document_id: Short


class Sentence(_Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    document_id: Short
    quote: Quote


class Claim(_Strict):
    """A number the coverage states about the company."""

    metric: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    value: float
    unit: Literal["usd", "usd_million", "usd_billion", "percent", "count", "per_share", "other"]
    document_id: Short
    quote: Quote


class EventRecord(_Strict):
    event_class: str  # a taxonomy class id, or "unclassified"
    proposed_class: Annotated[str, StringConstraints(max_length=40)] | None = None
    title: Short
    summary: list[Sentence] = Field(min_length=1, max_length=4)
    claims: list[Claim] = Field(default_factory=list, max_length=6)


class AnalystFinish(_Strict):
    tool: Literal["finish"]
    output: EventRecord


class Verdict(_Strict):
    claim_index: int = Field(ge=0)
    verdict: Literal["supported", "contradicted", "not_found"]
    document_id: Short | None = None  # the official source checked (filing or transcript)
    quote: Quote | None = None


class VerifierFinish(_Strict):
    tool: Literal["finish"]
    output: list[Verdict]


class Issue(_Strict):
    target: Literal["summary", "claim", "class"]
    index: int = Field(ge=0, default=0)
    problem: Literal["unsupported", "wrong_citation", "misclassified", "missing_key_fact",
                     "duplicate"]


class Review(_Strict):
    verdict: Literal["accept", "revise"]
    issues: list[Issue] = Field(default_factory=list, max_length=6)


class TaxonomyProposal(_Strict):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{2,39}$")]
    name: Short
    definition: Annotated[str, StringConstraints(min_length=10, max_length=300)]
    example_event_ids: list[str] = Field(min_length=2, max_length=10)


class StewardAnswer(_Strict):
    proposals: list[TaxonomyProposal] = Field(default_factory=list, max_length=5)
