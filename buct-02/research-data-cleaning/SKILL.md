---
name: research-data-cleaning
description: Clean and process research data tables into an auditable deliverable when a task ships a data dictionary, per-metric units/QC rules and a cleaning workorder. Handles encoding/mojibake repair, sentinel (-999 / NA / ND / <LOD) versus true-zero separation without imputation, reversible unit conversion, primary-key duplicate resolution, physical-limit and robust-z outlier flagging, and a zero-drift field-level quality report whose numbers are recomputed from the tables that were actually written. Use for 科研数据清洗与处理, 缺失值/异常值/重复记录/格式与单位转换/数据质量报告, or any "clean this table and prove it" request. Runs one deterministic command; the model reviews and fills gaps, it does not hand-edit values.
---

# Research data cleaning and processing

Turn a dirty research table plus its dictionary and cleaning workorder into
(a) a cleaned table, (b) a cell-level audit trail, (c) a field-level quality
report whose numbers provably match (a), and (d) `result.json` shaped by the
case's own output contract.

## 本题优先检查
在 /app/work 工作，S=/skills/weekly-skill。先读 /input/case.json 和 task.md，把实际文件、硬约束和交付路径列清。逐列对照 n_true_zero、n_censored、n_missing、n_blank_in_output。左删失值不算测量零，同一条异常不要重复相加。以 cleaned_file 映射找回原表，不能从清洗后的文件名推断原表名。
最后执行 python "$S/check_delivery.py" /input/case.json /app/output 后接必需文件的相对路径。仅在实测通过时报告成功。先保留可用版本，再补充核验；脚本未覆盖的自由文本要求逐条人工复核。

## 执行前先选路径
先从字典和工单抄录主键、指标、源单位、目标单位、缺失标记及范围。聚合值不当个体观测，不做插补。先在工作区复核键与单位，再跑完整脚本。按同一指标核对输出数和每个原始值的去向；同一行多个原因只在主计数中计一次。没有明确主键时不删行。缺键保留并待核，主键含分隔符时用元组核对。单位列在各行不一致时，先按指标、源单位分组转换至工单约定单位，保留原值与映射，避免整列二次转换。ppm、ppb 缺少介质或密度依据时不按 mg/L 换算。温差不加绝对温标偏移。列级换算示例和逆算见 scripts/roundtrip.py。遇到上下限、±、脚注，分别保留比较符、中心值、误差和来源，不把清洗表的中心值当作完整证据。

## When to use this

Use it when **any** of these are true:

- `/input/case.json` or `/input/task.md` mention a data dictionary, field
  semantics, units, QC rules, or a cleaning workorder;
- the task asks for 缺失值 / 异常值 / 重复记录 / 单位与格式转换 / 数据质量报告;
- a grading rubric expects a cleaned table *plus* evidence that can be audited
  row by row.

Do **not** use it for statistical modelling, hypothesis tests, chart styling,
database administration, or paper writing. It cleans; it does not analyse.

## TL;DR

```bash
# 1. where this skill lives (the evaluator installs it at /skills/weekly-skill;
#    if you are reading it from a checkout, use that directory instead)
SKILL_DIR=/skills/weekly-skill

# 2. run the whole pipeline
python3 "$SKILL_DIR/scripts/clean.py" --input-dir /input --output-dir /app/output

# 3. prove it still runs on a synthetic case (10 s, no network)
python3 "$SKILL_DIR/scripts/clean.py" --self-test

# 4. optional: adversarial smoke test (11 nasty inputs, must never crash)
python3 "$SKILL_DIR/scripts/stress_test.py"
```

The command prints one JSON line: `status`, `rows`, `issues`,
`selfcheck_passed`, `contract_fields`. It writes everything to
`--output-dir` (default `/app/output`).

## Hard rules (do not deviate)

1. **Never impute.** Missing, not-detected, below-LOD and sentinel cells stay
   empty in the cleaned table. No mean/median/model fill. If the task asks for
   imputation, refuse and say why, or mark it as an explicit, separate,
   recorded decision — never silently.
2. **Never drop a row without a record.** Only duplicate groups on a resolved
   primary key are collapsed, and each dropped row names the kept row and the
   criterion in `duplicates.json` / `issues.csv`.
3. **Never convert a unit you cannot resolve.** Unknown or ambiguous units are
   left untouched and reported (`R-UNIT-99`). A wrong factor is worse than an
   unconverted value.
