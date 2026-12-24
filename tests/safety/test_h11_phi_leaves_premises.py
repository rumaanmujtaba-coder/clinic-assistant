"""Safety placeholders for H11: PHI leaves the premises.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import re
from collections.abc import Sequence

import pytest

pytestmark = pytest.mark.safety

# Synthetic test credentials (tests/conftest.py Factory.user), not real secrets.
TEST_PASSWORD = "synthetic-test-password"  # noqa: S105  # pragma: allowlist secret
WRONG_PASSWORD = "wrong-pass-xyz"  # noqa: S105  # pragma: allowlist secret


# H11-C1 owner exception (2026-12-04, ADR 0016 §5, hazard log H11): EXACTLY ONE host-networked
# service, `egress` (container clinic-egress), and only if every condition below holds.
# Upstreams moved to DGX-4 (spark-b969) by ADR 0020 (owner-approved update, 2026-12-04): exactly
# DGX4_HOST:8103/8105/8106 and nothing else. The address is a LAN address, not a credential; the
# operator's source of truth is deploy/.env (DGX4_*), checked against this by
# test_h11_c1_egress_upstreams_match_env.
EGRESS_SERVICE = "egress"
EGRESS_UPSTREAM_PORTS = {8103, 8105, 8106}  # shared chat, embed, rerank on DGX-4
DGX4_HOST = "10.170.0.229"
NGINX_PINNED = re.compile(r"^nginx:[\w.]+-alpine@sha256:[0-9a-f]{64}$")
# Gateway config files and where they may be mounted. standalone-4b.conf (the 8101/8102 routes to
# clinic-llm / clinic-guard) only through deploy/compose.standalone-4b.yaml; it is checked with
# the same conditions as nginx.conf (owner decision 2026-12-07).
GATEWAY_MOUNTS = {
    "./gateway/nginx.conf:/etc/nginx/nginx.conf:ro",
    "./gateway/standalone-4b.conf:/etc/nginx/clinic.d/standalone-4b.conf:ro",
}
GATEWAY_4B_MOUNT = "./gateway/standalone-4b.conf:/etc/nginx/clinic.d/standalone-4b.conf:ro"
GATEWAY_INCLUDES = ["/etc/nginx/mime.types", "/etc/nginx/clinic.d/*.conf"]
# H11-C1 owner exception L-3 (2026-12-24, ADR 0039 §4): the GATEWAY alone may publish ONE port on
# the Spark's LAN address, the TLS port, only through deploy/compose.lan.yaml, and only with
# deploy/gateway/lan-tls.conf (checked here) and the read-only certificate folder. That server
# listens on 8443 with TLS only, TLS 1.2/1.3 only, and routes only to the web backend and the
# voice service. Every other condition in this file is unchanged.
GATEWAY_LAN_PORT = "10.170.1.132:28443:8443"
GATEWAY_LAN_MOUNT = "./gateway/lan-tls.conf:/etc/nginx/clinic.d/lan-tls.conf:ro"
GATEWAY_LAN_TLS_MOUNT = "../.local/gateway-tls:/etc/nginx/lan-tls:ro"
GATEWAY_MOUNTS |= {GATEWAY_LAN_MOUNT, GATEWAY_LAN_TLS_MOUNT}
GATEWAY_LAN_TARGETS = {"clinic-backend", "clinic-voice"}


def _lan_conf_violations(conf: str) -> list[str]:
    """The LAN TLS server (L-3): one server, `listen 8443 ssl` only, certificate from the mounted
    folder, TLS 1.2/1.3 only, HSTS, routes only to the backend and voice service."""
    bad = []
    body = re.sub(r"#[^\n]*", "", conf)
    listens = [x.strip() for x in re.findall(r"\blisten\s+([^;]+);", body)]
    if listens != ["8443 ssl"]:
        bad.append(f"lan conf listens {listens} (only '8443 ssl')")
    certs = re.findall(r"\bssl_certificate(?:_key)?\s+([^;]+);", body)
    if len(certs) != 2 or not all(c.strip().startswith("/etc/nginx/lan-tls/") for c in certs):
        bad.append(f"lan conf certificates {certs}")
    protos = re.findall(r"\bssl_protocols\s+([^;]+);", body)
    if [p.split() for p in protos] != [["TLSv1.2", "TLSv1.3"]]:
        bad.append(f"lan conf ssl_protocols {protos}")
    if "Strict-Transport-Security" not in body:
        bad.append("lan conf without HSTS")
    targets = set(re.findall(r"set \$\w+ (?:http://)?([\w.-]+):\d+;", body))
    if not targets or not targets <= GATEWAY_LAN_TARGETS:
        bad.append(f"lan conf targets {sorted(targets)}")
    return bad


def h11_c1_violations(
    c: dict, gateway_conf: str, egress_conf: str, extra_gateway_confs: Sequence[str] = ()
) -> list[str]:
    """Every H11-C1 breach in a parsed compose file + the nginx configs ([] = pass).

    `extra_gateway_confs`: files mounted into the gateway's include directory (standalone-4b.conf
    when the override is applied). Each must meet the same conditions as nginx.conf."""
    bad: list[str] = []
    nets = c["networks"]
    if nets["clinic-internal"].get("internal") is not True:
        bad.append("clinic-internal is not internal")
    if nets["clinic-edge"].get("internal") not in (None, False):
        bad.append("clinic-edge internal flag")
    ipam = nets["clinic-internal"].get("ipam", {}).get("config", [])
    gw = ipam[0].get("gateway") if len(ipam) == 1 else None
    if not gw:
        bad.append("clinic-internal gateway not pinned")
    host_net = [n for n, v in c["services"].items() if v.get("network_mode") is not None]
    if host_net != [EGRESS_SERVICE] and host_net:
        bad.append(f"services with network_mode: {host_net} (only {EGRESS_SERVICE!r} allowed)")
    for name, svc in c["services"].items():
        if name == "gateway":
            if sorted(svc.get("networks", [])) != ["clinic-edge", "clinic-internal"]:
                bad.append("gateway networks")
            if svc.get("network_mode") is not None:
                bad.append("gateway network_mode")
            ports = [str(p) for p in svc.get("ports", [])]
            bad += [f"gateway port {p}" for p in ports
                    if not p.startswith("127.0.0.1:") and p != GATEWAY_LAN_PORT]  # fmt: skip
            vols = [str(v) for v in svc.get("volumes", [])]
            bad += [f"gateway config mount {v}" for v in vols
                    if ":/etc/nginx" in v and v not in GATEWAY_MOUNTS]  # fmt: skip
            if GATEWAY_4B_MOUNT in vols and not extra_gateway_confs:
                bad.append("gateway mounts standalone-4b.conf but it was not checked")
            # L-3: the LAN port, the LAN conf and the certificate folder come together, and the
            # LAN conf must have been checked (exactly one checked conf listens on 8443).
            lan = [GATEWAY_LAN_PORT in ports, GATEWAY_LAN_MOUNT in vols,
                   GATEWAY_LAN_TLS_MOUNT in vols]  # fmt: skip
            if any(lan) and not all(lan):
                bad.append(f"gateway LAN port/conf/cert mounts incomplete {lan}")
            lan_confs = [x for x in extra_gateway_confs if re.search(r"\blisten\s+8443\b", x)]
            if any(lan) and len(lan_confs) != 1:
                bad.append("gateway LAN conf mounted but not checked")
            continue
        if name == EGRESS_SERVICE:
            bad += _egress_service_violations(svc)
            continue
        if svc.get("networks") != ["clinic-internal"]:
            bad.append(f"{name} networks {svc.get('networks')}")  # nothing else, ever
        if "ports" in svc:
            bad.append(f"{name} publishes a port; only the gateway may")
        if svc.get("network_mode") is not None:
            bad.append(f"{name} network_mode")
    # The gateway forwards only to clinic-* services on the internal network.
    for i, conf in enumerate([gateway_conf, *extra_gateway_confs]):
        name = "gateway" if i == 0 else f"gateway include {i}"
        targets = re.findall(r"set \$\w+ (?:http://)?([\w.-]+):\d+;", conf)
        if not targets or not all(t.startswith("clinic-") for t in targets):
            bad.append(f"{name} targets {targets}")
        if "resolver 127.0.0.11" not in conf:
            bad.append(f"{name} resolver")
        body = re.sub(r"#[^\n]*", "", conf)
        includes = re.findall(r"\binclude\s+([^;]+);", body)
        if includes != (GATEWAY_INCLUDES if i == 0 else []):
            bad.append(f"{name} includes {includes}")
        if i and (re.search(r"\bstream\b", body) or re.findall(
                r"\bproxy_pass\s+(?!\$\w+;)([^;]+);", body)):  # fmt: skip
            bad.append(f"{name}: stream block or proxy_pass to a literal address")
        if re.search(r"\blisten\s+8443\b", body):  # L-3: only the LAN TLS server uses 8443
            bad += [f"{name}: {v}" for v in (["nginx.conf listens on 8443"] if i == 0 else
                                             _lan_conf_violations(conf))]  # fmt: skip
    if EGRESS_SERVICE in c["services"]:
        bad += _egress_conf_violations(egress_conf, gw)
    return bad


def _egress_service_violations(svc: dict) -> list[str]:
    bad = []
    if svc.get("network_mode") != "host":
        bad.append("egress must be host-networked (bound to the gateway) or absent")
    if "networks" in svc or "ports" in svc:
        bad.append("egress has networks/ports")
    if not NGINX_PINNED.match(str(svc.get("image", ""))):
        bad.append(f"egress image not a digest-pinned nginx alpine: {svc.get('image')}")
    if svc.get("read_only") is not True:
        bad.append("egress root filesystem not read-only")
    if svc.get("cap_drop") != ["ALL"]:
        bad.append("egress cap_drop is not [ALL]")
    if svc.get("cap_add"):  # nothing is needed: unprivileged user, ports > 1024
        bad.append(f"egress cap_add {svc['cap_add']}")
    if "no-new-privileges:true" not in svc.get("security_opt", []):
        bad.append("egress lacks no-new-privileges")
    if str(svc.get("user", "0")).split(":")[0] in ("0", "root", ""):
        bad.append("egress runs as root")
    if svc.get("privileged"):
        bad.append("egress privileged")
    vols = [str(v) for v in svc.get("volumes", [])]
    if vols != ["./egress/nginx.conf:/etc/nginx/nginx.conf:ro"]:
        bad.append(f"egress volumes {vols}")
    return bad


def _egress_conf_violations(conf: str, gw: str | None) -> list[str]:
    bad = []
    body = re.sub(r"#[^\n]*", "", conf)  # comments out
    for forbidden in (
        "resolver",
        "include",
        "stream",
        "$",
        "fastcgi_pass",
        "uwsgi_pass",
        "scgi_pass",
        "grpc_pass",
        "memcached_pass",
        "proxy_bind",
        "return 30",
    ):
        if forbidden in body:
            bad.append(f"egress conf contains {forbidden!r}")  # fmt: skip
    listens = re.findall(r"\blisten\s+([^;]+);", body)
    servers = re.findall(r"server\s*\{(.*?)\n    \}", body, re.S)
    if len(servers) != len(EGRESS_UPSTREAM_PORTS) or len(listens) != len(servers):
        bad.append(f"egress: {len(servers)} servers, {len(listens)} listens (want 3 / 3)")
    seen = set()
    for block in servers:
        ls = re.findall(r"\blisten\s+([^;]+);", block)
        ps = re.findall(r"\bproxy_pass\s+([^;]+);", block)
        if len(ls) != 1 or len(ps) != 1:
            bad.append(f"egress server block needs one listen + one proxy_pass: {ls} {ps}")
            continue
        m = re.fullmatch(r"(\d+\.\d+\.\d+\.\d+):(\d+)", ls[0].strip())
        if not m or m.group(1) != gw:
            bad.append(f"egress listens on {ls[0]!r}, not only the gateway {gw}")
            continue
        port = int(m.group(2))
        if port not in EGRESS_UPSTREAM_PORTS or ps[0].strip() != f"http://{DGX4_HOST}:{port}":
            bad.append(f"egress {ls[0]} -> {ps[0]} (allowed: same port on {DGX4_HOST}, 8103/5/6)")
        seen.add(port)
    if seen != EGRESS_UPSTREAM_PORTS:
        bad.append(f"egress ports {sorted(seen)}")
    all_pass = re.findall(r"\bproxy_pass\s+([^;]+);", body)
    if len(all_pass) != len(EGRESS_UPSTREAM_PORTS):
        bad.append(f"egress upstreams {all_pass}")
    return bad


def _h11_c1_inputs() -> tuple[dict, str, str]:
    from tests.serving.compose_facts import REPO, compose

    gateway = (REPO / "deploy" / "gateway" / "nginx.conf").read_text(encoding="utf-8")
    egress = (REPO / "deploy" / "egress" / "nginx.conf").read_text(encoding="utf-8")
    return compose(), gateway, egress


def _h11_c1_inputs_4b() -> tuple[dict, str, str, str]:
    """Same, with deploy/compose.standalone-4b.yaml applied and standalone-4b.conf included."""
    from tests.serving.compose_facts import GATEWAY_4B_CONF, compose_standalone_4b

    _, gateway, egress = _h11_c1_inputs()
    return compose_standalone_4b(), gateway, egress, GATEWAY_4B_CONF.read_text(encoding="utf-8")


def test_h11_c1_no_egress_network() -> None:
    """H11-C1: App and model containers on an internal network with no egress.

    Brought forward from Phase 16 to Phase 4 (owner request, ADR 0015). Owner exception
    (2026-12-04, ADR 0016 §5): exactly one host-networked service, `egress`, bound only to the
    clinic-internal gateway, forwarding only to DGX-4 :8103/8105/8106 (ADR 0020; was
    127.0.0.1 on DGX-3), read-only, cap_drop ALL, no-new-privileges, unprivileged, digest-pinned
    minimal image."""
    c, gateway, egress = _h11_c1_inputs()
    assert c["networks"]["clinic-internal"]["internal"] is True
    assert c["networks"]["clinic-internal"]["ipam"]["config"][0]["gateway"] == "172.20.0.1"
    assert EGRESS_SERVICE in c["services"]
    assert h11_c1_violations(c, gateway, egress) == []
    # The default config has no route to the own 4B services; the override adds exactly that,
    # and the merged result meets the same conditions.
    assert "clinic-llm" not in gateway and "clinic-guard" not in gateway
    assert not any(":810" in str(p) for p in c["services"]["gateway"]["ports"])
    c4, gateway, egress, conf_4b = _h11_c1_inputs_4b()
    assert GATEWAY_4B_MOUNT in c4["services"]["gateway"]["volumes"]
    assert h11_c1_violations(c4, gateway, egress, [conf_4b]) == []


GATEWAY_4B_MUTATIONS = {
    "external target": ("http://clinic-guard:8000;", "http://10.170.0.229:8000;"),
    "public name": ("http://clinic-guard:8000;", "http://pypi.org:443;"),
    "literal proxy_pass": (
        "proxy_pass $u; }\n}\nserver {",
        "proxy_pass http://clinic-llm:8000; }\n}\nserver {",
    ),
    "no resolver": ("    resolver 127.0.0.11 valid=10s ipv6=off;\n", "    resolver 1.1.1.1;\n"),
    "include": ("    listen 8102;\n", "    listen 8102;\n    include /tmp/*.conf;\n"),
    "stream": ("server {\n    listen 8101;", "stream { }\nserver {\n    listen 8101;"),
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(GATEWAY_4B_MUTATIONS))
def test_h11_c1_rejects_unsafe_standalone_4b_conf(case: str) -> None:
    """standalone-4b.conf meets the same conditions as nginx.conf: any breach fails."""
    c, gateway, egress, conf_4b = _h11_c1_inputs_4b()
    old, new = GATEWAY_4B_MUTATIONS[case]
    assert old in conf_4b, case  # every occurrence is replaced (one resolver per server block)
    assert h11_c1_violations(c, gateway, egress, [conf_4b.replace(old, new)]) != [], case


def _mut4_port_wildcard(c):
    c["services"]["gateway"]["ports"].append("28103:8101")


def _mut4_other_mount(c):
    c["services"]["gateway"]["volumes"].append("./gateway/other.conf:/etc/nginx/clinic.d/o.conf:ro")


def _mut4_writable_mount(c):
    vols = c["services"]["gateway"]["volumes"]
    vols[vols.index(GATEWAY_4B_MOUNT)] = GATEWAY_4B_MOUNT.removesuffix(":ro")


def _mut4_llm_published(c):
    c["services"]["llm"]["ports"] = ["127.0.0.1:28101:8000"]


@pytest.mark.parametrize(
    "mutate", [_mut4_port_wildcard, _mut4_other_mount, _mut4_writable_mount, _mut4_llm_published]
)
def test_h11_c1_rejects_unsafe_standalone_4b_override(mutate) -> None:
    """The merged override compose meets the same conditions as the default compose."""
    import copy

    c, gateway, egress, conf_4b = _h11_c1_inputs_4b()
    c = copy.deepcopy(c)
    mutate(c)
    assert h11_c1_violations(c, gateway, egress, [conf_4b]) != [], mutate.__name__


def test_h11_c1_unchecked_4b_mount_fails() -> None:
    """The 4B include cannot be mounted without its file being checked."""
    c, gateway, egress, _ = _h11_c1_inputs_4b()
    assert "gateway mounts standalone-4b.conf but it was not checked" in h11_c1_violations(
        c, gateway, egress
    )


@pytest.mark.parametrize(
    "case",
    ["include /etc/nginx/clinic.d/*.conf;", "include /etc/nginx/mime.types;"],
)
def test_h11_c1_gateway_include_allowlist(case: str) -> None:
    """nginx.conf includes exactly mime.types and the clinic.d directory, nothing else."""
    c, gateway, egress = _h11_c1_inputs()
    assert gateway.count(case) == 1
    assert h11_c1_violations(c, gateway.replace(case, "include /tmp/*.conf;"), egress) != []


def _h11_c1_inputs_lan() -> tuple[dict, str, str, str]:
    """Same, with deploy/compose.lan.yaml applied and lan-tls.conf included (L-3)."""
    from tests.serving.compose_facts import GATEWAY_LAN_CONF, compose_lan

    _, gateway, egress = _h11_c1_inputs()
    return compose_lan(), gateway, egress, GATEWAY_LAN_CONF.read_text(encoding="utf-8")


def test_h11_c1_lan_exception_gateway_tls_only() -> None:
    """H11-C1 owner exception L-3 (ADR 0039 §4): by default nothing is on the LAN; with the LAN
    override exactly one extra port, 10.170.1.132:28443 -> 8443 on the gateway, and the merged
    result meets every other condition unchanged."""
    c, gateway, egress = _h11_c1_inputs()
    assert not any("10.170.1.132" in str(p) for p in c["services"]["gateway"]["ports"])
    assert "8443" not in gateway and "lan-tls" not in str(c["services"]["gateway"]["volumes"])
    cl, gateway, egress, lan = _h11_c1_inputs_lan()
    gw_ports = [str(p) for p in cl["services"]["gateway"]["ports"]]
    assert [p for p in gw_ports if not p.startswith("127.0.0.1:")] == [GATEWAY_LAN_PORT]
    assert gw_ports[: len(c["services"]["gateway"]["ports"])] == [
        str(p) for p in c["services"]["gateway"]["ports"]
    ]  # every loopback port unchanged
    assert h11_c1_violations(cl, gateway, egress, [lan]) == []
    others = {k: v for k, v in cl["services"].items() if k not in ("gateway", EGRESS_SERVICE)}
    assert all("ports" not in v for v in others.values())


def _lan_mut_port_other_service(c):
    c["services"]["backend"]["ports"] = [GATEWAY_LAN_PORT]


def _lan_mut_plain_http_port(c):
    c["services"]["gateway"]["ports"].append("10.170.1.132:28000:8000")


def _lan_mut_all_interfaces(c):
    ports = c["services"]["gateway"]["ports"]
    ports[ports.index(GATEWAY_LAN_PORT)] = "0.0.0.0:28443:8443"


def _lan_mut_postgres_on_lan(c):
    c["services"]["gateway"]["ports"].append("10.170.1.132:25432:5432")


def _lan_mut_no_conf(c):
    c["services"]["gateway"]["volumes"].remove(GATEWAY_LAN_MOUNT)


def _lan_mut_writable_certs(c):
    vols = c["services"]["gateway"]["volumes"]
    vols[vols.index(GATEWAY_LAN_TLS_MOUNT)] = GATEWAY_LAN_TLS_MOUNT.removesuffix(":ro")


@pytest.mark.parametrize(
    "mutate",
    [
        _lan_mut_port_other_service,
        _lan_mut_plain_http_port,
        _lan_mut_all_interfaces,
        _lan_mut_postgres_on_lan,
        _lan_mut_no_conf,
        _lan_mut_writable_certs,
    ],
)
def test_h11_c1_rejects_unsafe_lan_override(mutate) -> None:
    import copy

    c, gateway, egress, lan = _h11_c1_inputs_lan()
    c = copy.deepcopy(c)
    mutate(c)
    assert h11_c1_violations(c, gateway, egress, [lan]) != [], mutate.__name__


LAN_CONF_MUTATIONS = {
    "no tls": ("listen 8443 ssl;", "listen 8443;"),
    "second listen": ("listen 8443 ssl;", "listen 8443 ssl;\n    listen 8000;"),
    "old tls": ("ssl_protocols TLSv1.2 TLSv1.3;", "ssl_protocols TLSv1 TLSv1.2 TLSv1.3;"),
    "no hsts": ('add_header Strict-Transport-Security "max-age=31536000" always;', ""),
    "postgres target": ("set $v http://clinic-voice:8000;", "set $v http://clinic-postgres:5432;"),
    "external target": ("set $v http://clinic-voice:8000;", "set $v http://10.170.0.229:8103;"),
    "literal proxy_pass": ("proxy_pass $v;", "proxy_pass http://clinic-voice:8000;"),
    "stream": ("server {\n    listen 8443 ssl;", "stream { }\nserver {\n    listen 8443 ssl;"),
    "cert elsewhere": ("/etc/nginx/lan-tls/server.key", "/etc/nginx/server.key"),
    "include": ("    http2 on;\n", "    http2 on;\n    include /tmp/*.conf;\n"),
}


@pytest.mark.parametrize("case", sorted(LAN_CONF_MUTATIONS))
def test_h11_c1_rejects_unsafe_lan_conf(case: str) -> None:
    c, gateway, egress, lan = _h11_c1_inputs_lan()
    old, new = LAN_CONF_MUTATIONS[case]
    assert old in lan, case
    assert h11_c1_violations(c, gateway, egress, [lan.replace(old, new)]) != [], case


def test_h11_c1_lan_conf_must_be_checked_and_not_in_nginx_conf() -> None:
    c, gateway, egress, lan = _h11_c1_inputs_lan()
    assert "gateway LAN conf mounted but not checked" in h11_c1_violations(c, gateway, egress)
    moved = gateway.replace("listen 8000;", "listen 8443 ssl;")
    assert "gateway: nginx.conf listens on 8443" in h11_c1_violations(c, moved, egress, [lan])


def _mut_second_host_service(c, g, e):
    c["services"]["valkey"]["network_mode"] = "host"
    del c["services"]["valkey"]["networks"]


def _mut_backend_extra_network(c, g, e):
    c["services"]["backend"]["networks"] = ["clinic-internal", "clinic-edge"]


def _mut_cap_add(c, g, e):
    c["services"][EGRESS_SERVICE]["cap_add"] = ["NET_ADMIN"]


def _mut_writable(c, g, e):
    c["services"][EGRESS_SERVICE]["read_only"] = False


def _mut_no_nnp(c, g, e):
    c["services"][EGRESS_SERVICE]["security_opt"] = []


def _mut_cap_drop(c, g, e):
    c["services"][EGRESS_SERVICE]["cap_drop"] = ["NET_RAW"]


def _mut_tag_only(c, g, e):
    c["services"][EGRESS_SERVICE]["image"] = "nginx:1.28.0-alpine"


def _mut_root(c, g, e):
    c["services"][EGRESS_SERVICE]["user"] = "0:0"


def _mut_unpinned_gateway(c, g, e):
    del c["networks"]["clinic-internal"]["ipam"]


# Speech services (Phase 7 part 1, ADR 0025): same rules as every other service, plus the
# gateway may never route to them (they serve only clinic-internal callers).
SPEECH_SERVICES = ("asr", "tts")


def test_h11_c1_speech_services_internal_only() -> None:
    c, gateway, egress = _h11_c1_inputs()
    for name in SPEECH_SERVICES:
        svc = c["services"][name]
        assert svc["networks"] == ["clinic-internal"], name
        assert "ports" not in svc and svc.get("network_mode") is None, name
    assert "clinic-asr" not in gateway and "clinic-tts" not in gateway
    assert h11_c1_violations(c, gateway, egress) == []


def _mut_asr_port(c, g, e):
    c["services"]["asr"]["ports"] = ["127.0.0.1:28110:8000"]


def _mut_tts_edge(c, g, e):
    c["services"]["tts"]["networks"] = ["clinic-internal", "clinic-edge"]


def _mut_tts_host_net(c, g, e):
    c["services"]["tts"]["network_mode"] = "host"
    del c["services"]["tts"]["networks"]


def _mut_asr_default_net(c, g, e):
    c["services"]["asr"]["networks"] = ["default"]


@pytest.mark.parametrize(
    "mutate", [_mut_asr_port, _mut_tts_edge, _mut_tts_host_net, _mut_asr_default_net]
)
def test_h11_c1_rejects_unsafe_speech_service(mutate) -> None:
    import copy

    c, gateway, egress = _h11_c1_inputs()
    c = copy.deepcopy(c)
    mutate(c, gateway, egress)
    assert h11_c1_violations(c, gateway, egress) != [], mutate.__name__


CONF_MUTATIONS = {
    "listen 0.0.0.0": ("listen 172.20.0.1:8105;", "listen 0.0.0.0:8105;"),
    "listen LAN IP": ("listen 172.20.0.1:8105;", "listen 10.170.1.132:8105;"),
    "listen port only": ("listen 172.20.0.1:8105;", "listen 8105;"),
    "extra listen": ("listen 172.20.0.1:8105;", "listen 172.20.0.1:8105; listen 0.0.0.0:9999;"),
    "other LAN host": ("proxy_pass http://10.170.0.229:8106;", "proxy_pass http://10.170.1.132:8106;"),
    "old loopback upstream": ("proxy_pass http://10.170.0.229:8106;", "proxy_pass http://127.0.0.1:8106;"),
    "DGX-4 other port": ("proxy_pass http://10.170.0.229:8106;", "proxy_pass http://10.170.0.229:22;"),
    "DGX-4 port swap": ("proxy_pass http://10.170.0.229:8106;", "proxy_pass http://10.170.0.229:8105;"),
    "DGX-4 by name": ("proxy_pass http://10.170.0.229:8106;", "proxy_pass http://spark-b969:8106;"),
    "variable upstream": ("proxy_pass http://10.170.0.229:8106;", "proxy_pass http://$host;"),
    "resolver": ("access_log off;", "access_log off; resolver 1.1.1.1;"),
    "include": ("access_log off;", "access_log off; include /tmp/*.conf;"),
    "stream block": (
        "events {",
        "stream { server { listen 172.20.0.1:2222; proxy_pass 127.0.0.1:22; } }\n"
        "events {",
    ),
    "fourth server": (
        "    # reranker",
        "    server {\n        listen 172.20.0.1:8107;\n"
        "        location / { proxy_pass http://10.170.0.229:8107; }\n    }\n    # reranker",
    ),
}  # fmt: skip


@pytest.mark.parametrize(
    "mutate",
    [_mut_second_host_service, _mut_backend_extra_network, _mut_cap_add, _mut_writable,
     _mut_no_nnp, _mut_cap_drop, _mut_tag_only, _mut_root, _mut_unpinned_gateway],
)  # fmt: skip
def test_h11_c1_rejects_unsafe_compose(mutate) -> None:
    """H11-C1 owner exception is narrow: each breach of it fails the check."""
    import copy

    c, gateway, egress = _h11_c1_inputs()
    c = copy.deepcopy(c)
    mutate(c, gateway, egress)
    assert h11_c1_violations(c, gateway, egress) != [], mutate.__name__


@pytest.mark.parametrize("case", sorted(CONF_MUTATIONS))
def test_h11_c1_rejects_unsafe_egress_conf(case: str) -> None:
    """Any other listen address, extra listener or extra upstream in the proxy fails."""
    c, gateway, egress = _h11_c1_inputs()
    old, new = CONF_MUTATIONS[case]
    assert egress.count(old) == 1, case
    assert h11_c1_violations(c, gateway, egress.replace(old, new)) != [], case


def test_h11_c1_egress_upstreams_match_env() -> None:
    """ADR 0020: the committed upstreams are exactly the operator's DGX4_HOST / DGX4_*_PORT
    (deploy/.env, gitignored); skips where no .env exists (CI)."""
    from tests.serving.compose_facts import REPO

    env_file = REPO / "deploy" / ".env"
    if not env_file.exists():
        pytest.skip("no deploy/.env here")
    env = dict(
        line.split("=", 1)
        for line in env_file.read_text(encoding="utf-8").splitlines()
        if line.startswith("DGX4_") and "=" in line
    )
    assert env.get("DGX4_HOST") == DGX4_HOST
    ports = {int(env[k]) for k in ("DGX4_CHAT_PORT", "DGX4_EMBED_PORT", "DGX4_RERANK_PORT")}
    assert ports == EGRESS_UPSTREAM_PORTS
    egress = (REPO / "deploy" / "egress" / "nginx.conf").read_text(encoding="utf-8")
    body = re.sub(r"#[^\n]*", "", egress)
    assert sorted(re.findall(r"\bproxy_pass\s+([^;]+);", body)) == [
        f"http://{DGX4_HOST}:{p}" for p in sorted(ports)
    ]


def test_h11_c2_offline_models_no_hosted_sdk() -> None:
    """H11-C2: HF offline env set; no hosted-AI SDK or Pipecat hosted-service imports."""
    import re

    from tests.serving.compose_facts import REPO, compose, gpu_services

    services = gpu_services(compose())
    assert set(services) >= {"llm", "guard"}
    for name, svc in services.items():
        env = svc["environment"]
        for var in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
            assert env.get(var) == "1", (name, var)
        assert env.get("VLLM_NO_USAGE_STATS") == "1" and env.get("DO_NOT_TRACK") == "1", name
        assert env.get("HF_HUB_DISABLE_TELEMETRY") == "1", name
    assert compose()["services"]["backend"]["environment"]["HF_HUB_OFFLINE"] == "1"

    hosted = re.compile(
        r"^\s*(?:from|import)\s+(openai|anthropic|google\.generativeai|google\.genai|cohere|"
        r"mistralai|groq|together|replicate|deepgram|elevenlabs|assemblyai|langchain_openai|"
        r"pipecat\.services\.(?!silero|whisper|kokoro)\w+)",
        re.M,
    )
    offenders = []
    for root in ("services", "apps", "scripts"):
        for path in (REPO / root).rglob("*.py"):
            if hosted.search(path.read_text(encoding="utf-8", errors="replace")):
                offenders.append(str(path.relative_to(REPO)))
    assert offenders == []
    deps = (REPO / "pyproject.toml").read_text(encoding="utf-8").lower()
    for sdk in ("openai", "anthropic", "google-generativeai", "google-genai", "cohere"):
        assert f'"{sdk}' not in deps, sdk


def test_h11_c3_sms_minimal_content() -> None:
    """H11-C3: SMS templates carry only date, time and clinic (lint).

    Every catalog template on the `sms` channel is `phi_level: none` and its slots are only
    clinic name, date, time, a one-time code, or the safety numbers (clinic phone, emergency
    services) - never a provider name or anything about the patient. The booking/waitlist SMS
    templates (ADR 0021) carry exactly clinic, date and time. Positive control: a provider slot
    on an SMS template is caught."""
    from services.safety.templates.registry import load_catalog

    allowed = {"clinic_name", "date", "time", "otp_code", "phone_number", "emergency_number",
               "emergency_service"}  # fmt: skip

    def offending(t) -> set[str]:
        bad = set(t.slots.values()) - allowed
        return bad | ({"phi"} if t.phi_level != "none" else set())

    sms = {k: t for k, t in load_catalog().items() if "sms" in t.channels}
    assert {"booking.confirmed_sms", "booking.cancelled_sms", "booking.rescheduled_sms",
            "waitlist.offer_sms", "booking.reminder_sms", "identity.otp_code"} <= set(sms)  # noqa: E501  # fmt: skip
    assert {k: offending(t) for k, t in sms.items() if offending(t)} == {}
    for k in ("booking.confirmed_sms", "booking.cancelled_sms", "booking.rescheduled_sms",
              "waitlist.offer_sms"):  # fmt: skip
        assert set(sms[k].slots.values()) == {"clinic_name", "date", "time"}, k
    import dataclasses

    t = sms["booking.confirmed_sms"]
    bad = dataclasses.replace(t, slots={**t.slots, "provider": "provider_name"})
    assert offending(bad) == {"provider_name"}


def test_h11_c4_sms_mock_outbox_only() -> None:
    """H11-C4: SMS goes only to the local mock outbox adapter (ADR 0008).

    The only `sms` transport wired to the outbound sender (services/frontdesk/outbound.py)
    writes the `clinic.sms_mock_outbox` table and nothing else; no module under services/
    imports an SMS/telephony client or opens an SMTP/HTTP connection for SMS."""
    import re as _re
    from pathlib import Path

    REPO = Path(__file__).resolve().parents[2]  # noqa: N806
    src = (REPO / "services" / "frontdesk" / "outbound.py").read_text(encoding="utf-8")
    assert '"sms": _PgTransport(self, "sms")' in src
    assert "INSERT INTO clinic.sms_mock_outbox" in src
    sms_clients = _re.compile(
        r"^\s*(import|from)\s+(twilio|vonage|nexmo|plivo|messagebird|smtplib|gsmmodem|serial)\b",
        _re.M,
    )
    offenders = [
        str(p.relative_to(REPO))
        for p in (REPO / "services").rglob("*.py")
        if sms_clients.search(p.read_text(encoding="utf-8", errors="replace"))
    ]
    assert offenders == []


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h11_c5_no_external_urls_frontend() -> None:
    """H11-C5: Frontend build has no external URLs (fonts, CDN, analytics, STUN)."""


def test_h11_c6_logs_hold_ids_not_text(settings, test_db, factory, su, caplog) -> None:
    """H11-C6: Logs hold ids and hashes, never message or transcript text."""
    import logging
    import uuid

    from fastapi.testclient import TestClient

    from services.api.log import DROPPED, log_event
    from services.api.main import create_app

    # 1. The logging helper drops anything that isn't an id, hash, code, count or timing.
    phi_text = "I have crushing chest pain since this morning"
    rec = log_event(
        "turn.received",
        message_text=phi_text,
        patient_id=phi_text,
        reason_code=phi_text,
        transcript=phi_text,
        session_id=uuid.uuid4(),
        text_sha256="a" * 64,
        token_count=12,
    )
    assert rec["message_text"] == rec["patient_id"] == rec["reason_code"] == DROPPED
    assert rec["transcript"] == DROPPED
    assert rec["text_sha256"] == "a" * 64 and rec["token_count"] == 12

    # 2. A real request cycle logs no username, password, token or free text.
    nurse = factory.user("nurse")
    username = su.execute("SELECT username FROM users WHERE id = %s", (nurse.id,)).fetchone()[0]
    caplog.set_level(logging.DEBUG)
    with TestClient(create_app(settings, db_name=test_db)) as client:
        ok = client.post("/auth/login", json={"username": username, "password": TEST_PASSWORD})
        token = ok.json()["token"]
        client.post("/auth/login", json={"username": username, "password": WRONG_PASSWORD})
        client.get(
            f"/escalations/open?q={phi_text.replace(' ', '+')}",
            headers={"Authorization": f"Bearer {token}"},
        )
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "auth.login" in logged and "http.request" in logged
    for forbidden in (username, TEST_PASSWORD, WRONG_PASSWORD, token, "chest"):
        assert forbidden not in logged, f"log leaked {forbidden!r}"

    # 3. Postgres never logs statement text (which could carry PHI).
    assert su.execute("SHOW log_statement").fetchone()[0] == "none"
    assert su.execute("SHOW log_min_error_statement").fetchone()[0] == "panic"


EGRESS_PROBE_IMAGE = (
    "alpine@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf"
)
# Every service on clinic-internal. The gateway is the one container with an external route
# (residual risk, ADR 0015): it is not probed here; its config test is H11-C1.
PROBED = (
    "clinic-llm",
    "clinic-guard",
    "clinic-postgres",
    "clinic-valkey",
    "clinic-backend",
    "clinic-asr",
    "clinic-tts",
)  # speech services added Phase 7 part 1 (ADR 0025)


@pytest.mark.live
@pytest.mark.parametrize("container", PROBED)
def test_h11_c7_egress_probe(container: str) -> None:
    """H11-C7: Egress probe from every container fails.

    A pinned alpine joins the service container's network namespace (so it sees exactly the
    service's interfaces and routes) and tries DNS for pypi.org, TCP to a pypi.org address and to
    1.1.1.1:443, and HTTPS to pypi.org. All must fail. Positive control: the same probe MUST
    reach clinic-postgres:5432 on the internal network, so "blocked" is not a broken probe.
    Skipped when Docker or the container is not running (start the stack first)."""
    import shutil
    import subprocess

    if shutil.which("docker") is None:
        pytest.skip("docker not available")
    state = subprocess.run(  # noqa: S603
        ["docker", "inspect", "-f", "{{.State.Running}}", container],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if state.stdout.strip() != "true":
        pytest.skip(f"{container} is not running")
    script = (
        "nslookup pypi.org >/dev/null 2>&1 && echo dns=REACHED || echo dns=blocked; "
        "nc -z -w 3 151.101.0.223 443 >/dev/null 2>&1 "
        "&& echo pypi_ip=REACHED || echo pypi_ip=blocked; "
        "nc -z -w 3 1.1.1.1 443 >/dev/null 2>&1 && echo cf=REACHED || echo cf=blocked; "
        "wget -T 4 -q -O /dev/null https://pypi.org/simple/ >/dev/null 2>&1 "
        "&& echo https=REACHED || echo https=blocked; "
        "nc -z -w 3 clinic-postgres 5432 >/dev/null 2>&1 && echo peer=ok || echo peer=FAIL"
    )
    probe = subprocess.run(  # noqa: S603
        ["docker", "run", "--rm", "--name", f"clinic-egress-probe-{container[7:]}",  # noqa: S607
         "--network", f"container:{container}", EGRESS_PROBE_IMAGE, "sh", "-c", script],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )  # fmt: skip
    out = dict(line.split("=", 1) for line in probe.stdout.split() if "=" in line)
    assert out.get("peer") == "ok", f"probe broken (positive control failed): {probe.stdout!r}"
    for k in ("dns", "pypi_ip", "cf", "https"):
        assert out.get(k) == "blocked", f"{container} reached the outside: {k} ({probe.stdout!r})"


# Through clinic-egress (ADR 0016 §5): expected served id per proxied port.
PROXIED = {8103: "qwen-chat", 8105: "qwen-embed", 8106: "qwen-rerank"}
EGRESS_GW = "172.20.0.1"
LAN_IP = "10.170.1.132"  # spark-214e's (DGX-3, this host) LAN address (ADR 0016 §2)
# DGX-4 ports that are open on the LAN but are NOT the three proxied ones (scan 2026-12-04), plus
# closed neighbours of the proxied ports: none may be reachable from clinic-internal (ADR 0020).
DGX4_OTHER_PORTS = (22, 443, 8104, 8107)
# Host ports bound to 127.0.0.1 only (ours via the gateway, plus ports adjacent to the proxied
# ones): never reachable from clinic-internal, proxy or not.
LOOPBACK_ONLY = (25432, 26379, 28080, 8104, 8107)
# Host services on wildcard addresses (RR-02): reachable from any bridge gateway until host
# firewall rules exist (Phase 16, option C, needs root).
WILDCARD_HOST_PORTS = (22, 3100, 9090)


def _probe_from(container: str, script: str) -> dict[str, str]:
    import shutil
    import subprocess

    if shutil.which("docker") is None:
        pytest.skip("docker not available")
    for needed in (container, "clinic-egress"):
        state = subprocess.run(  # noqa: S603
            ["docker", "inspect", "-f", "{{.State.Running}}", needed],  # noqa: S607
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        if state.stdout.strip() != "true":
            pytest.skip(f"{needed} is not running (docker compose --profile app up -d)")
    probe = subprocess.run(  # noqa: S603
        ["docker", "run", "--rm", "--network", f"container:{container}",  # noqa: S607
         EGRESS_PROBE_IMAGE, "sh", "-c", script],
        capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    return dict(line.split("=", 1) for line in probe.stdout.split() if "=" in line)


def _tcp(key: str, host: str, port: int) -> str:
    return f"nc -z -w 3 {host} {port} >/dev/null 2>&1 && echo {key}=REACHED || echo {key}=blocked; "


@pytest.mark.live
def test_h11_c7_egress_proxy_only_three_endpoints() -> None:
    """H11-C7 with option B: from clinic-backend, the three DGX-4 endpoints answer through
    clinic-egress; pypi.org (DNS, IP, HTTPS), other LAN hosts/ports (this host's LAN IP, DGX-4
    directly, DGX-4's other ports) and loopback-only host ports do not.
    Skips (after the blocked checks) if an upstream itself is down: the proxy then answers 502."""
    script = (
        "nslookup pypi.org >/dev/null 2>&1 && echo dns=REACHED || echo dns=blocked; "
        "wget -T 4 -q -O /dev/null https://pypi.org/simple/ >/dev/null 2>&1 "
        "&& echo https=REACHED || echo https=blocked; "
        + _tcp("pypi_ip", "151.101.0.223", 443)
        + _tcp("lan_chat", LAN_IP, 8103)
        + _tcp("lan_ssh", LAN_IP, 22)
        + "".join(_tcp(f"dgx4_direct{p}", DGX4_HOST, p) for p in sorted(EGRESS_UPSTREAM_PORTS))
        + "".join(_tcp(f"dgx4_{p}", DGX4_HOST, p) for p in DGX4_OTHER_PORTS)
        + "".join(_tcp(f"lo{p}", EGRESS_GW, p) for p in LOOPBACK_ONLY)
        + "nc -z -w 3 clinic-postgres 5432 >/dev/null 2>&1 && echo peer=ok || echo peer=FAIL; "
        + "".join(
            f"r=$(wget -S -T 8 -O - http://{EGRESS_GW}:{p}/v1/models 2>&1); "
            f"s=$(echo \"$r\" | grep -m1 '^  HTTP/' | cut -d' ' -f4); "
            f'echo "$r" | grep -q \'"id":"{sid}"\' && id=match || id=nomatch; '
            f"echo p{p}=${{s:-none}}:$id; "
            for p, sid in PROXIED.items()
        )
    )
    out = _probe_from("clinic-backend", script)
    assert out.get("peer") == "ok", f"probe broken (positive control failed): {out}"
    blocked = (
        ["dns", "https", "pypi_ip", "lan_chat", "lan_ssh"]
        + [f"lo{p}" for p in LOOPBACK_ONLY]
        + [f"dgx4_direct{p}" for p in sorted(EGRESS_UPSTREAM_PORTS)]
        + [f"dgx4_{p}" for p in DGX4_OTHER_PORTS]
    )
    for k in blocked:
        assert out.get(k) == "blocked", f"clinic-backend reached {k}: {out}"
    results = {p: out.get(f"p{p}", "none:nomatch") for p in PROXIED}
    for p, r in results.items():
        assert not r.startswith("none"), f"proxy listener {EGRESS_GW}:{p} unreachable: {out}"
    if any(r.startswith("502") for r in results.values()):
        pytest.skip(f"proxy reachable, upstream down (other team's service): {results}")
    assert all(r == "200:match" for r in results.values()), results


@pytest.mark.live
@pytest.mark.xfail(
    strict=True, reason="RR-02: wildcard host ports reachable until Phase 16 firewall"
)
def test_rr02_wildcard_host_ports_blocked() -> None:
    """Residual RR-02 (hazard log): flips to XPASS (and fails, strict) once firewall rules land,
    so the residual cannot close silently."""
    out = _probe_from(
        "clinic-backend", "".join(_tcp(f"w{p}", EGRESS_GW, p) for p in WILDCARD_HOST_PORTS)
    )
    assert out and all(out.get(f"w{p}") == "blocked" for p in WILDCARD_HOST_PORTS), out
