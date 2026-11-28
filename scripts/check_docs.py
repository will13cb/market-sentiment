"""Check that README.md and docs/*.md still describe the code.

Standard library only, so it runs anywhere (CI, Claude Code hook, pre-commit).

    python scripts/check_docs.py          # exit 1 and list problems if docs drifted
    python scripts/check_docs.py --hook   # Claude Code PostToolUse hook (JSON on stdin)

Automated checks cover facts that can be extracted from code: CLI flags and their
choices, model fields, environment variables, SQL objects, and LangGraph node names. They cannot judge prose,
so the hook also reminds Claude which docs mention the edited module.
"""

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "market_sentiment"
DOC_FILES = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]


def doc_text() -> str:
    return "\n".join(path.read_text() for path in DOC_FILES if path.exists())


def cli_flags() -> dict[str, list[str]]:
    """Map each `--flag` in the market-sentiment CLI to its `choices`, if any."""
    flags: dict[str, list[str]] = {}
    tree = ast.parse((SRC / "cli.py").read_text())
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "add_argument"):
            continue
        names = [a.value for a in node.args if isinstance(a, ast.Constant)]
        flag = next((n for n in names if isinstance(n, str) and n.startswith("--")), None)
        if flag is None:
            continue
        choices = []
        for keyword in node.keywords:
            if keyword.arg == "choices" and isinstance(keyword.value, (ast.List, ast.Tuple)):
                choices = [e.value for e in keyword.value.elts if isinstance(e, ast.Constant)]
        flags[flag] = choices
    return flags


def documented_cli_flags(text: str) -> set[str]:
    """Flags used in `market-sentiment` commands in code blocks, or in backticks in prose."""
    found: set[str] = set()
    in_fence = in_command = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence, in_command = not in_fence, False
            continue
        if in_fence:
            if stripped.startswith("market-sentiment"):
                in_command = True
            if in_command:
                found.update(re.findall(r"(?<![\w-])(--[a-z][a-z-]*)", stripped))
                in_command = stripped.endswith("\\")
        else:
            found.update(re.findall(r"`(--[a-z][a-z-]*)", line))
    return found


def model_fields(class_name: str) -> list[str]:
    tree = ast.parse((SRC / "models.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return [
                stmt.target.id
                for stmt in node.body
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
            ]
    return []


def env_vars() -> set[str]:
    names: set[str] = set()
    for path in SRC.glob("*.py"):
        source = path.read_text()
        names.update(re.findall(r"os\.environ(?:\.get)?[\(\[]\s*\"([A-Z][A-Z0-9_]+)\"", source))
        # Indirect lookups such as BedrockScorer.MODEL_ENV values.
        names.update(re.findall(r"\"([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_(?:ID|URL|KEY))\"", source))
    return names


def sql_objects() -> dict[str, str]:
    objects = {}
    for path in sorted((ROOT / "sql").glob("*.sql")):
        for name in re.findall(
            r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW)\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.]+)",
            path.read_text(),
            flags=re.IGNORECASE,
        ):
            objects[name] = path.name
    return objects


def problems() -> list[str]:
    text = doc_text()
    readme = (ROOT / "README.md").read_text()
    found = []

    orchestration = ROOT / "docs" / "orchestration.md"
    graph_source = (SRC / "graph.py").read_text()
    nodes = re.findall(r"add_node\(\s*\"(\w+)\"", graph_source)
    diagram = orchestration.read_text() if orchestration.exists() else ""
    for node in nodes:
        if not re.search(rf"\b{node}\b", diagram):
            found.append(f"graph node '{node}' (graph.py) is missing from docs/orchestration.md")

    flags = cli_flags()
    for flag, choices in flags.items():
        if flag not in text:
            found.append(f"CLI flag {flag} (src/market_sentiment/cli.py) is not documented")
        for choice in choices:
            if not re.search(rf"\b{re.escape(choice)}\b", text):
                found.append(f"choice '{choice}' of {flag} is not documented")
    for flag in sorted(documented_cli_flags(text) - flags.keys()):
        found.append(f"docs use {flag}, which src/market_sentiment/cli.py does not define")

    for field in model_fields("Document"):
        if f"`{field}`" not in readme:
            found.append(f"input field `{field}` (models.Document) missing from README input contract")
        if f"`{field}`" not in (ROOT / "docs" / "inputs.md").read_text():
            found.append(f"input field `{field}` (models.Document) missing from docs/inputs.md")
    for field in model_fields("FeatureRow"):
        if f"`{field}`" not in readme:
            found.append(f"output column `{field}` (models.FeatureRow) missing from README")

    for name in sorted(env_vars()):
        if name not in text:
            found.append(f"environment variable {name} is read by the code but not documented")

    for name, filename in sql_objects().items():
        if name not in text and name.split(".")[-1] not in text:
            found.append(f"SQL object {name} (sql/{filename}) is not documented")
    for path in sorted((ROOT / "sql").glob("*.sql")):
        if f"sql/{path.name}" not in readme:
            found.append(f"sql/{path.name} is not mentioned in the README setup steps")
    for name in sorted(set(re.findall(r"sql/[\w.-]+\.sql", text))):
        if not (ROOT / name).exists():
            found.append(f"docs reference {name}, which does not exist")
    return found


def mentions(module: str) -> list[str]:
    """Doc files that mention the edited module by name, for the prose reminder."""
    pattern = re.compile(rf"\b{re.escape(module)}\b")
    return [
        str(path.relative_to(ROOT))
        for path in DOC_FILES
        if path.exists() and pattern.search(path.read_text())
    ]


def hook() -> int:
    payload = json.load(sys.stdin)
    tool_input = payload.get("tool_input", {})
    response = payload.get("tool_response") or {}
    file_path = tool_input.get("file_path") or (
        response.get("filePath") if isinstance(response, dict) else None
    )
    if not file_path or not file_path.endswith((".py", ".sql")):
        return 0
    path = Path(file_path)
    try:
        relative = path.resolve().relative_to(ROOT)
    except ValueError:
        return 0  # outside this repository
    if relative.parts[:1] == ("tests",) or relative == Path("scripts/check_docs.py"):
        return 0  # tests and this checker are not user-facing behaviour

    issues = problems()
    if issues:
        print(
            json.dumps(
                {
                    "decision": "block",
                    "reason": f"Documentation is out of date after editing {relative}:\n- "
                    + "\n- ".join(issues)
                    + "\nUpdate README.md or docs/*.md (or the code) so they agree.",
                    "systemMessage": f"Docs check: {len(issues)} issue(s) after editing {relative}",
                }
            )
        )
        return 0
    related = mentions(path.stem) or ["README.md"]
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": (
                        f"Docs check passed for {relative} (CLI flags, model fields, env vars, "
                        "SQL objects). It cannot judge prose: if behaviour changed, check "
                        + ", ".join(related)
                        + " before finishing."
                    ),
                }
            }
        )
    )
    return 0


def main() -> int:
    if "--hook" in sys.argv[1:]:
        return hook()
    issues = problems()
    for issue in issues:
        print(f"docs: {issue}")
    if not issues:
        print("docs: up to date")
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
