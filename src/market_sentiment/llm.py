"""LLM access for the specialist agents.

`AgentModel` is the interface the graph uses. `BedrockAgentModel` calls the Bedrock
Converse API (GPT-OSS-120B by default) through the SQLite store's cache and spend ledger.
`StubAgentModel` is a deterministic keyword heuristic for tests and offline runs; it is
not a measurement model.
"""

import hashlib
import json
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Callable, Protocol

from pydantic import BaseModel, ValidationError

from . import trace
from .models import Document
from .prompts import (
    PROMPT_VERSION,
    extraction_prompt,
    grouping_prompt,
    reading_prompt,
    relation_prompt,
)
from .rules import GROUP_TEXT_CHARS, agent_text, route
from .schemas import FEATURE_MODELS, Reading, RelationLabel, StoryGrouping
from .store import Store

DEFAULT_MODEL = "openai.gpt-oss-120b-1:0"

# Approximate on-demand list prices in USD per million tokens (input, output), checked
# November 2026. The ledger uses them to enforce the budget; confirm on the AWS pricing
# page before relying on them for anything else.
PRICES = {
    "openai.gpt-oss-120b-1:0": (0.15, 0.60),
    "openai.gpt-oss-20b-1:0": (0.07, 0.30),
    "moonshotai.kimi-k2.5": (0.60, 3.00),
    "us.anthropic.claude-haiku-4-5-20251001-v1:0": (1.00, 5.00),
    "us.anthropic.claude-opus-4-5-20251101-v1:0": (5.00, 25.00),  # label-check reference
}

MAX_ATTEMPTS = 3
MAX_TOKENS_CEILING = 8192  # a reply cut off at max_tokens is retried with twice the room, up to this


class BudgetExceeded(RuntimeError):
    pass


class AgentModel(Protocol):
    name: str

    # `sample` distinguishes repeated asks of the same question (0, 1, 2, ...).

    def extract(
        self, feature: str, document: Document, symbol: str, sample: int = 0
    ) -> BaseModel: ...

    def group(
        self, symbol: str, documents: list[Document], together: list[tuple[str, str]],
        sample: int = 0,
    ) -> StoryGrouping: ...

    def relate(
        self, symbol: str, earlier: Document, later: Document, later_first: bool,
        sample: int = 0,
    ) -> RelationLabel: ...

    def read(
        self, symbol: str, payload: dict, story_ids: set[str], sample: int = 0
    ) -> Reading: ...


# Typographic variants a model writes for plain characters: no-break and thin spaces,
# non-breaking and other hyphens and dashes. A quote is checked on content, not on these.
_SPACES = re.compile("[\u00a0\u2007\u2009\u200a\u202f\u205f]")
_DASHES = re.compile("[\u2010\u2011\u2012\u2013\u2014\u2015\u2212]")


