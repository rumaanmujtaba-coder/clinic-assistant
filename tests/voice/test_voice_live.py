"""Live voice call through the gateway (ADR 0026): skips when clinic-voice is not reachable.
Keypad only (no microphone audio): the disclosure is heard, key 0 reaches staff."""

from __future__ import annotations

import asyncio
import json
import urllib.request

import pytest

pytestmark = pytest.mark.live
BASE = "127.0.0.1:28000"


def _up() -> bool:
    try:
        with urllib.request.urlopen(f"http://{BASE}/voice/health", timeout=2) as r:  # noqa: S310
            return json.loads(r.read())["service"] == "clinic-voice"
    except Exception:  # noqa: BLE001
        return False


@pytest.mark.skipif(not _up(), reason="clinic-voice not reachable through the gateway")
def test_live_call_disclosure_then_key_0_transfer() -> None:
    import websockets

    async def main() -> tuple[list[dict], int]:
        events, audio = [], 0
        async with websockets.connect(f"ws://{BASE}/voice/call", max_size=2**22) as ws:

            async def read() -> None:
                nonlocal audio
                async for m in ws:
                    if isinstance(m, bytes):
                        audio += 1
                    else:
                        events.append(json.loads(m))

            r = asyncio.create_task(read())
            await asyncio.sleep(1.5)
            await ws.send(json.dumps({"type": "key", "digit": "0"}))
            await asyncio.sleep(2.5)
            await ws.send(json.dumps({"type": "hangup"}))
            r.cancel()
        return events, audio

    events, audio = asyncio.run(main())
    spoken = [e["template_key"] for e in events if e.get("type") == "speaking"]
    assert spoken[0] == "voice.disclosure" and "voice.transfer" in spoken
    assert {"type": "stop"} in events  # the disclosure was cut by the key press
    assert {"type": "state", "state": "transferred"} in events
    assert audio > 0
