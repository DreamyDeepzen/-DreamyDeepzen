# result.json — shape and contract mapping

`result.json` must carry **every field the case's `output_contract` declares**
plus `case_id`. The canonical payload is always present too, so a contract that
uses unusual names loses nothing.

## Layout

```jsonc
{
  // contract-declared fields, resolved by alias
  "case_id": "…",
  "status": "complete | partial | blocked",
  "descriptive": { "<table>": { "<field>": { n, n_missing, mean, sd, median, q1, q3,
                                             min, max, skew, kurtosis, ci95_mean,
                                             counts? } } },
  "comparisons": [ {
      table, group, outcome, test, primary, primary_reason,
      groups: { "A": {n, mean, sd}, "B": {…} },
      assumptions: { normality: {per_group, all_normal_at_alpha},
                     homogeneity: {test, F, p, equal_variance_at_alpha} },
      welch_t | student_t | mann_whitney_u | anova | kruskal_wallis,
      primary_test, alternative_test,
      effect_size: { cohens_d, hedges_g, rank_biserial | eta_squared, omega_squared | epsilon_squared,
                     interpretation },
      mean_difference, ci95_mean_difference, ci95_cohens_d,
      posthoc: [ {pair, mann_whitney_p, welch_p, mann_whitney_p_holm, welch_p_holm,
                  significant_after_holm} ],
      text: [ … interpretation lines … ], caveats: [ … ] } ],
  "correlations": [ {x, y, n, pearson:{r,p,t,df}, spearman:{r,p}, ci95_pearson} ],
  "contingency": [ {row_variable, col_variable, levels_row, levels_col, table,
                    chi2:{chi2,df,p,cramers_v,min_expected}, fisher_exact? } ],
  "regression": [ {outcome, predictors, n, r_squared, adj_r_squared, F, F_p,
                   terms:[{name, estimate, se, t, p, ci95}]} ],
  "effect_sizes": [ … ], "confidence_intervals": [ … ], "interpretation": [ … ],
  "methods": { policy, per_comparison:[{primary, primary_test, statistic, df, p, effect}], alpha, correction },
  "uncertainty": [ {scope, question, detail?} ],
  "provenance": { inputs:[{path,bytes,sha256,snapshot}], engine:{version} },
  "data_quality": { per_table, missing },
  "artifacts": { "<file>": "<sha256>" },
  "code": { entrypoint, library, version, reproduce },

  "_contract": { path, fields, filled, unresolved, raw },
  "_engine":   { schema, version, selfcheck, n_checks, n_failed }
}
```

## How resolution works

1. The engine deep-searches the case for a contract block: `output_contract`,
   `contract`, `required_output(s)`, `deliverables`, `output_schema`,
   `expected_output`, `outputs`, `交付契约`.
2. Every field name in it (dict keys or list items) is normalised and looked up
   in the alias table (below).
3. Unmatched names become `null` and are listed in `_contract.unresolved` — never
   filled with a guess.

| canonical | also matched |
|---|---|
| case_id | caseid, case, id |
| status | run_status |
| descriptive | descriptives, summary_statistics, describe, 描述性统计, summary |
| comparisons | test_results, tests, group_comparisons, inference, statistics, 检验结果 |
| correlations | correlation, correlation_matrix, 相关 |
| contingency | contingency_tables, chi_square, crosstabs, 列联表 |
| regression | models, model, ols, linear_model, 回归 |
| effect_sizes | effect_size, effects, 效应量 |
| confidence_intervals | ci, intervals, 区间 |
| interpretation | conclusions, conclusion, findings, result_text, 解读, 结论 |
| methods | method, analysis_plan, procedure, 方法 |
| assumptions | diagnostics, assumption_checks, 假设检验 |
| uncertainty | limitations, caveats, unknowns, 不确定性 |
| provenance | sources, inputs, data_sources, 来源 |
| artifacts | outputs, files, deliverables |
| code | script, scripts, pipeline, reproduce |
| design | study_design, analysis_design, 设计 |
| data_quality | data_checks, quality, 质量 |

Extend `contract_aliases` in `config/rules.json` to teach it a new name.

## Verification without trusting prose

| claim | checkable at |
|---|---|
| "group means are …" | `descriptive` / `comparisons.groups` and one recomputation from the raw table |
| "the test was Welch t" | `comparisons[].primary`, `primary_reason`, `primary_test.name` |
| "normality was checked" | `assumptions.normality.per_group` (p or "not testable" + reason) |
| "p = …" | `primary_test.p`, in [0,1], recomputed by `selfcheck.json` |
| "effect size d = …" | `effect_size.cohens_d` + `ci95_cohens_d` |
| "difference CI [a,b]" | `ci95_mean_difference`, must contain `mean_difference` |
| "post-hoc corrected" | `posthoc[].*_holm` + `methods.correction` |
| "missing handled" | `data_quality.missing`, `descriptive[].n_missing` |
| "inputs unchanged" | `provenance.inputs[].sha256` vs the snapshot bytes |
