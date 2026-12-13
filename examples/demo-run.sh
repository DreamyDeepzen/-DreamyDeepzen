#!/usr/bin/env bash
# Regenerate the synthetic demo end to end. Safe to run anywhere: writes only
# to a directory you pass as $1 (default ./demo-out).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$HERE/.." && pwd)"
OUT="${1:-./demo-out}"

rm -rf "$OUT"

echo "== 1. run the pipeline on the synthetic case =="
python3 "$SKILL_DIR/scripts/clean.py" \
  --input-dir "$HERE/tiny_case" \
  --output-dir "$OUT" \
  --rules "$SKILL_DIR/config/rules.json"

echo
echo "== 2. cleaned table =="
cat "$OUT/cleaned_measurements.csv"

echo
echo "== 3. field findings =="
cat "$OUT/field_report.csv"

echo
echo "== 4. self-check (must print true / 0) =="
python3 -c "import json;d=json.load(open('$OUT/selfcheck.json'));print(d['passed'],d['n_failed'],d['n_checks'])"

echo
echo "== 5. contract resolution =="
python3 -c "import json;d=json.load(open('$OUT/result.json'));c=d['_contract'];print('filled:',[x['field'] for x in c['filled']]);print('unresolved:',c['unresolved'])"

echo
echo "== 6. determinism: run again and compare quality_report.json =="
python3 "$SKILL_DIR/scripts/clean.py" --input-dir "$HERE/tiny_case" \
  --output-dir "$OUT.rerun" --rules "$SKILL_DIR/config/rules.json" >/dev/null
if diff -q "$OUT/quality_report.json" "$OUT.rerun/quality_report.json" >/dev/null; then
  echo "identical across runs"
else
  echo "DIFFERS across runs - investigate before shipping" >&2
  exit 1
fi
rm -rf "$OUT.rerun"

echo
echo "done: $OUT"
