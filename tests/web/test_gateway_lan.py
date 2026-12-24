"""LAN access over HTTPS (ADR 0039 §4; owner items L-1, L-2). Config-only checks: no Docker, no
network. The H11-C1 conditions themselves are in tests/safety/test_h11_phi_leaves_premises.py.

- 127.0.0.1:28000 and every other loopback port stay exactly as they are; the LAN gets only
  10.170.1.132:28443 (TLS) and only with deploy/compose.lan.yaml;
- only the gateway is reachable from the LAN: no other service publishes a port, the LAN server
  has no stream proxy and routes only to the backend API and the voice WebSocket;
- the LAN server serves the same locations as the loopback web server, with the SAME CSP, plus
  HSTS, hardened cookie flags, a fixed HTTP -> HTTPS redirect and sign-in rate limiting;
- the certificate folder is gitignored and outside committed config.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

from tests.serving.compose_facts import COMPOSE_LAN, GATEWAY_LAN_CONF, compose, compose_lan

ROOT = Path(__file__).resolve().parents[2]
GATEWAY_CONF = ROOT / "deploy" / "gateway" / "nginx.conf"
LAN_PORT = "10.170.1.132:28443:8443"


def _strip(conf: str) -> str:
    return re.sub(r"#[^\n]*", "", conf)


def _block(conf: str, listen: str) -> str:
    start = conf.index(listen)
    return conf[start : conf.index("\n    }\n", start)]


def _locations(block: str) -> str:
    """Everything from the first location to the end of the server, whitespace-normalised."""
    return " ".join(block[block.index("location ") :].split())


def _header(block: str, name: str) -> str | None:
    m = re.search(rf'add_header {name} "([^"]+)" always;', block)
    return m.group(1) if m else None


def _lan_server() -> str:
    conf = GATEWAY_LAN_CONF.read_text(encoding="utf-8")
    body = _strip(conf)
    return body[body.index("server {") : body.rindex("}")]  # without the server's closing brace


def _loopback_server() -> str:
    return _block(_strip(GATEWAY_CONF.read_text(encoding="utf-8")), "listen 8000;")


def test_default_stack_unchanged_and_lan_only_with_the_override() -> None:
    base = compose()
    gw = base["services"]["gateway"]
    assert [str(p) for p in gw["ports"]] == [
        "127.0.0.1:${CLINIC_WEB_PORT:-28000}:8000",
        "127.0.0.1:${CLINIC_DB_PORT:-25432}:5432",
        "127.0.0.1:${VALKEY_PORT:-26379}:6379",
        "127.0.0.1:${CLINIC_API_PORT:-28080}:8080",
    ]
    over = yaml.safe_load(COMPOSE_LAN.read_text(encoding="utf-8"))
    assert set(over["services"]) == {"gateway"}  # the override touches the gateway only
    assert over["services"]["gateway"]["ports"] == [LAN_PORT]
    merged = compose_lan()
    assert [str(p) for p in merged["services"]["gateway"]["ports"]] == [
        *map(str, gw["ports"]),
        LAN_PORT,
    ]


def test_only_the_gateway_is_reachable_from_the_lan() -> None:
    merged = compose_lan()
    for name, svc in merged["services"].items():
        if name == "gateway":
            continue
        assert "ports" not in svc, name
        assert "clinic-edge" not in (svc.get("networks") or []), name
    # The LAN port maps to the TLS server only: nothing else listens on 8443, and the LAN server
    # has no stream proxy (Postgres/Valkey) and no route to the 8080 backend port or the models.
    lan = _lan_server()
    assert re.findall(r"\blisten\s+([^;]+);", lan) == ["8443 ssl"]
    assert "stream" not in lan
    targets = set(re.findall(r"set \$\w+ (?:http://)?([\w.-]+):(\d+);", lan))
    assert targets == {("clinic-backend", "8000"), ("clinic-voice", "8000")}
    assert "8443" not in GATEWAY_CONF.read_text(encoding="utf-8")


def test_lan_server_serves_the_same_locations_and_the_same_csp() -> None:
    lan, loop = _lan_server(), _loopback_server()
    login = re.search(r"\n    location = /api/auth/login \{.*?\n    \}", lan, re.S)
    assert login, "no rate-limited sign-in location"
    # apart from the rate-limited sign-in location, the locations are identical
    assert _locations(lan.replace(login.group(0), "")) == _locations(loop)
    body = " ".join(login.group(0).split())
    assert "limit_req zone=lan_login" in body
    api = re.search(r"location /api/ \{(.*?)\}", _locations(loop)).group(1).strip()
    assert body.endswith(api + " }")
    for h in ("Content-Security-Policy", "X-Content-Type-Options", "Referrer-Policy",
              "X-Frame-Options", "Cross-Origin-Opener-Policy", "Permissions-Policy"):  # fmt: skip
        assert _header(lan, h) == _header(loop, h) and _header(lan, h), h
    assert "microphone=(self)" in _header(lan, "Permissions-Policy")  # /call works on HTTPS


def test_hsts_cookies_redirect_and_rate_limit() -> None:
    lan, loop = _lan_server(), _loopback_server()
    assert _header(lan, "Strict-Transport-Security") == "max-age=31536000"
    assert _header(loop, "Strict-Transport-Security") is None  # never on plain-HTTP loopback
    assert "proxy_cookie_flags ~ secure httponly samesite=strict;" in lan
    # plain HTTP on the TLS port -> fixed HTTPS URL (no Host header echo: no open redirect)
    assert "error_page 497 =301 https://10.170.1.132:28443$request_uri;" in lan
    assert "$host" not in lan and "$http_host" not in lan
    conf = _strip(GATEWAY_LAN_CONF.read_text(encoding="utf-8"))
    assert re.search(r"limit_req_zone \$binary_remote_addr zone=lan_login:1m rate=\d+r/m;", conf)
    assert "limit_req_status 429;" in lan
    assert re.findall(r"ssl_protocols ([^;]+);", lan) == ["TLSv1.2 TLSv1.3"]
    assert "ssl_session_tickets off;" in lan


def test_certificate_folder_is_gitignored_and_never_committed() -> None:
    vols = yaml.safe_load(COMPOSE_LAN.read_text(encoding="utf-8"))["services"]["gateway"]["volumes"]
    assert "../.local/gateway-tls:/etc/nginx/lan-tls:ro" in vols
    for path in (".local/gateway-tls/server.key", ".local/lan-ca/ca.key"):
        r = subprocess.run(  # noqa: S603
            ["git", "check-ignore", "-q", path],  # noqa: S607
            cwd=ROOT,
            check=False,
        )
        assert r.returncode == 0, f"{path} is not gitignored"
    tracked = subprocess.run(  # noqa: S603
        ["git", "ls-files", ".local"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert tracked == ""


def test_cert_script_is_offline_and_never_mounts_the_ca_key() -> None:
    script = (ROOT / "scripts" / "gateway" / "make_lan_cert.sh").read_text(encoding="utf-8")
    assert "subjectAltName=IP:$LAN_IP" in script and 'LAN_IP="10.170.1.132"' in script
    assert not re.search(r"\b(curl|wget|git\s+push|scp|ssh)\b", script)
    assert 'CA_DIR="$ROOT/.local/lan-ca"' in script  # CA key outside the mounted folder
    assert "umask 077" in script and "--force" in script
