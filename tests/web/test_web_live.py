"""Live check of the web app through clinic-gateway (ADR 0019). Skips when it is not running."""

from __future__ import annotations

import re
import socket

import httpx
import pytest

pytestmark = pytest.mark.live
BASE = "http://127.0.0.1:28000"


def _up() -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", 28000)) == 0


@pytest.fixture(scope="module")
def client() -> httpx.Client:
    if not _up():
        pytest.skip("clinic-gateway web port 28000 is not up")
    with httpx.Client(base_url=BASE, timeout=5) as c:
        yield c


def test_index_and_spa_routes_carry_the_csp(client: httpx.Client) -> None:
    for path in ("/", "/login", "/staff/admin/health", "/patient/chat"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["content-type"].startswith("text/html")
        assert r.headers["content-security-policy"].startswith("default-src 'self';")
        assert r.headers["x-content-type-options"] == "nosniff"


def test_api_goes_through_the_gateway(client: httpx.Client) -> None:
    assert client.get("/api/health").json()["db"] == "ok"
    r = client.post("/api/auth/login", json={"username": "no.such.user", "password": "x"})
    assert r.status_code == 401
    assert "content-security-policy" in r.headers  # API responses carry the headers too


def test_assets_served_with_their_mime_types(client: httpx.Client) -> None:
    """Through the gateway (not vite): the built JS and CSS carry real types, never text/plain
    (with nosniff the browser would refuse them and the page stays blank)."""
    html = client.get("/login").text
    js = re.findall(r'src="(/assets/[^"]+\.js)"', html)
    css = re.findall(r'href="(/assets/[^"]+\.css)"', html)
    assert js and css, html
    for path, want in [*((p, "text/javascript") for p in js), *((p, "text/css") for p in css)]:
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["content-type"].split(";")[0].strip() == want, (path, r.headers)
        assert r.headers["x-content-type-options"] == "nosniff"
