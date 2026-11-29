"""A deterministic offline stand-in for the agents (tests and `--stub` runs, no Bedrock).

It reads the story's first document, classifies by keywords, cites the first sentence and
the first number it finds, marks every claim not_found, and accepts every record. It shows
the workflow runs end to end; it says nothing about agent quality.
"""

import json
import re

from .schemas import AnalystFinish, Review, StewardAnswer, VerifierFinish
from .tools import numbers_in

_KEYWORDS = [("earnings_results", ("revenue", "earnings", "results", "eps")),
             ("guidance_change", ("guidance", "outlook")),
             ("analyst_action", ("price target", "upgrade", "downgrade")),
             ("legal_regulatory", ("probe", "lawsuit", "antitrust")),
             ("product_and_operations", ("launch", "supply", "product"))]


def _transcript(prompt: str) -> list[dict]:
    return json.loads(prompt.split("TRANSCRIPT so far (your actions and the tool results):\n", 1)[1])


class StubEventModel:
    name = "stub-events-1"

    def ask(self, task, prompt, schema, check=None):
        if task == "agent:critic":
            return Review(verdict="accept", issues=[])
        if task == "agent:steward":
            return StewardAnswer(proposals=[])
        transcript = _transcript(prompt)
        read = [t["result"] for t in transcript if t["action"]["tool"] == "read"
                and "text" in t["result"]]
        if task == "agent:analyst":
            if not read:
                first = json.loads(prompt.split("Story documents: ", 1)[1].split("\n", 1)[0])[0]
                return schema.model_validate({"action": {"tool": "read", "document_id": first}})
            doc = read[0]
            sentence = re.split(r"(?<=[.!?])\s+", " ".join(doc["text"].split()))[0][:280]
            low = doc["text"].lower()
            cls = next((c for c, words in _KEYWORDS if any(w in low for w in words)),
                       "market_move")
            claims = []
            numbered = next((s for s in re.split(r"(?<=[.!?])\s+", " ".join(doc["text"].split()))
                             if numbers_in(s)), None)
            if numbered:
                claims.append({"metric": "stated figure", "value": numbers_in(numbered)[0],
                               "unit": "other", "document_id": doc["document_id"],
                               "quote": numbered[:300]})
            out = {"event_class": cls, "title": sentence[:110], "claims": claims,
                   "summary": [{"text": sentence, "document_id": doc["document_id"],
                                "quote": sentence}]}
            action = AnalystFinish(tool="finish", output=out)
        else:
            claims = json.loads(prompt.split("Claims: ", 1)[1].split("\n", 1)[0])
            action = VerifierFinish(tool="finish", output=[
                {"claim_index": c["claim_index"], "verdict": "not_found"} for c in claims])
        parsed = schema.model_validate({"action": action.model_dump()})
        if check:
            check(parsed)
        return parsed
