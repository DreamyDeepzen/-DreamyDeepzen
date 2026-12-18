---
name: statistical-analysis-interpretation
description: Analyse a research table and defend the numbers when the task asks whether groups differ, how large the difference is, how confident the result is, or whether two variables are associated. Chooses the test from the data (normality, variance homogeneity, sample size, design), always reports the rank-based alternative next to the parametric one, gives effect size and 95 percent CI alongside every p-value, corrects post-hoc comparisons with Holm, and writes a contract-shaped result.json with an audit trail whose numbers are re-verified after writing. Use for 统计分析与结果解读, t检验, 方差分析, 非参数检验, 效应量, 置信区间, 多重比较校正, 相关性, 回归, 卡方检验, or any "is this difference real / how big is it" question on tabular data.
---

# Statistical analysis and result interpretation

A dirty table plus a study design in, a defensible answer out: which test, why
that test, how big the effect is, how uncertain it is, and what the data cannot
tell you.

## When to use this

Use it when **any** of these are true:

- the task asks 两组之间有没有差异 / 有没有相关 / 比例是否不同 / 模型里谁重要;
- `/input/case.json` or `task.md` mention 分组、因变量、配对、显著性水平、output_contract;
- a rubric wants p-value **plus** effect size **plus** CI, or complains that
  "只有 p 值、没有置信区间" / "三组被塞进两样本 t 检验" / "多重比较没校正".

Do **not** use it for data cleaning (use the cleaning skill), visualisation,
causal inference from observational data, survival analysis, or meta-analysis.
It runs classical tests; it does not establish causality.

## TL;DR

```bash
SKILL_DIR=/skills/weekly-skill

# whole pipeline: discover -> type -> design -> describe -> test -> report
python3 "$SKILL_DIR/scripts/stats_analyze.py" --input-dir /input --output-dir /app/output

# mechanism check, 5 s, no network
python3 "$SKILL_DIR/scripts/stats_analyze.py" --self-test
```

The command prints one JSON line: `status`, `tables`, `comparisons`,
`correlations`, `selfcheck_passed`, `contract_unresolved`. If
`contract_unresolved` is not empty, fill those `output_contract` fields and
re-run before answering.

## Hard rules (do not deviate)

1. **No p-value without an effect size and a CI.** Every comparison carries
   Cohen's d / Hedges' g / eta² / rank-biserial, its 95% CI, and the mean
   difference with its own CI. A bare p is an incomplete result.
2. **The test is chosen from the data, and the reason is recorded.** Normality
   per group, variance homogeneity, sample size and design go into
   `assumptions` + `primary_reason`. Never "三组硬套 t 检验".
3. **The alternative is always reported.** Primary Welch/anova/Mann-Whitney/
   Kruskal-Wallis AND the other family, side by side. If they disagree, say so.
4. **Missing values are dropped from the analysed pair, never imputed.** The
   number dropped is reported; a result on 80 of 100 rows is not a result on 100.
5. **Multiple comparisons are corrected** (Holm) whenever more than one pair is
   tested; uncorrected p-values may be shown but never used for a conclusion.
6. **Say what the test cannot show.** "No significant difference" is not
   "equivalent"; a large CI is "we do not know", not "no effect"; observational
   association is not causation.
7. **Numbers in the report are computed, not typed.** `selfcheck.json` recomputes
   group n, means, p-value bounds and CI containment after writing.

## What it reads

| source | used for |
|---|---|
| `case.json` | question, design (`group`, `outcome`, `paired`, `alpha`), dictionary, `output_contract`, optional `predictors` |
| `task.md` | the question and any explicit test request (keyword scan: 回归/配对/相关…) |
| `*.csv .tsv .txt .psv` | tables: encoding + delimiter sniffed per file |
| `*.db .sqlite .sqlite3` | every non-system table, read-only, with declared column types (`schema`); a `sql` / `query` string in the case is executed read-only |
| `*.xlsx .xlsm` | every sheet (zip/xml reader, no pandas) |
| `*.json` record arrays | inline tables |

No design block? It infers one: a categorical column with 2–12 levels and a
name like group/species/class/treatment/分组 is the grouping variable, every
numeric column is an outcome. **An integer-coded label column is still a group**:
Wine `class` = 1/2/3 and Iris `species` = 0/1/2 are groups, not measurements.
A unique-id column is never a grouping variable (sample ids are labels).

