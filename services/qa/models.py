"""Model clients for Q&A: shared embed, rerank and a STREAMING 30B chat (ADR 0016/0020).

Only the shared DGX-4 services, through clinic-egress (never a 4B model, rule 15). Each call:
- is refused unless the endpoint monitor reports the pinned identity (ADR 0020 §3);
- chat goes through the endpoint's client-side limiter (priority `other`, H18-C5);
- leaves a `ModelCallRecord` (hashes only, never text; H11-C6) with the recorder (rule 4).
Any fault raises `ModelUnavailable`; the caller degrades (keyword-only search) or answers with
an error, never with unchecked text.
"""

from __future__ import annotations

import datetime as dt
import json
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

import httpx

from services.models.client import CallRecorder, ModelCallRecord, ModelUnavailable, sha256
from services.models.limiter import OTHER, LimiterRejected, RequestLimiter, limiter_for
from services.models.shared import AVAILABLE, CHAT, EMBED, RERANK, SharedEndpoint

PROMPT_EMBED = "qa-embed-v1"
PROMPT_RERANK = "qa-rerank-v1"


def model_label(ep: SharedEndpoint) -> str:
    return f"{ep.repo_id}@{ep.revision}"


@dataclass
class _Base:
    endpoint: SharedEndpoint
    recorder: CallRecorder
    available: Callable[[], bool] = lambda: True
    timeout_s: float = 3.0
    client: httpx.Client | None = None

    def _http(self) -> httpx.Client:
        if self.client is None:
            self.client = httpx.Client(timeout=self.timeout_s, trust_env=False)
        return self.client

    def _record(
        self,
        prompt_version: str,
        started: dt.datetime,
        secs: float,
        outcome: str,
        inp: str,
        out: str | None,
        reason: str = "",
    ) -> None:
        ep = self.endpoint
        self.recorder.record(
            ModelCallRecord(
                call_id=str(uuid.uuid4()),
                service=ep.name,
                model_id=model_label(ep),
                revision=ep.revision,
                served_name=ep.served_id,
                prompt_version=prompt_version,
                started_at=started,
                latency_ms=round(secs * 1000, 2),
                attempts=1,
                outcome=outcome,
                input_sha256=sha256(inp),
                output_sha256=None if out is None else sha256(out),
                reason=reason,
                endpoint=ep.base_url(),
            )
        )

    def _post(self, path: str, body: dict, prompt_version: str) -> dict:
        started, t0 = dt.datetime.now(dt.UTC), time.monotonic()
        inp = json.dumps(body, ensure_ascii=False, sort_keys=True)
        if not self.available():
            self._record(prompt_version, started, 0.0, "endpoint_unavailable", inp, None)
            raise ModelUnavailable(f"{self.endpoint.name}: endpoint unavailable")
        try:
            r = self._http().post(self.endpoint.base_url() + path, json=body)
            r.raise_for_status()
            data = r.json()
            if data.get("model") not in (None, self.endpoint.served_id):
                raise ValueError("served model mismatch")
        except (httpx.HTTPError, ValueError) as exc:
            self._record(
                prompt_version,
                started,
                time.monotonic() - t0,
                "error",
                inp,
                None,
                type(exc).__name__,
            )
            raise ModelUnavailable(f"{self.endpoint.name}: {type(exc).__name__}") from None
        self._record(
            prompt_version,
            started,
            time.monotonic() - t0,
            "ok",
            inp,
            json.dumps(data, sort_keys=True),
        )
        return data


class EmbedClient(_Base):
    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 64):
            data = self._post(
                "/v1/embeddings",
                {"model": self.endpoint.served_id, "input": list(texts[i : i + 64])},
                PROMPT_EMBED,
            )
            rows = sorted(data["data"], key=lambda d: d["index"])
            if len(rows) != len(texts[i : i + 64]):
                raise ModelUnavailable("embed: wrong count")
            out.extend(r["embedding"] for r in rows)
        return out


