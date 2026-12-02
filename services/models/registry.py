"""Served models: name -> repo id + manifest-pinned revision (ADR 0003, ADR 0015).

Plain constants, no YAML at runtime. tests/serving/test_serving_config.py checks that these equal
deploy/models/manifest.yaml (status selected) and the compose commands.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ServedModel:
    service: str  # compose service / container suffix
    served_name: str  # --served-model-name
    repo_id: str
    revision: str  # 40-char pin from the manifest

    @property
    def model_id(self) -> str:
        return f"{self.repo_id}@{self.revision}"

    def base_url(self) -> str:
        # Inside clinic-internal: http://clinic-<service>:8000. From the host: the gateway port.
        env = f"CLINIC_{self.service.upper()}_URL"
        return os.environ.get(env, f"http://clinic-{self.service}:8000")


LLM = ServedModel(
    "llm",
    "clinic-llm",
    "Qwen/Qwen3-4B-Instruct-2507-FP8",
    "8591804019c8b22094c3b5b4454e0edc05dffc98",  # public Hub revision  # pragma: allowlist secret
)
GUARD = ServedModel(
    "guard",
    "clinic-guard",
    "Qwen/Qwen3Guard-Gen-4B",
    "6ec42827da0c1ff11e7a49dc269d2e810d27e108",  # public Hub revision  # pragma: allowlist secret
)
SERVED = {m.service: m for m in (LLM, GUARD)}
