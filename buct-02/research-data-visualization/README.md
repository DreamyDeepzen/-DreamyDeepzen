# research-data-visualization

A figure skill for agent harnesses: choose the chart from the data shape,
annotate it, export it at a usable size, and keep the numbers behind the marks
checkable.

**Design principle: every visual element must correspond to the source data, and
the reason for the chart type is recorded, not implied.**

## Quick start

```bash
python3 scripts/viz_engine.py --input-dir /input --output-dir /app/output
python3 scripts/viz_engine.py --self-test          # synthetic, no network
python3 scripts/stress_test.py                      # 11 adversarial cases
```

Python 3.8+, standard library only; matplotlib is optional (PNG 300 dpi + SVG).
Without it the same charts are written as SVG by `scripts/charts.py`.

## What it does

| data shape | chart | annotation |
|---|---|---|
| numeric × 2–6 groups, mean question | bar + 95 % CI | n on the bar, error-bar definition in the caption |
| numeric × groups, distribution question | box (quartiles, 1.5 IQR, mean diamond) | overall test p |
| datetime × numeric | line | axis labels with units |
| numeric × numeric | scatter + least-squares guide | r, p, n |
| one numeric | histogram | unit from the dictionary |
| category counts | bar (not pie) | n |

Colour: Okabe-Ito reduced to luminance-separated colours, hatch as the greyscale
second cue; `selfcheck.json` reports the minimum luminance gap.

## Evidence, not claims

- `figures.json` — chart, reason, rejected alternative, panels, n, stats, caption, dpi, width, renderer
- `captions.md` — a caption that can be read without the code
- `selfcheck.json` — files exist, SVG dimensions, dpi ≥ 300, width in (3.5, 7.0),
  caption present, palette luminance gap
- `provenance.json`, `run_log.json` — input hashes, engine version, matplotlib availability

## Layout

```
SKILL.md                          agent entry point
config/rules.json                 chart policy, palette, export specs, aliases
scripts/viz_engine.py             the pipeline
scripts/charts.py                 stdlib SVG fallback
scripts/statlib.py                CI/test annotations (stdlib)
scripts/stress_test.py            11 adversarial scenarios
references/chart-selection.md     chart rules, encoding, export specs
examples/tiny_case/               synthetic demo
examples/demo-run.sh              run + determinism check
```

## Licence

MIT. `examples/tiny_case` is synthetic and must not be cited as experimental data.
