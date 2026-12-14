# statistical-analysis-interpretation

A statistics skill for agent harnesses: pick the right test from the data, report
the effect size and CI next to every p-value, and leave an audit trail.

**Design principle: no p-value without an effect size and a CI, and the test is
chosen from diagnostics that are recorded.**

## Quick start

```bash
# mechanism check, ~5 s, no network
python3 scripts/stats_analyze.py --self-test

# run on a case directory (case.json + task.md + data)
python3 scripts/stats_analyze.py --input-dir /input --output-dir /app/output

# adversarial inputs (constant columns, one group, tiny n, SQLite, garbage)
python3 scripts/stress_test.py
```

Python 3.8+, standard library only. Distributions (t, F, chi-square), the tests,
the effect sizes and the bootstrap are implemented in `scripts/statlib.py`; if
scipy is installed the same numbers are cross-checked, never silently replaced.

## What it handles

| question | primary | also reported |
|---|---|---|
| two groups | Welch t | Student t, Mann-Whitney U, Cohen's d, Hedges' g, CI |
| ≥ 3 groups | one-way ANOVA | Kruskal-Wallis, eta²/omega², pairwise Holm post-hoc |
| paired | paired t | Wilcoxon signed-rank, Cohen's dz |
| association | Pearson r + Fisher-z CI | Spearman rho |
| 2×2 table | Fisher exact | chi-square, Cramér's V |
| many pairs | chi-square | warning when expected count < 5 |
| outcome ~ predictors | OLS (R², F, t-tests) | only when asked |

Missing values are dropped from the analysed pair and counted — never imputed.

## Evidence, not claims

- `selfcheck.json` — group n, finite means, p in [0,1], CI contains the estimate,
  Holm consistency; `passed` must be true.
- `comparisons.json` — assumptions, primary test + reason, alternative test,
  effect size, CI, post-hoc.
- `run_log.json` — input hashes, alpha, bootstrap seed, engine version, errors.

## Layout

```
SKILL.md                        agent entry point
config/rules.json               thresholds, selection policy, contract aliases
scripts/statlib.py              distributions + tests (stdlib)
scripts/stats_analyze.py        pipeline
scripts/stress_test.py          11 adversarial scenarios
references/methods.md           formulas, decision rules, audit
references/output-contract.md   result.json + alias mapping
examples/tiny_case/             synthetic demo
examples/demo-run.sh            determinism check
```

## Licence

MIT. `examples/tiny_case` is synthetic and must not be cited as experimental data.
