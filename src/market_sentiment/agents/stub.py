"""A deterministic offline stand-in for the agents (tests and `--stub` runs, no Bedrock).

It reads the story's first document, classifies by keywords, cites the first sentence and
the first number it finds, marks every claim not_found, and accepts every record. It shows
the workflow runs end to end; it says nothing about agent quality.
"""

import json
import re

from .schemas import Review, StewardAnswer
from .tools import numbers_in

_KEYWORDS = [("earnings_results", ("revenue", "earnings", "results", "eps")),
             ("guidance_change", ("guidance", "outlook")),
             ("analyst_action", ("price target", "upgrade", "downgrade")),
             ("legal_regulatory", ("probe", "lawsuit", "antitrust")),
             ("product_and_operations", ("launch", "supply", "product"))]


def _results(messages: list[dict]) -> list[dict]:
    return [block["toolResult"]["content"][0]["json"] for m in messages if m["role"] == "user"
            for block in m["content"] if "toolResult" in block]


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+", " ".join(text.split()))


class StubEventModel:
    name = "stub-events-1"

    def ask(self, task, prompt, schema, check=None):
        return Review(verdict="accept", issues=[]) if task == "agent:critic" \
            else StewardAnswer(proposals=[])

    def act(self, task, messages, tools):
        brief = messages[0]["content"][0]["text"]
        read = [r for r in _results(messages) if "text" in r]
        n = len(messages)
        if task == "agent:analyst":
            if not read:
                first = json.loads(brief.split("Story documents: ", 1)[1].split("\n", 1)[0])[0]
                return {"id": f"t{n}", "name": "read", "input": {"document_id": first}}
            doc = read[0]
            sentence = _sentences(doc["text"])[0][:280]
            low = doc["text"].lower()
            cls = next((c for c, words in _KEYWORDS if any(w in low for w in words)), "market_move")
            numbered = next((s for s in _sentences(doc["text"]) if numbers_in(s)), None)
            claims = [] if not numbered else [{
                "metric": "stated figure", "value": numbers_in(numbered)[0], "unit": "other",
                "document_id": doc["document_id"], "quote": numbered[:300]}]
            return {"id": f"t{n}", "name": "finish", "input": {
                "event_class": cls, "title": sentence[:110], "claims": claims,
                "summary": [{"text": sentence, "document_id": doc["document_id"],
                             "quote": sentence}]}}
        claims = json.loads(brief.split("Claims: ", 1)[1].split("\n", 1)[0])
        return {"id": f"t{n}", "name": "finish", "input": {"verdicts": [
            {"claim_index": c["claim_index"], "verdict": "not_found"} for c in claims]}}
