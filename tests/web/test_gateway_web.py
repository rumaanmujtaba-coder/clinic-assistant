"""Web app delivery (ADR 0019): the gateway serves the static build with a strict CSP, the
same CSP is used by the e2e checks, and the built bundle references no external origin.

Rule 5 / H11: zero external requests at runtime (no CDN, no Google Fonts, no analytics).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "apps" / "web"
GATEWAY_CONF = ROOT / "deploy" / "gateway" / "nginx.conf"
DIST = WEB / "dist"

# Strings in the built bundle that look like URLs but are never fetched: XML namespace
# identifiers (React DOM), and error/warning message text in React and React Router.
# Exact strings only; anything else fails. (The CSP would block a fetch to them anyway.)
ALLOWED_URL_STRINGS = {
    "http://www.w3.org/2000/svg",
    "http://www.w3.org/1998/Math/MathML",
    "http://www.w3.org/XML/1998/namespace",
    "http://www.w3.org/1999/xlink",
    "https://react.dev/errors/",
    "https://reactrouter.com/en/main/routers/picking-a-router.",
    "http://localhost",  # React Router's base for parsing relative paths (new URL(path, base))
}
URL_RE = re.compile(
    r"""(?:https?:)?//[A-Za-z0-9.-]+\.[A-Za-z]{2,}[^\s"'`)<>]*|https?://[^\s"'`)<>]+"""
)


def _web_server_block(conf: str) -> str:
    start = conf.index("listen 8000;")
    return conf[start : conf.index("\n    }\n", start)]


def _csp(conf: str) -> str:
    m = re.search(r'add_header Content-Security-Policy "([^"]+)" always;', _web_server_block(conf))
    assert m, "no CSP on the web server"
    return m.group(1)