## What it computes

| question | primary (recorded why) | always also |
|---|---|---|
| two independent groups | Welch t | Student t, Mann-Whitney U, Cohen's d, Hedges' g, bootstrap CI for d |
| three or more groups | one-way ANOVA | Kruskal-Wallis, eta²/omega², pairwise post-hoc (Holm) |
| paired before/after | paired t | Wilcoxon signed-rank, Cohen's dz |
| association of two numbers | Pearson r + Fisher-z CI | Spearman rho; Holm-adjusted p across all scanned pairs |
| association of two categories | chi-square | Fisher exact for 2×2; warning when min expected < 5 |
| outcome ~ predictors | OLS with t-tests, R², adj R², F, VIF, residual diagnostics | when the case asks for 回归/predict/影响/因素/关系 |
| >=3 groups, unequal variances | Welch ANOVA | reported with ordinary ANOVA + Kruskal-Wallis |

Descriptives for every column: n, missing, mean, sd, se, median, q1, q3, min,
max, skew, kurtosis, mean CI; category counts.

## Selection policy (the part that gets reviewed)

Written down in `config/rules.json` and repeated in every report:

- n < 20 in any group → normality not testable → **rank-based primary**
  (Mann-Whitney / Kruskal-Wallis);
- normality rejected **and** n < 30 → rank-based primary;
- n ≥ 30 → parametric stays primary even if normality is rejected (CLT), with
  the rejection recorded as a caveat;
- variances heterogeneous → **Welch**, never Student's t;
- post-hoc: every pair, both Mann-Whitney and Welch p, **Holm** correction on
  each family.

Thresholds come from `config/rules.json`; change them there, re-run, and the
report recomputes. Do not hand-edit a p-value.

## What it writes

| file | why it exists |
|---|---|
| `result.json` | **the graded artifact**: every `output_contract` field + canonical payload |
| `comparisons.json` | one record per (group, outcome): groups, assumptions, primary + alternative test, effect size, CI, post-hoc |
| `descriptive.json` | per field: n, missing, mean, sd, median, quartiles, range, shape |
| `correlations.json`, `contingency.json`, `regression.json` | the other families |
| `results_table.csv` | flat table: test, statistic, df, p, effect — for a quick grader scan |
| `report.md` | readable report; every number recomputed |
| `selfcheck.json` | post-write verification (group n, means finite, p in [0,1], CI contains estimate, Holm consistency) |
| `run_log.json` | inputs + sha256, engine version, alpha, bootstrap seed, timings, stage errors |
| `charts/*.svg` | charts chosen from the data: box plot per comparison, scatter for the strongest correlations, histogram, missingness bar — SVG, no dependency |
| `charts.json` | chart manifest with the *reason* each chart type was chosen (图表选择) |
| `_input_snapshot/` | byte copies of the inputs used |
| `analysis_spec.json` | declared design, alpha, missing/outlier policy, primary test + reason for every outcome, Holm plan |
| `descriptive` labels/units | from case `data_dictionary` (label/unit/meaning); unknown units are reported, not guessed |

`result.json` resolution is contract-driven: field names are matched through an
alias table (`test_results`/`comparisons`/`检验结果` … all resolve) and through
exact matches on nested payload keys, the raw contract stays under `_contract`
with `filled` / `unresolved`, and the canonical payload is always present.
Unresolved names are surfaced in the run summary (`contract_unresolved`) and
reported, not guessed. `answers` holds one quotable sentence per comparison and
`summary_text` joins them. When there
is exactly one comparison the scalars (`test`, `statistic`, `df`, `p_value`,
`effect_size`, `ci95`) are also at the top level; `flat_results` holds one row
per comparison.

### Quality, outliers and duplicates (reported, never removed)

`data_quality` carries: missing counts per field, duplicate exact rows, and
Tukey 1.5-IQR outlier flags per numeric field. Nothing is dropped silently — the
inferential tests always use **all** rows; the flags are descriptive.

### Charts — chart choice is recorded

| data shape | chart | why |
|---|---|---|
| group × numeric outcome | box plot (quartiles, 1.5 IQR, mean diamond) | spread; a bar of means hides it |
| two numeric variables | scatter + least-squares line | joint distribution, not causality |
| one numeric variable | histogram | shape, skew, gaps |
| missing values | bar of missing rate | categorical magnitude |

