"""Local tracing: one record per graph node run and per LLM call, written to trace.jsonl.

Nothing leaves the machine (no hosted tracing service: prompts contain licensed text).
Records hold ids, timings, tokens, cost, cache hits and outcomes, never prompt or reply
text. `scripts/trace_view.py` summarises a trace.

- Node spans come from a LangGraph callback handler (`TraceCallback`).
- LLM calls are recorded by the model layer (`BedrockAgentModel._complete` and `_json`),
  with the question's context (stage, feature, symbol, document, order) set by
  `SampledModel` through a context variable, so parallel calls don't mix up.
"""

import contextvars
import json
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler

_context: contextvars.ContextVar[dict] = contextvars.ContextVar("trace_context", default={})


@contextmanager
def context(**fields):
    """Attach fields (stage, feature, symbol, document_id, order …) to calls made inside."""
    token = _context.set(_context.get() | {k: v for k, v in fields.items() if v is not None})
    try:
        yield
    finally:
        _context.reset(token)


class Tracer:
    def __init__(self):
        self.records: list[dict] = []
        self._lock = threading.Lock()

    def record(self, kind: str, **fields) -> None:
        row = {"kind": kind, "at": datetime.now(UTC).isoformat()} | _context.get() | fields
        with self._lock:
            self.records.append(row)

    def take(self) -> list[dict]:
        """Records so far, and start a new list (one trace file per cutoff)."""
        with self._lock:
            records, self.records = self.records, []
        return records

    @staticmethod
    def write(path: Path, records: list[dict]) -> None:
        path.write_text("".join(json.dumps(r, sort_keys=True, default=str) + "\n"
                                for r in records))


class TraceCallback(BaseCallbackHandler):
    """Records the duration of every LangGraph node run (including subgraph nodes)."""

    def __init__(self, tracer: Tracer):
        self.tracer = tracer
        self._started: dict = {}

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None,
                       metadata=None, **kwargs):
        node = (metadata or {}).get("langgraph_node")
        parent = self._started.get(parent_run_id)
        if node and not (parent and parent[0] == node):  # skip a node's inner runnable
            self._started[run_id] = (node, (metadata or {}).get("checkpoint_ns", ""),
                                     time.perf_counter())

    def _end(self, run_id, outcome: str):
        started = self._started.pop(run_id, None)
        if started:
            node, namespace, t0 = started
            subgraph = namespace.split(":")[0] if "|" in namespace or ":" in namespace else None
            self.tracer.record("node", node=node, subgraph=subgraph if subgraph != node else None,
                               duration_ms=round((time.perf_counter() - t0) * 1000, 1),
                               outcome=outcome)

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        self._end(run_id, "ok")

    def on_chain_error(self, error, *, run_id, **kwargs):
        self._end(run_id, f"error: {type(error).__name__}")
