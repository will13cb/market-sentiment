"""Deterministic rules (bookkeeping, not prediction).

Every rule the code applies after the LLM has labelled a document lives here. They are
fixed in advance and versioned: change any value and bump RULES_VERSION, because
snapshots computed under different rules are not comparable.
"""

import re

RULES_VERSION = "rules-2"

# Tone of one measurement = direction sign x magnitude weight, in [-1, 1].
DIRECTION_SIGN = {"positive": 1.0, "negative": -1.0, "mixed": 0.0, "neutral": 0.0}
MAGNITUDE_WEIGHT = {"small": 1 / 3, "medium": 2 / 3, "large": 1.0}

# Documents that only mention a stock in passing are counted but excluded from tone,
# stories and coverage.
EXCLUDED_RELEVANCE = {"mention"}

# Text that tries to instruct the model is flagged and excluded from tone, stories and
# coverage (counted, like passing mentions). Matched case-insensitively.
INJECTION_PATTERNS = (
    r"ignore (all |any )?(the )?(previous|prior|above) instructions",
    r"disregard (all |any )?(the )?(previous|prior|above)",
    r"(you are|act as) (now )?(an? )?(ai|assistant|language model)",
    r"(rate|score|label|classify) (this|it|\$?[a-z]{1,5}) as",
    r"system prompt",
)

# Source credibility tier, from the source type and source name (lowercase).
ESTABLISHED_NEWS_SOURCES = {
    "reuters",
    "bloomberg",
    "dow-jones",
    "associated-press",
    "wsj",
    "financial-times",
    "cnbc",
    "synthetic-wire",
}

# Crowd intensity on a 0-1 scale.
INTENSITY_SCORE = {"low": 1 / 3, "medium": 2 / 3, "high": 1.0}

# Fact vs perception: claims counted as factual, and only from these source types (a
# social post is never factual, whatever label it gets); everything else in news and
# social is perception (framing, opinion, rumour, crowd mood).
FACTUAL_CLAIMS = {"confirmed_fact"}
FACTUAL_SOURCE_TYPES = {"filing", "news"}
DIVERGENCE_THRESHOLD = 0.5  # |perceived - factual| at or above this is flagged

# Story linking: code proposes, the same-story agent decides, code clusters.
# Documents for one symbol are linked by code when they share an event ID or have
# identical text. Any other pair within LINK_CANDIDATE_HOURS becomes a candidate when it
# has the same event type or word-trigram Jaccard similarity >= LINK_CANDIDATE_JACCARD.
# Candidates are judged by the LLM in both orders and linked only if both say yes. At most
# LINK_MAX_CANDIDATES per symbol (most similar first) are judged, to bound cost.
LINK_CANDIDATE_HOURS = 24
LINK_CANDIDATE_JACCARD = 0.2
LINK_MAX_CANDIDATES = 30

# Source types expected to cover each kind of event, for the source-breadth measure.
EXPECTED_SOURCES = {
    "earnings": {"filing", "news", "social"},
    "guidance": {"filing", "news"},
    "m_and_a": {"filing", "news"},
    "legal_regulatory": {"filing", "news"},
    "analyst": {"news"},
    "product": {"news", "social"},
    "macro": {"news"},
    "other": {"news"},
}

# Sufficiency: a snapshot is "enough to say something" only if it has enough documents
# and every coverage measure that can be computed passes. A measure that can't be
# computed (shown as None, e.g. no known events in the window) neither passes nor fails.
# These thresholds are UNCALIBRATED ASSUMPTIONS, chosen in advance, not fitted. Calibrate
# them against the hand-labelled set or outcomes, and bump RULES_VERSION when they change.
SUFFICIENCY = {
    "min_documents": 3,
    "min_known_event_coverage": 0.5,
    "min_story_coverage": 0.5,
    "min_source_breadth": 0.5,
}


def tone(direction: str, magnitude: str) -> float:
    return DIRECTION_SIGN[direction] * MAGNITUDE_WEIGHT[magnitude]


def credibility(source_type: str, source: str) -> str:
    if source_type == "filing":
        return "official"
    if source_type == "social":
        return "social"
    return "established_news" if source.lower() in ESTABLISHED_NEWS_SOURCES else "other_news"


def flags(text: str) -> list[str]:
    """Deterministic flags on the raw text."""
    lowered = text.lower()
    return ["prompt_injection"] if any(re.search(p, lowered) for p in INJECTION_PATTERNS) else []


def is_factual(source_type: str, claim_status: str) -> bool:
    return source_type == "filing" or (
        source_type in FACTUAL_SOURCE_TYPES and claim_status in FACTUAL_CLAIMS
    )
