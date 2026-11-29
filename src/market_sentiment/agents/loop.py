"""A tool-use loop on native tool calling (Bedrock Converse `toolConfig`).

The agent gets a brief and three tools: `search` (point-in-time retrieval), `read` (one
document) and `finish` (submit the answer, whose input schema is the output model). Code
runs each tool call and returns the result as a tool result. A `finish` that fails
validation or the code checks is *not* accepted: the error goes back to the agent as a
tool result, so it can correct itself, until `max_steps`.

Every turn goes through the model layer used by the measurement workflow (cache keyed by
the whole conversation, budget, local trace), so a rerun replays the same turns. Only
tool calls and tool results are kept; reasoning text is not.
"""

from typing import Callable

from pydantic import BaseModel, ValidationError

from .. import trace


class StepLimit(ValueError):
    pass


def inline_schema(schema: dict) -> dict:
    """Resolve `$ref`s into one self-contained JSON schema (models follow nested object
    schemas much more reliably than references)."""
    defs = schema.get("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            return {k: resolve(v) for k, v in node.items() if k not in ("$defs", "title")}
        if isinstance(node, list):
            return [resolve(x) for x in node]
        return node

    return resolve(schema)


def explain(exc: Exception) -> str:
    """A short, actionable message from a validation error (first few problems)."""
    if isinstance(exc, ValidationError):
        parts = [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()[:5]]
        return "; ".join(parts) + (f" (+{len(exc.errors()) - 5} more)" if len(exc.errors()) > 5
                                   else "")
    return str(exc)[:600]


FIND_SPEC = {"toolSpec": {"name": "find", "description":
             "Find sentences in official documents (SEC filings, earnings-call transcripts, "
             "any age up to the cutoff) containing numbers or a phrase. Pass several numbers "
             "at once to check several claims in one call, e.g. \"114.5 57.6 47.9\"; numbers "
             "match in any written form ($114.5 billion), other words are ignored. Returns up "
             "to 8 sentences per number (or for the phrase), newest first, with document ids; "
             "each sentence can be quoted as is.",
             "inputSchema": {"json": {"type": "object", "properties": {
                 "text": {"type": "string"}}, "required": ["text"]}}}}


def tool_specs(finish_schema: type[BaseModel], finish_description: str,
               find: bool = False) -> list[dict]:
    return ([FIND_SPEC] if find else []) + [
        {"toolSpec": {"name": "search", "description":
                      "Search the archive for documents about the stock available at the "
                      "cutoff. Returns ids, source, time and a snippet.",
                      "inputSchema": {"json": {"type": "object", "properties": {
                          "query": {"type": "string"}}, "required": ["query"]}}}},
        {"toolSpec": {"name": "read", "description": "Read one document's text by id.",
                      "inputSchema": {"json": {"type": "object", "properties": {
                          "document_id": {"type": "string"}}, "required": ["document_id"]}}}},
        {"toolSpec": {"name": "finish", "description": finish_description,
                      "inputSchema": {"json": inline_schema(finish_schema.model_json_schema())}}},
    ]


def run(model, task: str, brief: str, finish_schema: type[BaseModel], tools,
        check: Callable[[BaseModel], None] | None = None, max_steps: int = 12,
        finish_description: str = "Submit your final answer.", find: bool = False) -> tuple:
    """Returns (validated finish input, number of turns)."""
    specs = tool_specs(finish_schema, finish_description, find)
    messages: list[dict] = [{"role": "user", "content": [{"text": brief}]}]
    for step in range(max_steps):
        with trace.context(stage=f"agent:{task}", step=step):
            call = model.act(f"agent:{task}", messages, specs)
        if not call.get("name"):
            messages.append({"role": "assistant", "content": [{"text": "(no tool call)"}]})
            messages.append({"role": "user", "content": [{"text":
                             "Call one of the tools: search, read, or finish."}]})
            continue
        messages.append({"role": "assistant", "content": [{"toolUse": {
            "toolUseId": call["id"], "name": call["name"], "input": call["input"]}}]})
        status, result = "success", None
        if call["name"] == "find" and find:
            result = {"results": tools.find(str(call["input"].get("text", "")))}
        elif call["name"] == "search":
            result = {"results": tools.search(str(call["input"].get("query", "")))}
        elif call["name"] == "read":
            result = tools.read(str(call["input"].get("document_id", "")))
            status = "error" if "error" in result else "success"
        elif call["name"] == "finish":
            try:
                output = finish_schema.model_validate(call["input"])
                if check:
                    check(output)
                return output, step + 1
            except (ValidationError, ValueError) as exc:
                status, result = "error", {"error": "finish rejected: " + explain(exc)
                                           + ". Fix these and call finish again."}
                trace_record(model, task, step, explain(exc))
        else:
            status, result = "error", {"error": f"unknown tool {call['name']}; the tools are "
                                                "search, read and finish"}
        messages.append({"role": "user", "content": [{"toolResult": {
            "toolUseId": call["id"], "status": status, "content": [{"json": result}]}}]})
    raise StepLimit(f"{task}: no accepted finish after {max_steps} steps")


def trace_record(model, task, step, error) -> None:
    tracer = getattr(model, "tracer", None)
    if tracer:
        tracer.record("invalid", task=f"agent:{task}", step=step, error=error[:160])
