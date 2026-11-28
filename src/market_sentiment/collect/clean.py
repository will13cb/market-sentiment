"""Clean extracted article text before anything reads it.

Mechanical text hygiene, not judgement: removes page furniture that extraction keeps
(sponsor disclosures, privacy links, "sign in", bylines, repeated headlines) and detects
teaser or paywall stubs, whose "body" is a link to another page or a subscription offer.
A stub is stored as headline + vendor summary, marked text_kind "summary". Whether an
article is really about the stock stays the relevance agent's job.

Bump CLEANER_VERSION when a pattern changes; re-clean stored news with
`market-sentiment-collect news-reclean` (ADR 0016: new run, old runs retired).
"""

import re

CLEANER_VERSION = "clean-1"
MIN_BODY_CHARS = 400  # a cleaned body shorter than this is not an article

# Whole lines that are page furniture, not article text (case-insensitive).
BOILERPLATE_LINES = [
    r"this post may contain links from our sponsors.*",
    r"contact \[?email.*for any questions or corrections\.?",
    r".*terms and privacy policy.*",
    r"your privacy choices",
    r"more info",
    r"already a subscriber\?.*",
    r"sign in.*",
    r"subscribe( now)?.*",
    r"advertisement",
    r"(story continues|continue reading)\.?",
    r"read (more|next)",
    r"share( this article)?",
    r"- (premium news|stock picks|research reports)\b.*",
]
# Markers that the page is a teaser or paywall stub; everything from the marker on goes.
STUB_MARKERS = [
    r"continue reading",
    r"keep reading this article with",
    r"to read the full article",
    r"subscribe to read",
]
# Byline lines such as "Investor's Business Daily NAME and NAME August 3, 2026 7 min read".
BYLINE = re.compile(r"\b\d+\s+min read\b", re.I)

_BOILER = re.compile(r"^\s*(?:" + "|".join(BOILERPLATE_LINES) + r")\s*$", re.I)
_STUB = re.compile("|".join(STUB_MARKERS), re.I)


def clean_body(headline: str, body: str) -> tuple[str, bool]:
    """(cleaned body, is_stub)."""
    stub = False
    match = _STUB.search(body)
    if match:
        body, stub = body[: match.start()], True
    title = " ".join(headline.split()).lower()
    lines = []
    for line in body.splitlines():
        text = line.strip()
        if not text or _BOILER.match(text):
            continue
        if " ".join(text.split()).lower() == title:  # the headline repeated in the page
            continue
        if BYLINE.search(text) and len(text) < 300:
            # A byline line, sometimes glued to a teaser: keep what follows "min read"
            # only if it is a real paragraph.
            rest = BYLINE.split(text, maxsplit=1)[-1].strip()
            if len(rest) < 200:
                continue
            text = rest
        lines.append(text)
    cleaned = "\n".join(lines).strip()
    return cleaned, stub or len(cleaned) < MIN_BODY_CHARS


def article_text(headline: str, summary: str, body: str) -> tuple[str, str]:
    """(document text, text_kind) for one news item."""
    cleaned, stub = clean_body(headline, body or "")
    if stub:
        parts = [headline.strip(), (summary or "").strip()]
        return "\n\n".join(p for p in parts if p), "summary"
    return f"{headline.strip()}\n\n{cleaned}", "full"
