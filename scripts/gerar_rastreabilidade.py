"""Generate ``docs/rastreabilidade.md``, the traceability matrix of the RN-xx rules (ADR-0022).

Usage (standard library only)::

    uv run python scripts/gerar_rastreabilidade.py           # rewrite the matrix
    uv run python scripts/gerar_rastreabilidade.py --check   # exit 1 if it is outdated (CI)

For each rule of ``docs/regras-de-negocio.md`` (a ``### RN-xx — title`` heading), the matrix
lists:

- the tests that cite it, as ``file::test`` (``file::Class::test`` for methods): every
  function or method of ``tests/**/*.py`` whose name starts with ``test_`` followed by one or
  more ``rnXX_`` (``test_rn11_rn17_...`` cites RN-11 and RN-17), read with ``ast``, so comments,
  strings and helpers do not count;
- the ADRs (``docs/adr/*.md``, except the template) and the code files (``src/**/*.py`` and
  ``migrations/**/*.py``) that mention it in their text. A range written ``RN-30 a RN-33`` or
  ``RN-30 to RN-33`` counts for every existing rule in it. A mention is a textual reference,
  not a proof of implementation.

Rules without tests are highlighted, and ids cited somewhere but missing from the rules are
listed. The output depends only on the files (sorted paths and names, no date), so the
``--check`` of the CI is stable; line endings are compared as ``\\n``, so a Windows checkout
with CRLF passes too.
"""

import argparse
import ast
import re
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

ROOT = Path(__file__).resolve().parents[1]
RULES_FILE = "docs/regras-de-negocio.md"
OUTPUT = "docs/rastreabilidade.md"
ADR_DIR = "docs/adr"
ADR_TEMPLATE = "0000-template.md"
CODE_DIRS = ("src", "migrations")

_RULE_HEADING = re.compile(r"### (RN-\d{2}) — (.*\S)\s*")
_TEST_PREFIX = re.compile(r"^test_((?:rn\d{2}_)+)(?=[a-z0-9])")
_MENTION = re.compile(r"\bRN-(\d{2})(?!\d)(?:\s+(?:a|to)\s+RN-(\d{2})(?!\d))?")


class MalformedRuleHeadingError(ValueError):
    """A ``### RN-`` line of the rules that is not ``### RN-xx — title``."""


@dataclass(frozen=True, slots=True)
class Rule:
    """A business rule: its stable id and the title of its heading."""

    rule_id: str
    title: str


@dataclass(frozen=True, slots=True)
class Matrix:
    """Per rule id, the sorted references found; ``unknown`` maps ids missing from the rules."""

    rules: tuple[Rule, ...]
    tests: Mapping[str, tuple[str, ...]]
    adrs: Mapping[str, tuple[str, ...]]
    modules: Mapping[str, tuple[str, ...]]
    unknown: Mapping[str, tuple[str, ...]]


def parse_rules(text: str) -> tuple[Rule, ...]:
    """Rules in document order, from the ``### RN-xx — title`` headings.

    Raises:
        MalformedRuleHeadingError: A line starting with ``### RN-`` is out of that format (a
            typo would otherwise drop the rule from the matrix without notice).
    """
    rules: list[Rule] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.startswith("### RN-"):
            continue
        match = _RULE_HEADING.fullmatch(line)
        if match is None:
            raise MalformedRuleHeadingError(
                f"{RULES_FILE}, linha {number}: cabeçalho de regra fora do formato "
                "'### RN-xx — título'"
            )
        rules.append(Rule(match[1], match[2]))
    return tuple(rules)


def rule_ids_in_test_name(name: str) -> tuple[str, ...]:
    """Rule ids of the ``test_rnXX_[rnYY_...]`` prefix of a test name, in order."""
    match = _TEST_PREFIX.match(name)
    if match is None:
        return ()
    return tuple(f"RN-{number}" for number in re.findall(r"rn(\d{2})_", match[1]))


def rule_ids_in_text(text: str, known: Sequence[str]) -> set[str]:
    """Rule ids mentioned in a text; a range counts for every known rule inside it."""
    found: set[str] = set()
    for match in _MENTION.finditer(text):
        first = f"RN-{match[1]}"
        found.add(first)
        if match[2] is not None:
            last = f"RN-{match[2]}"
            found.add(last)
            found.update(rule for rule in known if first <= rule <= last)
    return found


def _python_files(root: Path, directory: str) -> list[Path]:
    return sorted((root / directory).rglob("*.py"), key=lambda path: path.as_posix())


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _test_functions(tree: ast.Module) -> Iterator[str]:
    """Qualified names (``Class::method``) of the functions of a module and its classes."""

    def walk(body: Iterable[ast.stmt], prefix: str) -> Iterator[str]:
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                yield prefix + node.name
            elif isinstance(node, ast.ClassDef):
                yield from walk(node.body, f"{prefix}{node.name}::")

    yield from walk(tree.body, "")


