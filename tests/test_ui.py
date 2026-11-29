"""The UI server (src/weathertop/ui.py): the built app, deep links, headers, and the API on the same origin."""

import httpx
import pytest
from fastapi.testclient import TestClient

from weathertop.ui import CSP, create_ui_app


@pytest.fixture
def dist(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text('<!doctype html><div id="root"></div><script type="module" src="/assets/a.js">'
                                         "</script>")
    (tmp_path / "assets" / "a.js").write_text("console.log(1)")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    return tmp_path


def test_deep_links_get_the_app_and_files_stay_files(dist):
    with TestClient(create_ui_app(dist)) as c:
        for path in ("/", "/rates", "/providers/openai/models/gpt-4o", "/learn/reference"):
            r = c.get(path)
            assert r.status_code == 200 and 'id="root"' in r.text, path
            assert r.headers["cache-control"] == "no-cache"
        asset = c.get("/assets/a.js")
        assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
        assert c.get("/assets/gone-after-a-deploy.js").status_code == 404
        # Without an API to forward to, the API's paths are 404s, never the app.
        assert c.get("/v1/rates").status_code == 404
        assert c.get("/_ui/healthz").json() == {"status": "ok"}


def test_security_headers_on_every_response(dist):
    with TestClient(create_ui_app(dist)) as c:
        for path in ("/", "/assets/a.js", "/nope.js", "/_ui/healthz"):
            h = c.get(path).headers
            assert h["content-security-policy"] == CSP, path
            assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
    assert "script-src 'self';" in CSP and "connect-src 'self'" in CSP and "frame-ancestors 'none'" in CSP


def test_the_api_is_forwarded_on_the_same_origin(dist):
    seen = []

    def api(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/estimates":
            return httpx.Response(200, json={"echo": request.content.decode()})
        return httpx.Response(503, json={"code": "not_ready", "title": "Rates not loaded yet", "status": 503},
                              headers={"content-type": "application/problem+json"})

    app = create_ui_app(dist, "http://api.test", transport=httpx.MockTransport(api))
    with TestClient(app) as c:
        r = c.get("/v1/rates", params={"provider": "openai", "as_of": "2026-11-01"})
        assert r.status_code == 503 and r.headers["content-type"] == "application/problem+json"
        assert seen[-1].url.params["provider"] == "openai"
        r = c.post("/v1/estimates", json={"items": []})
        assert r.json() == {"echo": '{"items":[]}'}
        assert "content-security-policy" in r.headers
        assert c.get("/rates").status_code == 200  # the app still answers its own paths


def test_api_down_is_a_problem(dist):
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with TestClient(create_ui_app(dist, "http://api.test", transport=httpx.MockTransport(down))) as c:
        r = c.get("/v1/providers")
        assert r.status_code == 502 and r.headers["content-type"] == "application/problem+json"


def test_a_deployment_can_replace_the_branding(dist, tmp_path_factory):
    (dist / "branding").mkdir()
    (dist / "branding" / "theme.css").write_text("/* default */")
    with TestClient(create_ui_app(dist)) as c:
        assert c.get("/branding/theme.css").text == "/* default */"
    own = tmp_path_factory.mktemp("branding")
    (own / "theme.css").write_text(":root { --brand: #7a3ff2; }")
    with TestClient(create_ui_app(dist, branding_dir=own)) as c:
        r = c.get("/branding/theme.css")
        assert "--brand: #7a3ff2" in r.text and r.headers["cache-control"] == "no-cache"
        assert r.headers["content-security-policy"] == CSP
        assert c.get("/branding/nope.css").status_code == 404


def test_link_previews_get_the_origin_asked_for(dist):
    (dist / "index.html").write_text('<meta property="og:url" content="__WEATHERTOP_URL__">'
                                     '<meta property="og:image" content="__WEATHERTOP_ORIGIN__/og-image.png">')
    c = TestClient(create_ui_app(dist))
    page = c.get("/rates", headers={"host": "weathertop.example.com", "x-forwarded-proto": "https"}).text
    assert 'content="https://weathertop.example.com/rates"' in page
    assert 'content="https://weathertop.example.com/og-image.png"' in page
    assert c.get("/", headers={"host": "weathertop.example.com", "x-forwarded-proto": "https"}).headers[
        "cache-control"] == "no-cache"
    # A Host that isn't a host name leaves the URLs relative rather than writing it into the page.
    odd = c.get("/", headers={"host": 'x"><script>', "x-forwarded-proto": "https"}).text
    assert "<script>" not in odd and 'content="/og-image.png"' in odd


def test_the_agent_skill_points_at_the_deployment_that_serves_it(dist):
    (dist / "skill.md").write_text("curl -s __WEATHERTOP_ORIGIN__/v1/rates\n")
    (dist / "llms.txt").write_text("# Weathertop\n")
    c = TestClient(create_ui_app(dist))
    r = c.get("/skill.md", headers={"host": "weathertop.example.com", "x-forwarded-proto": "https"})
    assert r.text == "curl -s https://weathertop.example.com/v1/rates\n"
    assert r.headers["content-type"].startswith("text/markdown") and r.headers["cache-control"] == "no-cache"
    assert c.get("/llms.txt").text == "# Weathertop\n"
