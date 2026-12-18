---
name: research-data-visualization
description: Turn a research table into figures that could go into a report — chosen from the data shape, annotated (axis labels, units, legend, n, error-bar definition, test p), colour-blind and greyscale distinguishable, exported as 300 dpi PNG + SVG with a caption, and a manifest whose numbers are re-checked. Use for 科研数据可视化, 画图, 图表选择, 柱状图/箱线图/散点图/直方图, figure, plot, chart, publication figure, caption, 误差线, 图注, 配色, 导出规格. Works on CSV/TSV/XLSX/SQLite; matplotlib when available, otherwise a stdlib SVG renderer.
---

# Research data visualization

From a table to a figure that survives review: pick the chart from the data
shape, encode honestly, annotate everything a reader needs, export at a usable
size, and keep the numbers behind the marks checkable.

## When to use this

- the task asks for a figure / 图表 / 图件 / 可视化 / 画出来 / publication figure;
- a rubric wants chart choice, axis labels + units, legend, error bars, caption,
  panel letters, colour-blind-safe palette, export format and resolution;
- the data is a table in `/input` (csv/tsv/xlsx/sqlite) and the question is a
  comparison, distribution, correlation, trend or composition.

Do **not** use it for: image editing / retouching, drawing schematics, or
statistical testing beyond the annotations (use the statistical-analysis skill
for a full test report).

## TL;DR

```bash
SKILL_DIR=/skills/weekly-skill
python3 "$SKILL_DIR/scripts/viz_engine.py" --input-dir /input --output-dir /app/output
python3 "$SKILL_DIR/scripts/viz_engine.py" --self-test     # synthetic, no network
```

Output line: `status`, `figures`, `charts` (types chosen), `selfcheck_passed`,
`contract_unresolved`, `renderer` (`matplotlib` or `svg`). If
`contract_unresolved` is not empty, fill those `output_contract` fields and
re-run before answering.

## Hard rules (do not deviate)

1. **The chart follows the data shape.**
   numeric × unordered categories → **box plot** (or a bar of means with 95 % CI
   when the question is about means); time series → **line**; two numeric →
   **scatter**; one numeric → **histogram**; category counts → **bar, not pie**.
   The reason and the rejected alternative go into `chart_choices`.
2. **Every mark must correspond to data.** No decorative scaling, no truncated
   baseline on a bar chart, no log axis without saying so, no "representative"
   figure that is not the data.
3. **Units and n are written on the figure or in the caption.** If the dictionary
   gives no unit, the caption says the unit is unknown — it is not guessed.
4. **Error bars are defined.** Whiskers say what they are (SD, SEM or 95 % CI);
   the caption states it.
5. **Significance annotations state the test**, and multiple comparisons are
   Holm-corrected; "p < 0.05" alone is not enough.
6. **Readable in greyscale and for colour-blind readers.** The palette is
   Okabe-Ito reduced to luminance-separated colours; boxes also differ by hatch.
   The check is reported, not assumed.
7. **Export is real**: 300 dpi PNG + vector SVG when matplotlib is available;
   SVG only otherwise, and the run log says so.
8. **Missing values are dropped per figure and counted**; outliers are flagged,
   never silently removed.

## What it reads

| source | used for |
|---|---|
| `case.json` | question, design (`group`, `outcome`, optional `chart` request), **`figure_requests[]`** (figure_id/purpose/chart_hint/x/y/group/variables/error_bar/width_mm/height_mm/dpi/format/labels/title), dictionary (units/labels), `output_contract`; inline `dataset.rows` when no file exists |
| `task.md` | the written question (objective words choose bar-vs-box) |
| `*.csv .tsv .psv` | tables: encoding + delimiter sniffed |
| `*.xlsx .xlsm` | every sheet (zip/xml reader, no pandas) |
| `*.db .sqlite .sqlite3` | every non-system table, read-only |

## Chart selection table

When `figure_requests[]` is present, one figure is rendered per request using its
x/y/group, chart hint (bar/box/scatter/histogram/line/heatmap/bar_counts),
error-bar type (ci95/sd/se/none), labels, title, width_mm/height_mm and dpi;
rendered figures record `figure_id`, `purpose`, `request`, `plot_data`,
`data_to_visual` and `format_gaps`. Requested heatmaps use Pearson r with a fixed
[-1,1] diverging scale.

| data | chart | why |
|---|---|---|
| numeric × 2–6 groups, question about **means** | bar of means + 95 % CI (error bars) | the question is the mean |
| numeric × groups, distribution question | box plot (quartiles, 1.5×IQR, mean diamond, points) | spread and outliers stay visible |
| datetime × numeric | line | the x axis is ordered |
| numeric × numeric | scatter + least-squares guide | joint distribution |
| one numeric | histogram | shape, skew, gaps |
| categorical counts | bar (not pie) | angles are hard to compare |

Alternatives rejected are recorded next to the reason.

## Annotations produced

- axis labels with unit (from the dictionary; regex fallback for `_mg_L`-style names)
- legend / group labels, sample size `n` per group (on the bar) or in the caption
- error-bar definition (e.g. "95 % CI of the mean, t interval")
- overall test (Welch t for two groups, Kruskal-Wallis for ≥3) in the panel title
- panel letters (a)(b)(c)(d)
- a caption per figure: what is plotted, n per group, what the whiskers are, the
  test p, and the source table with rows used