def _collect_tests(root: Path) -> dict[str, set[str]]:
    cited: dict[str, set[str]] = {}
    for path in _python_files(root, "tests"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for qualified in _test_functions(tree):
            for rule_id in rule_ids_in_test_name(qualified.rsplit("::", 1)[-1]):
                cited.setdefault(rule_id, set()).add(f"{_relative(root, path)}::{qualified}")
    return cited


def _collect_mentions(
    files: Iterable[tuple[str, Path]], known: Sequence[str]
) -> dict[str, set[str]]:
    cited: dict[str, set[str]] = {}
    for label, path in files:
        for rule_id in rule_ids_in_text(path.read_text(encoding="utf-8"), known):
            cited.setdefault(rule_id, set()).add(label)
    return cited


def build_matrix(root: Path) -> Matrix:
    """Read the rules, tests, ADRs and code of the project at ``root``."""
    rules = parse_rules((root / RULES_FILE).read_text(encoding="utf-8"))
    known = [rule.rule_id for rule in rules]
    adr_files = sorted(path for path in (root / ADR_DIR).glob("*.md") if path.name != ADR_TEMPLATE)
    code_files = [path for directory in CODE_DIRS for path in _python_files(root, directory)]
    tests = _collect_tests(root)
    adrs = _collect_mentions(((path.name, path) for path in adr_files), known)
    modules = _collect_mentions(((_relative(root, p), p) for p in code_files), known)

    adr_paths = {
        rule_id: {f"{ADR_DIR}/{name}" for name in names} for rule_id, names in adrs.items()
    }
    unknown: dict[str, set[str]] = {}
    for found in (tests, adr_paths, modules):
        for rule_id, places in found.items():
            if rule_id not in known:
                unknown.setdefault(rule_id, set()).update(places)

    def per_rule(found: Mapping[str, set[str]]) -> dict[str, tuple[str, ...]]:
        return {rule_id: tuple(sorted(found.get(rule_id, ()))) for rule_id in known}

    return Matrix(
        rules=rules,
        tests=per_rule(tests),
        adrs=per_rule(adrs),
        modules=per_rule(modules),
        unknown={rule_id: tuple(sorted(unknown[rule_id])) for rule_id in sorted(unknown)},
    )


def _adr_link(name: str) -> str:
    return f"[ADR-{name[:4]}](adr/{name})"


def render(matrix: Matrix) -> str:
    """Markdown of the matrix (PT-BR), with ``\\n`` line endings."""
    lines = [
        "# Matriz de rastreabilidade",
        "",
        "> **Gerado por `scripts/gerar_rastreabilidade.py`; não edite à mão.** Depois de mudar",
        "> regras, testes, ADRs ou código, rode `uv run python scripts/gerar_rastreabilidade.py`;",
        "> a CI roda o mesmo script com `--check` e falha se este arquivo estiver desatualizado.",
        "",
        "Critérios (ver [ADR-0022](adr/0022-ci-dependabot-demo-e-rastreabilidade.md)):",
        "",
        "- **Testes:** funções e métodos de `tests/` cujo nome começa com `test_rnXX_` (um teste",
        "  pode citar várias regras: `test_rn11_rn17_...`), no formato `arquivo::teste`.",
        "- **ADRs e código:** arquivos de `docs/adr/` (exceto o template), `src/` e `migrations/`",
        "  que mencionam a regra no texto; um intervalo `RN-30 a RN-33` conta para todas as regras",
        "  dentro dele. Menção não é prova de implementação.",
        "",
        "## Resumo",
        "",
        "| Regra | Título | Testes | ADRs | Arquivos de código |",
        "|---|---|---|---|---|",
    ]
    for rule in matrix.rules:
        tests = matrix.tests[rule.rule_id]
        count = str(len(tests)) if tests else "**SEM TESTE**"
        adrs = ", ".join(name[:4] for name in matrix.adrs[rule.rule_id]) or "—"
        modules = str(len(matrix.modules[rule.rule_id]))
        lines.append(f"| {rule.rule_id} | {rule.title} | {count} | {adrs} | {modules} |")

    lines += ["", "## Regras sem teste", ""]
    untested = [rule for rule in matrix.rules if not matrix.tests[rule.rule_id]]
    lines += [f"- {rule.rule_id} — {rule.title}" for rule in untested] or ["Nenhuma."]

    lines += ["", "## Identificadores citados que não existem nas regras", ""]
    if matrix.unknown:
        for rule_id, places in matrix.unknown.items():
            lines.append(f"- {rule_id}: " + ", ".join(f"`{place}`" for place in places))
    else:
        lines.append("Nenhum.")

    for rule in matrix.rules:
        rule_id = rule.rule_id
        lines += ["", f"## {rule_id} — {rule.title}", ""]
        adr_links = ", ".join(_adr_link(name) for name in matrix.adrs[rule_id]) or "nenhum"
        lines.append(f"**ADRs:** {adr_links}")
        lines += ["", "**Arquivos de código:**", ""]
        lines += [f"- `{module}`" for module in matrix.modules[rule_id]] or ["Nenhum."]
        rule_tests = matrix.tests[rule_id]
        lines += ["", f"**Testes ({len(rule_tests)}):**", ""]
        lines += [f"- `{test}`" for test in rule_tests] or ["**SEM TESTE**"]
    return "\n".join(lines) + "\n"


def main(
    argv: Sequence[str] | None = None,
    *,
    root: Path = ROOT,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    """Write the matrix, or with ``--check`` compare it with the file: 0 if equal, else 1."""
    parser = argparse.ArgumentParser(description="Gera docs/rastreabilidade.md.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="não grava; falha (código 1) se o arquivo estiver desatualizado",
    )
    arguments = parser.parse_args(argv)
    try:
        expected = render(build_matrix(root))
    except MalformedRuleHeadingError as error:
        err.write(f"{error}\n")
        return 1
    target = root / OUTPUT
    if arguments.check:
        if not target.exists():
            err.write(f"{OUTPUT} não existe; rode scripts/gerar_rastreabilidade.py\n")
            return 1
        # Universal newlines: a CRLF checkout (git autocrlf) is the same content.
        with target.open(encoding="utf-8") as file:
            if file.read() != expected:
                err.write(f"{OUTPUT} está desatualizado; rode scripts/gerar_rastreabilidade.py\n")
                return 1
        out.write(f"{OUTPUT} está atualizado\n")
        return 0
    target.write_text(expected, encoding="utf-8", newline="\n")
    out.write(f"{OUTPUT} gerado\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
