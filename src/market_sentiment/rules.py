"""Deterministic rules (bookkeeping, not prediction).

Every rule the code applies after the LLM has labelled a document lives here. They are
fixed in advance and versioned: change any value and bump RULES_VERSION, because
snapshots computed under different rules are not comparable.
"""

import re

RULES_VERSION = "rules-6"

# Tone of one measurement = direction sign x magnitude weight, in [-1, 1].
DIRECTION_SIGN = {"positive": 1.0, "negative": -1.0, "mixed": 0.0, "neutral": 0.0}
MAGNITUDE_WEIGHT = {"small": 1 / 3, "medium": 2 / 3, "large": 1.0}

# Documents that only mention a stock in passing, are mainly about a peer, or are market
# roundups are counted but excluded from tone, stories and coverage.
EXCLUDED_RELEVANCE = {"mention", "peer", "roundup"}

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
# social post is never factual, whatever label it gets); everything else is perception
# (framing, opinion, rumour, crowd mood). Earnings-call prepared remarks can be factual;
# the Q&A (analysts' questions and unscripted answers) counts as perception.
FACTUAL_CLAIMS = {"confirmed_fact"}
FACTUAL_SOURCE_TYPES = {"filing", "news", "transcript_prepared"}

# Earnings-call labels on a numeric scale. UNCALIBRATED ASSUMPTIONS, like SUFFICIENCY.
MANAGEMENT_TONE_SCORE = {"confident": 1.0, "cautious": 0.0, "defensive": -1.0}
SKEPTICISM_SCORE = {"low": 0.0, "medium": 0.5, "high": 1.0}

# Fed text: hawkish (tighter policy) is +, dovish is -, times the stated magnitude.
STANCE_SIGN = {"hawkish": 1.0, "dovish": -1.0, "neutral": 0.0, "mixed": 0.0}
CERTAINTY_SCORE = {"low": 1 / 3, "medium": 2 / 3, "high": 1.0}
FED_SYMBOL = "FED"

# Narrative is not read from summaries. A headline + vendor summary is enough to detect an
# event and judge relevance, not to measure tone or framing: such documents go to the
# news_summary route (event and relevance only) and are left out of every tone feature.
NARRATIVE_TEXT_KINDS = {"full"}
# Flags that keep a document out of tone (it still counts for events and relevance).
TONE_EXCLUDING_FLAGS = {"possible_later_edit"}

# Earnings calls are spoken live: prepared remarks are public at the call's start, the Q&A
# about this many minutes later (replay transcripts are stamped at the call start).
QA_OFFSET_MINUTES = 30

# A re-fetched page may have been edited after publication. A date written next to an
# "updated"/"correction" marker that falls after the publication day flags the document.
# This is a partial guard: an undated edit ("shares fell 6% after ...") can't be seen.
LATER_EDIT_MARKERS = r"(?:updated|update|corrected|correction|editor's note|edited)"
DIVERGENCE_THRESHOLD = 0.5  # |perceived - factual| at or above this is flagged

# Story grouping: the grouping agent sorts each symbol's scored documents into stories.
# Code adds only facts (documents sharing an event ID or identical text stay together)
# and, above GROUP_MAX_DOCUMENTS, a cost guard: documents are split into blocks that
# share a distinctive token (a number or a capitalised name) and each block is grouped
# separately.
GROUP_MAX_DOCUMENTS = 25

# Source types expected to cover each kind of event, for the source-breadth measure.
EXPECTED_SOURCES = {
    "earnings": {"filing", "news", "social", "transcript"},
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


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE = re.compile(
    r"(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<day>\d{1,2})"
    r"(?:,?\s+(?P<year>\d{4}))?|(?P<iso>\d{4}-\d{2}-\d{2})", re.I)


def later_edit(text: str, published_at) -> bool:
    """True if an update/correction marker is followed, within 40 characters, by a date
    after the publication day (a page edited after it was first published)."""
    from datetime import date

    for marker in re.finditer(LATER_EDIT_MARKERS, text, re.I):
        found = _DATE.search(text[marker.end(): marker.end() + 40])
        if not found:
            continue
        if found.group("iso"):
            day = date.fromisoformat(found.group("iso"))
        else:
            year = int(found.group("year") or published_at.year)
            try:
                day = date(year, _MONTHS[found.group("mon").lower()[:3]], int(found.group("day")))
            except ValueError:
                continue
        if day > published_at.date():
            return True
    return False


def scores_tone(measurement) -> bool:
    """Whether a measurement may count toward tone, perceived tone or any tone feature."""
    return (measurement.text_kind in NARRATIVE_TEXT_KINDS
            and not set(measurement.flags) & TONE_EXCLUDING_FLAGS)


def available_at(document):
    """When the document's content was public: max(published_at, observed_at), plus the Q&A
    offset for earnings-call Q&A sections."""
    from datetime import timedelta

    base = document.available_at
    if document.source_type == "transcript" and transcript_section(document) == "qa":
        return base + timedelta(minutes=QA_OFFSET_MINUTES)
    return base


def stance_score(stance: str, magnitude: str) -> float:
    return STANCE_SIGN[stance] * MAGNITUDE_WEIGHT[magnitude]


def transcript_section(document) -> str | None:
    """"prepared" or "qa" for a transcript: the field if set, else the ID suffix."""
    if document.section:
        return document.section
    tail = document.document_id.rsplit(":", 1)[-1]
    return "qa" if tail.startswith("qa") else "prepared" if tail.startswith("prepared") else None


def route(document) -> str:
    """The subgraph a document goes to: its source type, except transcripts, which go to
    `transcript_prepared` or `transcript_qa` (prepared when the section is unknown)."""
    if document.source_type == "transcript":
        return "transcript_qa" if transcript_section(document) == "qa" else "transcript_prepared"
    if document.source_type == "news" and document.text_kind not in NARRATIVE_TEXT_KINDS:
        return "news_summary"
    return document.source_type


def fed_kind(document_id: str) -> str:
    """`fed:statement:20261028` -> "statement"."""
    parts = document_id.split(":")
    kind = parts[1] if len(parts) > 2 and parts[0] == "fed" else "other"
    return kind if kind in {"statement", "presconf", "minutes"} else "other"


def credibility(source_type: str, source: str) -> str:
    if source_type in {"filing", "fed"}:
        return "official"
    if source_type == "transcript":
        return "company"
    if source_type == "social":
        return "social"
    return "established_news" if source.lower() in ESTABLISHED_NEWS_SOURCES else "other_news"


def flags(text: str, manipulation: str | None = None, published_at=None) -> list[str]:
    """Flags from the regex patterns, the integrity agent's label and the later-edit check."""
    found = set()
    if published_at is not None and later_edit(text, published_at):
        found.add("possible_later_edit")
    if any(re.search(p, text.lower()) for p in INJECTION_PATTERNS):
        found.add("prompt_injection")
    if manipulation in MANIPULATION_FLAGS:
        found.add(MANIPULATION_FLAGS[manipulation])
    return sorted(found)


def is_factual(source_type: str, claim_status: str, section: str | None = None) -> bool:
    kind = f"transcript_{section or 'prepared'}" if source_type == "transcript" else source_type
    return kind == "filing" or (kind in FACTUAL_SOURCE_TYPES and claim_status in FACTUAL_CLAIMS)
