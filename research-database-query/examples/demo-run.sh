#!/usr/bin/env bash
# Run the synthetic demo and check determinism. Writes only to $1.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$HERE/.." && pwd)"
OUT="${1:-./demo-out}"
rm -rf "$OUT"
python3 "$SKILL_DIR/scripts/db_analyze.py" --input-dir "$HERE/tiny_case" \
  --output-dir "$OUT" --work-dir "$OUT/_w"
python3 - "$OUT" <<'PY'
import json, sys
out = sys.argv[1]
r = json.load(open(out + "/result.json", encoding="utf-8"))
print("status:", r["status"], "| tables:", r["summary"]["n_tables"],
      "| queries:", r["summary"]["n_queries"], "| ok:", r["summary"]["n_ok"])
for q in r["results"]:
    print("  q%02d" % q["query_index"], q["columns"], q["preview"][:2])
PY
python3 "$SKILL_DIR/scripts/db_analyze.py" --input-dir "$HERE/tiny_case" \
  --output-dir "$OUT.rerun" --work-dir "$OUT.rerun/_w" >/dev/null
for f in schema.json queries.json data_quality.json result.json; do
  if diff -q "$OUT/$f" "$OUT.rerun/$f" >/dev/null; then echo "identical: $f"; else echo "DIFFERS: $f" >&2; exit 1; fi
done
rm -rf "$OUT.rerun"
echo "done: $OUT"
