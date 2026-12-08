"""Every third-party package imported by services/ is a RUNTIME dependency (pyproject
[project].dependencies), not only a dev one. The backend image installs `--no-dev`; on
2026-12-08 the merged Q&A code imported httpx (dev-only) and the backend failed to start."""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# import name -> distribution name, where they differ
DIST = {"yaml": "pyyaml", "argon2": "argon2-cffi", "pydantic_settings": "pydantic-settings"}
# imported only inside optional/operator code paths that the services never load at runtime
OPTIONAL = {
    "huggingface_hub",
    "numpy",
    "torch",
    "transformers",
    "soundfile",
    "kokoro",
    "silero_vad",
}  # silero_vad: lazy import, ASR image only (services/voice/vad.py)
# installed with a runtime dependency (pydantic: fastapi / pydantic-settings)
TRANSITIVE = {"pydantic", "starlette", "anyio"}


def _runtime_dists() -> set[str]:
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    return {re.split(r"[\[<>=~ ;]", d, maxsplit=1)[0].lower() for d in deps}


def _top_imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.add(node.module.split(".")[0])
    return out


def test_services_import_only_runtime_dependencies() -> None:
    runtime = _runtime_dists()
    local = {"services", "datasets", "eval", "scripts", "__future__"}
    missing = {}
    for path in (ROOT / "services").rglob("*.py"):
        if "speech" in path.parts and path.name.endswith("_server.py"):
            continue  # own speech images (deploy/speech), separate dependency set
        for name in (
            _top_imports(path) - local - set(sys.stdlib_module_names) - OPTIONAL - TRANSITIVE
        ):
            if DIST.get(name, name).replace("_", "-").lower() not in runtime:
                missing.setdefault(name, []).append(str(path.relative_to(ROOT)))
    assert not missing, missing
