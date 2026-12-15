---
name: research-database-query
description: Query a research database and leave a trail that can be audited. Use for 科研数据库查询与分析, SQL, SQLite, 跨表分析, 数据字典/字段解释, 结果导出, 行数膨胀, schema, CSV+SQL. Builds one read-only SQLite view over every .db/.sqlite and CSV in /input, runs the queries the case supplies (sql / query / queries) plus any --sql, diagnoses SQL errors with nearest-name suggestions, checks JOIN keys for one-to-many fan-out, reports missing/duplicates/outliers/label-coded columns, exports every result set to CSV+JSON and writes a contract-shaped result.json with hashes and a post-write self-check. Never writes to the source database.
---

# Research database query and analysis

Connect → discover schema → read the field dictionary → run SQL → check the
join grain → export → verify. The point is not "write a query", it is that the
query, the numbers and the field meaning can be checked by someone else.

## When to use this

- `/input` contains a `.db` / `.sqlite` / `.sqlite3`, or CSV tables that should
  be queried with SQL;
- the task asks 有多少 / 每组 / 跨表 / 平均 / 趋势 / 字段含义 / 数量统计 / 数据字典;
- a rubric wants the executed SQL, the result set, the schema and the run log.

Do **not** use it for: writing (it is read-only), schema migrations, remote
databases (SQLite only here), or statistics beyond describing the result set
(use the statistical-analysis skill for tests).

## TL;DR

```bash
SKILL_DIR=/skills/weekly-skill

# 1. run the case's own queries (case.json: sql / query / queries)
python3 "$SKILL_DIR/scripts/db_analyze.py" --input-dir /input --output-dir /app/output

# 2. add queries the model wrote (repeatable), or profile every table
python3 "$SKILL_DIR/scripts/db_analyze.py" --input-dir /input --output-dir /app/output \
    --sql "SELECT arm, COUNT(*) n, AVG(value) mean_value FROM samples GROUP BY arm"
python3 "$SKILL_DIR/scripts/db_analyze.py" --input-dir /input --output-dir /app/output --profile
```

One JSON line comes back: `status`, `tables`, `queries`, `ok`, `failed`,
`selfcheck_passed`.

## Hard rules (do not deviate)

1. **Read-only.** The connection runs `PRAGMA query_only=ON`; write attempts are
   refused and recorded. Never modify the source database or the CSV.
2. **Quote every identifier** and write one statement per `--sql`. Do not guess a
   table or column name — read `schema.json` first.
3. **Verify the join grain before trusting a cross-table number.** A join on a
   non-unique key multiplies rows; `join_checks` reports `unique: false` with the
   row/key counts. Never use `DISTINCT` to hide a fan-out; aggregate to the key.
4. **A field's meaning comes from the dictionary, not from its name.** State the
   unit and the meaning you used; where the dictionary is silent, say so.
5. **Missing values are NULL, not 0.** `AVG(col)` skips NULLs — that is correct
   if you mean "mean of measured values", and wrong if the missing are true zeros.
   Say which you mean, and report the null count.
6. **Never average an integer-coded label** (`class`=1/2/3, `arm`=1/2). It is a
   category; group by it.
7. **A failed query is a result, not a silence.** The engine records the error and
   a diagnosis (unknown table/column with nearest names, ambiguous column with
   which tables own it). Report it; do not swap in a made-up number.
8. **The exported CSV must match the reported row count.** `selfcheck.json`
   re-reads it after writing.

## What it reads

| source | used for |
|---|---|
| `case.json` | question, `sql` / `query` / `queries`, data dictionary, `output_contract` |
| `task.md` | the written question |
| `*.db .sqlite .sqlite3` | every non-system table (declared types, primary keys kept) |
| `*.csv .tsv .psv` | imported into the same in-memory database as tables (type inferred) |

All tables from all files go into **one** read-only in-memory SQLite database, so
a query can join a CSV with a `*.db` table. Name collisions get a `_2` suffix and
are listed in `schema.json → origin`.

## Pipeline

1. **Discover** inputs → build the in-memory DB (CSV type inference).
2. **Schema card** (`schema.json`): rows, columns, declared + inferred type,
   null rate, distinct count, min/max, primary key, join candidates.
3. **Dictionary** (`dictionary.json`): the case's field meanings/units/notes
   mapped onto the columns. A silent dictionary is reported as silent.
4. **Queries**: case-supplied SQL (sql / query / queries) + each `--sql` + optional
   `--profile` (per-table counts and low-cardinality breakdowns).