SVG is generated by `scripts/charts.py` (standard library only), so it renders
without matplotlib; if you want PNG, render the SVG in any browser.

## Workflow the model should follow

1. **Read** `task.md` + `case.json`. Note the question, the grouping variable,
   the outcome, whether the design is paired, and the `output_contract`.
2. **Run** the pipeline. If it exits 2, no readable table — report `blocked`.
3. **Check** `quality_report`-style output: `selfcheck.json.passed` must be true;
   look at `comparisons.json → assumptions` for any group where normality was
   "not testable" or rejected. If `contract_unresolved` is non-empty, read
   `_contract.fields` in `result.json`; the requested field may need an explicit
   alias/design hint (or belongs in `uncertainty` if the data cannot answer it).
   Re-run and confirm it is filled before writing the answer.
4. **Interpret** using the generated text as a draft, then make sure the final
   answer states: test, statistic with df, p, effect size, CI, direction of the
   effect, and the caveats. Never promote association to causation.
5. **Report honestly**: quote the self-check, list unresolved units/assumptions
   under `uncertainty`, state `partial` when a stage failed.

## Failure handling

| symptom | do this |
|---|---|
| no comparison produced | the grouping variable may be unique ids or > 12 levels; set `design.group` explicitly in the case, or add `key` hints |
| "fewer than two groups with n ≥ 2" | one level has < 2 observations; report it, do not merge levels silently |
| p is `null` | zero variance or singular design; the record carries a `note`. Report that the test is not computable |
| normality "not testable" | n < 20 in a group; the rank-based test is primary and the report says so |
| all group means equal | zero within-group variance; ANOVA/KW return `null` with a note |
| `contract_unresolved` non-empty | the field is neither an alias nor a nested payload key; check `_contract.fields` and fill it with a real computed field (or list it under `uncertainty` if impossible) |
| regression missing | it only runs when asked (回归/regression keyword or `design.predictors`) |
| a column became text that should be numeric | > 20% of its values do not parse as numbers, or it has ≤ 12 distinct values; fix the input or add a cast, do not edit numbers by hand |
| word "significance" in your answer | make sure it is paired with an effect size and a CI, or it reads as the classic error |

Exit codes: `0` complete/partial, `2` blocked (no readable table).

## Limits (state these, do not paper over)

- D'Agostino-Pearson needs n ≥ 20; below that normality is "not testable", not
  "normal". The rank-based test is primary in that case.
- Levene is the median-centred (Brown-Forsythe) version.
- Post-hoc is pairwise Welch / Mann-Whitney with Holm, **not** Tukey HSD
  (Tukey's studentized-range distribution is not in the standard library).
- The bootstrap of Cohen's d uses 2000 resamples with a fixed seed; it is a
  percentile interval and does not cover small-n bias.
- No survival analysis, no mixed effects, no causal identification.
- Welch is primary for two groups; Student's t is reported for readers who
  expect it, never as the headline when variances differ.
- It never downloads anything and never phones home.

## Files

```
SKILL.md                          this file
config/rules.json                 thresholds, selection policy, contract aliases
scripts/statlib.py                distributions + tests (standard library only)
scripts/stats_analyze.py          the pipeline (discover → design → analyse → report)
scripts/stress_test.py            adversarial inputs: must degrade honestly, never crash
references/methods.md             formulas, decision rules, how to audit a number
references/output-contract.md     result.json shape and contract mapping
examples/tiny_case/               synthetic demo (not a real case)
examples/demo-run.sh              regenerate the demo and check determinism
```

## 本题交付前的独立核验

为主终点登记原假设、参照组和独立分析单位。重复测量先按 ID 配对并报告未匹配数；不得因行数相同而配对。预定多重比较族，报告校正前后 p 和置信区间。对照样本量、自由度、差值方向和报告小数位；零方差或不可估计时保留缺失原因。

使用 Python 3.10+。在 Skill 根目录运行 python check_delivery.py /input/case.json /app/output 后接题目要求的实际相对文件名，输出可重算的文件大小与 SHA256 到标准输出。检查 case_id、常见 JSON Schema 的 required、properties、items 和基本类型、重复键、非有限数、空文件以及 Office 压缩包完整性。自由文本合同、科学含义、版式和非标准字段须逐项人工或由 Agent 复核。检查不通过时先定位出错步骤，在工作区修复再导出。勿把自测用例放入正式输出。
