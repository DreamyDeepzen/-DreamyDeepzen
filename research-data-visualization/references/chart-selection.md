# Chart selection, encoding and export specs

## Choose the chart from the data shape (and the question)

| data | question | chart | why not the alternative |
|---|---|---|---|
| numeric × 2–6 unordered groups | "do the means differ" | bar + 95 % CI | box hides the mean comparison; pie is wrong for numbers |
| numeric × groups | "distribution / spread / outliers" | box (quartiles, 1.5 IQR, mean diamond, points) | bar of means discards the distribution |
| datetime × numeric | "trend over time" | line | side-by-side bars break the order |
| numeric × numeric | "relationship" | scatter + least-squares guide | bins of a continuous variable are arbitrary |
| one numeric | "distribution" | histogram | pie has no meaning |
| categorical counts | "composition" | bar | angles are hard to compare; too many slices |

The engine writes the reason and the rejected alternative into `figures.json`
(`reason`, `rejected_alternatives`) and `chart_choices`.

## Encoding

- **Position** for magnitude; **length** for bars. Never **area** or **angle**
  for differences (jitter plots and pies exaggerate).
- **Colour**: Okabe-Ito (colour-blind safe) reduced to colours whose luminance
  differs by at least 0.06 — two Okabe-Ito colours (orange #E69F00 vs sky blue
  #56B4E9) have an almost identical luminance (gap 0.011) and collapse in
  greyscale. Boxes additionally alternate a hatch pattern (`//`) as a second cue.
- **One y axis**; do not put two measures with different units on two axes of one
  plot — use two panels instead.
- Log scale only when declared and when the ratio, not the difference, is the
  message; the caption must say it.

## Annotations (generated)

- axis title with unit (dictionary first; regex for `*_mg_L`-style names; else the
  caption says "unit not given")
- legend / group labels; `n` on bars or in the caption
- error-bar definition: "95 % CI of the mean (t interval)" or "whiskers 1.5×IQR"
- overall test in the panel title: Welch t (2 groups) / Kruskal-Wallis (≥3);
  pairwise Holm-corrected p is available from the statistical-analysis skill
- panel letters (a)(b)(c)(d)

## Readability

- base font 8 pt, ticks 7.5 pt, titles 9 pt (nothing below the 7 pt floor)
- no top/right spines, light dotted grid
- single column = 3.5 in; double column = 7.0 in
- labels rotated 30° when long — never deleted

## Export

| format | spec |
|---|---|
| PNG | 300 dpi, bbox tight, white background |
| SVG | vector, same figure |
| without matplotlib | SVG only; `export.formats` and `run_log.matplotlib` say so |

`selfcheck.json` verifies: every figure has a PNG (or SVG fallback), the SVG has
width/height, dpi ≥ 300, the width is one of the column widths, the caption is
present, and the palette's minimum luminance gap is ≥ 0.05.

## Captions

Each caption should let a reader who never sees the code understand the figure:

> Figure 1. Grouped comparison by species. (a) sepal length (setosa n=50,
> versicolor n=50, virginica n=50). Boxes show quartiles, whiskers 1.5×IQR,
> diamonds the mean; points are observations. Overall test: Kruskal-Wallis
> p < 0.001. Data: iris.csv (rows used: 150 of 150).

Missing values are dropped per figure and counted in `data_quality.json`;
outliers are flagged, never removed.
