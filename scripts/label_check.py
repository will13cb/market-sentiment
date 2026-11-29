"""Label check: a stronger model relabels a sample, and the owner adjudicates disagreements.

    python scripts/label_check.py run --runs data/runs/poc-v2 [--per-stratum 10]
    python scripts/label_check.py report
    python scripts/label_check.py sheet     # the owner's sheet, with the text read
    python scripts/label_check.py verdicts  # accuracy after data/eval/.../verdicts.jsonl

The workflow's labels (GPT-OSS-120B, majority of 3 samples) are read from a run's
measurements, at no cost. A stronger model (Claude Opus 4.5 on Bedrock) relabels the same
(document, stock) pairs with the same specialists, prompts and schemas, one sample at
temperature 0: only the model changes. The report gives agreement per label field, and
`disagreements.md` lists each disagreement with both labels and quotes for the owner to
judge. A stronger model is a reference, not ground truth: the owner's verdicts are.

Strata (deterministic by a hash of the document id): news with full text, news summaries,
filings, call prepared remarks, call Q&A, Fed sections. Outputs go to the git-ignored
data/eval/label_check/ (they quote licensed text).
"""

import argparse
import hashlib
import json
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_sentiment.models import Document  # noqa: E402

OUT = ROOT / "data" / "eval" / "label_check"
REFERENCE = "us.anthropic.claude-opus-4-5-20251101-v1:0"
DOCUMENTS = [ROOT / "data/archive/public/documents/2026-11-28.jsonl",
             ROOT / "data/archive/s3/news/documents.jsonl",
             ROOT / "data/archive/s3/transcripts/documents.jsonl"]
FEATURES = ("event", "fact", "crowd", "relevance", "management", "qa_pressure",
            "policy_stance", "policy_focus", "policy_guidance")
STRATA = ("news_full", "news_summary", "filing", "call_prepared", "call_qa", "fed")


def stratum(m: dict) -> str | None:
    if m["symbol"] == "FED":
        return "fed"
    if m["source_type"] == "news":
        return "news_full" if m["text_kind"] == "full" else "news_summary"
    if m["source_type"] == "filing":
        return "filing"
    if m["source_type"] == "transcript":
        return "call_qa" if ":qa-" in m["document_id"] else "call_prepared"
    return None


def labels_of(m: dict) -> dict:
    return {f: {k: v for k, v in m[f].items()} for f in FEATURES if m.get(f)}


def sample(runs: list[Path], per_stratum: int) -> list[dict]:
    seen, by = set(), defaultdict(list)
    for run in runs:
        for path in sorted(run.glob("*/measurements.jsonl")) + sorted(
                run.glob("*/macro_measurements.jsonl")):
            for line in path.read_text().splitlines():
                if not line.strip():
                    continue
                m = json.loads(line)
                m.setdefault("source_type", "fed")
                m.setdefault("text_kind", "full")
                key = (m["document_id"], m["symbol"])
                s = stratum(m)
                if key in seen or s is None or not labels_of(m):
                    continue
                seen.add(key)
                by[s].append(m)
    picked = []
    for s in STRATA:
        ranked = sorted(by[s], key=lambda m: hashlib.sha256(
            f"label-check|{m['document_id']}|{m['symbol']}".encode()).hexdigest())
        picked += [m | {"stratum": s} for m in ranked[:per_stratum]]
    return picked


def lenient(base_class):
    """The reference model adds keys of its own ("reasoning", "analysis_notes"), which the
    workflow's strict schemas reject. For this check only, unknown keys are dropped before
    validation; the labels and the quote check are unchanged. The workflow stays strict."""
    from market_sentiment.llm import MAX_ATTEMPTS, parse_json_object

    class Lenient(base_class):
        def _json(self, task, prompt, schema, check=None, sample=0):
            last = None
            for attempt in range(MAX_ATTEMPTS):
                text = self._complete(task, prompt, attempt, sample)
                try:
                    data = json.loads(parse_json_object(text))
                    result = schema.model_validate(
                        {k: v for k, v in data.items() if k in schema.model_fields})
                    if check:
                        check(result)
                    return result
                except ValueError as exc:  # pydantic's ValidationError is a ValueError
                    last = exc
            raise ValueError(f"{task}: no valid answer after {MAX_ATTEMPTS} attempts: {last}")

    return Lenient


