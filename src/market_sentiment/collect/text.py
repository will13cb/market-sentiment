"""Text helpers shared by collectors."""

import re

from ..rules import AGENT_TEXT_CHARS


def split_sections(text: str, limit: int = AGENT_TEXT_CHARS) -> list[str]:
    """Split long text into sections of at most `limit` characters, at paragraph breaks.

    Agents read one section at a time, so every part of a long document (a transcript, FOMC
    minutes) gets read instead of only its beginning.
    """
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    sections: list[str] = []
    current = ""
    for paragraph in paragraphs:
        while len(paragraph) > limit:  # a single huge paragraph: hard split
            if current:
                sections.append(current)
                current = ""
            sections.append(paragraph[:limit])
            paragraph = paragraph[limit:]
        if current and len(current) + 1 + len(paragraph) > limit:
            sections.append(current)
            current = paragraph
        else:
            current = f"{current}\n{paragraph}" if current else paragraph
    if current:
        sections.append(current)
    return sections


def between(html: str, start_marker: str, end_markers: tuple[str, ...]) -> str:
    """The part of a page from `start_marker` up to the first end marker, if present."""
    start = html.find(start_marker)
    if start == -1:
        return html
    close = html.find(">", start)  # the marker is usually inside a tag: start after it
    start = close + 1 if close != -1 else start
    ends = [html.find(m, start) for m in end_markers]
    ends = [e for e in ends if e != -1]
    return html[start : min(ends)] if ends else html[start:]
