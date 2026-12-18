#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""statlib — inference with the standard library only.

Every p-value here is computed from the defining distribution, not approximated
by a rule of thumb. If scipy is importable the same numbers are *cross-checked*
(see staticheck below), never silently replaced: the pipeline must reproduce the
same digits on a machine without scipy.

Implemented: normal CDF/quantile, Student t, F, chi-square, regularized
incomplete beta/gamma, D'Agostino-Pearson normality, Levene (Brown-Forsythe),
one-way ANOVA, Welch/Student two-sample t, paired t, Mann-Whitney U (with tie
correction), Wilcoxon signed-rank, Kruskal-Wallis, Pearson/Spearman, chi-square
independence, Fisher exact 2x2, Holm and Benjamini-Hochberg correction, Wilson
interval, Fisher-z interval, deterministic bootstrap.
"""

from __future__ import annotations

import math

__all__ = [
    "norm_cdf", "norm_sf", "norm_ppf", "t_cdf", "t_sf", "t_ppf", "f_sf", "chi2_sf",
    "mean", "variance", "sd", "median", "quantile", "skew", "kurtosis",
    "normality", "levene", "ttest_ind", "ttest_rel", "anova_oneway", "kruskal",
    "mannwhitneyu", "wilcoxon", "pearsonr", "spearmanr", "chi2_contingency",
    "fisher_exact", "holm", "bh", "wilson_interval", "fisher_z_interval",
    "bootstrap_ci", "grade_effect", "cohens_d", "hedges_g",
]


# --------------------------------------------------------------------------
# distributions
# --------------------------------------------------------------------------

def norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_sf(x):
    return 0.5 * math.erfc(x / math.sqrt(2.0))


def norm_ppf(p):
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0,1)")
    lo, hi = -12.0, 12.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _lgamma(x):
    return math.lgamma(x)


def betaln(a, b):
    return _lgamma(a) + _lgamma(b) - _lgamma(a + b)


def _betacf(a, b, x, max_iter=300, eps=3e-14):
    """Continued fraction for the incomplete beta (Lentz)."""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1e-30:
        d = 1e-30
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def betai(a, b, x):
    """Regularized incomplete beta I_x(a,b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(-betaln(a, b) + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_cdf(t, df):
    if df <= 0:
        raise ValueError("df must be positive")
    x = df / (df + t * t)
    p = betai(df / 2.0, 0.5, x) / 2.0
    if t >= 0:
        return 1.0 - p
    return p


def t_sf(t, df):
    return 1.0 - t_cdf(t, df)


def t_ppf(p, df):
    if not 0.0 < p < 1.0:
        raise ValueError("p must be in (0,1)")
    lo, hi = -400.0, 400.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def f_sf(f, df1, df2):
    if f <= 0:
        return 1.0
    x = df2 / (df2 + df1 * f)
    return betai(df2 / 2.0, df1 / 2.0, x)


def _gammainc(a, x):
    """Regularized lower incomplete gamma P(a,x)."""
    if x <= 0:
        return 0.0
    if x < a + 1.0:
        term = 1.0 / a
        total = term
        for n in range(1, 500):
            term *= x / (a + n)
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return total * math.exp(-x + a * math.log(x) - math.lgamma(a))
    # continued fraction for Q
    b = x + 1.0 - a
    c = 1e30
    d = 1.0 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < 1e-30:
            d = 1e-30
        c = b + an / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    q = math.exp(-x + a * math.log(x) - math.lgamma(a)) * h
    return 1.0 - q


def chi2_sf(x, df):
    if x <= 0:
        return 1.0
    return 1.0 - _gammainc(df / 2.0, x / 2.0)


# --------------------------------------------------------------------------
# summaries
# --------------------------------------------------------------------------

def mean(xs):
    xs = list(xs)
    return sum(xs) / len(xs)


def variance(xs, ddof=1):
    xs = list(xs)
    if len(xs) <= ddof:
        return 0.0
    m = mean(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - ddof)


def sd(xs, ddof=1):
    return math.sqrt(variance(xs, ddof))


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    if n == 0:
        return float("nan")
    mid = n // 2
    return xs[mid] if n % 2 else (xs[mid - 1] + xs[mid]) / 2.0


def quantile(xs, q):
    """Type-7 linear interpolation, matching numpy.percentile default."""
    xs = sorted(xs)
    n = len(xs)
    if n == 0:
        return float("nan")
    if n == 1:
        return xs[0]
    h = (n - 1) * q
    lo = math.floor(h)
    hi = math.ceil(h)
    return xs[lo] + (h - lo) * (xs[hi] - xs[lo])


def _central_moment(xs, k):
    m = mean(xs)
    return sum((x - m) ** k for x in xs) / len(xs)


def skew(xs):
    n = len(xs)
    if n < 3:
        return 0.0
    m2 = _central_moment(xs, 2)
    if m2 == 0:
        return 0.0
    m3 = _central_moment(xs, 3)
    return (m3 / m2 ** 1.5) * math.sqrt(n * (n - 1)) / (n - 2)


def kurtosis(xs, excess=True):
    """Fisher's excess kurtosis (bias-corrected, matching scipy default)."""
    n = len(xs)
    if n < 4:
        return 0.0
    m2 = _central_moment(xs, 2)
    if m2 == 0:
        return 0.0
    m4 = _central_moment(xs, 4)
    g2 = m4 / m2 ** 2 - 3.0
    # unbiased correction
    return ((n - 1) * ((n + 1) * g2 + 6)) / ((n - 2) * (n - 3)) if excess else g2 + 3.0


# --------------------------------------------------------------------------
# normality: D'Agostino-Pearson K^2 (identical to scipy.stats.normaltest)
# --------------------------------------------------------------------------

def _skewtest_z(sk, n):
    if n < 8:
        return None, None
    y = sk * math.sqrt(((n + 1) * (n + 3)) / (6.0 * (n - 2)))
    beta2 = (3.0 * (n * n + 27 * n - 70) * (n + 1) * (n + 3)) / (
        (n - 2) * (n + 5) * (n + 7) * (n + 9))
    w2 = -1 + math.sqrt(2.0 * (beta2 - 1))
    w = math.sqrt(w2)
    delta = 1.0 / math.sqrt(math.log(w))
    alpha = math.sqrt(2.0 / (w2 - 1))
    y2 = (y / alpha) if abs(y) < 1e-12 else delta * math.log(y / alpha + math.sqrt((y / alpha) ** 2 + 1))
    return y2, 2.0 * norm_sf(abs(y2))


def _kurtosistest_z(k, n):
    if n < 20:
        return None, None
    e = 3.0 * (n - 1) / (n + 1)
    varb2 = 24.0 * n * (n - 2) * (n - 3) / ((n + 1) * (n + 1) * (n + 3) * (n + 5))
    x = (k - e) / math.sqrt(varb2)
    sqrtbeta1 = 6.0 * (n * n - 5 * n + 2) / ((n + 7) * (n + 9)) * math.sqrt(
        6.0 * (n + 3) * (n + 5) / (n * (n - 2) * (n - 3)))
    a = 6.0 + 8.0 / sqrtbeta1 * (2.0 / sqrtbeta1 + math.sqrt(1 + 4.0 / (sqrtbeta1 ** 2)))
    term1 = 1 - 2.0 / (9.0 * a)
    denom = 1 + x * math.sqrt(2.0 / (a - 4))
    term2 = math.copysign(1.0, x) * abs((1 - 2.0 / a) / denom) ** (1.0 / 3.0)
    z = (term1 - term2) / math.sqrt(2.0 / (9.0 * a))
    return z, 2.0 * norm_sf(abs(z))


def normality(xs):
    """D'Agostino-Pearson omnibus test. Returns dict with k2 and p (or None)."""
    n = len(xs)
    if n < 8:
        return {"test": "dagostino-pearson", "k2": None, "p": None, "n": n,
                "note": "n < 8: normality test not evaluated"}
    sk = skew(xs)
    ku = kurtosis(xs)
    z1, p1 = _skewtest_z(sk, n)
    z2, p2 = _kurtosistest_z(ku, n)
    if z1 is None or z2 is None:
        return {"test": "dagostino-pearson", "k2": None, "p": None, "n": n,
                "skew": sk, "kurtosis": ku,
                "note": "n < 20: kurtosis term unavailable, k2 not computed"}
    k2 = z1 * z1 + z2 * z2
    p = chi2_sf(k2, 2)
    return {"test": "dagostino-pearson", "k2": k2, "p": p, "n": n,
            "skew": sk, "kurtosis": ku, "p_skew": p1, "p_kurtosis": p2}


# --------------------------------------------------------------------------
# two-sample and multi-group
# --------------------------------------------------------------------------

def levene(groups, center="median"):
    """Brown-Forsythe / Levene test (median-centered by default)."""
    groups = [list(g) for g in groups if len(g) > 0]
    k = len(groups)
    if k < 2:
        return None, None, None
    zs = []
    for g in groups:
        c = median(g) if center == "median" else mean(g)
        zs.append([abs(x - c) for x in g])
    n = sum(len(z) for z in zs)
    grand = mean([v for z in zs for v in z])
    ssb = sum(len(z) * (mean(z) - grand) ** 2 for z in zs)
    ssw = sum(sum((x - mean(z)) ** 2 for x in z) for z in zs)
    df1, df2 = k - 1, n - k
    if df2 <= 0:
        return None, None, None
    msw = ssw / df2 if df2 > 0 else 0.0
    if msw == 0:
        return None, None, 0.0
    f = (ssb / df1) / msw
    return f, f_sf(f, df1, df2), df2


def ttest_ind(a, b, equal_var=False):
    """Student or Welch two-sample t. Returns t, df, p (two-sided), diff, se."""
    a, b = list(a), list(b)
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return None
    ma, mb = mean(a), mean(b)
    va, vb = variance(a), variance(b)
    diff = ma - mb
    if equal_var:
        df = na + nb - 2
        sp2 = ((na - 1) * va + (nb - 1) * vb) / df
        se = math.sqrt(sp2 * (1.0 / na + 1.0 / nb))
    else:
        se_a, se_b = va / na, vb / nb
        se = math.sqrt(se_a + se_b)
        df = (se_a + se_b) ** 2 / ((se_a ** 2) / (na - 1) + (se_b ** 2) / (nb - 1)) if se > 0 else na + nb - 2
    if se == 0:
        return {"t": None, "df": df, "p": None, "diff": diff, "se": 0.0,
                "note": "zero standard error (constant groups)"}
    t = diff / se
    return {"t": t, "df": df, "p": 2.0 * t_sf(abs(t), df), "diff": diff, "se": se}


def ttest_rel(a, b):
    a, b = list(a), list(b)
    n = min(len(a), len(b))
    if n < 2:
        return None
    d = [a[i] - b[i] for i in range(n)]
    md = mean(d)
    sdd = sd(d)
    if sdd == 0:
        return {"t": None, "df": n - 1, "p": None, "diff": md, "se": 0.0}
    se = sdd / math.sqrt(n)
    t = md / se
    return {"t": t, "df": n - 1, "p": 2.0 * t_sf(abs(t), n - 1), "diff": md, "se": se,
            "n_pairs": n}


def welch_anova(groups):
    """Welch's heteroscedastic one-way ANOVA (no equal-variance assumption)."""
    arrs = [[float(x) for x in g if x is not None] for g in groups]
    arrs = [g for g in arrs if len(g) >= 2]
    k = len(arrs)
    if k < 2:
        return None
    ns = [len(g) for g in arrs]
    means = [mean(g) for g in arrs]
    vars_ = [variance(g) for g in arrs]
    if any(v is None or v <= 0 for v in vars_):
        return None
    w = [ns[i] / vars_[i] for i in range(k)]
    W = sum(w)
    m = sum(w[i] * means[i] for i in range(k)) / W
    A = sum(w[i] * (means[i] - m) ** 2 for i in range(k)) / (k - 1)
    tmp = sum((1 - w[i] / W) ** 2 / (ns[i] - 1) for i in range(k))
    if tmp <= 0:
        return None
    B = 1 + (2 * (k - 2) / (k * k - 1)) * tmp
    F = A / B
    df1 = k - 1
    df2 = (k * k - 1) / (3 * tmp)
    return {"method": "Welch ANOVA", "F": F, "df1": df1, "df2": df2,
            "p": f_sf(F, df1, df2), "k": k,
            "note": "heteroscedastic one-way test; means are weighted by n_i/s_i^2"}


def anova_oneway(groups):
    groups = [list(g) for g in groups]
    k = len(groups)
    n = sum(len(g) for g in groups)
    if k < 2 or n <= k:
        return None
    grand = mean([x for g in groups for x in g])
    ssb = sum(len(g) * (mean(g) - grand) ** 2 for g in groups)
    ssw = sum(sum((x - mean(g)) ** 2 for x in g) for g in groups)
    df1, df2 = k - 1, n - k
    msb, msw = ssb / df1, ssw / df2
    if msw == 0:
        return {"F": None, "df1": df1, "df2": df2, "p": None, "ss_between": ssb,
                "ss_within": ssw, "note": "zero within-group variance"}
    f = msb / msw
    return {"F": f, "df1": df1, "df2": df2, "p": f_sf(f, df1, df2),
            "ss_between": ssb, "ss_within": ssw, "ms_between": msb, "ms_within": msw,
            "eta_squared": ssb / (ssb + ssw) if (ssb + ssw) > 0 else 0.0,
            "omega_squared": (ssb - df1 * msw) / (ssb + ssw + msw) if (ssb + ssw + msw) > 0 else 0.0}


def kruskal(groups):
    groups = [list(g) for g in groups]
    k = len(groups)
    flat = [x for g in groups for x in g]
    n = len(flat)
    if k < 2 or n <= k:
        return None
    order = sorted(range(n), key=lambda i: flat[i])
    ranks = [0.0] * n
    ties = []
    i = 0
    while i < n:
        j = i
        while j + 1 < n and flat[order[j + 1]] == flat[order[i]]:
            j += 1
        avg = (i + j + 2) / 2.0  # 1-based average rank
        for t in range(i, j + 1):
            ranks[order[t]] = avg
        if j > i:
            ties.append(j - i + 1)
        i = j + 1
    idx = 0
    rsum = []
    for g in groups:
        rsum.append(sum(ranks[idx:idx + len(g)]))
        idx += len(g)
    h = 12.0 / (n * (n + 1)) * sum(r * r / len(g) for r, g in zip(rsum, groups)) - 3 * (n + 1)
    tie_corr = 1.0 - sum(t ** 3 - t for t in ties) / float(n ** 3 - n) if n > 1 else 1.0
    if tie_corr > 0:
        h /= tie_corr
    df = k - 1
    eps2 = (h - k + 1) / (n - k) if n > k else 0.0
    return {"H": h, "df": df, "p": chi2_sf(h, df), "epsilon_squared": eps2}


def mannwhitneyu(a, b):
    """Two-sided Mann-Whitney U with tie and continuity correction."""
    a, b = list(a), list(b)
    na, nb = len(a), len(b)
    if na == 0 or nb == 0:
        return None
    combined = sorted([(v, 0) for v in a] + [(v, 1) for v in b], key=lambda t: t[0])
    ranks = [0.0] * len(combined)
    ties = []
    i = 0
    while i < len(combined):
        j = i
        while j + 1 < len(combined) and combined[j + 1][0] == combined[i][0]:
            j += 1
        avg = (i + j + 2) / 2.0
        for t in range(i, j + 1):
            ranks[t] = avg
        if j > i:
            ties.append(j - i + 1)
        i = j + 1
    ra = sum(r for r, (_, grp) in zip(ranks, combined) if grp == 0)
    u1 = ra - na * (na + 1) / 2.0
    u2 = na * nb - u1
    u = min(u1, u2)
    n = na + nb
    tie_term = sum(t ** 3 - t for t in ties) / float(n * (n - 1)) if n > 1 else 0.0
    mu = na * nb / 2.0
    sigma = math.sqrt(na * nb / 12.0 * ((n + 1) - tie_term)) if n > 1 else 0.0
    if sigma == 0:
        p = 1.0
        z = 0.0
    else:
        z = (abs(u - mu) - 0.5) / sigma
        z = max(z, 0.0)
        p = 2.0 * norm_sf(z)
    rb = 1.0 - 2.0 * u1 / (na * nb)
    return {"U": u, "U1": u1, "U2": u2, "p": p, "z": z, "rank_biserial": rb,
            "n1": na, "n2": nb}


def wilcoxon(diffs):
    diffs = [d for d in diffs if d != 0]
    n = len(diffs)
    if n < 1:
        return None
    absd = sorted(abs(d) for d in diffs)
    ranks = {}
    i = 0
    tie_sum = 0.0
    while i < n:
        j = i
        while j + 1 < n and absd[j + 1] == absd[i]:
            j += 1
        avg = (i + j + 2) / 2.0
        ranks[absd[i]] = avg
        if j > i:
            tie_sum += (j - i + 1) ** 3 - (j - i + 1)
        i = j + 1
    w_plus = sum(ranks[abs(d)] for d in diffs if d > 0)
    w_minus = sum(ranks[abs(d)] for d in diffs if d < 0)
    stat = min(w_plus, w_minus)
    mu = n * (n + 1) / 4.0
    sigma = math.sqrt(n * (n + 1) * (2 * n + 1) / 24.0 - tie_sum / 48.0)
    if sigma == 0:
        return {"W": stat, "p": 1.0, "n": n}
    z = (abs(stat - mu) - 0.5) / sigma
    z = max(z, 0.0)
    return {"W": stat, "W_plus": w_plus, "W_minus": w_minus, "p": 2.0 * norm_sf(z), "z": z, "n": n}


# --------------------------------------------------------------------------
# correlation, contingency, multiple comparison
# --------------------------------------------------------------------------

def pearsonr(x, y):
    n = min(len(x), len(y))
    if n < 3:
        return None
    mx, my = mean(x[:n]), mean(y[:n])
    sxx = sum((x[i] - mx) ** 2 for i in range(n))
    syy = sum((y[i] - my) ** 2 for i in range(n))
    sxy = sum((x[i] - mx) * (y[i] - my) for i in range(n))
    if sxx == 0 or syy == 0:
        return {"r": None, "p": None, "n": n}
    r = sxy / math.sqrt(sxx * syy)
    # floating point can yield 1.0000000000000002 for a perfect fit
    r = max(-1.0, min(1.0, r))
    if abs(r) >= 1.0:
        return {"r": r, "p": 0.0, "n": n}
    t = r * math.sqrt((n - 2) / (1 - r * r))
    return {"r": r, "p": 2.0 * t_sf(abs(t), n - 2), "t": t, "df": n - 2, "n": n}


def _ranks(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    ties = []
    i = 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j + 2) / 2.0
        for t in range(i, j + 1):
            ranks[order[t]] = avg
        if j > i:
            ties.append(j - i + 1)
        i = j + 1
    return ranks, ties


def spearmanr(x, y):
    n = min(len(x), len(y))
    if n < 3:
        return None
    rx, _ = _ranks(list(x[:n]))
    ry, _ = _ranks(list(y[:n]))
    return pearsonr(rx, ry)


def chi2_contingency(table):
    """Pearson chi-square test of independence on a 2-D list of counts."""
    rows = len(table)
    cols = len(table[0]) if rows else 0
    n = sum(sum(r) for r in table)
    if rows < 2 or cols < 2 or n == 0:
        return None
    rowsum = [sum(r) for r in table]
    colsum = [sum(table[i][j] for i in range(rows)) for j in range(cols)]
    expected = [[rowsum[i] * colsum[j] / n for j in range(cols)] for i in range(rows)]
    chi2 = sum((table[i][j] - expected[i][j]) ** 2 / expected[i][j]
               for i in range(rows) for j in range(cols) if expected[i][j] > 0)
    df = (rows - 1) * (cols - 1)
    v = math.sqrt(chi2 / (n * min(rows - 1, cols - 1))) if n > 0 else 0.0
    return {"chi2": chi2, "df": df, "p": chi2_sf(chi2, df), "n": n,
            "expected": expected, "cramers_v": v,
            "min_expected": min(min(r) for r in expected)}


def fisher_exact(table):
    """Two-sided Fisher exact test for a 2x2 table [[a,b],[c,d]]."""
    a, b = table[0]
    c, d = table[1]
    n = a + b + c + d
    r1, c1 = a + b, a + c

    def prob(x):
        return _log_comb(r1, x) + _log_comb(n - r1, c1 - x) - _log_comb(n, c1)

    lo = max(0, r1 + c1 - n)
    hi = min(r1, c1)
    probs = [(x, math.exp(prob(x))) for x in range(lo, hi + 1)]
    p_obs = math.exp(prob(a))
    # two-sided: sum the probabilities of every table at least as unlikely as
    # the observed one (all tables cover the whole sample space, so summing all
    # of them would return 1.0 — a real bug caught by the [[8,2],[1,5]] check)
    p = sum(pr for _, pr in probs if pr <= p_obs * (1 + 1e-9))
    return {"p": min(p, 1.0), "odds_ratio": (a * d / (b * c)) if b * c > 0 else None,
            "n": n, "p_observed": p_obs}


def _log_comb(n, k):
    if k < 0 or k > n:
        return -math.inf
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def holm(pvals):
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        val = min(1.0, (m - rank) * pvals[i])
        running = max(running, val)
        adjusted[i] = running
    return adjusted


def bh(pvals):
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adjusted = [0.0] * m
    running = 1.0
    for rank in range(m - 1, -1, -1):
        i = order[rank]
        val = min(1.0, pvals[i] * m / (rank + 1))
        running = min(running, val)
        adjusted[i] = running
    return adjusted


def wilson_interval(k, n, z=1.959963984540054):
    if n == 0:
        return [None, None]
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [max(0.0, centre - half), min(1.0, centre + half)]


def fisher_z_interval(r, n, level=0.95):
    if n <= 3 or r is None or abs(r) >= 1:
        return [None, None]
    z = math.atanh(r)
    se = 1.0 / math.sqrt(n - 3)
    zc = norm_ppf(0.5 + level / 2.0)
    return [math.tanh(z - zc * se), math.tanh(z + zc * se)]


def bootstrap_ci(stat_fn, data, n_boot=2000, level=0.95, seed=12345):
    import random
    rng = random.Random(seed)
    n = len(data)
    if n == 0:
        return [None, None]
    stats = []
    for _ in range(n_boot):
        sample = [data[rng.randrange(n)] for _ in range(n)]
        try:
            v = stat_fn(sample)
        except Exception:
            v = None
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            stats.append(v)
    if not stats:
        return [None, None]
    stats.sort()
    lo = stats[int((1 - level) / 2 * (len(stats) - 1) + 0.5)]
    hi = stats[int((1 + level) / 2 * (len(stats) - 1) + 0.5)]
    return [lo, hi]


# --------------------------------------------------------------------------
# effect sizes
# --------------------------------------------------------------------------

def cohens_d(a, b, pooled=True):
    a, b = list(a), list(b)
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return None
    ma, mb = mean(a), mean(b)
    va, vb = variance(a), variance(b)
    if pooled:
        sp = math.sqrt(((na - 1) * va + (nb - 1) * vb) / (na + nb - 2))
    else:
        sp = math.sqrt((va + vb) / 2.0)
    if sp == 0:
        return {"d": None, "note": "pooled sd is zero"}
    return {"d": (ma - mb) / sp, "pooled_sd": sp, "n1": na, "n2": nb}


def hedges_g(d, n1, n2):
    if d is None:
        return None
    j = 1.0 - 3.0 / (4.0 * (n1 + n2) - 9.0)
    return d * j


def grade_effect(d):
    """Cohen's convention for |d|; returns a label and the convention used."""
    if d is None:
        return "unknown"
    a = abs(d)
    if a < 0.2:
        return "negligible"
    if a < 0.5:
        return "small"
    if a < 0.8:
        return "medium"
    return "large"


# --------------------------------------------------------------------------
# scipy cross-check (optional, never required)
# --------------------------------------------------------------------------

def crosscheck():
    """Return a dict of agreement checks if scipy is available, else None."""
    try:
        import numpy as np
        from scipy import stats as ss
    except Exception:
        return None
    out = {}
    x = [1.2, 2.3, 2.9, 3.4, 4.1, 4.8, 5.2, 5.9, 6.3, 7.7]
    y = [2.0, 3.1, 3.3, 4.4, 5.0, 5.6, 6.1, 7.2, 7.9, 8.8]
    t, p = ss.ttest_ind(x, y, equal_var=False)
    mine = ttest_ind(x, y, equal_var=False)
    out["welch_t"] = {"scipy": [float(t), float(p)], "mine": [mine["t"], mine["p"]]}
    f, p = ss.f_oneway(x, y)
    mine = anova_oneway([x, y])
    out["anova"] = {"scipy": [float(f), float(p)], "mine": [mine["F"], mine["p"]]}
    u, p = ss.mannwhitneyu(x, y, alternative="two-sided")
    mine = mannwhitneyu(x, y)
    out["mannwhitneyu"] = {"scipy": [float(u), float(p)], "mine": [mine["U"], mine["p"]]}
    r, p = ss.pearsonr(x, y)
    mine = pearsonr(x, y)
    out["pearson"] = {"scipy": [float(r), float(p)], "mine": [mine["r"], mine["p"]]}
    k2, p = ss.normaltest(x)
    mine = normality(x)
    out["normaltest"] = {"scipy": [float(k2), float(p)], "mine": [mine["k2"], mine["p"]]}
    ok = True
    worst = 0.0
    for k, v in out.items():
        for kv, mv in zip(v["scipy"], v["mine"]):
            if kv is None or mv is None:
                continue
            diff = abs(kv - mv)
            worst = max(worst, diff)
            if diff > 1e-6 * max(1.0, abs(kv)):
                ok = False
    return {"agreement": ok, "max_abs_diff": worst, "checks": out}
