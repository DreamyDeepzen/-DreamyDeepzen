# Rules reference — ids, sentinel vocabulary, units

Everything on this page is data, not code: it lives in `config/rules.json` and
can be corrected without touching `scripts/clean.py`. Re-run after editing; all
counts in the report are recomputed.

## Rule ids

| id | action | meaning |
|---|---|---|
| `R-HDR-01` | `preamble_skipped` | comment/preamble lines before the real header were excluded from the data (count and first lines recorded) |
| `R-ENC-01` | `encoding_low_confidence` | the file only decoded through a last-resort encoding, or undecodable bytes were dropped (count recorded) |
| `R-TAB-01` | `table_has_no_data_rows` | header only — reported instead of silently producing an empty table |
| `R-COL-01` | `column_kind_inferred` | a column was classified as text (no measurement) vs measured |
| `R-KEY-01` | `keys_resolved` | which column(s) form the record key |
| `R-MISS-01` | `left_missing` | empty cell — kept empty |
| `R-MISS-02` | `left_missing` | `NA`/`null`-style token **in a text column** — kept empty |
| `R-SENT-00` | `left_missing` | a sentinel declared for that field in the dictionary |
| `R-SENT-01` | `left_missing` | a global sentinel token (see table below) |
| `R-SENT-02` | `flagged_censored` | `<LOD` — LOD captured, value withheld |
| `R-SENT-03` | `flagged_censored` | `>limit` |
| `R-SENT-04` | `left_missing` | numeric sentinel such as `-999` or `9999` |
| `R-NUM-01` | `format_normalized` | thousands separator / decimal comma / `×10^n` / scientific |
| `R-NUM-02` | `format_normalized` | value with an uncertainty (`1.2±0.1`) — value kept, uncertainty recorded |
| `R-NUM-03` | `format_normalized` | value with a source flag (`3.4*`) |
| `R-TXT-01` | `kept_as_text` | non-numeric content in a text column |
| `R-UNIT-01` | `unit_converted` | same-dimension conversion applied |
| `R-UNIT-99` | `unit_unresolved_left_as_is` | unknown/ambiguous unit — untouched, reported |
| `R-DUP-00` | `dedup_skipped_no_key` | no key could be resolved |
| `R-DUP-01` | `duplicate_group_collapsed` | duplicate group; kept row + criterion recorded |
| `R-DUP-02` | `near_duplicate_flagged` | two sample ids differ only by a typo and the rest of the row is identical — **flagged, never merged** |
| `R-DUP-03` | `near_duplicate_scan_capped` | table too large for a full pairwise scan; the cap is reported rather than silently truncated |
| `R-ANO-01` | `flagged_not_removed` | outside the dictionary's physical limits |
| `R-ANO-02` | `flagged_not_removed` | robust-z extreme **and** above the minimum effect size |
| `R-ANO-03` | `distribution_check_no_extreme` | distribution checked, nothing passed both criteria |

## Sentinel vocabulary

| class | tokens (matched case-insensitively on the whole cell) |
|---|---|
| `missing_record` | *(empty)*, `na`, `n/a`, `n.a.`, `nan`, `null`, `none`, `nil`, `#n/a`, `?`, `??`, `--`, `...`, `—`, `–` |
| `not_detected` | `nd`, `n.d.`, `n/d`, `not detected`, `未检测`, `未检出`, `未测`, `无` |
| `below_detection_limit` | `<lod`, `bdl`, `below lod`, `below detection limit`, `低于检出限`, `<loq`, `nd*` |
| `invalid_sentinel` | `-999`, `-9999`, `-99999`, `9999`, `99999`, `-1e9`, `-9e9`, `inf`, `-inf`, `error`, `err`, `#div/0!` |
| `not_applicable` | `not applicable`, `不适用` |

Regex patterns add: `<0.01` → censored (LOD = 0.01); `>5` → censored;
`1.2±0.1` → 1.2 + flag; `3.4*` → 3.4 + flag; any `^9{3,}$` → invalid.

