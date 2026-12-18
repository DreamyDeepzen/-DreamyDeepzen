# Methods — what is computed, why that test, how to audit a number

## Test selection (stated in every report)

| situation | primary | reported alongside |
|---|---|---|
| any group n < 20 | Mann-Whitney U (2 groups) / Kruskal-Wallis (≥ 3) | Welch t / ANOVA |
| 20 ≤ n < 30 and normality rejected | rank-based | Welch t / ANOVA |
| n ≥ 30 | Welch t / one-way ANOVA | rank-based |
| variances heterogeneous | Welch, never Student's t | Student's t shown for reference |
| paired design | paired t | Wilcoxon signed-rank |
| 2×2 contingency | Fisher exact | chi-square |

Rationale: D'Agostino-Pearson needs n ≥ 20, so normality is *not testable* below
that, not "normal". For n ≥ 30 the CLT makes Welch/ANOVA usable even when the
normality test rejects; the rejection is still recorded as a caveat.
BOTH families are always reported, so a reviewer can see whether the conclusion
flips under the alternative.

## Formulas

- Welch t: (x̄₁ − x̄₂) / √(s₁²/n₁ + s₂²/n₂), df by Welch–Satterthwaite.
- One-way ANOVA: F = MS_between / MS_within, df = (k−1, n−k).
- eta² = SS_between / SS_total; omega² = (SS_between − (k−1)·MS_within) / (SS_total + MS_within).
- Kruskal-Wallis H with tie correction; epsilon² = (H − k + 1)/(n − k).
- Mann-Whitney U with tie + continuity correction; rank-biserial = 1 − 2U₁/(n₁n₂).
- Cohen's d (pooled SD), Hedges' g = d·(1 − 3/(4N−9)).
- Correlation CI: Fisher z ± z₀.₉₇₅/√(n−3) → tanh.
- Proportion CI: Wilson.
- Bootstrap CI for d: 2000 resamples, seed 12345 (reported in run_log.json).
- Holm: sort p ascending, p_adj(i) = max over j≤i of min(1, (m−j+1)·p(j)).
- Chi-square independence with Cramér's V; Fisher exact two-sided sums tables at
  least as unlikely as the observed one.

## Determinism

No random numbers except the bootstrap, whose seed is fixed and recorded. Two
runs on the same input produce byte-identical `descriptive.json`, `comparisons.json`
and `result.json` (timestamps live only in run_log.json and the report header).

## Self-check (`selfcheck.json`)

After writing, the engine re-verifies:

- every group n > 0 and every mean finite,
- `groups_n` equals the per-group `n` in `groups`,
- every p-value lies in [0, 1] (Welch, Student, MWU, ANOVA, KW, primary),
- the 95% CI of the mean difference contains the estimate,
- Holm-adjusted p-values are valid and the "significant after Holm" flag matches
  `p_holm < alpha`,
- correlation r in [−1, 1] (floating point can produce 1.0000000000000002 — it is
  clamped, not hidden).

If any check fails the run reports `status: partial` and lists the failures.

## What the raw data cannot tell you (kept in `uncertainty`)

- a group with n < 8: normality untestable, estimates unstable;
- normality rejected: rank-based primary, caveat recorded;
- variances heterogeneous: Welch/rank-based used, Student's t not the headline;
- "no significant difference" ≠ "equivalent" — the CI shows the compatible range;
- observational association is not causation.
