"""Unit tests for non-parametric bootstrap confidence intervals."""

from __future__ import annotations

import numpy as np
import pytest

from perp_bench.analytics.bootstrap import bootstrap_ci


def test_bootstrap_deterministic_and_covers_true_mean() -> None:
    rng = np.random.default_rng(123)
    samples = rng.normal(loc=10.0, scale=1.5, size=200)

    res1 = bootstrap_ci(samples, stat_fn=np.mean, n_resamples=2000, seed=42)
    res2 = bootstrap_ci(samples, stat_fn=np.mean, n_resamples=2000, seed=42)

    assert res1 == res2
    assert res1.n_obs == 200
    assert res1.ci_low < res1.estimate < res1.ci_high
    assert res1.ci_low <= 10.0 <= res1.ci_high


def test_bootstrap_edge_cases() -> None:
    single = bootstrap_ci([5.25], n_resamples=500, seed=42)
    assert single.estimate == pytest.approx(5.25)
    assert single.ci_low == pytest.approx(5.25)
    assert single.ci_high == pytest.approx(5.25)
    assert single.std_error == pytest.approx(0.0)

    const = bootstrap_ci([3.0, 3.0, 3.0, 3.0], n_resamples=500, seed=42)
    assert const.ci_low == pytest.approx(3.0)
    assert const.ci_high == pytest.approx(3.0)

    with pytest.raises(ValueError, match="empty"):
        bootstrap_ci([np.nan, np.nan])