class RerankClient(_Base):
    def rerank(self, query: str, docs: Sequence[str]) -> list[float]:
        if not docs:
            return []
        data = self._post(
            "/rerank",
            {"model": self.endpoint.served_id, "query": query, "documents": list(docs)},
            PROMPT_RERANK,
        )
        scores = [0.0] * len(docs)
        for r in data["results"]:
            scores[int(r["index"])] = float(r["relevance_score"])
        return scores


@dataclass
class StreamingChat(_Base):
    limiter: RequestLimiter | None = None
    max_wait_s: float = 1.0

    def stream(
        self,
        messages: Sequence[dict],
        *,
        prompt_version: str,
        max_tokens: int,
        seed: int | None = None,
    ) -> Iterator[str]:
        """Yield content deltas. Raises ModelUnavailable before the first delta on any fault;
        a fault after it also raises (the caller then withholds the partial answer)."""
        ep = self.endpoint
        body = {
            "model": ep.served_id,
            "messages": list(messages),
            "max_tokens": max_tokens,
            "temperature": 0.0,
            "stream": True,
        }
        if seed is not None:
            body["seed"] = seed
        inp = json.dumps(body["messages"], ensure_ascii=False, sort_keys=True)
        started, t0 = dt.datetime.now(dt.UTC), time.monotonic()
        if not self.available():
            self._record(prompt_version, started, 0.0, "endpoint_unavailable", inp, None)
            raise ModelUnavailable("chat: endpoint unavailable")
        limiter = self.limiter or limiter_for(ep.name)
        try:
            limiter.acquire(OTHER, self.max_wait_s)
        except LimiterRejected as exc:
            self._record(prompt_version, started, time.monotonic() - t0, exc.outcome, inp, None)
            raise ModelUnavailable(f"chat: {exc.outcome}") from exc
        parts: list[str] = []
        outcome, reason = "error", ""
        try:
            with self._http().stream(
                "POST",
                ep.base_url() + "/v1/chat/completions",
                json=body,
                timeout=httpx.Timeout(self.timeout_s, read=10.0),
            ) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    chunk = json.loads(payload)
                    if chunk.get("model") not in (None, ep.served_id):
                        raise ValueError("served model mismatch")
                    for ch in chunk.get("choices", []):
                        delta = (ch.get("delta") or {}).get("content")
                        if delta:
                            parts.append(delta)
                            yield delta
            outcome = "ok"
        except (httpx.HTTPError, ValueError) as exc:
            reason = type(exc).__name__
            raise ModelUnavailable(f"chat: {reason}") from None
        finally:
            limiter.release()
            self._record(
                prompt_version,
                started,
                time.monotonic() - t0,
                outcome,
                inp,
                "".join(parts) if outcome == "ok" else None,
                reason,
            )


@dataclass
class QAModels:
    chat: StreamingChat
    embed: EmbedClient | None
    rerank: RerankClient | None

    def model_ids(self) -> dict[str, str]:
        return {
            "chat": model_label(CHAT),
            "embed": model_label(EMBED),
            "rerank": model_label(RERANK),
        }


def build_shared(recorder: CallRecorder) -> tuple[QAModels, Callable[[], object]]:
    """Shared models behind ONE identity monitor (started here; re-checked by the monitor)."""
    from services.models.shared import process_monitor

    monitor = process_monitor()  # the process-wide monitor (H-1), checked every 180 s
    monitor.start()  # idempotent

    def up(name: str) -> Callable[[], bool]:
        return lambda: monitor.status(name).state == AVAILABLE

    models = QAModels(
        StreamingChat(CHAT, recorder, up("chat"), timeout_s=3.0),
        EmbedClient(EMBED, recorder, up("embed"), timeout_s=3.0),
        RerankClient(RERANK, recorder, up("rerank"), timeout_s=3.0),
    )
    return models, monitor.check_all
