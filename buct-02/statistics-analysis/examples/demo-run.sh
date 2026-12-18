#!/usr/bin/env bash
# Regenerate the synthetic demo and assert determinism. Writes only to $1.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$HERE/.." && pwd)"
OUT="${1:-./demo-out}"

rm -rf "$OUT"

echo "== 1. run =="
python3 "$SKILL_DIR/scripts/stats_analyze.py" \
  --input-dir "$HERE/tiny_case" --output-dir "$OUT" --work-dir "$OUT/_w"

echo
echo "== 2. primary test and effect size =="
python3 - "$OUT" <<'PY'
import json, sys
out = sys.argv[1]
c = json.load(open(out + "/comparisons.json", encoding="utf-8"))[0]
print("primary:", c["primary"], "|", c["primary_test"].get("name"))
print("p:", c["primary_test"].get("p"))
print("effect:", c.get("effect_size"))
print("ci95 diff:", c.get("ci95_mean_difference"))
PY

echo
echo "== 3. self-check =="
python3 -c "import json;d=json.load(open('$OUT/selfcheck.json'));print(d['passed'],d['n_failed'],d['n_checks'])"

echo
echo "== 4. determinism =="
python3 "$SKILL_DIR/scripts/stats_analyze.py" --input-dir "$HERE/tiny_case" \
  --output-dir "$OUT.rerun" --work-dir "$OUT.rerun/_w" >/dev/null
for f in comparisons.json descriptive.json correlations.json contingency.json; do
  if diff -q "$OUT/$f" "$OUT.rerun/$f" >/dev/null; then
    echo "identical: $f"
  else
    echo "DIFFERS: $f" >&2
    exit 1
  fi
done
rm -rf "$OUT.rerun"

echo
echo "done: $OUT"
