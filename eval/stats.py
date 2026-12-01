"""Interval estimates for eval reports (metrics-spec §1, ADR 0012).

- Proportions: Wilson score interval (metrics-spec §1) AND a percentile bootstrap (owner request).
- Percentiles, means, maxima: percentile bootstrap.

Bootstraps are seeded, so the same data always gives the same interval.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence

Z95 = 1.959963984540054
N_BOOT = 2000
SEED = 20261201


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile, q in [0, 100]."""
    if not values:
        raise ValueError("percentile of no values")
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def bootstrap_ci(
    values: Sequence[float],
    stat: Callable[[Sequence[float]], float],
    n_boot: int = N_BOOT,
    seed: int = SEED,
    alpha: float = 0.05,
) -> tuple[float, float]:
    if not values:
        raise ValueError("bootstrap of no values")
    rng = random.Random(seed)  # noqa: S311 - statistical resampling, not cryptography
    n = len(values)
    stats = sorted(stat([values[rng.randrange(n)] for _ in range(n)]) for _ in range(n_boot))
    return (percentile(stats, 100 * alpha / 2), percentile(stats, 100 * (1 - alpha / 2)))


def paired_bootstrap_diff(
    a: Sequence[float],
    b: Sequence[float],
    stat: Callable[[Sequence[float]], float] = mean,
    n_boot: int = N_BOOT,
    seed: int = SEED,
) -> tuple[float, float]:
    """95 % interval of stat(a) - stat(b) over paired resamples (M-23)."""
    if len(a) != len(b) or not a:
        raise ValueError("paired bootstrap needs equal, non-empty samples")
    rng = random.Random(seed)  # noqa: S311 - statistical resampling, not cryptography
    n = len(a)
    diffs = []
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        diffs.append(stat([a[i] for i in idx]) - stat([b[i] for i in idx]))
    diffs.sort()
    return (percentile(diffs, 2.5), percentile(diffs, 97.5))
