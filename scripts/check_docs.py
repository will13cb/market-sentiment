"""Check that README.md and docs/*.md still describe the code.

Standard library only, so it runs anywhere (CI, Claude Code hook, pre-commit).

    python scripts/check_docs.py          # exit 1 and list problems if docs drifted
    python scripts/check_docs.py --hook   # Claude Code PostToolUse hook (JSON on stdin)

Automated checks cover facts that can be extracted from code: CLI flags and their
choices, input fields, snapshot fields, rule names and versions, graph nodes, environment
variables, and links to SQL files and decision records. They cannot judge prose, so the
hook also reminds Claude which docs mention the edited module. Decision records
(docs/decisions/) are history and are not checked against the current code.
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


CLI_FILES = [SRC / "cli.py", SRC / "collect" / "cli.py", SRC / "collect" / "pull.py",
             SRC / "edmp.py", SRC / "agents" / "cli.py"]


def cli_flags() -> dict[str, list[str]]:
    """Map each `--flag` in the command-line tools to its `choices`, if any."""
    flags: dict[str, list[str]] = {}
    nodes = [n for f in CLI_FILES if f.exists() for n in ast.walk(ast.parse(f.read_text()))]
    for node in nodes:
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


def scoring_cli_defaults() -> dict[str, str]:
    """`--flag` -> its literal `default=` in the scoring CLI (src/market_sentiment/cli.py)."""
    defaults = {}
    for node in ast.walk(ast.parse((SRC / "cli.py").read_text())):
        if not (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "add_argument"):
            continue
        names = [a.value for a in node.args if isinstance(a, ast.Constant)]
        flag = next((n for n in names if isinstance(n, str) and n.startswith("--")), None)
        for keyword in node.keywords:
            if flag and keyword.arg == "default" and isinstance(keyword.value, ast.Constant):
                value = keyword.value.value
                if isinstance(value, float) and value.is_integer():
                    value = int(value)
                defaults[flag] = str(value)
    return defaults


def documented_defaults(readme: str) -> dict[str, str]:
    """Rows of the scoring-CLI table in docs/cli.md (`| Option | Default | Meaning |`) whose
    default is a backticked literal."""
    found, in_table = {}, False
    for line in readme.splitlines():
        if line.strip().startswith("| Option | Default | Meaning |"):
            in_table = True
            continue
        if in_table and not line.startswith("|"):
            break
        match = re.match(r"\|\s*`(--[a-z-]+)`[^|]*\|\s*`([^`]+)`\s*\|", line)
        if in_table and match:
            found[match.group(1)] = match.group(2)
    return found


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
            if re.search(r"(^|\s)market-sentiment(-collect)?(\s|$)", stripped):
                in_command = True
            if in_command:
                found.update(re.findall(r"(?<![\w-])(--[a-z][a-z-]*)", stripped))
                in_command = stripped.endswith("\\")
        else:
            found.update(re.findall(r"`(--[a-z][a-z-]*)", line))
    return found


def class_fields(module: str, class_name: str) -> list[str]:
    tree = ast.parse((SRC / module).read_text())
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return [
                stmt.target.id
                for stmt in node.body
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
            ]
    return []


def module_constants(module: str) -> dict[str, object]:
    """Top-level UPPER_CASE assignments, with literal values where they have one."""
    constants: dict[str, object] = {}
    for node in ast.parse((SRC / module).read_text()).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (isinstance(target, ast.Name) and target.id.isupper()
                        and not target.id.startswith("_")):
                    try:
                        constants[target.id] = ast.literal_eval(node.value)
                    except ValueError:
                        constants[target.id] = None
    return constants


def env_vars() -> set[str]:
    names: set[str] = set()
    for path in SRC.rglob("*.py"):
        source = path.read_text()
        names.update(re.findall(r"os\.environ(?:\.get)?[\(\[]\s*\"([A-Z][A-Z0-9_]+)\"", source))
    return names


def problems() -> list[str]:
    text = doc_text()
    reference = (ROOT / "docs" / "cli.md").read_text()  # the command reference
    design = (ROOT / "docs" / "design.md").read_text()
    inputs = (ROOT / "docs" / "inputs.md").read_text()
    orchestration = (ROOT / "docs" / "orchestration.md").read_text()
    found = []

    # Graph nodes, source subgraphs and feature specialists must be on the diagrams page.
    nodes = set(re.findall(r"add_node\(\s*\"(\w+)\"", (SRC / "graph.py").read_text()))
    source_features = module_constants("schemas.py").get("SOURCE_FEATURES") or {}
    nodes |= set(source_features) | {f for fs in source_features.values() for f in fs}
    for node in sorted(nodes):
        if not re.search(rf"\b{node}\b", orchestration):
            found.append(f"graph node '{node}' is missing from docs/orchestration.md")

    flags = cli_flags()
    for flag, choices in flags.items():
        if flag not in text:
            found.append(f"CLI flag {flag} (command-line tools) is not documented")
        for choice in choices:
            if not re.search(rf"\b{re.escape(choice)}\b", text):
                found.append(f"choice '{choice}' of {flag} is not documented")
    for flag in sorted(documented_cli_flags(text) - flags.keys()):
        found.append(f"docs use {flag}, which no command-line tool defines")
    code_defaults = scoring_cli_defaults()
    for flag, shown in documented_defaults(reference).items():
        if flag in code_defaults and code_defaults[flag] != shown.strip("$"):
            found.append(f"docs/cli.md says {flag} defaults to {shown}; the code says "
                         f"{code_defaults[flag]}")

    for field in class_fields("models.py", "Document"):
        if f"`{field}`" not in reference:
            found.append(f"input field `{field}` (models.Document) missing from docs/cli.md")
        if f"`{field}`" not in inputs:
            found.append(f"input field `{field}` (models.Document) missing from docs/inputs.md")
    for field in class_fields("models.py", "KnownEvent"):
        if f'"{field}"' not in reference and f"`{field}`" not in reference:
            found.append(f"known-event field `{field}` (models.KnownEvent) missing from "
                         "docs/cli.md")
    for cls in ("AgentSnapshot", "Coverage"):
        for field in class_fields("schemas.py", cls):
            if f"`{field}`" not in design:
                found.append(f"snapshot field `{field}` (schemas.{cls}) missing from docs/design.md")

    rule_constants = module_constants("rules.py")
    for name in sorted(rule_constants):
        if name != "RULES_VERSION" and f"`{name}`" not in design:
            found.append(f"rule {name} (rules.py) is not documented in docs/design.md")
    for module, name in (("rules.py", "RULES_VERSION"), ("prompts.py", "PROMPT_VERSION")):
        value = module_constants(module).get(name)
        if value and f"`{value}`" not in design:
            found.append(f"{name} = {value!r} ({module}) is not the version shown in docs/design.md")

    for name in sorted(env_vars()):
        if name not in text:
            found.append(f"environment variable {name} is read by the code but not documented")

    for name in sorted(set(re.findall(r"sql/[\w.-]+\.sql", text))):
        if not (ROOT / name).exists():
            found.append(f"docs reference {name}, which does not exist")
    for name in sorted(set(re.findall(r"decisions/(\d{4}-[\w-]+\.md)", text))):
        if not (ROOT / "docs" / "decisions" / name).exists():
            found.append(f"docs link to decisions/{name}, which does not exist")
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
