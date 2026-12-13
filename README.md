# research-data-cleaning

A deterministic, auditable research-data cleaning skill for agent harnesses.

Give it a dirty table plus a data dictionary and a cleaning workorder; it returns
a cleaned table, a cell-level audit trail, and a field-level quality report whose
numbers are recomputed from the files it just wrote — then `result.json` shaped by
the case's own `output_contract`.

**Design principle: it never invents data.** Missing, not-detected, below-LOD and
sentinel cells are classified and left empty. There is no imputation code path at all.

## Quick start

```bash
git clone <this repo> research-data-cleaning
cd research-data-cleaning

# end-to-end self test on synthetic dirty data (~10 s, no network)
python3 scripts/clean.py --self-test

# run on your own case
python3 scripts/clean.py --input-dir /input --output-dir /app/output
```

Requires Python 3.8+. No third-party packages — `csv`, `json`, `sqlite3`,
`zipfile` and `xml.etree` are enough for CSV/TSV/XLSX/SQLite input.

## What it handles

| concern | behaviour |
|---|---|
| encoding / mojibake | per-file sniff (UTF-8 → GB18030 → Big5 → cp1252), chosen encoding recorded |
| delimiters | sniffed per file (`, \t ; |`), including quoted fields |
| missing vs `ND` vs `<LOD` vs `-999` vs true `0` | six distinct classes, counted separately, **never filled** |
| duplicates | normalised primary key (case/space/separator insensitive), kept row + criterion recorded |
| units | same-dimension only, factor direction verified, unknown units left untouched and reported |
| numbers | thousands separators, decimal comma, `×10^n`, scientific notation, `1.2±0.1`, `3.4*` |
| outliers | physical limits + MAD robust z with a minimum-effect-size guard; flagged, never deleted |
| quality report | every number recomputed from the written table and asserted in `selfcheck.json` |
| output contract | resolved by alias table from the case's own `output_contract`; unresolved names reported, not guessed |

## Layout

```
SKILL.md                       when/how to use the skill (agent entry point)
config/rules.json              all policy: sentinels, units, key roles, thresholds, contract aliases
scripts/clean.py               the engine
scripts/stress_test.py         adversarial smoke test: 11 broken inputs, must not crash
scripts/trace_from_dsh.mjs     convert a DeepSeek Harness session log into a Playground ARM trace
references/output-contract.md  result.json shape + contract mapping
references/rules-reference.md  rule ids, sentinel vocabulary, unit table
references/verification.md     how to audit a run in five minutes
references/submitting-from-dsh.md  trace conversion + the measured validate results
examples/tiny_case/            synthetic 8-row case with 8 injected faults
examples/demo-run.sh           regenerate the demo and assert determinism
```

## Evidence, not claims

- `selfcheck.json` — post-write verification (row accounting, per-field missing
  counts, numeric ranges, no placeholders). `passed` must be `true`.
- `issues.csv` — one row per changed or flagged cell with raw value, rule id,
  action and note. Any row can be inverted to audit the table.
- `run_log.json` — input sha256, engine version, rules sha256, timings, stage
  errors. Deterministic: same input → byte-identical output.

## Licence

MIT. The demo data in `examples/tiny_case` is synthetic and must not be cited as
experimental data.
