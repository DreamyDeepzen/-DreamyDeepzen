"""Distribution-level checks: the numbers every p-value depends on.

Run:  python3 tests/test_distributions.py
Each case is a known critical value, so a sign slip or a wrong df shows up at
once (one such slip — the incomplete-beta prefactor — was found exactly here).
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import statlib as S

CASES = [
    ("norm_cdf(1.959964) = 0.975", S.norm_cdf(1.959963984540054), 0.975),
    ("norm_ppf(0.975) = 1.959964", S.norm_ppf(0.975), 1.959963984540054),
    ("t_cdf(2.085963, 20) = 0.975", S.t_cdf(2.085963, 20), 0.975),
    ("t_ppf(0.975, 20) = 2.085963", S.t_ppf(0.975, 20), 2.085963),
    ("f_sf(4.964603, 1, 10) = 0.05", S.f_sf(4.964603, 1, 10), 0.05),
    ("chi2_sf(3.841459, 1) = 0.05", S.chi2_sf(3.841459, 1), 0.05),
    ("chi2_sf(5.991465, 2) = 0.05", S.chi2_sf(5.991465, 2), 0.05),
    ("betai(2, 1, 0.3) = 0.09", S.betai(2, 1, 0.3), 0.09),
    ("betai(0.5, 0.5, 0.5) = 0.5", S.betai(0.5, 0.5, 0.5), 0.5),
]


def main():
    bad = 0
    for name, got, want in CASES:
        ok = abs(got - want) < 1e-5
        bad += 0 if ok else 1
        print(("OK  " if ok else "BAD "), name, "->", round(got, 8))
    if not all(S.t_cdf(a, 10) < S.t_cdf(a + 0.1, 10) for a in (-3, 0, 3)):
        print("BAD  t is not monotone")
        bad += 1
    if abs(S.t_cdf(1.5, 12) + S.t_cdf(-1.5, 12) - 1) > 1e-12:
        print("BAD  t is not symmetric")
        bad += 1
    print("distribution checks:", "PASS" if bad == 0 else "FAIL")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
