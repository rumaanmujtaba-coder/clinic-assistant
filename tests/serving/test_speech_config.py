"""Static checks of the speech services (clinic-asr, clinic-tts; ADR 0025). No Docker needed."""

from __future__ import annotations

import pytest

from services.models import budget
from tests.serving.compose_facts import REPO, arg, compose, default, gpu_services, manifest_selected

SPEECH = {
    "asr": ("services.speech.asr_server", "openai/whisper-large-v3-turbo"),
    "tts": ("services.speech.tts_server", "hexgrad/Kokoro-82M"),
}
TOTAL_GIB = 121.7


@pytest.mark.parametrize("name", sorted(SPEECH))
def test_speech_service_config(name: str) -> None:
    c = compose()
    svc = c["services"][name]
    module, repo = SPEECH[name]
    cmd = [str(x) for x in svc["command"]]
    env = svc["environment"]
    assert name in gpu_services(c)  # covered by H14-C1/C2 like every GPU service
    assert svc["container_name"] == f"clinic-{name}"
    assert svc["image"] == f"clinic-{name}:0.1"
    assert svc["profiles"] == ["app"] and svc["restart"] == "unless-stopped"
    assert env["CLINIC_SERVER_MODULE"] == module
    for var in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
        assert env[var] == "1", var
    pins = manifest_selected()
    assert arg(cmd, "--model") == repo and pins[repo] == arg(cmd, "--revision")
    if name == "asr":
        adapter = arg(cmd, "--adapter")
        assert adapter == "awaaz-se-alfaaz/whisper-turbo-v3-urdu"
        assert pins[adapter] == arg(cmd, "--adapter-revision")
        assert arg(cmd, "--silence-ms") == "400"  # ADR 0004 starting point
    assert svc["networks"] == ["clinic-internal"] and "ports" not in svc
    hub = [v for v in svc["volumes"] if "/root/.cache/huggingface/hub" in v]
    assert hub and all(v.endswith(":ro") for v in hub)
    assert all(v.endswith(":ro") for v in svc["volumes"] if "/opt/clinic" in v)
    assert float(default(env["CLINIC_POOL_CAP_GIB"])) == budget.POOL_CAP_GIB[f"clinic-{name}"]


def test_speech_caps_match_adr_0002() -> None:
    c = compose()
    utils = {n: float(arg(c["services"][n]["command"], "--gpu-memory-utilization")) for n in SPEECH}
    assert utils == {"asr": 0.0247, "tts": 0.0165}  # 3.0 / 2.0 GiB of 121.7 (ADR 0002 lines)
    assert round(utils["asr"] * TOTAL_GIB, 1) == 3.0 and round(utils["tts"] * TOTAL_GIB, 1) == 2.0
    for n in SPEECH:
        assert default(c["services"][n]["mem_limit"]) == "3g", n


def test_gateway_never_routes_to_speech_services() -> None:
    for conf in (REPO / "deploy" / "gateway").glob("*.conf"):
        text = conf.read_text(encoding="utf-8")
        assert "clinic-asr" not in text and "clinic-tts" not in text, conf.name


def test_gpl_g2p_chain_only_in_the_tts_image() -> None:
    asr = (REPO / "deploy/speech/asr.Dockerfile").read_text(encoding="utf-8")
    body = "\n".join(x for x in asr.splitlines() if not x.lstrip().startswith("#"))
    for gpl in ("espeak", "phonemizer", "misaki", "kokoro"):
        assert gpl not in body.lower(), gpl
    server = (REPO / "services/speech/tts_server.py").read_text(encoding="utf-8")
    assert "GPL_MODULES" in server and "REFUSED: GPL G2P modules" in server
    for mod in ("misaki", "phonemizer", "espeakng_loader"):
        assert f"import {mod}" not in server and f"from {mod}" not in server


def test_entrypoint_only_execs_allowlisted_speech_modules() -> None:
    text = (REPO / "deploy/vllm/entrypoint.sh").read_text(encoding="utf-8")
    assert "services.speech.asr_server|services.speech.tts_server)" in text
