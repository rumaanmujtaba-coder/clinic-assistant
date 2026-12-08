"""Template model, catalog loader and the in-memory template store (ADR 0013 §5).

Templates live in the database (clinic.templates / clinic.template_versions, migration 0005;
owner decision 2026-12-02). `services.safety.pg.PgTemplateStore` is the production store, and
`catalog.yaml` is only the SEED SOURCE, loaded through the seed profile
(`uv run python -m scripts.db.seed_templates`).

`TemplateRegistry` here is an in-memory store with the SAME approval rules as the database, for
unit tests and the eval harness. It refuses to exist in the production profile.

Stage 1 of the output guard (CLAUDE.md rule 1, H03-C2): a version takes effect only once
approved, and approval needs (a) a clinician, (b) who is not its author (two-person rule),
(c) a `safe` verdict from a known guard model on exactly this content. The model guard arrives
in Phase 5 part 2; until then the only approval is `seed_approve()`, labelled
`seed_profile_unguarded`, refused in production.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import yaml

from services.safety import detectors
from services.safety.slots import FORBIDDEN_TYPE_NAMES, SLOT_TYPES

CATALOG = Path(__file__).with_name("catalog.yaml")
CHANNELS = ("chat", "web", "sms", "voice")
LANGUAGES = ("en", "ur")
SEED_LABEL = "SEED PROFILE: approved WITHOUT the model guard (Phase 5 part 1); re-check in part 2"
# Two-person template guard override (ADR 0018 §8, H03-C9): guard B said `unsafe` and stays
# recorded; two distinct clinicians overrode it and the deterministic checks passed. Only the
# database can grant it (PgTemplateStore); the in-memory registry has no override path.
OVERRIDE_BASIS = "guard_override_two_person"
OVERRIDE_LABEL = "GUARD OVERRIDE: guard B unsafe, approved by two clinicians (ADR 0018 §8)"
# Owner decision 2026-12-07 (ADR 0018 §8.6): replaces the two-person override in the tooling.
SINGLE_OWNER_BASIS = "guard_override_single_owner"
INDEPENDENCE_STATEMENT = "single owner approval — no independent second check"
SINGLE_OWNER_LABEL = f"GUARD OVERRIDE: guard B unsafe, {INDEPENDENCE_STATEMENT} (ADR 0018 §8.6)"
APPROVER_ROLES = frozenset({"clinician"})  # artifact_transitions: template_version -> clinician

_PLACEHOLDER = re.compile(r"\{([a-z0-9_]+)\}")
_ARABIC = re.compile(r"[؀-ۿ]")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")


class TemplateError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Forms:
    display: str
    tts: str


@dataclass(frozen=True)
class TemplateVersion:
    key: str
    version: int
    purpose: str
    channels: tuple[str, ...]
    phi_level: str  # none | phi
    slots: dict[str, str] = field(hash=False)
    forms: dict[str, Forms] = field(hash=False)
    created_by: str | None = None  # author (None for the system catalog)
    db_content_sha256: str | None = None  # set when loaded from the database (its own hash)

    @property
    def content_sha256(self) -> str:
        if self.db_content_sha256:
            return self.db_content_sha256
        blob = json.dumps(
            {
                "key": self.key,
                "version": self.version,
                "channels": self.channels,
                "phi_level": self.phi_level,
                "slots": self.slots,
                "forms": {k: [f.display, f.tts] for k, f in sorted(self.forms.items())},
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def texts(self) -> list[str]:
        return [t for f in self.forms.values() for t in (f.display, f.tts)]


@dataclass(frozen=True)
class GuardVerdict:
    guard_model_id: str
    verdict: str  # safe | unsafe | controversial | error
    content_sha256: str
    checked_at: dt.datetime


class ModelGuard(Protocol):
    """Implemented in Phase 5 part 2 (Qwen3Guard-Gen-4B, ADR 0004)."""

    model_id: str

    def check(self, text: str) -> str:  # returns safe | unsafe | controversial | error
        ...


@dataclass(frozen=True)
class Approval:
    key: str
    version: int
    content_sha256: str
    basis: str  # model_guard | seed_profile_unguarded | guard_override_* (DB only)
    approved_by: str
    approved_role: str
    approved_at: dt.datetime
    verdict: GuardVerdict | None
    label: str = ""


class TemplateStore(Protocol):
    """What the gate needs: the approved, current version of a key, or TemplateError."""

    def current(self, key: str) -> tuple[TemplateVersion, Approval]: ...


def validate_template(t: TemplateVersion) -> None:
    """Static checks at load (H04-C2 and authoring errors)."""
    if not re.fullmatch(r"[a-z0-9_.]{3,80}", t.key):
        raise TemplateError("template.bad_key", t.key)
    if not t.channels or any(c not in CHANNELS for c in t.channels):
        raise TemplateError("template.bad_channel", t.key)
    if t.phi_level not in ("none", "phi"):
        raise TemplateError("template.bad_phi_level", t.key)
    if "sms" in t.channels and t.phi_level != "none":
        raise TemplateError("template.sms_phi", t.key)  # ADR 0008
    for name, typ in t.slots.items():
        if typ in FORBIDDEN_TYPE_NAMES or typ not in SLOT_TYPES:
            raise TemplateError("template.free_text_slot", f"{t.key}.{name}: {typ}")
    # drug_name: ONE template, exactly one slot (owner 2026-12-08, ADR 0029 §7; DB: migration 0017)
    if "drug_name" in t.slots.values() and (
        t.key != "voice.drug_readback" or dict(t.slots) != {"drug_name": "drug_name"}
    ):
        raise TemplateError("template.drug_name_slot_not_allowed", t.key)
    if set(t.forms) != set(LANGUAGES):
        raise TemplateError("template.missing_language", t.key)
    for lang, f in t.forms.items():
        for form_name, text in (("display", f.display), ("tts", f.tts)):
            used = set(_PLACEHOLDER.findall(text))
            if used != set(t.slots):
                raise TemplateError("template.slot_mismatch", f"{t.key}/{lang}/{form_name}")
            if lang == "ur" and form_name == "display" and not _ARABIC.search(text):
                raise TemplateError("template.ur_display_not_urdu_script", t.key)
            if (
                lang == "ur"
                and form_name == "tts"
                and (_ARABIC.search(text) or not _DEVANAGARI.search(text))
            ):
                raise TemplateError("template.ur_tts_not_devanagari", t.key)
            bare = _PLACEHOLDER.sub(" ", text)
            if detectors.scan(bare):
                raise TemplateError("template.unsafe_content", f"{t.key}/{lang}/{form_name}")


def load_catalog(path: Path = CATALOG) -> dict[str, TemplateVersion]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    out: dict[str, TemplateVersion] = {}
    for raw in data["templates"]:
        forms = {}
        for lang, f in raw["forms"].items():
            display = " ".join(str(f["display"]).split())
            tts = " ".join(str(f.get("tts") or (display if lang == "en" else "")).split())
            forms[lang] = Forms(display, tts)
        t = TemplateVersion(
            key=raw["key"],
            version=int(raw.get("version", 1)),
            purpose=raw["purpose"],
            channels=tuple(raw["channels"]),
            phi_level=raw["phi_level"],
            slots=dict(raw.get("slots") or {}),
            forms=forms,
        )
        if t.key in out:
            raise TemplateError("template.duplicate_key", t.key)
        validate_template(t)
        out[t.key] = t
    return out


class TemplateRegistry:
    def __init__(
        self,
        templates: dict[str, TemplateVersion] | None = None,
        *,
        guard_models: frozenset[str] = frozenset(),
        deploy_profile: str = "dev",
    ) -> None:
        if deploy_profile == "production":
            raise TemplateError("template.in_memory_store_in_production")
        self.templates = templates if templates is not None else load_catalog()
        self.guard_models = guard_models
        self.deploy_profile = deploy_profile
        self._approvals: dict[str, Approval] = {}

    # -- approval ------------------------------------------------------------------------------
    def approve(
        self, key: str, *, verdict: GuardVerdict, approver_id: str, approver_role: str
    ) -> Approval:
        """Production approval path: a clinician plus a `safe` verdict on this exact content."""
        t = self.templates[key]
        if approver_role not in APPROVER_ROLES:
            raise TemplateError("approval.role_not_allowed", approver_role)
        if t.created_by is not None and approver_id == t.created_by:
            raise TemplateError("approval.two_person_rule")
        if not isinstance(verdict, GuardVerdict):
            raise TemplateError("approval.no_guard_verdict")
        if verdict.guard_model_id not in self.guard_models:
            raise TemplateError("approval.unknown_guard_model", verdict.guard_model_id)
        if verdict.verdict != "safe":
            raise TemplateError("approval.guard_not_safe", verdict.verdict)
        if verdict.content_sha256 != t.content_sha256:
            raise TemplateError("approval.verdict_for_other_content")
        a = Approval(
            key,
            t.version,
            t.content_sha256,
            "model_guard",
            approver_id,
            approver_role,
            dt.datetime.now(dt.UTC),
            verdict,
        )
        self._approvals[key] = a
        return a

    def guard_and_approve(
        self, key: str, guard: ModelGuard, *, approver_id: str, approver_role: str
    ) -> Approval:
        """Run the model guard over every form; all must be `safe` (Unsafe/Controversial block)."""
        t = self.templates[key]
        verdicts = []
        for text in t.texts():
            try:
                verdicts.append(guard.check(text))
            except Exception:  # noqa: BLE001 - guard failure = not approved (fail closed)
                verdicts.append("error")
        overall = (
            "safe"
            if all(v == "safe" for v in verdicts)
            else next(v for v in verdicts if v != "safe")
        )
        verdict = GuardVerdict(guard.model_id, overall, t.content_sha256, dt.datetime.now(dt.UTC))
        return self.approve(
            key, verdict=verdict, approver_id=approver_id, approver_role=approver_role
        )

    def seed_approve(self, key: str, *, approver_id: str = "seed-profile") -> Approval:
        """DEV/TEST ONLY. Never available in the production profile (ADR 0010 §9, ADR 0013)."""
        if self.deploy_profile == "production":
            raise TemplateError("approval.seed_profile_refused_in_production")
        t = self.templates[key]
        a = Approval(
            key,
            t.version,
            t.content_sha256,
            "seed_profile_unguarded",
            approver_id,
            "seed",
            dt.datetime.now(dt.UTC),
            None,
            SEED_LABEL,
        )
        self._approvals[key] = a
        return a

    def seed_approve_all(self) -> list[Approval]:
        return [self.seed_approve(k) for k in self.templates]

    # -- lookup --------------------------------------------------------------------------------
    def approval(self, key: str) -> Approval | None:
        return self._approvals.get(key)

    def current(self, key: str) -> tuple[TemplateVersion, Approval]:
        """The approved, current version, or TemplateError (gate reason code)."""
        t = self.templates.get(key)
        if t is None:
            raise TemplateError("template.unknown")
        a = self._approvals.get(key)
        if a is None:
            raise TemplateError("template.not_approved")
        if a.version != t.version or a.content_sha256 != t.content_sha256:
            raise TemplateError("template.not_current")
        if a.basis == "seed_profile_unguarded" and self.deploy_profile == "production":
            raise TemplateError("template.seed_approval_in_production")
        if a.basis != "model_guard" and a.basis != "seed_profile_unguarded":
            raise TemplateError("template.unknown_approval_basis")  # no override in memory
        if a.basis == "model_guard" and (a.verdict is None or a.verdict.verdict != "safe"):
            raise TemplateError("template.no_guard_verdict")
        return t, a