def run(args) -> None:
    from market_sentiment.llm import BedrockAgentModel
    from market_sentiment.store import Store

    docs = {}
    for path in DOCUMENTS:
        for line in path.read_text().splitlines():
            if line.strip():
                d = Document.model_validate_json(line)
                docs[d.document_id] = d
    store = Store(args.store)
    model = lenient(BedrockAgentModel)(store, REFERENCE, budget_usd=args.budget_usd, temperature=0.0)
    picked = [m for m in sample(args.runs, args.per_stratum) if m["document_id"] in docs]
    spent = store.spent_usd()

    def relabel(m):
        doc, ref, errors = docs[m["document_id"]], {}, {}
        for feature in labels_of(m):
            for wait in (5, 15, 30, 60, 120, None):  # Bedrock throttles Opus quickly
                try:
                    ref[feature] = model.extract(feature, doc, m["symbol"]).model_dump()
                    break
                except ValueError as exc:  # no valid answer: recorded, not guessed
                    errors[feature] = str(exc)[:120]
                    break
                except Exception as exc:
                    if "Throttling" not in type(exc).__name__ or wait is None:
                        raise
                    time.sleep(wait)
        return {"document_id": m["document_id"], "symbol": m["symbol"],
                "stratum": m["stratum"], "source": m["source"], "workflow": labels_of(m),
                "workflow_agreement": m.get("agreement", {}), "reference": ref,
                "errors": errors}

    with ThreadPoolExecutor(args.max_concurrency) as pool:
        rows = list(pool.map(relabel, picked))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "labels.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"{len(rows)} pairs; spend ${store.spent_usd() - spent:.4f}", file=sys.stderr)
    report(args)


def compare(rows: list[dict]) -> tuple[dict, list[dict]]:
    """Per field: n, agreement; and every disagreement with both labels and quotes."""
    stats, disagreements = defaultdict(lambda: [0, 0]), []
    for r in rows:
        for feature, ref in r["reference"].items():
            ours = r["workflow"].get(feature) or {}
            for field, value in ref.items():
                if field == "quote" or field not in ours:
                    continue
                name = f"{feature}.{field}"
                stats[name][0] += 1
                if ours[field] == value:
                    stats[name][1] += 1
                else:
                    disagreements.append({
                        "document_id": r["document_id"], "symbol": r["symbol"],
                        "stratum": r["stratum"], "field": name, "workflow": ours[field],
                        "reference": value,
                        "workflow_self_agreement": r["workflow_agreement"].get(name),
                        "workflow_quote": ours.get("quote"), "reference_quote": ref.get("quote")})
    table = {k: {"n": n, "agreement": round(a / n, 3)} for k, (n, a) in sorted(stats.items())}
    return table, disagreements


