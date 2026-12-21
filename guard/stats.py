"""Fixed-readout arithmetic. Only display values and the chi-square tail use floats."""
from fractions import Fraction
from math import erfc, sqrt

SRM_CUTOFF = 0.001
TOLERANCE = {"revenue_d0_d7": 1, "retention_d7": Fraction(1, 10000)}


def allocation(control, treatment):
    total = control + treatment
    result = dict(C=control, T=treatment, expected_each=total / 2, df=1, p_cutoff=SRM_CUTOFF,
                  chi_square=None, p=None, reason=None)
    if total < 10:
        result["reason"] = "TOO_SMALL"
    else:
        chi = (treatment - control) ** 2 / total
        p = erfc(sqrt(chi / 2))
        result.update(chi_square=chi, p=p, reason="SRM" if p < SRM_CUTOFF else None)
    return result


def compare(metric, claimed, observed):
    if abs(claimed - observed) > TOLERANCE[metric]:
        return "METRIC_MISMATCH"


def interval(delta, variance, limit):
    if variance is None or variance <= 0:
        return None, "UNCERTAIN"
    # Compare squared distances exactly, including at either touching boundary.
    radius_squared = Fraction(196, 100) ** 2 * variance
    radius = sqrt(radius_squared)
    bounds = [float(delta) - radius, float(delta) + radius]
    gap = delta - limit
    if gap ** 2 <= radius_squared:
        return bounds, "UNCERTAIN"
    return bounds, "HARM" if gap < 0 else None


def moments(values):
    n, total = len(values), sum(values)
    squares = sum(x * x for x in values)
    mean = Fraction(total, n) if n else None
    var = Fraction(n * squares - total ** 2, n * (n - 1)) if n > 1 else None
    return dict(numerator=total, denominator=n, sum_squares=squares,
                mean=float(mean) if n else None, variance=float(var) if var is not None else None), var


def difference(arms):
    if all(arms[k]["denominator"] for k in "CT"):
        c, t = (Fraction(arms[k]["numerator"], arms[k]["denominator"]) for k in "CT")
        return t - c


def endpoint(control, treatment, limit, *, suppression=None):
    """Compute descriptive statistics even when policy withholds inference."""
    c, vc = moments(control)
    t, vt = moments(treatment)
    arms = {"C": c, "T": t}
    delta = difference(arms)
    variance = None
    if vc is not None and vt is not None:
        variance = vc / len(control) + vt / len(treatment)
    if suppression:
        bounds = None
        reason = "TOO_SMALL" if suppression == "TOO_SMALL" else "UNCERTAIN"
    else:
        bounds, reason = interval(delta, variance, limit)
        if bounds is None:
            suppression = "NO_VARIANCE"
    return dict(**arms, delta=float(delta) if delta is not None else None,
                ci95=bounds, threshold=float(limit), reason=reason, suppression=suppression), reason