def _directives(csp: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for part in filter(None, (p.strip() for p in csp.split(";"))):
        name, *vals = part.split()
        out[name] = vals
    return out


def test_gateway_web_csp_is_strict() -> None:
    d = _directives(_csp(GATEWAY_CONF.read_text()))
    assert d["default-src"] == ["'self'"]
    for name in ("script-src", "style-src", "img-src", "font-src", "connect-src"):
        assert d.get(name) == ["'self'"], name
    assert d["object-src"] == ["'none'"]
    assert d["frame-ancestors"] == ["'none'"]
    assert d["base-uri"] == ["'self'"]
    flat = " ".join(v for vals in d.values() for v in vals)
    for banned in ("unsafe-inline", "unsafe-eval", "data:", "blob:", "http:", "https:", "*"):
        assert banned not in flat, banned


def test_gateway_web_headers_and_routes() -> None:
    block = _web_server_block(GATEWAY_CONF.read_text())
    for header in (
        "X-Content-Type-Options",
        "Referrer-Policy",
        "X-Frame-Options",
        "Permissions-Policy",
    ):
        assert f"add_header {header}" in block
    assert "root /usr/share/clinic-web;" in block
    # /api/ goes to the backend on the internal network only, prefix stripped.
    api = block[block.index("location /api/") :]
    assert re.search(r"set \$u http://clinic-backend:8000;", api)
    assert "rewrite ^/api(/.*)$ $1 break;" in api
    # No location may add its own headers (nginx would then drop the server-level CSP).
    assert len(re.findall(r"^\s*add_header ", block, re.M)) == 6


def test_gateway_sets_mime_types() -> None:
    """Without mime.types every asset is text/plain and, with nosniff, the browser refuses the
    JS/CSS (blank page). JS is served as text/javascript (RFC 9239)."""
    conf = GATEWAY_CONF.read_text()
    http = conf[conf.index("\nhttp {") : conf.index("listen 8000;")]
    assert "include /etc/nginx/mime.types;" in http
    assert "default_type application/octet-stream;" in http
    assets = _web_server_block(conf)
    assets = assets[assets.index("location /assets/") :]
    assert re.search(r"location ~ \\\.m\?js\$ \{ types \{ text/javascript js mjs; \}", assets)


def test_compose_serves_web_build_read_only_on_loopback() -> None:
    gw = yaml.safe_load((ROOT / "deploy" / "compose.yaml").read_text())["services"]["gateway"]
    assert "../apps/web/dist:/usr/share/clinic-web:ro" in gw["volumes"]
    assert "127.0.0.1:${CLINIC_WEB_PORT:-28000}:8000" in gw["ports"]
    assert gw["read_only"] is True


def test_vite_preview_uses_the_gateway_csp() -> None:
    """The Playwright checks run under `vite preview`; its CSP must equal the gateway's."""
    vite = (WEB / "vite.config.ts").read_text()
    parts = re.findall(
        r'"([^"]*)"',
        vite[vite.index("export const CSP") : vite.index(";\n", vite.index("export const CSP"))],
    )
    assert "".join(parts) == _csp(GATEWAY_CONF.read_text())


def test_sources_reference_no_external_origin() -> None:
    """index.html, stylesheets and source files: no CDN, Google Fonts or remote @import."""
    bad: list[str] = []
    for p in [WEB / "index.html", *(WEB / "src").rglob("*")]:
        if p.suffix not in {".html", ".css", ".ts", ".tsx"}:
            continue
        text = p.read_text(encoding="utf-8")
        for m in URL_RE.finditer(text):
            bad.append(f"{p.relative_to(WEB)}: {m.group(0)}")
        if re.search(r"fonts\.(googleapis|gstatic)\.com|@import\s+url\(\s*['\"]?https?:", text):
            bad.append(f"{p.relative_to(WEB)}: remote font/import")
    assert bad == []


def bundle_external_urls(files: dict[str, str]) -> list[str]:
    found: list[str] = []
    for name, text in files.items():
        for m in URL_RE.finditer(text):
            url = m.group(0)
            if url not in ALLOWED_URL_STRINGS:
                found.append(f"{name}: {url}")
        for m in re.finditer(r"url\(\s*['\"]?([^)'\"]+)", text):
            if not m.group(1).startswith("/assets/"):
                found.append(f"{name}: css url({m.group(1)})")
        if not name.endswith(".html"):
            continue
        for m in re.finditer(r"""(?:src|href)=["']([^"']+)""", text):
            if not m.group(1).startswith("/"):
                found.append(f"{name}: attribute {m.group(1)}")
    return found


def test_bundle_scanner_catches_external_urls() -> None:
    """Positive control for the bundle scan below."""
    assert bundle_external_urls({"a.js": 'fetch("https://cdn.example.com/x.js")'})
    assert bundle_external_urls({"a.css": "@font-face{src:url(//fonts.gstatic.com/s/inter.woff2)}"})
    assert bundle_external_urls({"a.css": "@font-face{src:url(data:font/woff2;base64,AAAA)}"})
    assert bundle_external_urls({"i.html": '<link href="https://fonts.googleapis.com/css2">'})
    assert bundle_external_urls({"i.html": '<script src="//cdn.example.com/a.js">'})
    assert not bundle_external_urls({"a.js": '"http://www.w3.org/2000/svg"'})


def test_built_bundle_has_no_external_urls() -> None:
    """Scans the production build (apps/web/dist). Build first: `cd apps/web && npm run build`."""
    if not (DIST / "index.html").exists():
        pytest.skip("apps/web/dist not built (cd apps/web && npm ci && npm run build)")
    files = {
        str(p.relative_to(DIST)): p.read_text(encoding="utf-8")
        for p in DIST.rglob("*")
        if p.suffix in {".html", ".js", ".css", ".json", ".txt", ".map"}
    }
    assert any(n.endswith(".js") for n in files) and any(n.endswith(".css") for n in files)
    assert bundle_external_urls(files) == []
    # Fonts are bundled as files, not data: URIs, and both families are present.
    fonts = [p.name for p in DIST.rglob("*.woff2")]
    assert any(n.startswith("plus-jakarta-sans-") for n in fonts)
    assert not any(n.startswith("inter-") for n in fonts)  # replaced 2026-12-31
    assert any(n.startswith("noto-nastaliq-urdu-") for n in fonts)
    assert not list(DIST.rglob("*.map")), "source maps must not ship"