5. **Execute** read-only, record columns, row count, elapsed ms; export every
   result to `results/qNN.csv`.
6. **Error diagnosis**: `no such table` → closest table names; `no such column` →
   closest columns (table-qualified); `ambiguous column` → which tables own it;
   write attempt → "read-only" explanation.
7. **JOIN fan-out check**: alias-resolved, counts rows vs distinct keys on each
   side. `unique: false` → "many-to-one; joining can multiply rows".
8. **Quality**: exact duplicate rows, outliers (Tukey 1.5 IQR), empty columns,
   numeric-looking text, integer-coded label columns.
9. **Chart**: bar of a category × measure from the first result set (SVG), with
   the reason recorded in `charts.json`.
10. **Write and verify**: result.json, report.md, selfcheck.json, run_log.json.

## What it writes

| file | why it exists |
|---|---|
| `result.json` | **the graded artifact**: every `output_contract` field + canonical payload |
| `schema.json` | per table: rows, columns, types, nulls, distincts, PK, join candidates |
| `dictionary.json` | field meaning/unit/note from the case, mapped |
| `queries.json` | executed SQL, ok/error, row count, elapsed, diagnosis, join checks |
| `results/qNN.csv` | every result set, as run |
| `data_quality.json` | duplicates, outliers, empty columns, numeric text, label-coded |
| `charts.json` + `charts/*.svg` | chart of the first result set, with the reason |
| `report.md` | readable report |
| `selfcheck.json` | CSV rows == reported rows, columns match, every failure has a diagnosis |
| `run_log.json`, `provenance.json` | inputs + sha256, engine version, timings |

`result.json` resolves `output_contract` field names through an alias table
(`results`/`query_results`/`结果`, `schema`/`tables`/`数据库结构`, …), lists what
was filled/unresolved under `_contract`, and also carries flat scalars
(`n_tables`, `n_queries`, `n_ok`, `n_failed`, `n_result_rows`).

## Workflow the model should follow

1. **Read** `task.md` + `case.json`: the question, the `sql` block if any, the
   dictionary, the `output_contract`.
2. **Run** the engine. Read `schema.json` before writing any SQL of your own.
3. **Write** the SQL the question needs, one statement per `--sql`; use
   `GROUP BY` at the grain the question asks. Join only on keys you have seen;
   when `join_checks` says `unique: false`, aggregate to the key first.
4. **Check** `diagnostics` for failures and `data_quality` for nulls/duplicates;
   report both.
5. **Answer** the question in words: the number, the filter/period, the fields
   used and their meaning; list what was not covered.

## Failure handling

| symptom | do this |
|---|---|
| `status: blocked` (exit 2) | no readable source; report it, do not invent a database |
| `no such table` / `no such column` | the diagnosis lists nearest names; read `schema.json` and fix the identifier |
| `ambiguous column` | qualify it with the table alias |
| write attempt refused | only SELECT / PRAGMA are allowed |
| `join_checks` unique:false | fan-out risk; aggregate the many side to the key, or use a window/distinct key list |
| null rate high in an aggregated column | `AVG` skips NULL; say whether the missing are unknown or true zero |
| integer-coded label in a measure position | group by it, do not average it |
| result row count differs from CSV | selfcheck flags it; do not report the CSV then |
| no `sql` in the case | the engine still writes schema/quality/charts; you must write the queries |

Exit codes: `0` complete/partial, `2` blocked.

## Limits (state them)

- SQLite dialect only; CSV imports type-infer to INTEGER/REAL/TEXT (a leading-zero
  code column may become INTEGER — check the schema card).
- Join check looks at `ON a.x = b.y` equality; `USING`, subqueries and JOIN
  conditions with functions are not resolved (the check list will be short).
- Outlier flags are descriptive, never removed.
- Charts are SVG-only here (no PNG without a renderer); see the visualisation skill
  for publication figures.
- No access to a remote/authenticated database; no schema changes.

## Files

```
SKILL.md                      this file
config/rules.json             limits, read-only flags, contract aliases
scripts/db_analyze.py         the pipeline
scripts/charts.py             dependency-free SVG charts
scripts/stress_test.py        adversarial inputs
references/sql-patterns.md    join grain, NULL/AVG, dates, window, dictionary use
examples/tiny_case/           synthetic CSV + case.json (not a real case)
examples/demo-run.sh          run + determinism check
```
