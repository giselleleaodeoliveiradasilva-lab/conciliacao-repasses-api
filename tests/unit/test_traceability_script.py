"""Tests of ``scripts/gerar_rastreabilidade.py`` (D10, ADR-0022).

The script builds ``docs/rastreabilidade.md`` from the rules (``### RN-xx — title`` in
``docs/regras-de-negocio.md``), the ``test_rnXX_`` tests of ``tests/`` and the mentions of each
rule in the ADRs (``docs/adr/``) and in the code (``src/``, ``migrations/``). Each test here
builds a small project tree in ``tmp_path``; the real matrix is checked by the CI with
``--check``.
"""

import io
from pathlib import Path

import pytest

from scripts.gerar_rastreabilidade import (
    OUTPUT,
    MalformedRuleHeadingError,
    build_matrix,
    main,
    parse_rules,
    render,
    rule_ids_in_test_name,
    rule_ids_in_text,
)

RULES = """# Regras

## A. Grupo

### RN-01 — Primeira regra
Texto que cita RN-02 sem ser cabeçalho.

### RN-02 — Segunda `regra`

### RN-03 — Terceira regra

### RN-10 — Outra seção
"""

KNOWN = ("RN-01", "RN-02", "RN-03", "RN-10")


def _write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    _write(tmp_path, "docs/regras-de-negocio.md", RULES)
    _write(
        tmp_path,
        "tests/unit/test_b.py",
        "def test_rn03_b() -> None: ...\n"
        "def test_rn01_rn03_a() -> None: ...\n"
        "def test_without_rule() -> None: ...\n"
        "def helper_rn02() -> None: ...\n"
        "class TestGroup:\n"
        "    def test_rn01_in_class(self) -> None: ...\n"
        "    def other_rn02(self) -> None: ...\n",
    )
    _write(tmp_path, "tests/contracts/contract.py", "class C:\n    def test_rn07_x(self): ...\n")
    _write(tmp_path, "tests/a/test_a.py", "def test_rn01_first_file() -> None: ...\n")
    _write(tmp_path, "docs/adr/0000-template.md", "- **Regras relacionadas:** RN-01\n")
    _write(tmp_path, "docs/adr/0002-b.md", "Regras: RN-01 a RN-03.\n")
    _write(tmp_path, "docs/adr/0001-a.md", "Cita RN-10 e RN-99.\n")
    _write(tmp_path, "src/pkg/mod.py", '"""Implements RN-01 to RN-02."""\n')
    _write(tmp_path, "src/pkg/__pycache__/mod.cpython-313.pyc", "RN-03")
    _write(tmp_path, "migrations/versions/0001_x.py", "# trigger (RN-10)\n")
    return tmp_path


# ---------------------------------------------------------------- parsing


def test_rules_are_read_from_the_level_3_headings_in_document_order() -> None:
    # Act
    rules = parse_rules(RULES)
    # Assert: the mention of RN-02 in the text of RN-01 is not a rule
    assert [(rule.rule_id, rule.title) for rule in rules] == [
        ("RN-01", "Primeira regra"),
        ("RN-02", "Segunda `regra`"),
        ("RN-03", "Terceira regra"),
        ("RN-10", "Outra seção"),
    ]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        pytest.param("test_rn03_rounds_half_to_even", ("RN-03",), id="one"),
        pytest.param("test_rn11_rn17_window", ("RN-11", "RN-17"), id="two"),
        pytest.param("test_rn30_rn31_rn33_chain", ("RN-30", "RN-31", "RN-33"), id="three"),
        pytest.param("test_rn41", (), id="no-behavior-after-the-id"),
        pytest.param("test_parses_rn41_values", (), id="not-a-prefix"),
        pytest.param("test_rn4_short", (), id="one-digit"),
        pytest.param("test_rn041_three_digits", (), id="three-digits"),
        pytest.param("rn41_helper", (), id="not-a-test"),
    ],
)
def test_rule_ids_come_only_from_the_prefix_of_the_test_name(
    name: str, expected: tuple[str, ...]
) -> None:
    # Act / Assert
    assert rule_ids_in_test_name(name) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("ver RN-02.", {"RN-02"}, id="single"),
        pytest.param("RN-01 a RN-03", {"RN-01", "RN-02", "RN-03"}, id="range-pt"),
        pytest.param("RN-02 to RN-10", {"RN-02", "RN-03", "RN-10"}, id="range-en-known-only"),
        pytest.param("RN-99 e RN-01", {"RN-99", "RN-01"}, id="unknown-kept"),
        pytest.param("RN-xx, RN-1, RN-0101", set(), id="not-an-id"),
    ],
)
def test_rule_ids_in_text_expand_ranges_to_the_known_rules(text: str, expected: set[str]) -> None:
    # Act / Assert
    assert rule_ids_in_text(text, KNOWN) == expected


# ---------------------------------------------------------------- matrix


