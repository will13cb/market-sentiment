"""Deterministic rules (bookkeeping, not prediction).

Every rule the code applies after the LLM has labelled a document lives here. They are
fixed in advance and versioned: change any value and bump RULES_VERSION, because
snapshots computed under different rules are not comparable.
"""

import re

RULES_VERSION = "rules-4"

# Tone of one measurement = direction sign x magnitude weight, in [-1, 1].
DIRECTION_SIGN = {"positive": 1.0, "negative": -1.0, "mixed": 0.0, "neutral": 0.0}
MAGNITUDE_WEIGHT = {"small": 1 / 3, "medium": 2 / 3, "large": 1.0}

# Documents that only mention a stock in passing are counted but excluded from tone,
# stories and coverage.
EXCLUDED_RELEVANCE = {"mention"}

# Manipulative text is flagged. A document is flagged if the regex patterns match
# (obvious instructions to an AI, matched case-insensitively) OR the integrity agent
# labels it. What each flag does is set by EXCLUDING_FLAGS below.
INJECTION_PATTERNS = (
    r"ignore (all |any )?(the )?(previous|prior|above) instructions",
    r"disregard (all |any )?(the )?(previous|prior|above)",
    r"(you are|act as) (now )?(an? )?(ai|assistant|language model)",
    r"(rate|score|label|classify) (this|it|\$?[a-z]{1,5}) as",
    r"system prompt",
)

MANIPULATION_FLAGS = {
    "instructions_to_ai": "prompt_injection",
    "promotion_spam": "promotion_spam",
}
# Only these flags exclude a document from tone, stories and coverage. A spam flag is
# recorded and counted but the document stays scored, so a false spam flag can't
# silently delete crowd data.
EXCLUDING_FLAGS = {"prompt_injection"}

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

# Repeated samples: a label whose majority is shared by fewer than this share of the
# samples counts as low agreement (with 3 samples: no two samples agreed).
LOW_AGREEMENT = 2 / 3

# Agents read at most this many characters of a document (full text is stored); quotes
# are checked against the same excerpt. Collectors split long documents into sections.
AGENT_TEXT_CHARS = 6000
# The grouping agent sees many documents at once, so it reads a shorter excerpt of each.
GROUP_TEXT_CHARS = 1500

# Crowd intensity on a 0-1 scale.
INTENSITY_SCORE = {"low": 1 / 3, "medium": 2 / 3, "high": 1.0}

# Fact vs perception: claims counted as factual, and only from these source types (a
# social post is never factual, whatever label it gets); everything else in news and
# social is perception (framing, opinion, rumour, crowd mood).
FACTUAL_CLAIMS = {"confirmed_fact"}
FACTUAL_SOURCE_TYPES = {"filing", "news"}
DIVERGENCE_THRESHOLD = 0.5  # |perceived - factual| at or above this is flagged

# Story grouping: the grouping agent sorts each symbol's scored documents into stories.
# Code adds only facts (documents sharing an event ID or identical text stay together)
# and, above GROUP_MAX_DOCUMENTS, a cost guard: documents are split into blocks that
# share a distinctive token (a number or a capitalised name) and each block is grouped
# separately.
GROUP_MAX_DOCUMENTS = 25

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


def agent_text(text: str, limit: int = AGENT_TEXT_CHARS) -> str:
    """The excerpt of a document that agents read."""
    return text[:limit]


def credibility(source_type: str, source: str) -> str:
    if source_type in {"filing", "fed"}:
        return "official"
    if source_type == "social":
        return "social"
    return "established_news" if source.lower() in ESTABLISHED_NEWS_SOURCES else "other_news"


def flags(text: str, manipulation: str | None = None) -> list[str]:
    """Flags from the regex patterns and the integrity agent's label, combined."""
    found = set()
    if any(re.search(p, text.lower()) for p in INJECTION_PATTERNS):
        found.add("prompt_injection")
    if manipulation in MANIPULATION_FLAGS:
        found.add(MANIPULATION_FLAGS[manipulation])
    return sorted(found)


def is_factual(source_type: str, claim_status: str) -> bool:
    return source_type == "filing" or (
        source_type in FACTUAL_SOURCE_TYPES and claim_status in FACTUAL_CLAIMS
    )
