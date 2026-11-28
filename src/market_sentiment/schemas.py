"""Schemas for the multi-agent pipeline.

Every LLM output is a closed set of labels plus a verbatim quote. Extra fields are
rejected, so no model-written rationale can be stored or passed to a later step.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .models import EventType

Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]

SourceType = Literal["news", "filing", "social", "transcript", "fed"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# --- Specialist outputs (LLM) -------------------------------------------------------


class EventFeatures(_Strict):
    event_type: EventType
    direction: Literal["positive", "negative", "mixed", "neutral"]
    magnitude: Literal["small", "medium", "large"]
    orientation: Literal["reported", "forward_looking", "none"]
    quote: Quote


class FactFeatures(_Strict):
    claim_status: Literal["confirmed_fact", "attributed_report", "rumor", "opinion"]
    hedging: Literal["none", "some", "heavy"]
    quote: Quote


class CrowdFeatures(_Strict):
    emotion: Literal["fear", "greed", "hype", "anger", "optimism", "neutral", "mixed"]
    intensity: Literal["low", "medium", "high"]
    sarcasm: bool
    quote: Quote


class RelevanceFeatures(_Strict):
    # "peer": mainly about a competitor or the sector; "roundup": a market wrap or list of
    # movers. Both, like "mention", are counted but not scored for this stock.
    relevance: Literal["primary", "secondary", "mention", "peer", "roundup"]
    stance: Literal["bullish", "bearish", "neutral", "mixed"]
    quote: Quote


class IntegrityFeatures(_Strict):
    """Is the text trying to manipulate a reader or an AI, rather than inform?"""

    manipulation: Literal["none", "instructions_to_ai", "promotion_spam"]
    # Required unless manipulation is "none".
    quote: Quote | None = None

    @model_validator(mode="after")
    def quote_when_flagged(self):
        if self.manipulation != "none" and not self.quote:
            raise ValueError("a manipulation label needs the manipulative quote")
        return self


class ManagementFeatures(_Strict):
    """Earnings-call prepared remarks: how management presents the business."""

    tone: Literal["confident", "cautious", "defensive"]
    guidance: Literal["raised", "maintained", "lowered", "none"]
    quote: Quote


class QAPressureFeatures(_Strict):
    """Earnings-call Q&A: how hard analysts push, and on what."""

    skepticism: Literal["low", "medium", "high"]
    topic: Literal["margins", "growth", "guidance", "costs", "competition", "capital_return",
                   "regulation", "ai", "other"]
    quote: Quote


class PolicyStanceFeatures(_Strict):
    """Fed text: the monetary-policy stance it expresses."""

    stance: Literal["hawkish", "dovish", "neutral", "mixed"]
    magnitude: Literal["small", "medium", "large"]
    quote: Quote


class PolicyFocusFeatures(_Strict):
    focus: Literal["inflation", "labor", "growth", "financial_conditions", "balance_sheet",
                   "other"]
    quote: Quote


class PolicyGuidanceFeatures(_Strict):
    path: Literal["easing", "holding", "tightening", "unclear"]
    certainty: Literal["low", "medium", "high"]
    quote: Quote


FEATURE_MODELS: dict[str, type[_Strict]] = {
    "event": EventFeatures,
    "fact": FactFeatures,
    "crowd": CrowdFeatures,
    "relevance": RelevanceFeatures,
    "integrity": IntegrityFeatures,
    "management": ManagementFeatures,
    "qa_pressure": QAPressureFeatures,
    "policy_stance": PolicyStanceFeatures,
    "policy_focus": PolicyFocusFeatures,
    "policy_guidance": PolicyGuidanceFeatures,
}

# Subgraph -> its feature specialists. A document goes to one subgraph (rules.route):
# its source type, except transcripts, which split into prepared remarks and Q&A.
# Filings have no crowd emotion to measure; news gets it as "tone of coverage".
SOURCE_FEATURES: dict[str, tuple[str, ...]] = {
    "news": ("event", "fact", "crowd", "relevance", "integrity"),
    # Headline + summary only: enough to detect the event and judge relevance, not to
    # measure narrative (rules.NARRATIVE_TEXT_KINDS).
    "news_summary": ("event", "relevance"),
    "filing": ("event", "fact", "relevance"),
    "social": ("event", "fact", "crowd", "relevance", "integrity"),
    "transcript_prepared": ("event", "fact", "relevance", "management"),
    "transcript_qa": ("event", "fact", "relevance", "qa_pressure"),
    "fed": ("policy_stance", "policy_focus", "policy_guidance"),
}
# Subgraphs whose documents describe the economy, not one stock: they produce macro
# measurements and a separate macro snapshot, and skip stories and relations.
MACRO_SUBGRAPHS = {"fed"}


class RelationLabel(_Strict):
    relation: Literal["confirms", "contradicts", "adds_new", "repeats", "unrelated"]


class StoryGrouping(_Strict):
    """The grouping agent's answer: every document ID exactly once, in story groups."""

    stories: list[list[str]] = Field(min_length=1)


