# Auditing a run in five minutes

Use this when a human (or a grader) asks "why should I believe your cleaned
table?". Every step is `cat` + one arithmetic check; no trust required.

## 0. Did it actually run?

```bash
python3 -c "import json;d=json.load(open('OUT/result.json'));print(d['status'], d['summary'])"
python3 -c "import json;d=json.load(open('OUT/selfcheck.json'));print(d['passed'], d['n_failed']);[print(p) for p in d['problems']]"
```

`selfcheck.json.passed` must be `true`. If it is false, **read the problems
before reading anything else** — a failed check means the report and the table
disagree, which invalidates every downstream claim.

## 1. Row accounting

```bash
python3 - <<'PY'
import csv, json
out = json.load(open('OUT/run_log.json'))
for t in out['tables']:
    n = sum(1 for _ in csv.DictReader(open('OUT/' + t['cleaned_file'], encoding='utf-8')))
    print(t['name'], 'in', t['rows_in'], 'out', t['rows_out'], 'csv', n,
          'dropped', t['dropped'])
    assert n == t['rows_out'] == t['rows_in'] - t['dropped'], 'accounting mismatch'
print('rows reconcile')
PY
```

## 2. Missing count, recomputed independently

```bash
python3 - <<'PY'
import csv, json
rep = list(csv.DictReader(open('OUT/field_report.csv', encoding='utf-8')))
rows = list(csv.DictReader(open('OUT/cleaned_measurements.csv', encoding='utf-8')))
for r in rep:
    blank = sum(1 for x in rows if (x[r['field']] or '').strip() == '')
    claim = int(r['n_missing']) + int(r['n_below_lod'])
    print(r['field'], 'claim', claim, 'actual', blank, 'OK' if claim == blank else 'MISMATCH')
PY
```

## 3. Spot-check the audit trail

Pick any row from `issues.csv` and verify the cleaned table agrees:

```bash
head -5 OUT/issues.csv
# then confirm: cleaned[table][row_index][column] == value_after ("" when action=left_missing)
```

A row in `issues.csv` with `action=left_missing` **must** correspond to an empty
cell. A row with `action=unit_converted` must satisfy
`value_after == raw_parsed * factor` (factor is in the `note`).

## 4. Confirm nothing was imputed

```bash
python3 - <<'PY'
import json
r = json.load(open('OUT/rules_applied.json'))
bad = [x for x in r if any(w in x['action'] for w in ('impute','fill','interpolat'))]
print('imputation rules:', bad or 'none')
print('summary.values_imputed =', json.load(open('OUT/result.json'))['summary']['values_imputed'])
PY
```

Both must be empty / zero. There is no fill code path in `clean.py` at all —
this is a check that the *rules file* was not edited to add one.

## 5. Confirm the inputs were not touched

```bash
python3 - <<'PY'
import hashlib, json, pathlib
prov = json.load(open('OUT/result.json'))['provenance']['inputs']
for i in prov:
    snap = pathlib.Path('OUT') / i['snapshot']
    h = hashlib.sha256(snap.read_bytes()).hexdigest()
    print(i['path'], 'OK' if h == i['sha256'] else 'CHANGED')
PY
```

## 6. Reproduce from scratch

```bash
rm -rf /tmp/rerun
python3 scripts/clean.py --input-dir INPUT --output-dir /tmp/rerun
diff <(python3 -c "import json;print(json.load(open('OUT/quality_report.json'))['summary'])") \
     <(python3 -c "import json;print(json.load(open('/tmp/rerun/quality_report.json'))['summary'])")
```

Deterministic by construction: no random seeds, no timestamps inside numbers,
tables sorted by source order, JSON keys in fixed order. A diff means either the
inputs changed (compare sha256) or someone edited an output by hand.

## What a *bad* run looks like

| smell | likely cause |
|---|---|
| one field at 100% missing | wrong delimiter or wrong encoding — check `run_log.json → tables[].encoding/delimiter` |
| a numeric field at 0% numeric | column classified as text (has no unit and <30% numbers); add `type`/`unit` to the dictionary |
| `R-UNIT-99` on every field | the unit table lacks that discipline's units; add them, do not guess factors |
| hundreds of `R-ANO-02` flags | physical limits are in the source unit while values were converted, or the column is near-constant |
| `selfcheck.passed = false` | the report was edited after the table was written — re-run, never patch |
| `status: "partial"` | at least one stage raised; `run_log.json → stage_errors` has the traceback tail |
