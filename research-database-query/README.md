# research-database-query

A read-only database query skill for agent harnesses: schema card, field
dictionary, auditable SQL execution, error diagnosis, and a JOIN fan-out check.

**Design principle: a query result is not a result until the grain, the field
meaning and the run itself can be checked.**

## Quick start

```bash
# case-supplied queries
python3 scripts/db_analyze.py --input-dir /input --output-dir /app/output

# add the query you wrote (repeatable)
python3 scripts/db_analyze.py --input-dir /input --output-dir /app/output \
  --sql "SELECT arm, COUNT(*) n, AVG(value) m FROM samples GROUP BY arm"

# profile every table (counts + low-cardinality breakdowns)
python3 scripts/db_analyze.py --input-dir /input --output-dir /app/output --profile

# adversarial inputs
python3 scripts/stress_test.py
```

Python 3.8+, standard library only (SQLite is built in).

## What it handles

- SQLite files + CSV/TSV in **one** read-only in-memory database (joins across
  sources work; collisions get `_2` and are listed).
- Schema card: declared/inferred type, null rate, distinct, min/max, PK, indexes.
- Error diagnosis: no such table/column → nearest names; ambiguous column → who
  owns it; write attempt → read-only explanation.
- Join grain: alias-resolved key uniqueness on both sides; non-unique → fan-out.
- Quality: duplicates, outliers, empty columns, numeric text, integer-coded labels.
- Export: every result set to CSV, chart of the first result set (SVG).

## Evidence, not claims

- `selfcheck.json` — CSV rows == reported rows, columns match, every failed query
  has a diagnosis.
- `schema.json`, `queries.json`, `join_checks` — what ran and what was found.
- `provenance.json`, `run_log.json` — source hashes, engine version, timings.

## Layout

```
SKILL.md                        agent entry point
config/rules.json               read-only policy, diagnosis rules, contract aliases
scripts/db_analyze.py           the pipeline
scripts/charts.py               dependency-free SVG chart
scripts/stress_test.py          13 adversarial scenarios
references/sql-patterns.md      grain, fan-out, NULL/AVG, dates, labels
examples/tiny_case/             synthetic CSV + SQL
examples/demo-run.sh            run + determinism check
```

## Licence

MIT. `examples/tiny_case` is synthetic and must not be cited as real data.
