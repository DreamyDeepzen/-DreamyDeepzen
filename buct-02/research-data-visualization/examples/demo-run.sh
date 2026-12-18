#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$HERE/.." && pwd)"
OUT="${1:-./demo-out}"
rm -rf "$OUT"
python3 "$SKILL_DIR/scripts/viz_engine.py" --input-dir "$HERE/tiny_case" \
  --output-dir "$OUT" --work-dir "$OUT/_w"
python3 - "$OUT" <<'PY'
import json, sys
out = sys.argv[1]
r = json.load(open(out + "/result.json", encoding="utf-8"))
print("status:", r["status"], "| figures:", len(r.get("figures") or []))
for f in r.get("figures") or []:
    print(" ", f.get("chart"), "|", f.get("reason"))
print("captions:", (r.get("captions") or [{}])[0].get("caption", "")[:160])
PY
python3 "$SKILL_DIR/scripts/viz_engine.py" --input-dir "$HERE/tiny_case" \
  --output-dir "$OUT.rerun" --work-dir "$OUT.rerun/_w" >/dev/null
for f in figures.json captions.json data_quality.json; do
  if diff -q "$OUT/$f" "$OUT.rerun/$f" >/dev/null; then echo "identical: $f"; else echo "DIFFERS: $f" >&2; exit 1; fi
done
rm -rf "$OUT.rerun"
echo "done: $OUT"