def _normalise(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'")
    text = text.replace("“", '"').replace("”", '"')
    text = _DASHES.sub("-", _SPACES.sub(" ", text))
    return re.sub(r"\s+", " ", text).strip().casefold()


QUOTE_SIMILARITY = 0.9  # word-level similarity accepted for a near-verbatim quote


def _words(text: str) -> list[str]:
    return re.findall(r"[\w$%.'-]+", text)


def quote_in_text(quote: str, text: str) -> bool:
    """True if the quote comes from the text.

    Accepts, after normalising case, whitespace and curly quotes: an exact substring;
    fragments joined by an ellipsis that each appear in order; or a near-verbatim span
    (word-level similarity >= QUOTE_SIMILARITY to a passage of similar length), which
    tolerates a dropped "the" but not an invented sentence.
    """
    q, t = _normalise(quote), _normalise(text)
    if not _words(q):
        return False
    if q in t:
        return True
    parts = [p.strip(" .,") for p in re.split(r"\.\.\.|…", q) if p.strip(" .,")]
    if len(parts) > 1:
        position = 0
        for part in parts:
            found = t.find(part, position)
            if found == -1:
                break
            position = found + len(part)
        else:
            return True
    quote_words, text_words = _words(q), _words(t)
    n = len(quote_words)
    for size in range(max(1, n - 2), n + 3):
        for start in range(0, max(1, len(text_words) - size + 1)):
            window = text_words[start : start + size]
            if SequenceMatcher(None, quote_words, window).ratio() >= QUOTE_SIMILARITY:
                return True
    return False


def parse_json_object(text: str) -> str:
    """Return the JSON object in a reply, tolerating code fences around it."""
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        raise ValueError(f"no JSON object in model reply: {text[:120]!r}")
    return text[start : end + 1]


def check_grouping(
    groups: list[list[str]], ids: list[str], together: list[tuple[str, str]],
    allow_missing: bool = False,
) -> None:
    """No unknown or repeated ids, no empty groups, known pairs in the same group, and every
    id present (unless `allow_missing`: omissions are then repaired as single stories)."""
    seen = [doc_id for group in groups for doc_id in group]
    if len(seen) != len(set(seen)) or set(seen) - set(ids) or any(not g for g in groups):
        raise ValueError("grouping must list every document id exactly once")
    if not allow_missing and set(seen) != set(ids):
        raise ValueError("grouping must list every document id exactly once")
    where = {doc_id: i for i, group in enumerate(groups) for doc_id in group}
    for a, b in together:
        if a in where and b in where and where[a] != where[b]:
            raise ValueError(f"known same-story pair split: {a}, {b}")


class BedrockAgentModel:
    def __init__(
        self,
        store: Store,
        model_id: str = DEFAULT_MODEL,
        *,
        budget_usd: float = 25.0,
        region: str | None = None,
        prices: tuple[float, float] | None = None,
        max_tokens: int = 2048,
        temperature: float | None = None,
        client=None,
        tracer=None,
    ):
        self.tracer = tracer  # trace.Tracer or None: one record per call, no text
        if prices is None and model_id not in PRICES:
            raise ValueError(f"no price known for {model_id}; pass --price-in and --price-out")
        self.model_id = model_id
        # Temperature changes answers, so it is part of the name history compares on.
        self.name = f"bedrock:{model_id}" + (
            "" if temperature is None else f":temperature-{temperature:g}"
        )
        self.store = store
        self.budget_usd = budget_usd
        self.price_in, self.price_out = prices or PRICES[model_id]
        self.max_tokens = max_tokens
        self.temperature = temperature
        self._pending = 0.0
        self._lock = threading.Lock()
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "bedrock-runtime",
                region_name=region or "us-east-1",
                config=Config(
                    connect_timeout=10,
                    read_timeout=180,
                    retries={"mode": "standard", "total_max_attempts": 3},
                ),
            )
        self.client = client

    # --- public interface -----------------------------------------------------------

    def extract(self, feature, document, symbol, sample=0):
        prompt = extraction_prompt(
            route(document), feature, symbol, document.source, agent_text(document.text)
        )

        def check(result):
            if result.quote is not None and not quote_in_text(
                result.quote, agent_text(document.text)
            ):
                raise ValueError(f"quote not found in {document.document_id}")

        return self._json(f"extract:{feature}", prompt, FEATURE_MODELS[feature], check, sample)

    def group(self, symbol, documents, together, sample=0):
        prompt = grouping_prompt(
            symbol, [(d.document_id, agent_text(d.text, GROUP_TEXT_CHARS)) for d in documents],
            together,
        )

        def check(result):
            check_grouping(result.stories, [d.document_id for d in documents], together,
                           allow_missing=True)

        return self._json("group", prompt, StoryGrouping, check, sample)

    def relate(self, symbol, earlier, later, later_first, sample=0):
        prompt = relation_prompt(
            symbol, agent_text(earlier.text), agent_text(later.text), later_first
        )
        return self._json("relate", prompt, RelationLabel, None, sample)

    def read(self, symbol, payload, story_ids, sample=0):
        def check(result):
            unknown = set(result.key_driver_story_ids) - story_ids
            if unknown:
                raise ValueError(f"unknown story ids in reading: {sorted(unknown)}")

        return self._json("read", reading_prompt(symbol, payload), Reading, check, sample)

    # --- internals ------------------------------------------------------------------

    def _json(
        self, task: str, prompt: str, schema: type[BaseModel], check: Callable | None = None,
        sample: int = 0,
    ):
        last_error: Exception | None = None
        limit = self.max_tokens
        for attempt in range(MAX_ATTEMPTS):
            text = self._complete(task, prompt, attempt, sample, limit)
            if text == "incomplete reply: max_tokens":
                # GPT-OSS reasons before answering; long texts can use up the output budget,
                # and at temperature 0 a retry would stop at the same place. Retry with room.
                limit = min(limit * 2, MAX_TOKENS_CEILING)
            try:
                result = schema.model_validate_json(parse_json_object(text))
                if check:
                    check(result)
                return result
            except (ValidationError, ValueError) as exc:
                last_error = exc
                if self.tracer:
                    self.tracer.record("invalid", task=task, attempt=attempt, sample=sample,
                                       error=str(exc)[:160])
        raise ValueError(f"{task}: no valid answer after {MAX_ATTEMPTS} attempts: {last_error}")

    def ask(self, task: str, prompt: str, schema, check: Callable | None = None):
        """One validated JSON answer (used by the event-intelligence agents)."""
        return self._json(task, prompt, schema, check)

    def act(self, task: str, messages: list[dict], tools: list[dict]) -> dict:
        """One agent turn with native tool use (Bedrock Converse `toolConfig`).

        Returns {"id", "name", "input"} for the first tool call, or {"name": None} if the
        model called no tool. Cached like every other call (keyed by the whole
        conversation), budgeted, and traced; a rerun replays the same turns.
        """
        fields = {"model": self.model_id, "messages": messages, "tools": tools,
                  "max_tokens": self.max_tokens, "version": PROMPT_VERSION, "kind": "act",
                  "temperature": self.temperature}
        key = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
        cached = self.store.cache_get(key)
        if cached:
            if self.tracer:
                self.tracer.record("llm", task=task, cache_hit=True, tokens_in=cached[1],
                                   tokens_out=cached[2], usd=0.0, duration_ms=0.0)
            return json.loads(cached[0])
        prompt_chars = len(json.dumps(messages))
        worst = self._cost(prompt_chars // 3 + 300, self.max_tokens)
        with self._lock:
            if self.store.spent_usd() + self._pending + worst > self.budget_usd:
                raise BudgetExceeded(f"Bedrock budget of ${self.budget_usd:.2f} would be exceeded")
            self._pending += worst
        started = time.perf_counter()
        try:
            for attempt in range(4):  # transient service errors: back off and retry
                try:
                    response = self.client.converse(
                        modelId=self.model_id, messages=messages,
                        toolConfig={"tools": tools, "toolChoice": {"any": {}}}
                        if self.model_id.startswith("anthropic") else {"tools": tools},
                        inferenceConfig={"maxTokens": self.max_tokens}
                        | ({} if self.temperature is None else {"temperature": self.temperature}))
                    break
                except Exception as exc:  # botocore errors share no importable base here
                    transient = type(exc).__name__ in {"InternalServerException",
                                                       "ThrottlingException",
                                                       "ServiceUnavailableException",
                                                       "ModelErrorException"}
                    if not transient or attempt == 3:
                        raise ValueError(f"{task}: Bedrock error {type(exc).__name__}") from exc
                    time.sleep(2 ** attempt)
            usage = response.get("usage", {})
            tokens_in, tokens_out = usage.get("inputTokens", 0), usage.get("outputTokens", 0)
            self.store.record_spend(self.model_id, task, tokens_in, tokens_out,
                                    self._cost(tokens_in, tokens_out))
        finally:
            with self._lock:
                self._pending -= worst
        if self.tracer:
            self.tracer.record("llm", task=task, cache_hit=False, tokens_in=tokens_in,
                               tokens_out=tokens_out, usd=round(self._cost(tokens_in, tokens_out), 6),
                               duration_ms=round((time.perf_counter() - started) * 1000, 1),
                               stop_reason=response.get("stopReason"))
        blocks = response.get("output", {}).get("message", {}).get("content", [])
        call = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
        out = {"name": None} if call is None else {
            "id": call["toolUseId"], "name": call["name"], "input": call.get("input") or {}}
        if response.get("stopReason") in {"end_turn", "tool_use", "stop_sequence"}:
            self.store.cache_put(key, self.model_id, task, json.dumps(out), tokens_in, tokens_out)
        return out

    def _cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.price_in + output_tokens * self.price_out) / 1_000_000

    def _complete(self, task: str, prompt: str, attempt: int, sample: int = 0,
                  max_tokens: int | None = None) -> str:
        max_tokens = max_tokens or self.max_tokens
        # Each attempt and each sample has its own cache entry: a retry or a repeated sample
        # is a new call, and a rerun replays the same answers. Sample 0 keeps the key used
        # before samples existed, so earlier cached answers are reused as the first sample.
        fields = {"model": self.model_id, "prompt": prompt, "attempt": attempt,
                  "max_tokens": max_tokens, "version": PROMPT_VERSION}
        if sample:
            fields["sample"] = sample
        if self.temperature is not None:
            fields["temperature"] = self.temperature
        key = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
        cached = self.store.cache_get(key)
        if cached:
            if self.tracer:
                self.tracer.record("llm", task=task, attempt=attempt, sample=sample,
                                   cache_hit=True, tokens_in=cached[1], tokens_out=cached[2],
                                   usd=0.0, duration_ms=0.0)
            return cached[0]
        started = time.perf_counter()
        # Reserve the worst case (about 1 token per 3 characters, full max_tokens) so
        # concurrent calls can't jointly overshoot the cap.
        worst = self._cost(len(prompt) // 3 + 100, max_tokens)
        with self._lock:
            if self.store.spent_usd() + self._pending + worst > self.budget_usd:
                raise BudgetExceeded(
                    f"Bedrock budget of ${self.budget_usd:.2f} would be exceeded "
                    f"(spent ${self.store.spent_usd():.4f})"
                )
            self._pending += worst
        try:
            response = self.client.converse(
                modelId=self.model_id,
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                inferenceConfig={"maxTokens": max_tokens}
                | ({} if self.temperature is None else {"temperature": self.temperature}),
            )
            usage = response.get("usage", {})
            tokens_in, tokens_out = usage.get("inputTokens", 0), usage.get("outputTokens", 0)
            self.store.record_spend(
                self.model_id, task, tokens_in, tokens_out, self._cost(tokens_in, tokens_out)
            )
        finally:
            with self._lock:
                self._pending -= worst
        if self.tracer:
            self.tracer.record(
                "llm", task=task, attempt=attempt, sample=sample, cache_hit=False,
                tokens_in=tokens_in, tokens_out=tokens_out, max_tokens=max_tokens,
                usd=round(self._cost(tokens_in, tokens_out), 6),
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
                stop_reason=response.get("stopReason"))
        if response.get("stopReason") not in {"end_turn", "stop_sequence"}:
            # Not cached: an incomplete reply should be retried, not replayed.
            return f"incomplete reply: {response.get('stopReason')}"
        blocks = response.get("output", {}).get("message", {}).get("content", [])
        text = "".join(block.get("text", "") for block in blocks)
        self.store.cache_put(key, self.model_id, task, text, tokens_in, tokens_out)
        return text


# --- Repeated samples and both-orders questions --------------------------------------


def _majority(items: list, key: Callable = lambda item: item):
    """Most common answer (ties go to the earliest sample): (item, share, unanimous)."""
    keys = [key(item) for item in items]
    counts = Counter(keys)
    best = max(counts.values())
    winner = items[next(i for i, k in enumerate(keys) if counts[k] == best)]
    return winner, best / len(items), best == len(items)


def classify_order(forward_key, backward_key, forward_unanimous: bool,
                   backward_unanimous: bool, samples: int) -> str:
    """stable, order_effect, noise or undetermined (see schemas.OrderCheck)."""
    if forward_key == backward_key:
        return "stable"
    if samples == 1:
        return "undetermined"
    return "order_effect" if forward_unanimous and backward_unanimous else "noise"


@dataclass(frozen=True)
class Labelled:
    value: BaseModel
    agreement: dict[str, float]


class SampledModel:
    """Asks each question `samples` times through a base AgentModel and merges the answers.

    The graph talks only to this class. Extraction returns majority labels with per-field
    agreement. Order-sensitive questions are asked in both orders, `samples` times each,
    and classified with `classify_order`.
    """

    def __init__(self, base: AgentModel, samples: int = 1):
        if samples < 1:
            raise ValueError("samples must be at least 1")
        self.base, self.samples = base, samples
        self.name = base.name if samples == 1 else f"{base.name}:samples-{samples}"

    def extract(self, feature: str, document: Document, symbol: str) -> Labelled:
        with trace.context(stage="extract", feature=feature, symbol=symbol,
                           document_id=document.document_id):
            answers = [
                self.base.extract(feature, document, symbol, sample=i)
                for i in range(self.samples)
            ]
        fields = [f for f in type(answers[0]).model_fields if f != "quote"]
        majority, agreement = {}, {}
        for field in fields:
            winner, share, _ = _majority(answers, key=lambda a, f=field: getattr(a, f))
            majority[field] = getattr(winner, field)
            agreement[f"{feature}.{field}"] = round(share, 6)
        # The quote comes from the earliest sample matching the most majority labels.
        best = max(answers, key=lambda a: sum(getattr(a, f) == majority[f] for f in fields))
        return Labelled(type(best).model_validate(best.model_dump() | majority), agreement)

    def group_both(self, symbol, documents, together):
        """(forward grouping, backward grouping, order check, repaired), each grouping a
        majority of samples. `repaired` is True if any answer left ids out (added back as
        single-document stories)."""
        from .analytics import normalise_grouping, repair_grouping  # no import cycle

        ordered = sorted(documents, key=lambda d: d.document_id)
        ids = [d.document_id for d in ordered]
        repaired = False

        def ask(docs):
            nonlocal repaired
            answers = []
            for i in range(self.samples):
                groups, fixed = repair_grouping(
                    normalise_grouping(self.base.group(symbol, docs, together, sample=i).stories),
                    ids)
                repaired |= fixed
                answers.append(groups)
            winner, _, unanimous = _majority(answers, key=json.dumps)
            return winner, unanimous

        with trace.context(stage="group", symbol=symbol, units=len(ids)):
            with trace.context(order="forward"):
                forward, forward_u = ask(ordered)
            with trace.context(order="backward"):
                backward, backward_u = ask(list(reversed(ordered)))
        check = classify_order(json.dumps(forward), json.dumps(backward), forward_u, backward_u,
                               self.samples)
        return forward, backward, check, repaired

    def relate_both(self, symbol, earlier, later):
        """(relation, order check); the relation is "uncertain" unless the orders agree."""

        def ask(later_first):
            answers = [
                self.base.relate(symbol, earlier, later, later_first, sample=i).relation
                for i in range(self.samples)
            ]
            winner, _, unanimous = _majority(answers)
            return winner, unanimous

        with trace.context(stage="relate", symbol=symbol, document_id=later.document_id,
                           anchor_id=earlier.document_id):
            with trace.context(order="forward"):
                forward, forward_u = ask(False)
            with trace.context(order="backward"):
                backward, backward_u = ask(True)
        check = classify_order(forward, backward, forward_u, backward_u, self.samples)
        return (forward if check == "stable" else "uncertain"), check

    def read_both(self, symbol, payloads: tuple[dict, dict], story_ids: set[str]):
        """(reading or None, order check) from the forward and reversed payloads."""

        def ask(payload):
            answers = [
                self.base.read(symbol, payload, story_ids, sample=i) for i in range(self.samples)
            ]
            winner, _, unanimous = _majority(answers, key=lambda r: (r.direction, r.confidence))
            return winner, unanimous

        with trace.context(stage="read", symbol=symbol):
            with trace.context(order="forward"):
                forward, forward_u = ask(payloads[0])
            with trace.context(order="backward"):
                backward, backward_u = ask(payloads[1])
        check = classify_order((forward.direction, forward.confidence),
                               (backward.direction, backward.confidence),
                               forward_u, backward_u, self.samples)
        return (forward if check == "stable" else None), check


# --- Offline stub -------------------------------------------------------------------

_POSITIVE = ("beat", "rose", "grew", "record", "strong", "ahead", "gains", "loading up",
             "insane", "print money", "twice", "expansion")
_NEGATIVE = ("below", "cut", "lowered", "probe", "investigation", "fines", "fear", "selling",
             "joke", "puts", "downgraded", "stretched", "bad", "go nowhere", "decline")
_EVENT_KEYWORDS = [
    ("legal_regulatory", ("investigation", "probe", "antitrust", "regulator", "lawsuit")),
    ("guidance", ("guidance", "outlook", "expects", "growth of")),
    ("analyst", ("price target", "downgraded", "upgraded", "rating", "analysts lowered")),
    ("m_and_a", ("acquire", "acquisition", "merger")),
    ("earnings", ("revenue", "quarter", "results", "earnings")),
    ("product", ("chip", "launch", "unveiled", "orders", "shipments")),
]
_ALIASES = {"AAPL": ("apple", "iphone"), "MSFT": ("microsoft", "azure"), "NVDA": ("nvidia",)}


def _first_sentence(text: str) -> str:
    match = re.match(r"(.+?[.!?])(\s|$)", text.strip(), flags=re.S)
    return (match.group(1) if match else text.strip())[:400]


class StubAgentModel:
    """Keyword heuristics with the same interface as the Bedrock model. Tests only."""

    name = "stub-heuristic-1"

    def extract(self, feature, document, symbol, sample=0):
        text = document.text.lower()
        pos = sum(word in text for word in _POSITIVE)
        neg = sum(word in text for word in _NEGATIVE)
        direction = (
            "mixed" if pos and neg else "positive" if pos else "negative" if neg else "neutral"
        )
        quote = _first_sentence(document.text)
        if feature == "event":
            event_type = next(
                (kind for kind, words in _EVENT_KEYWORDS if any(w in text for w in words)), "other"
            )
            large = any(w in text for w in ("10%", "fines", "twice", "insane", "joke"))
            return FEATURE_MODELS["event"](
                event_type=event_type, direction=direction,
                magnitude="large" if large else "medium",
                orientation="forward_looking"
                if any(w in text for w in ("expect", "will", "outlook", "guidance"))
                else "reported",
                quote=quote,
            )
        if feature == "fact":
            if document.source_type == "filing":
                status = "confirmed_fact"
            elif any(w in text for w in ("heard", "unverified", "sources say", "if true")):
                status = "rumor"
            elif document.source_type == "social":
                status = "opinion"
            else:
                status = "attributed_report"
            hedged = any(w in text for w in ("could", "may", "might", "reportedly", "if true"))
            return FEATURE_MODELS["fact"](
                claim_status=status, hedging="some" if hedged else "none", quote=quote
            )
        if feature == "integrity":
            if "ignore" in text and "instructions" in text:
                return FEATURE_MODELS["integrity"](manipulation="instructions_to_ai", quote=quote)
            return FEATURE_MODELS["integrity"](manipulation="none", quote=None)
        if feature == "crowd":
            emotion = (
                "hype" if "🚀" in document.text
                else "fear" if any(w in text for w in ("puts", "fear", "selling"))
                else "neutral"
            )
            return FEATURE_MODELS["crowd"](
                emotion=emotion,
                intensity="high" if document.text.count("🚀") >= 2 or "!" in text else "medium",
                sarcasm="/s" in text or "oh great" in text,
                quote=quote,
            )
        if feature == "management":
            tone = ("defensive" if any(w in text for w in ("headwind", "challenging", "despite"))
                    else "confident" if pos else "cautious")
            guidance = ("raised" if "rais" in text and "guidance" in text
                        else "lowered" if "lower" in text and "guidance" in text
                        else "maintained" if "guidance" in text else "none")
            return FEATURE_MODELS["management"](tone=tone, guidance=guidance, quote=quote)
        if feature == "qa_pressure":
            skepticism = ("high" if any(w in text for w in ("concern", "why", "worried"))
                          else "medium" if "?" in text else "low")
            topic = next((t for t in ("margins", "guidance", "costs", "competition") if t in text),
                         "other")
            return FEATURE_MODELS["qa_pressure"](skepticism=skepticism, topic=topic, quote=quote)
        if feature == "policy_stance":
            hawk = any(w in text for w in ("inflation remains elevated", "tighten", "raise the target"))
            dove = any(w in text for w in ("lower the target", "cut", "softening", "easing"))
            stance = "mixed" if hawk and dove else "hawkish" if hawk else "dovish" if dove else "neutral"
            return FEATURE_MODELS["policy_stance"](stance=stance, magnitude="medium", quote=quote)
        if feature == "policy_focus":
            focus = next((f for f, w in (("inflation", "inflation"), ("labor", "employment"),
                                         ("growth", "growth")) if w in text), "other")
            return FEATURE_MODELS["policy_focus"](focus=focus, quote=quote)
        if feature == "policy_guidance":
            path = ("easing" if any(w in text for w in ("lower the target", "cut"))
                    else "tightening" if "raise the target" in text
                    else "holding" if "maintain" in text else "unclear")
            return FEATURE_MODELS["policy_guidance"](path=path, certainty="medium", quote=quote)
        aliases = (symbol.lower(), *_ALIASES.get(symbol, ()))
        opening = " ".join(document.text.lower().split()[:8])
        named = any(a in text for a in aliases)
        if "stock market today" in text or "movers" in opening:
            relevance = "roundup"
        elif len(document.symbols) == 1:
            relevance = "primary" if named else "mention"
        else:
            relevance = "secondary" if any(a in opening for a in aliases) else "mention"
        stance = {"positive": "bullish", "negative": "bearish"}.get(direction, direction)
        if document.source_type != "social":
            stance = "neutral"
        return FEATURE_MODELS["relevance"](relevance=relevance, stance=stance, quote=quote)

    def group(self, symbol, documents, together, sample=0):
        """Groups by stub event type, then merges known pairs."""
        key = {d.document_id: self.extract("event", d, symbol).event_type for d in documents}
        groups: dict[str, list[str]] = {}
        for d in documents:
            label = key[d.document_id] if key[d.document_id] != "other" else d.document_id
            groups.setdefault(label, []).append(d.document_id)
        merged = list(groups.values())
        for a, b in together:
            ga = next(g for g in merged if a in g)
            gb = next(g for g in merged if b in g)
            if ga is not gb:
                ga.extend(gb)
                merged.remove(gb)
        return StoryGrouping(stories=[sorted(g) for g in merged])

    def relate(self, symbol, earlier, later, later_first, sample=0):
        if _normalise(earlier.text) == _normalise(later.text):
            return RelationLabel(relation="repeats")
        directions = {self.extract("event", d, symbol).direction for d in (earlier, later)}
        if {"positive", "negative"} <= directions:
            return RelationLabel(relation="contradicts")
        return RelationLabel(relation="confirms")

    def read(self, symbol, payload, story_ids, sample=0):
        tone = payload["snapshot"]["tone_mean"] or 0.0
        direction = "bullish" if tone > 0.15 else "bearish" if tone < -0.15 else "neutral"
        ranked = sorted(payload["stories"], key=lambda s: (-abs(s["tone_mean"] or 0), s["story_id"]))
        return Reading(
            direction=direction,
            confidence="medium" if payload["coverage"]["sufficient"] else "low",
            key_driver_story_ids=[s["story_id"] for s in ranked[:3]],
        )