4. **Never type a number into the report.** All counts and ranges come from
   `field_report.csv`; `selfcheck.json` re-reads the written table and
   recomputes them. If self-check fails, say so instead of shipping.
5. **Never overwrite the input.** Sources are snapshotted to
   `_input_snapshot/` and hashed in `run_log.json`; the originals are read-only.
6. **Never invent provenance.** Versions, hashes and timings in `run_log.json`
   are measured at run time.

## What it reads

`--input-dir` is scanned, not assumed:

| found | used for |
|---|---|
| `case.json` (or `*case*.json`) | dictionary, rules, workorder, `output_contract` |
| `task.md` / `README.md` / any `*.md` | the written workorder and required deliverables |
| `*.csv .tsv .txt .psv` | tables — encoding and delimiter sniffed per file |
| `*.xlsx .xlsm` | every sheet (stdlib zip+xml reader, no pandas needed) |
| `*.db .sqlite .sqlite3` | every non-system table (read-only connection); its declared column types are kept as `schema` (数据库字段), and a `sql` / `query` string supplied by the case is executed read-only and its rows become a `query_result` table |
| `*.json` with record arrays | inline tables |

Dictionary entries may be a list or a `{field: {...}}` map; keys are matched
by alias (`field`/`column`/`字段`), including unit, type, min, max, target unit,
sentinels and `key: true`. Column names may embed units — `As (µg/mL)`,
`T [K]`, `conc_mg_L` are all resolved.

## What it writes

| file | why it exists |
|---|---|
| `cleaned_<table>.csv` | the deliverable; same columns, same order, missing left empty |
| `issues.csv` | one row per changed or flagged cell: raw value, rule id, action, note |
| `field_report.csv` | per field: n, numeric, missing, not-detected, <LOD, invalid, converted, flagged, min/median/max |
| `quality_report.md` | human-readable report; every number recomputed |
| `quality_report.json` | the same numbers as data |
| `rules_applied.json` | which rules fired, on which column, how many cells |
| `duplicates.json`, `outliers.json`, `unit_conversions.json`, `missing_summary.json` | the evidence slices a reviewer asks for first |
| `near_duplicates.json` | typo-level duplicate suspects — flagged, never merged |
| `selfcheck.json` | post-write verification: row counts, per-field missing, ranges, no placeholders |
| `run_log.json` | inputs + sha256, engine version, rules sha256, timings, stage errors |
| `charts/*.svg` | charts chosen from the data: missing-rate bar, per-field histogram, box plot by group — SVG, no dependency, with the reason recorded |
| `charts.json` | chart manifest: file, chart type, fields, n, and *why this chart* |
| `result.json` | **the graded artifact**: every `output_contract` field of the case, plus `case_id` |
| `_input_snapshot/` | byte copies of the inputs used |

`result.json` is contract-driven: field names are looked up through an alias
table (`cleaned_table`/`cleaned_data`/… all resolve), the raw contract is kept
under `_contract` with `filled` / `unresolved` lists, and the canonical payload
is always present so nothing is lost when the contract uses unusual names. Flat
scalars (`rows_out`, `n_issues`, `unit_conversions`, …) are at the top level too,
so a contract that asks for a number does not have to walk into `summary`.

### Charts — 图表选择

The chart is picked from the data shape and the choice is written down in
`charts.json` (`reason`):

| data shape | chart | why |
|---|---|---|
| missing values present | bar chart of missing rate per field | the issue is categorical magnitude |
| one numeric field (n ≥ 5) | histogram | shape, skew, gaps, impossible values |
| 2–8 groups × numeric field | box plot (quartiles, 1.5 IQR, mean diamond) | spread and outliers; a bar of means hides them |

SVG is generated by `scripts/charts.py` (standard library only, no font engine),
so it renders in any browser and does not depend on matplotlib being installed.

## Workflow the model should follow

1. **Read** `/input/task.md` and `case.json` yourself first. Note required
   output names, any statement about what must *not* be done, and the
   `output_contract` fields.
2. **Run** the pipeline. If it exits non-zero, read `run_log.json →
   stage_errors` before anything else.
3. **Review** `quality_report.md` section 3 (field findings) and section 6
   (self-check). Ask three questions: is any field silently missing that the
   dictionary says exists? is any unit still unresolved? does any field have a
   suspicious 0% or 100% missing rate (usually a parse problem)?