class Reading(_Strict):
    direction: Literal["bullish", "bearish", "neutral", "mixed"]
    confidence: Literal["low", "medium", "high"]
    key_driver_story_ids: list[str] = Field(max_length=3)


# --- Records produced by the graph ------------------------------------------------


class Measurement(_Strict):
    """Everything measured about one document for one symbol."""

    document_id: str
    symbol: str
    source: str
    source_type: SourceType
    section: Literal["prepared", "qa"] | None = None
    credibility: Literal["official", "company", "established_news", "other_news", "social"]
    available_at: datetime
    text_sha256: str
    event_ids: list[str]
    engagement: int | None
    collection: Literal["live", "replay"] = "live"
    text_kind: Literal["full", "summary"] = "full"
    flags: list[str]
    model: str
    prompt_version: str
    event: EventFeatures
    fact: FactFeatures | None  # None for summary-only news (news_summary route)
    crowd: CrowdFeatures | None
    integrity: IntegrityFeatures | None
    relevance: RelevanceFeatures
    management: ManagementFeatures | None = None
    qa_pressure: QAPressureFeatures | None = None
    tone: float = Field(ge=-1, le=1)
    # Per label, the share of repeated samples that gave the majority answer, e.g.
    # {"event.direction": 0.67}. All 1.0 with one sample.
    agreement: dict[str, float] = Field(default_factory=dict)


class MacroMeasurement(_Strict):
    """Everything measured about one Fed document."""

    document_id: str
    symbol: str  # "FED"
    kind: Literal["statement", "presconf", "minutes", "other"]
    source: str
    available_at: datetime
    text_sha256: str
    event_ids: list[str]
    collection: Literal["live", "replay"] = "live"
    model: str
    prompt_version: str
    policy_stance: PolicyStanceFeatures
    policy_focus: PolicyFocusFeatures
    policy_guidance: PolicyGuidanceFeatures
    stance_score: float = Field(ge=-1, le=1)  # hawkish +, dovish -, x magnitude
    agreement: dict[str, float] = Field(default_factory=dict)


class MacroSnapshot(_Strict):
    """The Fed at a cutoff: what its own texts in the window say. Not mapped to stocks."""

    schema_version: Literal["macro-2"] = "macro-2"
    symbol: str
    as_of: datetime
    window_hours: int
    model: str
    document_count: int
    meetings: list[str]
    stance_counts: dict[str, int]
    # Mean of the per-kind means, so statement, press conference and minutes count equally.
    stance_balance: float | None
    stance_balance_sections: float | None  # every section counted once (Chair-heavy)
    stance_balance_by_kind: dict[str, float]
    statement_presser_gap: float | None
    focus_counts: dict[str, int]
    guidance_counts: dict[str, int]
    guidance_certainty_mean: float | None
    previous_as_of: datetime | None
    stance_change: float | None
    replay_share: float | None
    label_agreement_mean: float | None
    quarantined_count: int
    rules_version: str


class HardLink(_Strict):
    """Two documents known to be one story without judgement."""

    document_a: str
    document_b: str
    method: Literal["shared_event_id", "identical_text"]


# Outcome of asking an order-sensitive question in both orders, k samples each:
# "stable": the two orders' majority answers agree.
# "order_effect": they disagree, and each order's own samples were unanimous.
# "noise": they disagree, and the samples within an order disagreed too.
# "undetermined": they disagree, but with one sample per order the cause can't be told.
OrderCheck = Literal["stable", "order_effect", "noise", "undetermined"]