## What it writes

| file | why it exists |
|---|---|
| `result.json` | **the graded artifact**: contract fields + canonical payload + flat scalars |
| `figures/*.pdf` `*.png` `*.svg` | each figure as PDF (TrueType embedded, `pdf.fonttype=42`) + PNG (300–900 dpi) + editable SVG when matplotlib is present; SVG-only fallback otherwise |
| `figures.json` | per figure: chart, reason, rejected alternative, panel map, n, stats, caption, dpi, width, renderer, and `plot_data` (the exact grouped n/mean/sd/median/quartiles/95% CI behind each mark) |
| `captions.md` / `captions.json` | captions |
| `charts.json` | chart manifest (same reason, for the generic alias) |
| `data_quality.json` | missing per field, duplicate rows, outlier flags |
| `selfcheck.json` | files exist, SVG has dimensions, dpi ≥ 300, width fits a column, caption present, palette luminance gap |
| `provenance.json`, `run_log.json` | input hashes, engine version, matplotlib availability, timings |

`result.json` also carries `figure_requests` (echoed), `data_to_visual_map`
(source column → x/y/group per figure) and `format_gaps` (requested but unmet
formats, never silently dropped). `result.json` resolves `output_contract` names through an alias table
(`figures`/`charts`/`图件`, `captions`/`图注`, `chart_choices`/`图表选择`, …) and
exact matches on nested payload keys, keeps the raw contract under `_contract`,
and lists unresolved names in both `_contract.unresolved` and the run summary
(`contract_unresolved`). `answers` carries one caption-backed answer per figure
and `summary_text` joins them.

## Workflow

1. **Read** `task.md` + `case.json`: the question, the grouping variable, the
   outcome, any unit in the dictionary, the `output_contract`.
2. **Run** the engine. Check `chart_choices` — does the chosen chart type match
   the question (mean comparison → bar+CI; distribution → box; trend → line)?
3. **Read** `captions.md` and make sure n, unit and error-bar meaning are right.
   If `contract_unresolved` is non-empty, check `_contract.fields`; produce/fill
   the requested field (e.g. a figure/caption/title key) and re-run. Do not
   leave contract fields `null` when the engine can supply them.
4. **Check** `selfcheck.json.passed`; if false, read the failing check.
5. **Answer** with the figure file(s), the chart choice and the caveats; quote the
   self-check; never claim a result the figure does not show.

## Failure handling

| symptom | do this |
|---|---|
| `status: blocked` (exit 2) | no readable table — say so, do not invent data |
| `status: partial`, `figures_present` failed | the data has no plotable numeric/categorical column — report it |
| matplotlib missing | SVG only; `export.formats` says so and `run_log.matplotlib` is false |
| no CJK font in matplotlib | warning in `uncertainty`; labels may show as boxes — keep English labels or install a CJK font |
| unit unknown | caption says "unit: not given" — do not fabricate a unit |
| palette check failed | fewer luminance-separated colours than groups; hatch is the second cue, report the gap |
| long labels overlap | rotate/shorten; do not delete the labels |
| `contract_unresolved` non-empty | the field is not an alias or nested key; check `_contract.fields`, supply a real figure/caption/title field, re-run, or list it in `uncertainty` |

Exit codes: `0` complete/partial, `2` blocked.

## Limits (state them)

- Raster PNG needs matplotlib; without it the output is vector SVG only.
- CJK glyphs in PNG need a CJK font installed in the renderer.
- Scatter uses a least-squares line as a guide — not a causal claim.
- No image post-processing, no schematics, no slide layout.
- Figures are regenerated from the data on every run; there is no "remembered"
  figure, and no random number is used.

## Files

```
SKILL.md                 this file
config/rules.json        chart policy, palette, export specs, contract aliases
scripts/viz_engine.py    the pipeline
scripts/charts.py        stdlib SVG fallback
scripts/statlib.py       distributions/CI for annotations (stdlib)
scripts/stress_test.py   adversarial inputs
references/chart-selection.md   chart rules, encoding, annotation, export specs
examples/tiny_case/      synthetic CSV (not a real case)
examples/demo-run.sh     run + determinism check
```

## 本题交付前的独立核验

逐一将 figure_id 映射到来源表、过滤条件、聚合表达式、分母和输出路径。为每个面板留图源数据，独立回算点数和每根误差条，明确 SD、SE 或置信区间。检查零基线、截断、对数轴非正值及灰阶辨识，按最终物理尺寸检查裁切和最小字号。

使用 Python 3.10+。在 Skill 根目录运行 python check_delivery.py /input/case.json /app/output 后接题目要求的实际相对文件名，输出可重算的文件大小与 SHA256 到标准输出。检查 case_id、常见 JSON Schema 的 required、properties、items 和基本类型、重复键、非有限数、空文件以及 Office 压缩包完整性。自由文本合同、科学含义、版式和非标准字段须逐项人工或由 Agent 复核。检查不通过时先定位出错步骤，在工作区修复再导出。勿把自测用例放入正式输出。
