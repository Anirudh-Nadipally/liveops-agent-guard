from fractions import Fraction as F
import math

import pytest

from guard.stats import allocation, interval, compare, endpoint


def test_pearson_split():
    check = allocation(450, 550)
    assert check["chi_square"] == 10
    assert check["p"] == pytest.approx(0.001565402258)
    assert check["reason"] is None
    assert allocation(447, 553)["reason"] == "SRM"
    assert allocation(0, 9)["reason"] == "TOO_SMALL"
    assert allocation(0, 10)["p"] is not None


def test_unbiased_variance_and_incomplete_interval():
    data, reason = endpoint([7, 9], [40, 0], 0)
    assert data["T"] == dict(numerator=40, denominator=2, sum_squares=1600, mean=20, variance=800)
    assert data["delta"] == 12
    assert data["ci95"] == pytest.approx([12 - 1.96 * math.sqrt(401), 12 + 1.96 * math.sqrt(401)])
    assert reason == "UNCERTAIN"
    for c in ([1], [1, 1]):
        data, reason = endpoint(c, [2, 2], 0)
        assert data["ci95"] is None and reason == "UNCERTAIN"


@pytest.mark.parametrize("limit", [F(0), F(-1, 100)])
def test_touching_either_ci_boundary(limit):
    radius = F(196, 10000)
    variance = F(1, 10000)
    tiny = F(1, 10**20)
    assert interval(limit + radius, variance, limit)[1] == "UNCERTAIN"
    assert interval(limit - radius, variance, limit)[1] == "UNCERTAIN"
    assert interval(limit + radius + tiny, variance, limit)[1] is None
    assert interval(limit - radius - tiny, variance, limit)[1] == "HARM"


@pytest.mark.parametrize("metric,tolerance", [("revenue_d0_d7", 1), ("retention_d7", F(1,10000))])
def test_strict_metric_tolerance(metric, tolerance):
    for sign in (-1, 1):
        assert compare(metric, F(1,3) + sign * tolerance, F(1,3)) is None
        assert compare(metric, F(1,3) + sign * (tolerance + F(1,10**20)), F(1,3)) == "METRIC_MISMATCH"
