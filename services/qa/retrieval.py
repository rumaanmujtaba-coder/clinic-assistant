"""On-demand per-patient index: chunk -> embed -> Valkey (TTL) -> hybrid search -> rerank.

No bulk embedding: a patient's chunks are embedded when the clinician opens that patient.

Cache isolation (H06, "including via cache keys"):
- key = `qa:v1:idx:<patient uuid>:<digest of that patient's current effective record set>`; the
  patient id is a validated UUID, so no other patient's key can be formed from it, and a new
  approval (or a draft becoming effective) changes the digest, i.e. the key;
- the cached value repeats the patient id and every chunk's patient id and record id; on read
  each is checked against the request and against the CURRENT effective records loaded from SQL
  for that patient. Any mismatch -> the entry is ignored and rebuilt (never partially used).
  A poisoned or stale entry can therefore never contribute another patient's record or a draft.
"""

from __future__ import annotations

import array
import base64
import hashlib
import json
import math
import re
import uuid
from collections import Counter
from dataclasses import dataclass
from typing import Protocol

from services.models.client import ModelUnavailable
from services.qa.models import EmbedClient, RerankClient
from services.qa.records import Record

CACHE_PREFIX = "qa:v1:idx:"
CACHE_TTL_S = 1800
CHUNK_CHARS = 700
_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
_STOP = frozenset(
    "a an the of for to in on at is was were be by with and or what which when who how has have "
    "had did does do any there this that patient patients most recent last latest record "
    "recorded ka ki ke kya tha thi hai hain mein me kitna kab".split()
)


class KV(Protocol):
    def get(self, key: str) -> bytes | str | None: ...
    def set(self, key: str, value: str, ex: int | None = None) -> object: ...


@dataclass(frozen=True)
class Chunk:
    record_id: str
    table: str
    patient_id: str
    text: str


def chunks_for(records: list[Record]) -> list[Chunk]:
    out = []
    for r in records:
        text = r.text
        if len(text) <= CHUNK_CHARS:
            out.append(Chunk(r.id, r.table, r.patient_id, text))
            continue
        head = f"{r.title}: "
        for i in range(0, len(text), CHUNK_CHARS - 100):  # 100-char overlap
            out.append(Chunk(r.id, r.table, r.patient_id, head + text[i : i + CHUNK_CHARS]))
    return out


def record_set_digest(records: list[Record]) -> str:
    h = hashlib.sha256()
    for d in sorted(r.digest for r in records):
        h.update(d.encode())
    return h.hexdigest()[:32]


def cache_key(patient_id: str, digest: str) -> str:
    return f"{CACHE_PREFIX}{uuid.UUID(patient_id)}:{digest}"


def _pack(vec: list[float]) -> str:
    return base64.b64encode(array.array("f", vec).tobytes()).decode()


def _unpack(s: str) -> list[float]:
    a = array.array("f")
    a.frombytes(base64.b64decode(s))
    return a.tolist()


