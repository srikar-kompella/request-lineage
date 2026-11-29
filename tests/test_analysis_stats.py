"""Wilson intervals against published values, and the order statistics used by the analysis."""
import math
import random

import pytest

from analysis import stats as S


@pytest.mark.parametrize("k,n,lo,hi", [
    (1, 10, 0.0179, 0.4042),      # Newcombe (1998), Statistics in Medicine 17, table I
    (81, 263, 0.2553, 0.3662),    # standard worked example of the Wilson score interval
    (0, 10, 0.0, 0.2775),
    (5, 10, 0.2366, 0.7634),
    (10, 10, 0.7225, 1.0),
])
def test_wilson_known_values(k, n, lo, hi):
    a, b = S.wilson(k, n)
    assert a == pytest.approx(lo, abs=5e-5) and b == pytest.approx(hi, abs=5e-5)


def test_wilson_edges():
    assert S.wilson(0, 0) == (None, None)
    assert S.wilson(0, 7)[0] == 0.0 and S.wilson(7, 7)[1] == 1.0
    with pytest.raises(ValueError):
        S.wilson(3, 2)


def test_wilson_closed_form_agrees():
    z = S.Z95
    for n in range(1, 60):
        for k in range(0, n + 1):
            root = z * math.sqrt(z * z + 4 * k * (n - k) / n)
            lo = (2 * k + z * z - root) / (2 * (n + z * z))
            hi = (2 * k + z * z + root) / (2 * (n + z * z))
            a, b = S.wilson(k, n)
            assert a == pytest.approx(max(lo, 0.0), abs=1e-12) and b == pytest.approx(min(hi, 1.0), abs=1e-12)


def test_median_and_p99_nearest_rank():
    assert S.median([3, 1, 2]) == 2 and S.median([4, 1, 3, 2]) == 2.5
    assert S.p99(list(range(1, 101))) == 99          # ceil(0.99 * 100) = 99th smallest
    assert S.p99(list(range(1, 201))) == 198
    assert S.p99([5]) == 5 and S.p99([]) is None
    rng = random.Random(7)
    for n in range(1, 400):
        xs = [rng.random() for _ in range(n)]
        assert S.p99(xs) == sorted(xs)[math.ceil(99 * n / 100) - 1]


def test_finite_drops_blanks_and_nan():
    assert S.finite(["", None, "1.5", float("nan"), float("inf"), 2]) == [1.5, 2.0]
    assert S.mean(["", "1", "3"]) == 2.0 and S.mean([]) is None


def test_fmt():
    assert S.fmt(None) == "" and S.fmt(True) == "1" and S.fmt(3) == "3" and S.fmt(0.5) == "0.500000"
    with pytest.raises(ValueError):
        S.fmt(float("nan"))
