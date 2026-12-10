"""Route tests of the web interface: ``GET /``, ``GET /ui`` and its static files (ADR-0023).

The interface is served by the API itself and consumes only the existing endpoints. Checked
here: the redirect of the root (307, not in the OpenAPI document), the page and the two static
files with the exact content types and the security headers (CSP restricted to ``'self'``,
``frame-ancestors 'none'``, ``nosniff``, ``no-referrer``), which are sent only by the routes of
the interface (``/docs`` keeps working without them), the whitelist of files (path traversal
and unknown names are 404), query parameters refused with 422 as in the other routes without
parameters (RN-41) and errors as RFC 9457 Problem Details (RN-42).
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from conciliacao.api.app import create_app

STATIC_DIR = Path(__file__).resolve().parents[3] / "src" / "conciliacao" / "api" / "static"
CSP = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "content-security-policy": CSP,
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}
PROBLEM_KEYS = {"type", "title", "status", "detail", "instance"}
UI_FILES = [
    pytest.param("/ui", "index.html", "text/html; charset=utf-8", id="page"),
    pytest.param("/ui/app.js", "app.js", "text/javascript; charset=utf-8", id="script"),
    pytest.param("/ui/styles.css", "styles.css", "text/css; charset=utf-8", id="styles"),
]


@pytest.fixture
def client() -> Iterator[TestClient]:
    # The session factory is never used: the interface touches no unit of work.
    with TestClient(create_app(sessionmaker())) as test_client:
        yield test_client


def _security_headers(headers: Any) -> dict[str, str | None]:
    return {name: headers.get(name) for name in SECURITY_HEADERS}


# ================================================================ GET /


def test_root_redirects_temporarily_to_the_interface(client: TestClient) -> None:
    # Act
    response = client.get("/", follow_redirects=False)
    # Assert: 307 (temporary, the method is kept, browsers do not cache it for good)
    assert response.status_code == 307
    assert response.headers["location"] == "/ui"


def test_root_redirect_keeps_the_proxy_prefix() -> None:
    # Arrange
    with TestClient(create_app(sessionmaker()), root_path="/proxy") as client:
        # Act
        response = client.get("/proxy/", follow_redirects=False)
    # Assert
    assert response.status_code == 307
    assert response.headers["location"] == "/proxy/ui"


def test_root_followed_ends_on_the_page(client: TestClient) -> None:
    # Act
    response = client.get("/")
    # Assert
    assert response.status_code == 200
    assert response.url.path == "/ui"
    assert response.headers["content-type"] == "text/html; charset=utf-8"


# ================================================================ GET /ui and the static files


@pytest.mark.parametrize(("url", "name", "content_type"), UI_FILES)
def test_interface_files_are_served_with_their_content_type_and_security_headers(
    client: TestClient, url: str, name: str, content_type: str
) -> None:
    # Act
    response = client.get(url)
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == content_type
    assert _security_headers(response.headers) == SECURITY_HEADERS
    assert response.content == (STATIC_DIR / name).read_bytes()


def test_page_loads_its_script_and_styles_by_relative_urls(client: TestClient) -> None:
    # Act
    page = client.get("/ui").text
    # Assert: relative to /ui, so they also work behind a proxy prefix
    assert '<script src="ui/app.js" defer></script>' in page
    assert '<link rel="stylesheet" href="ui/styles.css">' in page


@pytest.mark.parametrize(
    "url",
    [
        "/ui/index.html",  # the page is only /ui
        "/ui/nope.js",
        "/ui/APP.JS",
        "/ui/app.js.map",
        "/ui/..%2f..%2fapp.py",
        "/ui/%2e%2e/%2e%2e/pyproject.toml",
        "/ui/..%5c..%5capp.py",
        "/ui/static/app.js",
        "/ui/%2e%2e%2fapp.py",
    ],
)
def test_rn42_unknown_names_and_path_traversal_are_404_problem_details(
    client: TestClient, url: str
) -> None:
    # Act
    response = client.get(url)
    # Assert: only the whitelisted files exist; nothing of the package is read
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert set(response.json()) == PROBLEM_KEYS
    assert b"import" not in response.content


def test_errors_under_the_interface_also_carry_the_security_headers(client: TestClient) -> None:
    # Act
    response = client.get("/ui/nope.js")
    # Assert
    assert response.status_code == 404
    assert _security_headers(response.headers) == SECURITY_HEADERS


@pytest.mark.parametrize("url", ["/", "/ui", "/ui/app.js", "/ui/styles.css"])
def test_rn41_query_parameters_are_refused_with_422_as_in_the_other_routes(
    client: TestClient, url: str
) -> None:
    # Act
    response = client.get(url, params={"v": "1"}, follow_redirects=False)
    # Assert: the same policy as every route without query parameters (RN-41)
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == "invalid request: query.v: Extra inputs are not permitted"


@pytest.mark.parametrize("url", ["/", "/ui", "/ui/app.js"])
def test_interface_routes_accept_only_get(client: TestClient, url: str) -> None:
    # Act
    response = client.post(url, content=b"x", headers={"Content-Type": "text/plain"})
    # Assert
    assert response.status_code == 405


# ================================================================ /docs, /openapi.json and the API


@pytest.mark.parametrize("url", ["/docs", "/redoc", "/openapi.json", "/health/live"])
def test_security_headers_of_the_interface_are_not_sent_by_other_routes(
    client: TestClient, url: str
) -> None:
    # Act
    response = client.get(url)
    # Assert: the Swagger UI loads its files from a CDN, so a 'self' CSP would break it
    assert response.status_code != 404
    assert _security_headers(response.headers) == dict.fromkeys(SECURITY_HEADERS)


def test_docs_still_serves_the_swagger_ui(client: TestClient) -> None:
    # Act
    response = client.get("/docs")
    # Assert
    assert response.status_code == 200
    assert "swagger-ui" in response.text


def test_openapi_does_not_document_the_interface(client: TestClient) -> None:
    # Act
    paths: dict[str, Any] = client.get("/openapi.json").json()["paths"]
    # Assert: the page, its files and the redirect are not API operations
    assert not [path for path in paths if path == "/" or path.startswith("/ui")]


def test_paths_that_only_start_like_the_interface_are_not_covered(client: TestClient) -> None:
    # Act
    response = client.get("/uix")
    # Assert: an unknown route, without the headers of the interface
    assert response.status_code == 404
    assert response.headers.get("content-security-policy") is None


# ================================================================ HEAD, 422 and proxy prefix


@pytest.mark.parametrize(("url", "name", "content_type"), UI_FILES)
def test_interface_files_answer_head_with_the_same_headers_and_no_body(
    client: TestClient, url: str, name: str, content_type: str
) -> None:
    # Act
    response = client.head(url)
    # Assert
    assert response.status_code == 200
    assert response.headers["content-type"] == content_type
    assert response.headers["content-length"] == str(len((STATIC_DIR / name).read_bytes()))
    assert _security_headers(response.headers) == SECURITY_HEADERS
    assert response.content == b""


def test_root_redirect_stays_get_only(client: TestClient) -> None:
    # Act
    response = client.head("/", follow_redirects=False)
    # Assert
    assert response.status_code == 405


def test_rn41_query_refused_under_the_interface_still_carries_the_security_headers(
    client: TestClient,
) -> None:
    # Act
    response = client.get("/ui", params={"v": "1"})
    # Assert
    assert response.status_code == 422
    assert _security_headers(response.headers) == SECURITY_HEADERS


@pytest.mark.parametrize("url", ["/proxy/ui", "/proxy/ui/app.js", "/proxy/ui/nope.js"])
def test_security_headers_also_apply_behind_a_proxy_prefix(url: str) -> None:
    # Arrange
    with TestClient(create_app(sessionmaker()), root_path="/proxy") as client:
        # Act
        response = client.get(url)
    # Assert: the prefix is not part of the route path
    assert response.status_code in {200, 404}
    assert _security_headers(response.headers) == SECURITY_HEADERS


def test_proxy_prefix_alone_is_not_the_interface() -> None:
    # Arrange
    with TestClient(create_app(sessionmaker()), root_path="/proxy") as client:
        # Act
        response = client.get("/proxy/docs")
    # Assert
    assert response.status_code == 200
    assert response.headers.get("content-security-policy") is None