def report(args) -> None:
    rows = [json.loads(x) for x in (OUT / "labels.jsonl").read_text().splitlines() if x]
    table, disagreements = compare(rows)
    by_stratum = {}
    for s in STRATA:
        t, d = compare([r for r in rows if r["stratum"] == s])
        n = sum(v["n"] for v in t.values())
        by_stratum[s] = {"pairs": sum(r["stratum"] == s for r in rows), "labels": n,
                         "agreement": round(1 - len(d) / n, 3) if n else None}
    unanimous = [d for d in disagreements if d["workflow_self_agreement"] == 1.0]
    metrics = {"reference_model": REFERENCE, "pairs": len(rows),
               "errors": sum(len(r["errors"]) for r in rows), "by_field": table,
               "by_stratum": by_stratum, "disagreements": len(disagreements),
               "disagreements_where_workflow_samples_were_unanimous": len(unanimous)}
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1))
    lines = ["| # | Pair | Field | Workflow (GPT-OSS) | Opus | Workflow quote | Opus quote | "
             "Your verdict |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for n, d in enumerate(disagreements, 1):
        q = [str(d[k] or "")[:160].replace("|", "/") for k in ("workflow_quote", "reference_quote")]
        lines.append(f"| {n} | {d['document_id']} {d['symbol']} | {d['field']} | "
                     f"{d['workflow']} | {d['reference']} | {q[0]} | {q[1]} | |")
    (OUT / "disagreements.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(metrics, indent=1))


SHEET_FIELDS = ("event.direction", "policy_stance.stance", "relevance.stance",
                "management.guidance", "qa_pressure.skepticism", "fact.claim_status")


def _around(text: str, quote: str | None, width: int = 400) -> str | None:
    if not quote:
        return None
    from market_sentiment.llm import _normalise
    at = _normalise(text).lower().find(_normalise(quote).lower()[:60])
    if at < 0:
        return None
    start = max(0, at - width // 2)
    return ("…" if start else "") + text[start:start + width + len(quote)] + "…"


def sheet(args) -> None:
    """The owner's sheet: the disagreements on the fields that feed EDMP features, each with
    the text both models read (all of it when short, else the passage around each quote)."""
    from market_sentiment import rules

    docs = {}
    for path in DOCUMENTS:
        for line in path.read_text().splitlines():
            if line.strip():
                d = Document.model_validate_json(line)
                docs[d.document_id] = d
    rows = [json.loads(x) for x in (OUT / "labels.jsonl").read_text().splitlines() if x]
    _, disagreements = compare(rows)
    picked = sorted((d for d in disagreements if d["field"] in SHEET_FIELDS),
                    key=lambda d: (SHEET_FIELDS.index(d["field"]), d["document_id"]))
    lines = ["# Label check: your verdicts", "",
             "The workflow (GPT-OSS-120B, majority of 3 samples) vs Claude Opus 4.5 (same "
             "prompts, 1 sample), on the fields that feed EDMP features. Under each item is "
             "the text both models read. Reply in chat with `1 W, 2 O, …`: **W** workflow "
             "right, **O** Opus right, **B** both acceptable, **N** neither.", ""]
    field = None
    for n, d in enumerate(picked, 1):
        if d["field"] != field:
            field = d["field"]
            lines += [f"## {field}", ""]
        doc = docs.get(d["document_id"])
        text = rules.agent_text(doc.text) if doc else ""
        share = d["workflow_self_agreement"]
        lines += [f"### {n}. {d['document_id']} ({d['symbol']})", "",
                  f"- **Workflow:** {d['workflow']}"
                  + ("" if share is None else f" ({share:.0%} of its samples)"),
                  f"- **Opus:** {d['reference']}"]
        if doc:
            lines.append(f"- {doc.source}, {doc.source_type}, published "
                         f"{doc.published_at:%Y-%m-%d %H:%M} UTC, {len(text):,} characters")
            if doc.text_kind == "summary":
                lines.append("- *Summary only: feeds event and relevance, not tone (ADR 0020).*")
        lines.append("")
        if len(text) <= 600:
            lines += ["> " + " ".join(text.split()), ""]
        else:
            for who, key in (("Workflow", "workflow_quote"), ("Opus", "reference_quote")):
                passage = _around(text, d[key])
                lines += [f"**{who} quoted:** \"{d[key] or '—'}\"", ""]
                if passage:
                    lines += ["> " + " ".join(passage.split()), ""]
    (OUT / "to_validate.md").write_text("\n".join(lines) + "\n")
    print(f"{len(picked)} items -> {OUT / 'to_validate.md'}", file=sys.stderr)


def accuracy(rows: list[dict], verdicts: list[dict]) -> dict:
    """Per sheet field, after the owner's verdicts: the workflow is right where it agreed
    with the reference (assumed, not checked) or the verdict is W or B; the reference
    where they agreed or the verdict is O or B. Documents a verdict excludes (e.g. a
    placeholder page instead of a filing) are left out of every field."""
    excluded = {v["document_id"] for v in verdicts if v.get("excluded")}
    by_item = {(v["document_id"], v["symbol"], v["field"]): v["verdict"] for v in verdicts}
    out = {}
    for name in SHEET_FIELDS:
        feature, field = name.split(".")
        n = workflow = reference = 0
        for r in rows:
            ref, ours = r["reference"].get(feature), r["workflow"].get(feature)
            if r["document_id"] in excluded or not ref or not ours or field not in ours:
                continue
            n += 1
            if ours[field] == ref[field]:
                workflow, reference = workflow + 1, reference + 1
                continue
            verdict = by_item.get((r["document_id"], r["symbol"], name))
            workflow += verdict in ("W", "B")
            reference += verdict in ("O", "B")
        out[name] = {"n": n, "workflow": round(workflow / n, 3) if n else None,
                     "reference": round(reference / n, 3) if n else None}
    return {"excluded_documents": sorted(excluded), "by_field": out}


def verdicts(args) -> None:
    rows = [json.loads(x) for x in (OUT / "labels.jsonl").read_text().splitlines() if x]
    owner = [json.loads(x) for x in (OUT / "verdicts.jsonl").read_text().splitlines() if x]
    result = accuracy(rows, owner)
    (OUT / "accuracy.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Label check against a stronger model")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--runs", type=Path, nargs="+", default=[ROOT / "data/runs/poc-v2"])
    r.add_argument("--per-stratum", type=int, default=10)
    r.add_argument("--max-concurrency", type=int, default=2)
    r.add_argument("--budget-usd", type=float, default=25.0)
    r.add_argument("--store", type=Path, default=ROOT / "data/store.sqlite")
    sub.add_parser("report")
    sub.add_parser("sheet")
    sub.add_parser("verdicts")
    args = parser.parse_args(argv)
    {"run": run, "report": report, "sheet": sheet, "verdicts": verdicts}[args.command](args)


if __name__ == "__main__":
    main()
