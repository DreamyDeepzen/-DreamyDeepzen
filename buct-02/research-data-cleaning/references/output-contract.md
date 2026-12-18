# result.json — shape, contract mapping, and what to check

`result.json` is the graded artifact. It must carry **every field the case's own
`output_contract` declares**, plus `case_id`. It also always carries the full
canonical payload, so nothing is lost when a contract uses unusual names.

## Layout

```jsonc
{
  // ---- contract-declared fields, resolved by alias ----
  "case_id": "…",                  // always forced to the real case id
  "cleaned_table": ["cleaned_<table>.csv"],
  "quality_report": "quality_report.md",
  "issues": [ … ],                 // cell-level records, same as issues.csv
  "missing": { "<table>": { "<field>": {…} } },
  // …whatever else the case asked for…

  // ---- canonical payload, always present ----
  "status": "complete | partial | blocked",
  "field_report": "field_report.csv",
  "duplicates": [ … ],             // exact duplicate groups that were collapsed
  "near_duplicates": [ … ],         // typo-level suspects, flagged and left in place
  "outliers": [ … ],
  "unit_conversions": [ … ],
  "rules": [ … ],
  "provenance": { "inputs": [ {path, bytes, sha256, snapshot} ], "engine": {version, rules_sha256}, "snapshot_dir": "_input_snapshot" },
  "uncertainty": [ {scope, question, n?, needs?} ],
  "change_log": [ {step, table|rule_id, …} ],
  "summary": {
    "tables", "fields", "rows_in", "rows_out", "rows_dropped",
    "actions": {action: count}, "unit_conversions", "duplicate_rows_dropped",
    "outliers_flagged", "values_imputed": 0, "selfcheck_passed", "stage_errors"
  },
  "artifacts": { "<file>": "<sha256>" },
  "code": { "entrypoint": "scripts/clean.py", "version": "…", "reproduce": "…" },

  // ---- engine bookkeeping (underscore = not part of the contract) ----
  "_contract": { "path": ["output_contract"], "fields": [ … ], "filled": [ {field, resolved_from} ], "unresolved": [ … ], "raw": { … } },
  "_engine":   { "schema": "research-data-cleaning/1", "version": "…", "selfcheck": true, "n_checks": 27, "n_failed": 0 }
}
```

## How contract resolution works

1. The engine deep-searches the case for a contract block under any of
   `output_contract`, `contract`, `required_output(s)`, `deliverables`,
   `output_schema`, `expected_output`, `outputs`, `交付契约`.
2. It collects every field name in that block (dict keys, nested dict keys, or
   `{field: …}` / bare strings in a list).
3. Each name is normalised (lowercase, non-alphanumerics stripped) and looked up
   in the alias table below. First hit wins.
4. Unmatched names become `null` and are listed in `_contract.unresolved` —
   they are never filled with a guess.

| canonical | also matched |
|---|---|
| `case_id` | caseid, case, id, case_name |
| `status` | run_status, result_status |
| `cleaned_table` | cleaned_data, cleaned_dataset, clean_table, data_cleaned, table, output_table, cleaned_csv, result_table, cleaned |
| `quality_report` | data_quality_report, qc_report, report, quality, dq_report, report_path |
| `issues` | issue_log, cell_issues, records, problems, issue_list, flags |
| `missing` | missing_values, missing_summary, nulls, missing_report |
| `duplicates` | duplicate_groups, dups, dedup, duplicate_records |
| `near_duplicates` | near_duplicate, near_dups, 近似重复 || `outliers` | anomalies, anomaly, outlier_list, extremes |
| `unit_conversions` | conversions, unit_map, unit_mapping, unit_table |
| `rules` | rule_table, rules_applied, applied_rules, rule_log |
| `provenance` | sources, source, inputs, input_files |
| `uncertainty` | uncertainties, limitations, open_questions, unknowns |
| `change_log` | changelog, changes, transformations, transform_log |
| `summary` | findings, answer(s), results, conclusion(s), key_findings |
| `artifacts` | files, outputs, deliverables, output_files |
| `code` | script(s), pipeline, reproduce, reproduce_script |
| `field_report` | field_summary, per_field, column_report, field_stats, dictionary |

Extend the table in `config/rules.json → contract_aliases` when a case uses a
name that is not listed. That is the supported way to teach it a new contract.

## What a grader can verify without trusting prose

| claim | where it is checkable |
|---|---|
| "N missing cells in field X" | `field_report.csv` row X, and `sum(1 for r in cleaned if r[X]=="")` |
| "row count reconciled" | `selfcheck.json → row_reconciliation`, `run_log.json → tables` |
| "no value was imputed" | `summary.values_imputed == 0`, `selfcheck` `no_imputation`, and the absence of any fill rule in `rules_applied.json` |
| "duplicate kept row 2" | `duplicates.json` entry with `note: kept row_index=2 (decided_by=…)` |
| "unit µg/mL → mg/L, factor 1" | `unit_conversions.json` `note` field |
| "this outlier was kept, not deleted" | `outliers.json` + `issues.csv` `action=flag_and_keep*` |
| "inputs unchanged" | `provenance.inputs[].sha256` vs the snapshot bytes |
| "the run is reproducible" | `run_log.json` rules sha256 + engine version + `code.reproduce` |

## Hand-written additions that are allowed

If a case needs a field the engine cannot produce (for example a domain
conclusion), add it in a small wrapper after the run, and record it in
`_contract.filled` with `resolved_from: "manual"`. Do not silently overwrite an
engine-produced field.
