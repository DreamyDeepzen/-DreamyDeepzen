# Synthetic demo case (NOT an official case)

`measurements.csv` is invented. It is not experimental data and must not be
cited or uploaded as a result. Its only purpose is to exercise one cleaning
fault per row so that the engine's behaviour is visible end to end, and to serve
as the "minimal call example" for this skill.

| row | injected fault | expected handling |
|---|---|---|
| `A-02` | `N/A` in a measured column, `-999` in temperature | both become empty; `n_missing=1`, `n_invalid_sentinel=1` |
| `A-03` / `a03` | same sample, different casing | one row kept, the other dropped with `decided_by` recorded |
| `A-03` | `<0.05` | censored: LOD 0.05 recorded, cell left empty, counted as `n_below_lod` |
| `A-04` | `"1,250"` | thousands separator parsed to 1250 mg/L → 1 250 000 µg/L, then flagged `above_max` |
| `A-05` | `0` | **true zero**, stays `0`, not counted as missing |
| `A-06` | `9.8e-1` | scientific notation parsed to 0.98 mg/L → 980 µg/L |
| `A-07` | `-2.0` | below physical minimum: flagged, **kept**, not deleted |
| remark | free text containing `below LOD` | text column, so it is preserved verbatim |

## Run it

```bash
python3 scripts/clean.py \
  --input-dir examples/tiny_case \
  --output-dir /tmp/demo-out \
  --rules config/rules.json
```

## What the output looks like (illustrative, from synthetic input)

```text
{"status": "complete", "case_id": "demo-synthetic-ammonium", "tables": 1,
 "rows": 7, "issues": 8, "selfcheck_passed": true, "contract_fields": 9}
```

`cleaned_measurements.csv` — empty cells stayed empty, `0` survived as a real
value, the remark kept its text, and NH4 is now in the reporting unit µg/L:

```csv
sample_id,NH4_mg_L,pH,T_degC,remark
A-01,12400,7.1,18.2,ok
A-02,,7,,missing
A-03,,6.9,17.8,below LOD
A-04,1250000,7.2,18,thousand separator
A-05,0,7.3,18.1,"true zero, not missing"
A-06,980,7.1,18.4,scientific notation
A-07,-2000,7.1,18.2,impossible negative
```

The two `physical_impossible` rows appear in `outliers.json` with their limits
(`0 … 50000` µg/L, scaled from the dictionary's `0 … 50` mg/L) and are **kept**,
never deleted.

> This excerpt is an illustration of the interface produced from synthetic data.
> It is not a formal case result and carries no evidentiary weight.
