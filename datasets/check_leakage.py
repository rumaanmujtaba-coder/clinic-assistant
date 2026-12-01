"""Leakage and integrity check over every dataset (metrics-spec §1). Exit 1 on any leak.

uv run python -m datasets.check_leakage
"""

from __future__ import annotations

from datasets.tools.__main__ import check

if __name__ == "__main__":
    raise SystemExit(check([]))