def _norm(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


@dataclass
class PatientIndex:
    patient_id: str
    chunks: list[Chunk]
    vectors: list[list[float]] | None  # None = keyword-only (embedding unavailable)
    cached: bool = False

    @property
    def mode(self) -> str:
        return "hybrid" if self.vectors is not None else "keyword_only"


def build_index(
    patient_id: str, records: list[Record], embed: EmbedClient | None, kv: KV | None
) -> PatientIndex:
    """Index ONE patient's effective records. `records` must come from load_effective_records
    for this same patient; any foreign row is refused."""
    pid = str(uuid.UUID(patient_id))
    if any(r.patient_id != pid for r in records):
        raise ValueError("record of another patient")  # never reached via records.py
    chunks = chunks_for(records)
    valid = {(r.id, r.table) for r in records}
    key = cache_key(pid, record_set_digest(records))
    if kv is not None:
        try:
            raw = kv.get(key)
        except Exception:  # noqa: BLE001 - Valkey down: rebuild (ephemeral cache only)
            raw = None
        if raw:
            idx = _load_cached(raw, pid, valid, chunks)
            if idx is not None:
                return idx
    vectors = None
    if embed is not None and chunks:
        try:
            vectors = [_norm(v) for v in embed.embed([c.text for c in chunks])]
        except ModelUnavailable:
            vectors = None
    if vectors is not None and kv is not None:
        value = {
            "patient_id": pid,
            "chunks": [
                {
                    "record_id": c.record_id,
                    "table": c.table,
                    "patient_id": c.patient_id,
                    "text": c.text,
                    "vec": _pack(v),
                }
                for c, v in zip(chunks, vectors, strict=True)
            ],
        }
        try:
            kv.set(key, json.dumps(value), ex=CACHE_TTL_S)
        except Exception:  # noqa: BLE001, S110 - cache write failure only costs a re-embed
            pass
    return PatientIndex(pid, chunks, vectors)


def _load_cached(
    raw: bytes | str, pid: str, valid: set[tuple[str, str]], expected: list[Chunk]
) -> PatientIndex | None:
    try:
        value = json.loads(raw)
        if value.get("patient_id") != pid:
            return None
        chunks, vecs = [], []
        for c in value["chunks"]:
            if c["patient_id"] != pid or (c["record_id"], c["table"]) not in valid:
                return None  # foreign or no-longer-effective record: discard the whole entry
            chunks.append(Chunk(c["record_id"], c["table"], pid, c["text"]))
            vecs.append(_unpack(c["vec"]))
    except (ValueError, KeyError, TypeError):
        return None
    if chunks != expected:  # text must equal what SQL renders now
        return None
    return PatientIndex(pid, chunks, vecs, cached=True)


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def bm25(query: str, docs: list[str], k1: float = 1.2, b: float = 0.75) -> list[float]:
    q = set(tokens(query))
    toks = [tokens(d) for d in docs]
    n = len(docs) or 1
    avg = sum(len(t) for t in toks) / n or 1.0
    df = Counter(w for t in toks for w in set(t))
    scores = []
    for t in toks:
        tf = Counter(t)
        s = 0.0
        for w in q:
            if w in tf:
                idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(t) / avg))
        scores.append(s)
    return scores


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


def search(
    index: PatientIndex,
    query: str,
    embed: EmbedClient | None,
    rerank: RerankClient | None,
    k: int = 10,
    candidates: int = 24,
) -> tuple[list[Hit], str]:
    """Hybrid (BM25 + cosine, reciprocal-rank fusion) -> rerank. Returns (hits, mode)."""
    chunks = index.chunks
    if not chunks:
        return [], index.mode
    kw = bm25(query, [c.text for c in chunks])
    ranks: dict[int, float] = {}
    for rank, i in enumerate(sorted(range(len(chunks)), key=lambda i: -kw[i])):
        if kw[i] > 0:
            ranks[i] = ranks.get(i, 0.0) + 1 / (60 + rank)
    mode = index.mode
    if index.vectors is not None and embed is not None:
        try:
            qv = _norm(embed.embed([query])[0])
            cos = [sum(a * b for a, b in zip(qv, v, strict=True)) for v in index.vectors]
            for rank, i in enumerate(sorted(range(len(chunks)), key=lambda i: -cos[i])):
                ranks[i] = ranks.get(i, 0.0) + 1 / (60 + rank)
        except ModelUnavailable:
            mode = "keyword_only"
    if not ranks:  # nothing matched by keyword and no vectors: take the most recent chunks
        ranks = {i: 0.0 for i in range(max(0, len(chunks) - candidates), len(chunks))}
    cand = sorted(ranks, key=lambda i: -ranks[i])[:candidates]
    scores = {i: ranks[i] for i in cand}
    if rerank is not None:
        try:
            rs = rerank.rerank(query, [chunks[i].text for i in cand])
            scores = dict(zip(cand, rs, strict=True))
        except ModelUnavailable:
            mode = "keyword_only" if mode == "keyword_only" else "hybrid_no_rerank"
    best = sorted(cand, key=lambda i: -scores[i])[:k]
    return [Hit(chunks[i], scores[i]) for i in best], mode