class Quarantine(_Strict):
    """A step that gave no valid answer after retries; the run continued without it."""

    stage: Literal["extract", "validate", "group", "relate", "read"]
    symbol: str
    document_ids: list[str]
    feature: str | None = None
    error: str


class GroupingDecision(_Strict):
    """How one symbol's documents were grouped into stories, for audit."""

    symbol: str
    document_ids: list[str]
    hard_links: list[HardLink]
    method: Literal["single_document", "llm_both_orders", "failed"]
    forward: list[list[str]] | None
    backward: list[list[str]] | None
    # True if both orders gave the same grouping. If not, documents stay together only
    # where both orders put them together. A failed grouping keeps every document apart.
    stable: bool | None
    order_check: OrderCheck | None = None
    # Units the agent actually sorted (hard-linked documents collapsed into one), and
    # whether an answer that left ids out was repaired with single-document stories.
    units: int | None = None
    repaired: bool = False
    final: list[list[str]]


class Relation(_Strict):
    story_id: str
    anchor_id: str
    other_id: str
    relation: Literal["confirms", "contradicts", "adds_new", "repeats", "unrelated", "uncertain"]
    method: Literal["identical_text", "llm_both_orders", "failed"]
    order_check: OrderCheck | None = None


class Story(_Strict):
    story_id: str
    symbol: str
    document_ids: list[str]
    anchor_id: str
    first_available_at: datetime
    event_ids: list[str]
    event_type: EventType
    source_types: list[str]
    # Mean tone of the members that may score tone (rules.scores_tone); None if none can.
    tone_mean: float | None


class Coverage(_Strict):
    known_events_in_window: int
    known_event_coverage: float | None
    observed_stories: int
    estimated_total_stories: float | None
    estimated_total_low: float | None
    estimated_total_high: float | None
    story_coverage_estimate: float | None
    source_breadth: float | None
    sufficient: bool
    insufficient_reasons: list[str]
    rules_version: str


class AgentSnapshot(_Strict):
    schema_version: Literal["agents-5"] = "agents-5"
    symbol: str
    as_of: datetime
    window_hours: int
    model: str
    document_count: int
    mention_only_count: int
    summary_document_count: int
    later_edit_flagged_count: int
    news_available_count: int | None
    peer_count: int
    roundup_count: int
    off_target_news_share: float | None
    flagged_count: int
    promotion_flagged_count: int
    story_count: int
    tone_mean: float | None  # mean of story tones: each story once
    tone_std: float | None
    tone_mean_documents: float | None  # mean over tone-scoring documents (weighted by count)
    source_tone: dict[str, float]  # news, filing, call_prepared, call_qa, social
    event_type_counts: dict[str, int]
    event_type_tone: dict[str, float]
    claim_status_shares: dict[str, float]
    heavy_hedging_share: float | None
    social_document_count: int
    social_engagement: int
    crowd_emotion_counts: dict[str, int]
    crowd_intensity_mean: float | None
    sarcasm_share: float | None
    stance_agreement: float | None
    transcript_document_count: int
    management_tone_counts: dict[str, int]
    management_guidance_counts: dict[str, int]
    management_tone_mean: float | None
    qa_pressure_mean: float | None
    qa_topic_counts: dict[str, int]
    retail_news_gap: float | None
    factual_tone: float | None
    perceived_tone: float | None
    fact_perception_gap: float | None
    fact_perception_divergent: bool | None
    news_fact_framing_gap: float | None  # news: framing tone minus confirmed-fact tone
    call_prepared_qa_gap: float | None  # earnings call: Q&A tone minus prepared tone
    previous_as_of: datetime | None
    tone_change: float | None
    document_count_change: int | None
    attention_change: int | None
    new_event_types: list[str] | None
    quarantined_count: int
    replay_share: float | None
    label_agreement_mean: float | None
    low_agreement_share: float | None
    coverage: Coverage
    reading: Reading | None
    reading_order_stable: bool | None
    reading_order_check: OrderCheck | None = None
