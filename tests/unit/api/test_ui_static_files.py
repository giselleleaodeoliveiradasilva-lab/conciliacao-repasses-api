"""Static checks of the files of the web interface (ADR-0023).

Text checks, no browser needed: the page must work under the CSP of the interface (no inline
script, style or event handler, no ``eval``) and must never turn a text of the API into HTML
(no ``innerHTML`` and similar sinks), so values such as ``<img src=x onerror=alert(1)>`` in a
source, a ``transaction_id``, a reason or an author are shown literally. Nothing is loaded from
outside (no ``http``/``https`` URL), and the script calls only routes that exist in the API (no
new business route; RN-22: a new ``Idempotency-Key`` per submission). The rendering itself is
checked in a browser by ``tests/e2e/test_ui_browser.py`` when one is installed.
"""

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app

STATIC_DIR = Path(__file__).resolve().parents[3] / "src" / "conciliacao" / "api" / "static"
SERVED = {"index.html", "app.js", "styles.css"}
HTML = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
SCRIPT = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
STYLES = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")


def _api_paths() -> set[str]:
    with TestClient(create_app(sessionmaker())) as client:
        paths: dict[str, Any] = client.get("/openapi.json").json()["paths"]
    return set(paths)


def _routes_of_the_script() -> dict[str, str]:
    """The ``ROUTES`` table of app.js: every API path the script calls."""
    match = re.search(r"const ROUTES = Object\.freeze\(\{(.*?)\}\);", SCRIPT, re.DOTALL)
    assert match, "app.js must declare its routes in one ROUTES table"
    return dict(re.findall(r'(\w+): "([^"]*)"', match.group(1)))


def test_static_directory_holds_exactly_the_served_files() -> None:
    # Assert: a file added without being served (or the reverse) is caught here
    assert {path.name for path in STATIC_DIR.iterdir()} == SERVED


@pytest.mark.parametrize(
    "sink",
    [
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "Function(",
        "createContextualFragment",
        "DOMParser",
        "srcdoc",
        ".style",
        'setAttribute("style"',
        'setAttribute("on',
        "javascript:",
    ],
)
def test_script_never_turns_text_into_html_nor_code(sink: str) -> None:
    # Assert: API texts enter the page only as text (textContent or text nodes)
    assert sink not in SCRIPT


def test_script_writes_texts_only_through_text_nodes() -> None:
    # Assert: the element helper sets textContent and appends strings as text nodes
    assert "textContent" in SCRIPT
    assert SCRIPT.count(".textContent =") >= 1


@pytest.mark.parametrize("timer", ['setTimeout("', 'setInterval("', "setTimeout('"])
def test_script_has_no_string_timers(timer: str) -> None:
    # Assert: a string timer is an eval
    assert timer not in SCRIPT


def test_page_has_only_external_scripts_without_inline_code() -> None:
    # Act
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", HTML, re.DOTALL | re.IGNORECASE)
    # Assert
    assert scripts == [(' src="ui/app.js" defer', "")]


@pytest.mark.parametrize(
    "pattern",
    [
        r"\sstyle\s*=",  # inline style attribute
        r"<style\b",  # inline style element
        r"\son[a-z]+\s*=",  # inline event handler
        r"javascript:",
        r"<iframe\b",
        r"<img\b",
        r"<base\b",
    ],
)
def test_page_has_no_inline_style_handler_nor_embedded_content(pattern: str) -> None:
    # Assert
    assert not re.search(pattern, HTML, re.IGNORECASE)


@pytest.mark.parametrize("name", sorted(SERVED))
def test_static_files_load_nothing_from_outside(name: str) -> None:
    # Arrange
    content = (STATIC_DIR / name).read_text(encoding="utf-8")
    # Assert: no absolute nor protocol-relative URL, no @import of another origin
    assert not re.search(r"https?:", content, re.IGNORECASE)
    assert not re.search(r"""(?:src|href|url\()\s*=?\s*["']?//""", content, re.IGNORECASE)
    assert "@import" not in content


def test_styles_use_only_system_fonts() -> None:
    # Assert
    assert "@font-face" not in STYLES
    assert "system-ui" in STYLES


def test_script_calls_only_existing_api_routes() -> None:
    # Arrange
    routes = _routes_of_the_script()
    # Act
    called = {"/" + path for path in routes.values()}
    # Assert: no new business route, every path as published in the OpenAPI document
    assert called <= _api_paths()
    assert called == {
        "/health/ready",
        "/contracts",
        "/batches",
        "/reconciliations",
        "/reconciliation-results",
        "/reconciliation-results/{result_id}/adjustments",
        "/reconciliation-results/{result_id}/resolutions",
        "/reconciliation-results/{result_id}/reversals",
        "/audit-events",
        "/audit-events/verification",
        "/exports/reconciliation-results.csv",
        "/exports/audit-events.csv",
    }


def test_rn22_script_sends_a_browser_generated_idempotency_key() -> None:
    # Assert: the key comes from crypto.randomUUID (RN-22), never from Math.random
    assert '"Idempotency-Key"' in SCRIPT
    assert "crypto.randomUUID()" in SCRIPT
    assert "Math.random" not in SCRIPT


def test_page_is_in_portuguese_and_points_to_the_example_files() -> None:
    # Assert
    assert '<html lang="pt-BR">' in HTML
    assert "examples/" in HTML


@pytest.mark.parametrize(
    ("pattern", "reason"),
    [
        (r"setAttribute\s*\(", "attributes only through known properties"),
        (r"\bReflect\.", "no indirect property access"),
        (r"""\[\s*["'][^"']*["']\s*\+""", "no property name built by concatenation"),
        (r"""\[\s*`""", "no property name built by a template"),
    ],
)
def test_script_has_no_indirect_attribute_or_property_writes(pattern: str, reason: str) -> None:
    # Assert: a property such as innerHTML cannot be reached by a computed name
    assert not re.search(pattern, SCRIPT), reason


def test_the_only_href_assignment_is_the_blob_url_of_a_download() -> None:
    # Act
    assignments = re.findall(r"[\w.]+\.href\s*=[^=][^;]*;", SCRIPT)
    # Assert: no API value ever becomes a link target
    assert assignments == ["link.href = url;"]


def test_script_never_assigns_src_nor_action() -> None:
    # Assert
    assert not re.search(r"\.(src|action|formAction)\s*=[^=]", SCRIPT)


def _luminance(hex_color: str) -> float:
    """WCAG 2.x relative luminance of ``#rrggbb``."""
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(first: str, second: str) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_focus_outline_has_at_least_3_to_1_contrast_on_the_page_and_on_the_top_bar() -> None:
    # Arrange
    (focus,) = re.findall(r"--focus:\s*(#[0-9a-fA-F]{6})", STYLES)
    (top_bar,) = re.findall(r"\.topbar \{\s*background:\s*(#[0-9a-fA-F]{6})", STYLES)
    # Assert: WCAG 1.4.11 (non-text contrast) on white and on the dark bar
    assert _contrast(focus, "#ffffff") >= 3
    assert _contrast(focus, top_bar) >= 3


def test_contrast_helper_matches_the_wcag_reference_values() -> None:
    # Assert: black on white is 21:1, equal colors 1:1
    assert round(_contrast("#000000", "#ffffff"), 2) == 21.0
    assert _contrast("#777777", "#777777") == 1.0