def test_matrix_lists_tests_adrs_and_modules_of_each_rule_in_stable_order(
    project: Path,
) -> None:
    # Act
    matrix = build_matrix(project)
    # Assert: tests sorted by path then name; the template ADR and the .pyc are ignored
    assert matrix.tests["RN-01"] == (
        "tests/a/test_a.py::test_rn01_first_file",
        "tests/unit/test_b.py::TestGroup::test_rn01_in_class",
        "tests/unit/test_b.py::test_rn01_rn03_a",
    )
    assert matrix.tests["RN-02"] == ()
    assert matrix.tests["RN-03"] == (
        "tests/unit/test_b.py::test_rn01_rn03_a",
        "tests/unit/test_b.py::test_rn03_b",
    )
    assert matrix.adrs["RN-01"] == ("0002-b.md",)
    assert matrix.adrs["RN-10"] == ("0001-a.md",)
    assert matrix.modules["RN-02"] == ("src/pkg/mod.py",)
    assert matrix.modules["RN-03"] == ()
    assert matrix.modules["RN-10"] == ("migrations/versions/0001_x.py",)


def test_matrix_reports_rule_ids_that_are_not_in_the_rules(project: Path) -> None:
    # Act
    matrix = build_matrix(project)
    # Assert
    assert matrix.unknown == {
        "RN-07": ("tests/contracts/contract.py::C::test_rn07_x",),
        "RN-99": ("docs/adr/0001-a.md",),
    }


def test_rendered_matrix_highlights_rules_without_tests(project: Path) -> None:
    # Act
    text = render(build_matrix(project))
    # Assert
    assert "| RN-02 | Segunda `regra` | **SEM TESTE** |" in text
    assert "| RN-01 | Primeira regra | 3 |" in text
    assert "- RN-02 — Segunda `regra`" in text
    assert "- `tests/unit/test_b.py::TestGroup::test_rn01_in_class`" in text
    assert "[ADR-0002](adr/0002-b.md)" in text
    assert "RN-99" in text


def test_rendered_matrix_does_not_depend_on_the_creation_order_of_the_files(
    project: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    # Arrange: the same files created in reverse order in another tree
    other = tmp_path_factory.mktemp("reverse")
    files = sorted(path for path in project.rglob("*") if path.is_file())
    for path in reversed(files):
        _write(other, path.relative_to(project).as_posix(), path.read_text(encoding="utf-8"))
    # Act / Assert
    assert render(build_matrix(other)) == render(build_matrix(project))


@pytest.mark.parametrize(
    "heading",
    [
        pytest.param("### RN-04 - Hífen em vez de travessão", id="hyphen"),
        pytest.param("### RN-4 — Um dígito", id="one-digit"),
        pytest.param("### RN-04 —", id="no-title"),
        pytest.param("### RN-04: Dois-pontos", id="colon"),
    ],
)
def test_a_rule_heading_out_of_the_format_is_an_error_with_its_line(heading: str) -> None:
    # Arrange: a typo would silently drop the rule from the matrix
    text = RULES + "\n" + heading + "\n"
    line = text.splitlines().index(heading) + 1
    # Act / Assert
    with pytest.raises(MalformedRuleHeadingError, match=f"linha {line}"):
        parse_rules(text)


# ---------------------------------------------------------------- command line


def test_main_writes_the_matrix_with_lf(project: Path) -> None:
    # Act
    code = main([], root=project, out=io.StringIO(), err=io.StringIO())
    # Assert
    written = (project / OUTPUT).read_bytes()
    assert code == 0
    assert b"\r\n" not in written
    assert written.decode("utf-8") == render(build_matrix(project))


def test_check_passes_when_the_file_is_up_to_date(project: Path) -> None:
    # Arrange
    main([], root=project, out=io.StringIO(), err=io.StringIO())
    # Act / Assert
    assert main(["--check"], root=project, out=io.StringIO(), err=io.StringIO()) == 0


def test_check_ignores_crlf_line_endings_of_a_windows_checkout(project: Path) -> None:
    # Arrange: git with autocrlf writes the committed file back with CRLF
    expected = render(build_matrix(project))
    (project / OUTPUT).write_bytes(expected.replace("\n", "\r\n").encode("utf-8"))
    # Act / Assert
    assert main(["--check"], root=project, out=io.StringIO(), err=io.StringIO()) == 0


def test_check_fails_when_the_file_is_outdated_and_does_not_rewrite_it(project: Path) -> None:
    # Arrange: a new test after the last generation
    main([], root=project, out=io.StringIO(), err=io.StringIO())
    before = (project / OUTPUT).read_bytes()
    _write(project, "tests/unit/test_c.py", "def test_rn02_new() -> None: ...\n")
    err = io.StringIO()
    # Act
    code = main(["--check"], root=project, out=io.StringIO(), err=err)
    # Assert
    assert code == 1
    assert "desatualizad" in err.getvalue()
    assert (project / OUTPUT).read_bytes() == before


def test_check_fails_when_the_file_does_not_exist(project: Path) -> None:
    # Arrange
    err = io.StringIO()
    # Act / Assert
    assert main(["--check"], root=project, out=io.StringIO(), err=err) == 1
    assert "não existe" in err.getvalue()


def test_main_reports_a_malformed_rule_heading_and_fails(project: Path) -> None:
    # Arrange
    rules = project / "docs" / "regras-de-negocio.md"
    rules.write_text(RULES + "\n### RN-04 - Hífen\n", encoding="utf-8")
    err = io.StringIO()
    # Act
    code = main(["--check"], root=project, out=io.StringIO(), err=err)
    # Assert
    assert code == 1
    assert "cabeçalho de regra fora do formato" in err.getvalue()
    assert not (project / OUTPUT).exists()