**Text columns only honour `missing_record`.** That is why `below LOD` in a
remarks column survives instead of being deleted — a real bug this repository
was built to avoid.

A column is classified as text when any of these hold, and measured otherwise:

1. the dictionary says `type: string/text/…`;
2. it is the record key, or its name matches a `primary_key` / `time` / `group`
   role — **integer sample ids are labels, not measurements**, so they are never
   unit-converted or flagged as outliers;
3. it has no unit / min / max **and nothing in it parses as a number**.

Rule 3 is deliberately one-sided: a measured column that is mostly `ND` still
contains numbers, so it stays numeric — otherwise those numbers would silently
become strings and escape unit conversion and outlier checks.

### Missing vs not-detected vs true zero

| source cell | status | cleaned table | report |
|---|---|---|---|
| `0`, `0.0`, `0,00` | ok | `0` | counted as numeric, **not** missing |
| *(blank)* | missing | empty | `n_missing` |
| `NA`, `null` | missing | empty | `n_missing` |
| `ND`, `未检测` | missing | empty | `n_not_detected` |
| `<0.01` | censored | empty | `n_below_lod`, LOD in `issues.csv` |
| `-999` | missing | empty | `n_invalid_sentinel` |

## Unit table

Conversion only happens when **both** the source and the target unit resolve to
the **same dimension**. Factors are "to the dimension base".

| dimension | base | units (factor) |
|---|---|---|
| `concentration_mass` | mg/L | mg/L 1, ppm 1, µg/mL 1, µg/ml 1, mg/mL 1000, g/L 1000, µg/L 0.001, ng/mL 0.001, ppb 0.001, ng/L 1e-6 |
| `concentration_amount` | mol/L | M 1, mM 0.001, µM 1e-6, nM 1e-9, pM 1e-12 |
| `mass` | g | kg 1000, g 1, mg 1e-3, µg 1e-6, ng 1e-9 |
| `volume` | L | L 1, mL 1e-3, µL 1e-6, m³ 1000 |
| `length` | m | m 1, cm 1e-2, mm 1e-3, µm 1e-6, nm 1e-9, Å 1e-10 |
| `time` | s | s 1, min 60, h 3600, d 86400 |
| `temperature` | K | affine: °C `x+273.15`, K `x`, °F `(x-32)*5/9+273.15` |
| `pressure` | Pa | Pa 1, kPa 1e3, MPa 1e6, bar 1e5, atm 101325, torr 133.322368 |
| `energy` | J | J 1, kJ 1e3, eV 1.602176634e-19, cal 4.184, kWh 3.6e6 |
| `dimensionless` | 1 | % 0.01 |

Where the target comes from, in priority order:

1. `target_unit` on the dictionary field (`归一单位` / `display_unit` also work);
2. the unit written in the column header (`As (µg/mL)`, `T [K]`, `_mg_L`);
3. otherwise the source unit — i.e. no conversion, values preserved verbatim.

Unit strings are matched after removing spaces, `·`, `*` and mapping
`μ`/`µ` → `u`; `degC`/`degF` collapse to `C`/`F`. A unit that is not in the
table is **not** guessed: the cell keeps its value and the run records
`R-UNIT-99` with the offending unit string.

## Thresholds worth knowing

| key | default | effect |
|---|---|---|
| `anomaly.robust_z_threshold` | 3.5 | MAD-based z cutoff |
| `anomaly.min_relative_effect` | 0.1 | a value must deviate ≥10% from the median **as well** — stops near-constant columns from being all-flagged |
| `anomaly.min_rows_for_distribution_check` | 8 | below this, only physical limits apply |
| `dedup.keep_rule_order` | most_non_missing → first_in_source | which row survives a duplicate group |
| `rounding.report_decimals` | 9 | significant digits written for converted numbers |
| `guards.max_cell_records` | 200000 | cap on `issues.csv` rows (truncation is visible in the row count) |