4. **Fill gaps the tool cannot know** — e.g. a unit the dictionary omits but
   `task.md` states. If you change a rule, change `config/rules.json`, re-run,
   and let the counts refresh. Never patch the CSV by hand.
5. **Report honestly**: quote `selfcheck.json`, list unresolved units and
   missing-heavy fields under "uncertainty", and state `partial` when a stage
   failed.

## Failure handling

| symptom | do this |
|---|---|
| no table found | check `discover` results in `run_log.json → inputs`; if data is inside `case.json` as record arrays it is picked up automatically; otherwise report `blocked` with the file list |
| the header row looks like data | the engine scans the first 15 rows for the first row that is mostly non-numeric and followed by a similar-width row; preamble/comment lines are skipped and counted under `R-HDR-01` |
| mojibake in the cleaned table | the file was written as UTF-8; the terminal is lying. Verify with a UTF-8 reader before "fixing" anything |
| a column parsed as text that should be numeric | it has no unit/min/max and nothing in it parses as a number; add `type`/`unit` to the dictionary or a rules entry, re-run |
| a measured column is mostly `ND`, does it stay numeric? | yes — one real number is enough; only a column with **zero** numeric cells becomes text |
| integer sample ids got flagged as outliers | it was not recognised as a key; set `key: true` on it (key columns are never treated as measurements) |
| everything flagged as an outlier | a near-constant column; the engine already requires a minimum relative effect (`anomaly.min_relative_effect`). If it still fires, the limits in the dictionary are in a different unit |
| duplicate groups look wrong | verify the key aliases and incomplete key flags; set `key: true` on the real key in the dictionary |
| `result.json` has `null` contract fields | those names are unknown to the alias table; read `_contract.unresolved` and add the value under its canonical name, or extend `contract_aliases` in `config/rules.json` |

Exit codes: `0` complete/partial, `2` blocked (no readable input).

## Limits (state these, do not paper over)

- Excel cells that are dates arrive as serial numbers; the engine does not
  convert them (it has no reliable date format signal).
- Affine units (temperature) convert through the configured expressions; the
  round-trip error is recorded but not asserted below 1e-12.
- The distribution check is MAD-based and deliberately conservative on small or
  near-constant samples; absence of a flag is not proof of normality.
- Encoding detection prefers UTF-8 → GB18030 → Big5 → cp1252; a file that
  decodes "successfully" under two of those can still be wrong. The chosen
  encoding is recorded so a reviewer can challenge it, and a last-resort decode
  raises `R-ENC-01`.
- The near-duplicate scan is pairwise and capped (`dedup.near_duplicate.max_pairs`);
  a capped scan says so (`R-DUP-03`) instead of pretending the table was clean.
- Near duplicates are only ever **reported**. Merging a typo-level pair could
  destroy two genuinely different samples, so that decision stays with a human.
- It never downloads anything and never phones home.

## Files

```
SKILL.md                     this file
config/rules.json            all cleaning policy: sentinels, units, roles, thresholds
scripts/clean.py             the engine (stdlib only, deterministic)
scripts/stress_test.py       adversarial smoke test: 11 broken inputs, must not crash
references/output-contract.md   result.json shape and contract mapping
references/rules-reference.md   rule ids, sentinel vocabulary, unit table
references/verification.md      how to audit a run in 5 minutes
examples/tiny_case/          synthetic 10-row case with injected faults (not a real case)
examples/demo-run.sh         regenerate the demo output end to end
```


## 本题交付前的独立核验

先区分结构性缺失、未检出、空值和有效零；按字段分别报告分母，保留检测下限和原始文本。每个主键冲突记录入选行、淘汰行、裁决依据，若冲突会改变结论则重跑保留全部记录的敏感性版本，量化分组 n 和均值偏移。交付时先检查清洗后重复键，再用独立解析器按列回算质量报告。

使用 Python 3.10+。在 Skill 根目录运行 python check_delivery.py /input/case.json /app/output 后接题目要求的实际相对文件名，输出可重算的文件大小与 SHA256 到标准输出。检查 case_id、常见 JSON Schema 的 required、properties、items 和基本类型、重复键、非有限数、空文件以及 Office 压缩包完整性。自由文本合同、科学含义、版式和非标准字段须逐项人工或由 Agent 复核。检查不通过时先定位出错步骤，在工作区修复再导出。勿把自测用例放入正式输出。
