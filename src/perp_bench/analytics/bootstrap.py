"""Non-parametric bootstrap confidence intervals using SciPy."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike
from scipy.stats import bootstrap


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    """Point estimate and non-parametric bootstrap confidence interval."""

    estimate: float
    std_error: float
    ci_low: float
    ci_high: float
    n_obs: int


def bootstrap_ci(
    values: ArrayLike,
    *,
    stat_fn: Callable[[np.ndarray], float] = np.mean,
    n_resamples: int = 5000,
    confidence_level: float = 0.95,
    seed: int = 42,
) -> BootstrapResult:
    """Compute a deterministic bootstrap confidence interval around ``stat_fn``.

    Handles empty, single-observation, and zero-variance inputs gracefully.
    """
    arr = np.asarray(values, dtype=float)
    arr = arr[~np.isnan(arr)]
    n_obs = int(arr.size)

    if n_obs == 0:
        raise ValueError("Cannot compute bootstrap CI on empty array")

    estimate = float(stat_fn(arr))
    if n_obs == 1 or np.allclose(arr, arr[0]):
        return BootstrapResult(
            estimate=estimate,
            std_error=0.0,
            ci_low=estimate,
            ci_high=estimate,
            n_obs=n_obs,
        )

    rng = np.random.default_rng(seed)

    def _vectorized_stat(data: np.ndarray, axis: int = -1) -> np.ndarray:
        if stat_fn is np.mean:
            return np.mean(data, axis=axis)
        if stat_fn is np.median:
            return np.median(data, axis=axis)
        return np.apply_along_axis(stat_fn, axis, data)

    res = bootstrap(
        data=(arr,),
        statistic=_vectorized_stat,
        n_resamples=n_resamples,
        confidence_level=confidence_level,
        method="percentile",
        random_state=rng,
    )

    ci_low = float(res.confidence_interval.low)
    ci_high = float(res.confidence_interval.high)
    std_err = float(res.standard_error)

    if np.isnan(ci_low) or np.isnan(ci_high):
        ci_low = estimate
        ci_high = estimate
    if np.isnan(std_err):
        std_err = 0.0

    return BootstrapResult(
        estimate=estimate,
        std_error=std_err,
        ci_low=ci_low,
        ci_high=ci_high,
        n_obs=n_obs,
    )
