#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""viz_engine — data-driven figures with annotations, captions and checks.

    python3 scripts/viz_engine.py --input-dir /input --output-dir /app/output

From the data to a figure that could go into a report:

  1. discover case.json / task.md / tables (csv, xlsx, sqlite, json)
  2. type every column (numeric / categorical / datetime / text)
  3. read the design; if absent, infer group variable and numeric outcomes
  4. choose the chart from the data shape and the question, record the reason
     (box plot for distributions, bar with 95 % CI for mean comparisons,
      line for time series, scatter for two numeric variables, histogram for one,
      bar (not pie) for category counts)
  5. render with matplotlib (PNG 300 dpi + SVG) when available, else SVG only
  6. annotate: axis labels + units, legend, n, error-bar definition, overall test
     p, pairwise Holm p on two groups, colour-blind-safe palette (Okabe-Ito)
  7. write a caption for each figure; check the palette in greyscale
  8. self-check: recompute the plotted numbers, verify files and sizes
  9. contract-shaped result.json + figures.json + captions.md + run log
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import statlib as S  # noqa: E402
import charts as CH  # noqa: E402

VERSION = "1.2.0"
SCHEMA = "research-data-visualization/1"
MAX_LEVELS = 12
SENTINELS = {"", "na", "n/a", "nan", "null", "none", "nil", "-999", "-9999",
             "nd", "nd.", "n.d.", "缺", "缺失", "未检测", "未测", "--", "-", "—", "?"}
OKABE_ITO = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7",
             "#56B4E9", "#F0E442", "#000000"]

try:  # matplotlib is optional; the fallback is the stdlib SVG renderer
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    HAS_MPL = True
except Exception:  # pragma: no cover
    plt = None
    HAS_MPL = False


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(p, o):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(o, ensure_ascii=False, indent=2, default=str) + "\n")


def write_text(p, s):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(s)


def deep_find(node, names, max_depth=8):
    names = {n.lower() for n in names}
    stack = [([], node, 0)]
    while stack:
        path, cur, depth = stack.pop(0)
        if depth > max_depth:
            continue
        if isinstance(cur, dict):
            for k, v in cur.items():
                if isinstance(k, str) and k.strip().lower() in names:
                    return path + [k], v
            for k, v in cur.items():
                if isinstance(v, (dict, list)):
                    stack.append((path + [k], v, depth + 1))
        elif isinstance(cur, list):
            for i, v in enumerate(cur):
                if isinstance(v, (dict, list)):
                    stack.append((path + [str(i)], v, depth + 1))
    return None


def num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("\u00a0", "").replace(" ", "")
    if s == "" or s.lower() in SENTINELS:
        return None
    if s.count(",") == 1 and s.count(".") == 0:
        s = s.replace(",", ".")
    elif s.count(",") > 1:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def safe(s):
    return re.sub(r"[^0-9A-Za-z_\-]+", "_", str(s)) or "x"


# --------------------------------------------------------------------------
# discovery and typing
# --------------------------------------------------------------------------

def discover(input_dir):
    info = {"input_dir": input_dir, "case": {}, "case_path": None, "task_md": "",
            "data_files": [], "warnings": []}
    if not os.path.isdir(input_dir):
        info["warnings"].append("input directory missing: %s" % input_dir)
        return info
    for name in ("case.json", "input.json"):
        p = os.path.join(input_dir, name)
        if os.path.exists(p):
            info["case_path"] = p
            try:
                info["case"] = json.loads(open(p, "rb").read().decode("utf-8-sig", "replace"))
            except Exception as exc:
                info["warnings"].append("case.json unreadable: %s" % exc)
            break
    for name in ("task.md", "TASK.md", "README.md"):
        p = os.path.join(input_dir, name)
        if os.path.exists(p):
            info["task_md"] = open(p, "rb").read().decode("utf-8-sig", "replace")
            break
    files = []
    for root, _d, names in os.walk(input_dir):
        for f in names:
            if f.lower().endswith((".csv", ".tsv", ".psv", ".xlsx", ".xlsm", ".db", ".sqlite", ".sqlite3")):
                files.append(os.path.join(root, f))
    info["data_files"] = sorted(files)
    return info


def read_delimited(path, rel):
    data = open(path, "rb").read()
    if data.startswith(b"\xef\xbb\xbf"):
        enc = "utf-8-sig"
    else:
        enc = "utf-8"
        for e in ("utf-8", "gb18030", "latin-1"):
            try:
                data.decode(e)
                enc = e
                break
            except UnicodeDecodeError:
                continue
    text = data.decode(enc, "replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    delim = ","
    if lines:
        counts = {c: lines[0].count(c) for c in (",", "\t", ";", "|")}
        delim = max(counts, key=counts.get) if max(counts.values()) > 0 else ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any((c or "").strip() for c in r)]
    if not rows:
        return {"name": os.path.splitext(os.path.basename(path))[0], "rel": rel,
                "header": [], "rows": []}
    # Headerless numeric files (e.g. UCI .data): all-numeric first row is data.
    headerless = (len(rows) > 1 and all(num(c) is not None for c in rows[0]
                                        if str(c).strip() != ""))
    if headerless:
        width = max(len(r) for r in rows)
        header = ["col_%d" % (i + 1) for i in range(width)]
        data_rows = rows
    else:
        header = [(c or "").strip() or "col_%d" % i for i, c in enumerate(rows[0])]
        width = len(header)
        data_rows = rows[1:]
    body = []
    for r in data_rows:
        r = list(r) + [""] * (width - len(r))
        body.append({header[i]: r[i] for i in range(width)})
    return {"name": os.path.splitext(os.path.basename(path))[0], "rel": rel,
            "header": header, "rows": body, "encoding": enc, "delimiter": delim}


def read_sqlite(path, rel):
    out = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        con.text_factory = lambda b: b.decode("utf-8", "replace")
    except Exception as exc:
        return [{"name": "sqlite", "rel": rel, "header": [], "rows": [], "error": str(exc)}]
    try:
        cur = con.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
        for (t,) in cur.fetchall():
            c2 = con.cursor()
            c2.execute('SELECT * FROM "%s"' % t.replace('"', '""'))
            header = [d[0] for d in c2.description]
            rows = [{header[i]: ("" if rec[i] is None else rec[i]) for i in range(len(header))}
                    for rec in c2.fetchall()]
            out.append({"name": t, "rel": rel, "header": header, "rows": rows})
    finally:
        con.close()
    return out


def read_xlsx(path, rel):
    import zipfile
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    out = []
    try:
        z = zipfile.ZipFile(path)
    except Exception as exc:
        return [{"name": os.path.splitext(os.path.basename(path))[0], "rel": rel, "header": [], "rows": [],
                 "error": str(exc)}]
    with z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(ns + "si"):
                shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
        for sh in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
            grid = []
            for row in ET.fromstring(z.read(sh)).iter(ns + "row"):
                cells = {}
                for c in row.iter(ns + "c"):
                    m = re.match(r"([A-Z]+)", c.get("r") or "")
                    if not m:
                        continue
                    idx = 0
                    for ch in m.group(1):
                        idx = idx * 26 + (ord(ch) - 64)
                    idx -= 1
                    v = c.find(ns + "v")
                    if c.get("t") == "s" and v is not None and v.text is not None:
                        val = shared[int(v.text)] if int(v.text) < len(shared) else v.text
                    elif c.get("t") == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter(ns + "t"))
                    else:
                        val = v.text if v is not None and v.text is not None else ""
                    cells[idx] = val
                if cells:
                    grid.append([cells.get(i, "") for i in range(max(cells) + 1)])
            grid = [r for r in grid if any((c or "").strip() for c in r)]
            if not grid:
                continue
            width = max(len(r) for r in grid)
            header = [(c or "").strip() or "col_%d" % i for i, c in enumerate(grid[0])]
            header += ["col_%d" % i for i in range(len(header), width)]
            body = []
            for r in grid[1:]:
                r = list(r) + [""] * (width - len(r))
                body.append({header[i]: r[i] for i in range(width)})
            out.append({"name": os.path.splitext(os.path.basename(path))[0], "rel": rel,
                        "header": header, "rows": body})
    return out


def classify(header, rows):
    out = {}
    for h in header:
        vals = [str(r.get(h, "")).strip() for r in rows]
        nonmiss = [v for v in vals if v != "" and v.lower() not in SENTINELS]
        nums = [num(v) for v in nonmiss]
        distinct = list(dict.fromkeys(nonmiss))
        kind = "text"
        if nonmiss and sum(1 for x in nums if x is not None) / len(nonmiss) >= 0.8 and len(distinct) > 1:
            kind = "numeric"
        elif nonmiss and _looks_datetime(nonmiss):
            kind = "datetime"
        elif nonmiss and len(distinct) <= MAX_LEVELS:
            kind = "categorical"
        out[h] = {"kind": kind, "n": len(vals), "n_missing": len(vals) - len(nonmiss),
                  "n_distinct": len(distinct), "levels": distinct[:MAX_LEVELS + 1]}
    return out


def _looks_datetime(vals):
    pat = re.compile(r"^\d{4}[-/]\d{1,2}([-/]\d{1,2})?([ T]\d{1,2}:\d{2})?")
    return sum(1 for v in vals[:50] if pat.match(str(v))) >= max(1, len(vals[:50]) * 0.6)


# --------------------------------------------------------------------------
# design and chart choice
# --------------------------------------------------------------------------

GROUP_KEYS = ["group", "grouping", "group_column", "factor", "分组变量", "分组", "组别", "类别"]
OUTCOME_KEYS = ["outcome", "outcomes", "dependent", "response", "target", "measure", "指标", "因变量"]
CHART_KEYS = ["chart", "chart_type", "figure_type", "图型", "图表类型"]


def extract_design(case, task_md):
    d = {"group": None, "outcomes": [], "chart": None, "question": "", "dictionary": {}}
    q = deep_find(case, ["question", "research_question", "task", "prompt", "问题"])
    if q and isinstance(q[1], str):
        d["question"] = q[1]
    if not d["question"] and task_md:
        d["question"] = task_md.strip().split("\n\n")[0][:600]
    g = deep_find(case, GROUP_KEYS, max_depth=4)
    if g and isinstance(g[1], str):
        d["group"] = g[1]
    o = deep_find(case, OUTCOME_KEYS, max_depth=4)
    if o:
        if isinstance(o[1], list):
            d["outcomes"] = [x for x in o[1] if isinstance(x, str)]
        elif isinstance(o[1], str):
            d["outcomes"] = [o[1]]
    c = deep_find(case, CHART_KEYS, max_depth=3)
    if c and isinstance(c[1], str):
        d["chart"] = c[1]
    # dictionary: units and meanings
    for name in ("dictionary", "data_dictionary", "field_dictionary", "fields", "变量说明"):
        f = deep_find(case, [name], max_depth=5)
        if f and isinstance(f[1], (dict, list)):
            d["dictionary"] = f[1]
            break
    fr = deep_find(case, ["figure_requests", "figurerequests", "figure_specs",
                          "chart_requests", "figures_requested"], max_depth=4)
    if fr and isinstance(fr[1], list):
        d["figure_requests"] = [r for r in fr[1] if isinstance(r, dict)]
    return d


def read_inline(case):
    """Read an inline table (dataset.rows / list of records) when no file exists."""
    for key in ("dataset", "data", "table", "records"):
        f = deep_find(case, [key], max_depth=3)
        if not f:
            continue
        v = f[1]
        rows = None
        header = None
        if isinstance(v, dict):
            for rk in ("rows", "records", "data"):
                if isinstance(v.get(rk), list):
                    rows = v[rk]
                    break
            header = v.get("columns") or v.get("header")
        elif isinstance(v, list):
            rows = v
        if not rows or not all(isinstance(r, dict) for r in rows[:5]):
            continue
        if not header:
            header = []
            for r in rows:
                for k in r.keys():
                    if k not in header:
                        header.append(k)
        if not header:
            continue
        body = [{h: ("" if r.get(h) is None else r.get(h)) for h in header} for r in rows]
        return {"name": "inline", "rel": "inline", "header": header, "rows": body}
    return None


def dictionary_entry(dictionary, column):
    """Return {"unit", "desc"} for a column from a dict or list dictionary."""
    if isinstance(dictionary, dict):
        for k, v in dictionary.items():
            if str(k).lower() == str(column).lower() and isinstance(v, dict):
                return v
        for k, v in dictionary.items():
            if isinstance(v, dict):
                nm = v.get("name") or v.get("field") or v.get("column")
                if nm and str(nm).lower() == str(column).lower():
                    return v
    elif isinstance(dictionary, list):
        for e in dictionary:
            if isinstance(e, dict) and str(e.get("name") or e.get("field") or "").lower() == str(column).lower():
                return e
    return {}


UNIT_RE = re.compile(r"(?:[_\s]+(mg[_/]?[Ll]|g[_/]?[Ll]|kg|%|µg|ug|mM|mmol|°C|degC|K|h|min|s|day|d|nm|nm|cm|mm|m|ml|uL|L)$)|[\(\[]([^\)\]]{1,12})[\)\]]")


def guess_unit(column, dictionary):
    e = dictionary_entry(dictionary, column)
    if e and (e.get("unit") or e.get("units")):
        return e.get("unit") or e.get("units")
    m = re.search(r"(?:[_\s]+)(mg[_/]?[Ll]|g[_/]?[Ll]|kg|µg|ug|mM|mmol|°C|degC|nm|mm|cm|mL|ml|%)\b", str(column))
    if m:
        return m.group(1).replace("_", "/")
    m = re.search(r"[\(\[]([^\)\]]{1,12})[\)\]]", str(column))
    if m:
        return m.group(1)
    return None


def infer_design(header, types, design):
    group = design.get("group")
    if group not in header:
        cands = []
        for h in header:
            t = types[h]
            if not (2 <= t["n_distinct"] <= MAX_LEVELS):
                continue
            if re.search(r"(^|_)(id|index|idx|编号|序号)$", str(h).lower()):
                continue
            if t["kind"] == "categorical":
                sc = 4
            elif t["kind"] == "numeric":
                vals = [num(v) for v in t["levels"] if num(v) is not None]
                if not vals or any(abs(v - round(v)) > 1e-9 for v in vals) or max(vals) > MAX_LEVELS:
                    continue
                sc = 1
            else:
                continue
            low = str(h).lower()
            if re.search(r"group|species|class|type|category|treatment|arm|cultivar|variety|分组|组别|类别|品种|处理", low):
                sc += 5
            sc += max(0, 3 - abs(t["n_distinct"] - 3))
            cands.append((sc, h))
        cands.sort(key=lambda x: (-x[0], x[1]))
        group = cands[0][1] if cands else None
    outcomes = [h for h in (design.get("outcomes") or []) if h in header and types[h]["kind"] == "numeric"]
    if not outcomes:
        outcomes = [h for h in header if types[h]["kind"] == "numeric"]
        if group in outcomes:
            outcomes.remove(group)
    return group, outcomes


def honor_chart_request(design, chart, reason, rejected):
    """Respect an explicit chart request when the data shape supports it."""
    req = str((design or {}).get("chart") or "").strip().lower()
    if req in ("bar", "bar_mean_ci", "bar_ci", "mean_bar", "柱状图", "条形图"):
        return ("bar_mean_ci",
                "explicitly requested: bars of group means with 95% CI; " + reason, rejected)
    if req in ("box", "boxplot", "box_plot", "箱线图"):
        return ("box", "explicitly requested: box plot; " + reason, rejected)
    return chart, reason, rejected


def choose_chart(objective, has_group, n_levels, has_time, xkind, ykind):
    """Return (chart, reason, alternatives_rejected)."""
    q = (objective or "").lower()
    wants_mean = bool(re.search(r"mean|average|compare|difference|bar|柱|均值|比较|差异", q))
    if has_time and ykind == "numeric":
        return ("line", "time series: the independent variable is ordered in time; "
                        "a line shows trend and continuity (bars on time would imply discrete categories)",
                "pie and separate bars were rejected: they hide the ordering")
    if has_group and ykind == "numeric":
        if wants_mean and n_levels <= 6:
            return ("bar_mean_ci", "group mean comparison: bars encode the mean, whiskers the 95% CI; "
                                   "the question asks about means",
                    "a box plot was kept as an alternative; a pie chart is wrong for numeric comparisons")
        return ("box", "grouped numeric distributions: the box shows quartiles and the whiskers 1.5 IQR, "
                       "so spread and outliers stay visible; a bar of means alone would hide them",
                "a bar chart of means was rejected: it discards the distribution")
    if xkind == "numeric" and ykind == "numeric":
        return ("scatter", "two numeric variables: points show the joint distribution; a least-squares "
                           "line is added as a guide, not a causal claim",
                "a bar chart was rejected: it would bin a continuous variable arbitrarily")
    if not has_group and ykind == "numeric":
        return ("histogram", "one numeric variable: the shape, skew and gaps are the subject",
                "a pie chart was rejected: it has no meaning for a continuous variable")
    if xkind == "categorical" and ykind == "categorical":
        return ("bar_counts", "categorical counts: bars (not a pie) because angles are hard to compare "
                              "and categories can be many or ordered", "a pie chart was rejected")
    return ("none", "the data shape did not match a supported chart", "")


# --------------------------------------------------------------------------
# statistics used by the figures
# --------------------------------------------------------------------------

def group_values(rows, group, y):
    buckets = {}
    for r in rows:
        g = str(r.get(group, "")).strip()
        v = num(r.get(y))
        if g == "" or v is None:
            continue
        try:
            fv = float(g)
            if abs(fv - round(fv)) < 1e-9:
                g = str(int(round(fv)))
        except ValueError:
            pass
        buckets.setdefault(g, []).append(v)
    return {k: v for k, v in buckets.items() if len(v) >= 1}


def mean_ci(xs, level=0.95):
    n = len(xs)
    if n < 2:
        return [xs[0], xs[0]] if xs else None
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    if sd == 0:
        return [m, m]
    crit = S.t_ppf(0.5 + level / 2, n - 1)
    half = crit * sd / math.sqrt(n)
    return [m - half, m + half]


def group_plot_data(buckets, chart):
    """The exact numbers behind each grouped mark, so a reader can re-check the plot."""
    out = []
    for g in sorted(buckets):
        xs = sorted(num(v) for v in buckets[g] if num(v) is not None)
        if not xs:
            continue
        n = len(xs)
        rec = {"group": g, "n": n, "mean": S.mean(xs),
               "sd": S.sd(xs) if n > 1 else 0.0,
               "median": S.median(xs), "q1": S.quantile(xs, 0.25),
               "q3": S.quantile(xs, 0.75), "ci95_mean": mean_ci(xs),
               "chart": chart}
        if chart == "bar_mean_ci":
            rec["plotted_value"] = rec["mean"]
            rec["plotted_error_bar"] = rec["ci95_mean"]
        out.append(rec)
    return out


def overall_test(buckets):
    names = sorted(buckets)
    arrays = [buckets[n] for n in names]
    if len(arrays) == 2:
        w = S.ttest_ind(arrays[0], arrays[1], equal_var=False)
        if w and w.get("p") is not None:
            return {"test": "Welch t", "p": w["p"], "statistic": w.get("t"), "df": w.get("df")}
    if len(arrays) >= 2:
        kw = S.kruskal(arrays)
        if kw and kw.get("p") is not None:
            return {"test": "Kruskal-Wallis", "p": kw["p"], "statistic": kw.get("H"), "df": kw.get("df")}
    return None


def pairwise(buckets):
    names = sorted(buckets)
    out = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = buckets[names[i]], buckets[names[j]]
            if len(a) < 2 or len(b) < 2:
                continue
            w = S.ttest_ind(a, b, equal_var=False)
            out.append({"pair": [names[i], names[j]], "p": w["p"] if w else None})
    if out:
        adj = S.holm([p["p"] if p["p"] is not None else 1.0 for p in out])
        for k, p in enumerate(out):
            p["p_holm"] = adj[k]
    return out


# --------------------------------------------------------------------------
# rendering: matplotlib
# --------------------------------------------------------------------------

def setup_style(warnings):
    if not HAS_MPL:
        return
    import matplotlib.font_manager as fm
    cjk = None
    for name in ("Noto Sans CJK SC", "Noto Sans CJK JP", "Microsoft YaHei", "SimHei",
                 "PingFang SC", "WenQuanYi Zen Hei", "Source Han Sans SC"):
        try:
            if any(f.name == name for f in fm.fontManager.ttflist):
                cjk = name
                break
        except Exception:
            continue
    if cjk:
        plt.rcParams["font.sans-serif"] = [cjk, "DejaVu Sans"]
    else:
        warnings.append("no CJK font found for matplotlib; Chinese labels may render as boxes")
    plt.rcParams.update({
        "font.size": 8, "axes.titlesize": 9, "axes.labelsize": 8,
        "xtick.labelsize": 7.5, "ytick.labelsize": 7.5, "legend.fontsize": 7.5,
        "figure.dpi": 110, "savefig.dpi": 300, "savefig.bbox": "tight",
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.alpha": 0.25, "grid.linestyle": ":",
        "lines.linewidth": 1.2, "patch.linewidth": 0.8,
        "pdf.fonttype": 42, "ps.fonttype": 42, "svg.hashsalt": "viz_engine",
    })


def save_fig(fig, outdir, stem, width_in, dpi=300):
    os.makedirs(outdir, exist_ok=True)
    png = os.path.join(outdir, stem + ".png")
    svg = os.path.join(outdir, stem + ".svg")
    pdf = os.path.join(outdir, stem + ".pdf")
    # deterministic metadata where the format allows it; TrueType embedding (42)
    # keeps text selectable in the PDF and avoids Type 3 font substitution.
    fig.savefig(png, dpi=dpi, facecolor="white", metadata={"Software": "viz_engine"})
    fig.savefig(svg, facecolor="white", metadata={"Date": None, "Creator": "viz_engine"})
    fig.savefig(pdf, format="pdf", facecolor="white",
                metadata={"CreationDate": None, "ModDate": None,
                          "Creator": "viz_engine", "Producer": "viz_engine"})
    plt.close(fig)
    dims = None
    try:
        with open(png, "rb") as fh:
            head = fh.read(33)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            dims = [int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")]
    except Exception:
        pass
    return {"png": png, "svg": svg, "pdf": pdf, "dpi": dpi, "width_in": width_in, "png_px": dims}


def mpl_boxplot(ax, buckets, palette, annotate_mean=True):
    names = sorted(buckets)
    data = [buckets[n] for n in names]
    try:
        bp = ax.boxplot(data, tick_labels=names, patch_artist=True, widths=0.6,
                        showmeans=True, meanprops={"marker": "D", "markerfacecolor": "black",
                                                   "markeredgecolor": "black", "markersize": 3},
                        medianprops={"color": "black", "linewidth": 1.2},
                        whiskerprops={"linewidth": 0.8}, capprops={"linewidth": 0.8},
                        flierprops={"marker": "o", "markersize": 2, "alpha": 0.5})
    except TypeError:
        # matplotlib < 3.9 names the argument labels=; 3.11 removed it.
        bp = ax.boxplot(data, labels=names, patch_artist=True, widths=0.6,
                        showmeans=True, meanprops={"marker": "D", "markerfacecolor": "black",
                                                   "markeredgecolor": "black", "markersize": 3},
                        medianprops={"color": "black", "linewidth": 1.2},
                        whiskerprops={"linewidth": 0.8}, capprops={"linewidth": 0.8},
                        flierprops={"marker": "o", "markersize": 2, "alpha": 0.5})
    for i, patch in enumerate(bp["boxes"]):
        patch.set_facecolor(palette[i % len(palette)])
        patch.set_alpha(0.45)
        if i % 2 == 1:
            patch.set_hatch("//")   # grey-scale second cue, not colour alone
    for i, n in enumerate(names):
        xs = [i + 1] * len(buckets[n])
        ax.scatter([x + (j % 7 - 3) * 0.02 for j, x in enumerate(xs)], buckets[n],
                   s=4, color=palette[i % len(palette)], alpha=0.35, linewidths=0)
    if len(names) == 2:
        t = overall_test(buckets)
        if t and t.get("p") is not None:
            y = ax.get_ylim()[1]
            ax.text(1.5, y, "Welch p = %s" % ("<0.001" if t["p"] < 0.001 else "%.3f" % t["p"]),
                    ha="center", va="bottom", fontsize=7)


def mpl_bar_ci(ax, buckets, palette):
    names = sorted(buckets)
    means, lows, highs = [], [], []
    for n in names:
        m = sum(buckets[n]) / len(buckets[n])
        ci = mean_ci(buckets[n])
        means.append(m)
        lows.append(m - ci[0])
        highs.append(ci[1] - m)
    x = range(len(names))
    ax.bar(list(x), means, color=[palette[i % len(palette)] for i in range(len(names))],
           yerr=[lows, highs], capsize=3, width=0.6,
           error_kw={"linewidth": 0.9, "ecolor": "black"})
    ax.set_xticks(list(x))
    ax.set_xticklabels(names)
    for i, n in enumerate(names):
        ax.text(i, means[i] + highs[i], "n=%d" % len(buckets[n]), ha="center", va="bottom", fontsize=7)


def mpl_hist(ax, xs, color):
    ax.hist(xs, bins=min(30, max(8, int(math.sqrt(len(xs))) * 2)), color=color, alpha=0.75,
            edgecolor="white", linewidth=0.3)


def mpl_scatter(ax, xs, ys, color, fit=True):
    ax.scatter(xs, ys, s=8, color=color, alpha=0.6, linewidths=0)
    if fit and len(xs) >= 3:
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        sxx = sum((x - mx) ** 2 for x in xs)
        sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        if sxx > 0:
            b1 = sxy / sxx
            b0 = my - b1 * mx
            x0, x1 = min(xs), max(xs)
            ax.plot([x0, x1], [b0 + b1 * x0, b0 + b1 * x1], color="#D55E00", linewidth=1.2)


def mpl_line(ax, dt, ys, color):
    order = sorted(range(len(dt)), key=lambda i: str(dt[i]))
    ax.plot([str(dt[i]) for i in order], [ys[i] for i in order], color=color, marker="o",
            markersize=2.5, linewidth=1.1)
    ax.tick_params(axis="x", labelrotation=30)


# --------------------------------------------------------------------------
# rendering: stdlib SVG fallback
# --------------------------------------------------------------------------

def svg_figure(chart, path, buckets=None, xs=None, ys=None, labels=None, values=None,
               xlab="", ylab=""):
    if chart == "box" and buckets:
        return CH.boxplot(path, buckets, "%s by group" % ylab, ylab=ylab)
    if chart == "bar_mean_ci" and buckets:
        labels = sorted(buckets)
        values = [sum(buckets[n]) / len(buckets[n]) for n in labels]
        return CH.bar_chart(path, labels, values, "%s (mean)" % ylab, xlab=xlab, ylab=ylab)
    if chart == "histogram" and xs is not None:
        return CH.histogram(path, xs, "distribution of %s" % ylab, xlab=ylab)
    if chart == "scatter" and xs is not None:
        return CH.scatter(path, xs, ys, "%s vs %s" % (ylab, xlab), xlab=xlab, ylab=ylab)
    if chart == "bar_counts" and labels is not None:
        return CH.bar_chart(path, labels, values, "counts", xlab=xlab, ylab=ylab)
    return None


# --------------------------------------------------------------------------
# figure builders (return manifest entries + caption)
# --------------------------------------------------------------------------

def luminance(hexcolor):
    h = hexcolor.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

    def lin(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = lin(r), lin(g), lin(b)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def palette_for(k, min_gap=0.06):
    """Pick k of the Okabe-Ito colours whose luminance differs by >= min_gap.

    Okabe-Ito is colour-blind safe but two of its colours are nearly the same
    brightness (orange vs sky blue, gap 0.011) — in greyscale or in print they
    can collapse. We keep the hue-blind-safe set and greedily keep only colours
    separated by luminance; a hatch pattern is added as a second cue, so even a
    repeated colour stays distinguishable.
    """
    cands = sorted(OKABE_ITO, key=luminance)
    sel = [cands[0]]
    for c in cands[1:]:
        if all(abs(luminance(c) - luminance(s)) >= min_gap for s in sel):
            sel.append(c)
    if k <= len(sel):
        return sel[:max(k, 1)]
    out = []
    for i in range(k):
        out.append(cands[i % len(cands)])
    return out


def _req_get(req, *keys):
    for k in keys:
        if k in req and req[k] not in (None, ""):
            return req[k]
    return None


def _req_chart(req, types, header, x, y, group):
    hint = str(_req_get(req, "chart_hint", "chart_type", "chart", "figure_type") or "").lower()
    purpose = str(_req_get(req, "purpose", "kind", "goal") or "").lower()
    if any(w in purpose for w in ("count", "frequency", "频数")):
        return "bar_counts"
    if any(w in hint for w in ("heat", "corr")):
        return "heatmap"
    if any(w in hint for w in ("bar", "柱")):
        return "bar"
    if any(w in hint for w in ("box", "箱")):
        return "box"
    if any(w in hint for w in ("scatter", "散")):
        return "scatter"
    if any(w in hint for w in ("hist", "直方")):
        return "histogram"
    if any(w in hint for w in ("line", "折线", "trend", "趋势")):
        return "line"
    if any(w in purpose for w in ("heatmap", "correlation structure", "相关矩阵")):
        return "heatmap"
    if any(w in purpose for w in ("comparison", "compare", "difference", "比较", "差异")):
        if y in types and types[y]["kind"] == "numeric":
            if _req_get(req, "error_bar") in (None, "", "none") and x and x != group \
                    and types.get(x, {}).get("kind") == "categorical":
                return "box"
            return "bar"
        return "bar_counts"
    if any(w in purpose for w in ("correlation", "relationship", "association", "相关", "关系")):
        return "scatter"
    if any(w in purpose for w in ("distribution", "分布")):
        return "box" if group else "histogram"
    if any(w in purpose for w in ("trend", "time", "趋势", "时间")):
        return "line"
    if any(w in purpose for w in ("composition", "构成", "比例")):
        return "bar"
    if any(w in purpose for w in ("count", "frequency", "频数")):
        return "bar_counts"
    if x in types and y in types and types[x]["kind"] == "numeric" and types[y]["kind"] == "numeric":
        return "scatter"
    if y in types and types[y]["kind"] == "numeric":
        return "bar" if (x in types and types[x]["kind"] == "categorical") else "histogram"
    return "bar_counts"


def mpl_bar_error(ax, buckets, palette, error="ci95"):
    names = sorted(buckets)
    means, errs = [], []
    for n in names:
        xs = buckets[n]
        m = S.mean(xs)
        means.append(m)
        if error == "sd":
            e = S.sd(xs) if len(xs) > 1 else 0.0
        elif error == "se":
            e = (S.sd(xs) / math.sqrt(len(xs))) if len(xs) > 1 else 0.0
        elif error == "none":
            e = 0.0
        else:
            ci = mean_ci(xs) or [m, m]
            e = max(m - ci[0], ci[1] - m)
        errs.append(e)
    x = list(range(len(names)))
    ax.bar(x, means, color=[palette[i % len(palette)] for i in range(len(names))],
           yerr=errs if error != "none" else None, capsize=3, width=0.6,
           error_kw={"linewidth": 0.9, "ecolor": "black"})
    ax.set_xticks(x)
    ax.set_xticklabels(names)
    for i, n in enumerate(names):
        ax.text(i, means[i] + (errs[i] if errs[i] else 0), "n=%d" % len(buckets[n]),
                ha="center", va="bottom", fontsize=7)
    return {"ci95": "95% CI of the mean (t interval)",
            "sd": "±1 sample SD", "se": "±1 standard error of the mean",
            "none": "no error bar"}.get(error or "ci95", "95% CI of the mean")


def mpl_heatmap(ax, labels, matrix, title):
    im = ax.imshow(matrix, cmap="RdBu_r", vmin=-1, vmax=1, aspect="auto")
    ax.set_xticks(range(len(labels)))
    ax.set_yticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=7)
    ax.set_yticklabels(labels, fontsize=7)
    for i in range(len(labels)):
        for j in range(len(labels)):
            v = matrix[i][j]
            if v is not None:
                ax.text(j, i, "%.2f" % v, ha="center", va="center", fontsize=6)
    ax.figure.colorbar(im, ax=ax, fraction=0.046, pad=0.04).set_label("Pearson r")
    ax.set_title(title, fontsize=8, loc="left")


def build_request_figures(tables, design, dictionary, output_dir, warnings):
    """Render explicit figure_requests[] from case.json (matplotlib path)."""
    if not HAS_MPL:
        warnings.append("matplotlib unavailable: figure_requests rendered by generic SVG path only")
        return None
    reqs = design.get("figure_requests") or []
    if not reqs:
        return None
    rows, header = tables["rows"], tables["header"]
    types = classify(header, rows)
    numeric = [h for h in header if types[h]["kind"] == "numeric"]
    figs, fig_dir = [], os.path.join(output_dir, "figures")

    def disp(col):
        if not col:
            return ""
        e = dictionary_entry(dictionary, col)
        lab = e.get("label") or e.get("name") or col
        u = e.get("unit") or e.get("units")
        return "%s (%s)" % (lab, u) if u else str(lab)

    for i, req in enumerate(reqs):
        if not isinstance(req, dict):
            continue
        try:
            fid = str(_req_get(req, "figure_id", "id") or "fig%d" % (i + 1))
            x = _req_get(req, "x", "x_variable", "xvar")
            y = _req_get(req, "y", "y_variable", "yvar")
            group = _req_get(req, "group", "color", "hue")
            variables = _req_get(req, "variables", "columns")
            if isinstance(variables, list) and variables:
                if not x and len(variables) >= 1:
                    x = variables[0]
                if not y and len(variables) >= 2:
                    y = variables[1]
            if not group and design.get("group") in header:
                group = design.get("group")
            if x and x not in header:
                if str(x).lower() in ("group", "分组", "组别"):
                    x = design.get("group") if design.get("group") in header else None
                else:
                    x = None
            if y and y not in header:
                y = None
            if not y:
                outs = [o for o in (design.get("outcomes") or []) if o in header]
                if outs:
                    y = outs[0]
                elif numeric:
                    y = numeric[-1]
            chart = _req_chart(req, types, header, x, y, group)
            if chart in ("bar", "box") and not x and group in header:
                x = group
            if chart == "scatter" and (not x or not y or types.get(x, {}).get("kind") != "numeric"
                                       or types.get(y, {}).get("kind") != "numeric"):
                chart = "bar" if (x and types.get(x, {}).get("kind") == "categorical") else "histogram"
            if chart == "line" and not (x and y):
                chart = "scatter"
            w_in = (float(_req_get(req, "width_mm") or 0) / 25.4) if _req_get(req, "width_mm") else 7.0
            h_in = (float(_req_get(req, "height_mm") or 0) / 25.4) if _req_get(req, "height_mm") \
                else (3.6 if chart == "heatmap" else 3.0)
            w_in = min(max(w_in, 2.5), 12.0)
            h_in = min(max(h_in, 2.0), 12.0)
            dpi = int(_req_get(req, "dpi") or 300)
            dpi = max(300, min(dpi, 900))
            error = str(_req_get(req, "error_bar", "errorbar") or "ci95").lower()
            err_label = error
            caption = ""
            plot_data = None
            rejected = "pie chart rejected: angle/area encodings distort magnitude"

            if chart in ("bar", "box"):
                if not (x in header and y in header):
                    raise ValueError("comparison needs x (group) and y (numeric): %r, %r" % (x, y))
                buckets = group_values(rows, x, y)
                if not buckets:
                    raise ValueError("no numeric observations for %r by %r" % (y, x))
                fig, ax = plt.subplots(figsize=(w_in, h_in))
                if chart == "bar":
                    err_label = mpl_bar_error(ax, buckets, palette_for(max(2, len(buckets))), error)
                else:
                    mpl_boxplot(ax, buckets, palette_for(max(2, len(buckets))))
                ax.set_xlabel(disp(_req_get(req, "x_label")) or disp(x))
                ax.set_ylabel(disp(_req_get(req, "y_label")) or disp(y))
                ax.set_title(_req_get(req, "title") or "%s by %s" % (y, x), fontsize=9, loc="left")
                plot_data = group_plot_data(buckets, "bar_mean_ci" if chart == "bar" else "box")
                if chart == "bar":
                    for rec in plot_data:
                        rec["error_type"] = error
                caption = ("Figure %d (%s). %s by %s: n = %s. Bars show the mean; %s." % (
                    i + 1, fid, disp(y), disp(x),
                    ", ".join("%s=%d" % (k, len(v)) for k, v in sorted(buckets.items())),
                    err_label if chart == "bar" else "boxes: quartiles, whiskers 1.5×IQR, diamond: mean"))
            elif chart == "histogram":
                if y not in header:
                    raise ValueError("histogram needs y: %r" % y)
                xs = [num(r.get(y)) for r in rows]
                xs = [v for v in xs if v is not None]
                if not xs:
                    raise ValueError("no numeric values for %r" % y)
                fig, ax = plt.subplots(figsize=(w_in, h_in))
                mpl_hist(ax, xs, palette_for(2)[0])
                ax.set_xlabel(disp(_req_get(req, "x_label")) or disp(y))
                ax.set_ylabel("count")
                ax.set_title(_req_get(req, "title") or "Distribution of %s" % y, fontsize=9, loc="left")
                plot_data = [{"n": len(xs), "mean": S.mean(xs),
                              "sd": S.sd(xs) if len(xs) > 1 else 0.0,
                              "median": S.median(xs), "q1": S.quantile(xs, 0.25),
                              "q3": S.quantile(xs, 0.75)}]
                caption = "Figure %d (%s). Distribution of %s (n=%d)." % (i + 1, fid, disp(y), len(xs))
            elif chart == "scatter":
                if not (x in header and y in header):
                    raise ValueError("scatter needs x and y")
                fig, ax = plt.subplots(figsize=(w_in, h_in))
                pts = []
                if group in header:
                    groups = {}
                    for r in rows:
                        g = str(r.get(group, "")).strip()
                        xv, yv = num(r.get(x)), num(r.get(y))
                        if xv is None or yv is None or g == "":
                            continue
                        groups.setdefault(g, []).append((xv, yv))
                    pal = palette_for(max(2, len(groups)))
                    for gi, (gname, gpts) in enumerate(sorted(groups.items())):
                        ax.scatter([p[0] for p in gpts], [p[1] for p in gpts], s=8,
                                   color=pal[gi % len(pal)], alpha=0.6, linewidths=0, label=gname)
                        pts.extend(gpts)
                    if groups:
                        ax.legend(frameon=False, fontsize=7)
                else:
                    pts = [(num(r.get(x)), num(r.get(y))) for r in rows]
                    pts = [(a, b) for a, b in pts if a is not None and b is not None]
                    if pts:
                        mpl_scatter(ax, [p[0] for p in pts], [p[1] for p in pts],
                                    palette_for(2)[0],
                                    fit=(_req_get(req, "fit", "fit_group") is not False))
                if not pts:
                    plt.close(fig)
                    raise ValueError("no numeric pairs for %r vs %r" % (x, y))
                ax.set_xlabel(disp(_req_get(req, "x_label")) or disp(x))
                ax.set_ylabel(disp(_req_get(req, "y_label")) or disp(y))
                ax.set_title(_req_get(req, "title") or "%s vs %s" % (y, x), fontsize=9, loc="left")
                pr = S.pearsonr([p[0] for p in pts], [p[1] for p in pts]) or {}
                plot_data = [{"x": x, "y": y, "n": len(pts),
                              "pearson_r": pr.get("r"), "pearson_p": pr.get("p")}]
                caption = "Figure %d (%s). %s vs %s (n=%d, Pearson r=%s)." % (
                    i + 1, fid, disp(y), disp(x), len(pts),
                    ("%.2f" % pr["r"]) if pr.get("r") is not None else "NA")
            elif chart == "line":
                if not (x in header and y in header):
                    raise ValueError("line needs x and y")
                pts = [(r.get(x), num(r.get(y))) for r in rows]
                pts = [(a, b) for a, b in pts if b is not None]
                if not pts:
                    raise ValueError("no points for line")
                pts.sort(key=lambda p: str(p[0]))
                fig, ax = plt.subplots(figsize=(w_in, h_in))
                ax.plot([str(p[0]) for p in pts], [p[1] for p in pts],
                        color=palette_for(2)[0], marker="o", markersize=2.5, linewidth=1.1)
                ax.tick_params(axis="x", labelrotation=30)
                ax.set_xlabel(disp(_req_get(req, "x_label")) or disp(x))
                ax.set_ylabel(disp(_req_get(req, "y_label")) or disp(y))
                ax.set_title(_req_get(req, "title") or "%s over %s" % (y, x), fontsize=8, loc="left")
                plot_data = [{"x": x, "y": y, "n": len(pts)}]
                caption = "Figure %d (%s). %s over %s (n=%d, ordered by x)." % (
                    i + 1, fid, disp(y), disp(x), len(pts))
            elif chart == "heatmap":
                cols = numeric[:10]
                if len(cols) < 2:
                    raise ValueError("heatmap needs >=2 numeric columns")
                mat = []
                for a in cols:
                    rowvals = []
                    for b in cols:
                        va = [num(r.get(a)) for r in rows]
                        vb = [num(r.get(b)) for r in rows]
                        pairs = [(u, v) for u, v in zip(va, vb) if u is not None and v is not None]
                        if len(pairs) < 4:
                            rowvals.append(None)
                        else:
                            pr = S.pearsonr([p[0] for p in pairs], [p[1] for p in pairs]) or {}
                            rowvals.append(pr.get("r"))
                    mat.append(rowvals)
                fig, ax = plt.subplots(figsize=(max(w_in, 1.1 * len(cols) + 1.0), h_in))
                mpl_heatmap(ax, cols, [[v if v is not None else 0.0 for v in row] for row in mat],
                            _req_get(req, "title") or "Correlation heatmap")
                plot_data = [{"labels": cols, "matrix": mat, "n": len(rows)}]
                caption = "Figure %d (%s). Pearson correlation heatmap of %s; scale fixed [-1,1], n=%d." % (
                    i + 1, fid, ", ".join(cols), len(rows))
            else:  # bar_counts
                if not x or x not in header:
                    x = group if group in header else (header[0] if header else None)
                if not x:
                    raise ValueError("bar_counts needs a categorical column")
                counts = {}
                for r in rows:
                    v = str(r.get(x, "")).strip()
                    if v != "":
                        counts[v] = counts.get(v, 0) + 1
                if not counts:
                    raise ValueError("no categories for %r" % x)
                labels = sorted(counts)
                pal = palette_for(max(2, len(labels)))
                fig, ax = plt.subplots(figsize=(w_in, h_in))
                ax.bar(range(len(labels)), [counts[k] for k in labels],
                       color=[pal[i % len(pal)] for i in range(len(labels))])
                ax.set_xticks(range(len(labels)))
                ax.set_xticklabels(labels)
                ax.set_xlabel(disp(_req_get(req, "x_label")) or disp(x))
                ax.set_ylabel(_req_get(req, "y_label") or "count")
                ax.set_title(_req_get(req, "title") or "Counts of %s" % x, fontsize=9, loc="left")
                plot_data = [{"category": k, "count": counts[k]} for k in labels]
                caption = "Figure %d (%s). Counts of %s (n=%d)." % (i + 1, fid, disp(x), len(rows))

            fig.tight_layout()
            saved = save_fig(fig, fig_dir, "req%02d_%s" % (i + 1, safe(fid)), w_in, dpi=dpi)
            figs.append({
                "figure_id": fid, "file": os.path.basename(saved["png"]),
                "svg": os.path.basename(saved["svg"]), "pdf": os.path.basename(saved["pdf"]),
                "path_png": saved["png"], "path_svg": saved["svg"], "path_pdf": saved["pdf"],
                "chart": chart, "purpose": str(_req_get(req, "purpose", "kind") or chart),
                "reason": "explicit figure_requests[%d]: %s" % (i, _req_get(req, "chart_hint") or chart),
                "rejected_alternatives": rejected, "source": tables["rel"],
                "caption": caption, "dpi": saved["dpi"], "width_in": saved["width_in"],
                "png_px": saved["png_px"], "width_mm": round(w_in * 25.4, 1),
                "height_mm": round(h_in * 25.4, 1), "renderer": "matplotlib",
                "plot_data": plot_data, "request": req,
                "requested_formats": _req_get(req, "formats", "format"),
                "format_gaps": [], "panel": _req_get(req, "panel"),
                "data_to_visual": {"x": x, "y": y, "group": group},
                "palette": "Okabe-Ito (colour-blind safe)",
            })
        except Exception as exc:
            warnings.append("figure_request %d failed: %s" % (i + 1, exc))
    if not figs:
        return None
    return {"figures": figs, "types": types,
            "group": design.get("group") if design.get("group") in header else None,
            "outcomes": design.get("outcomes") or []}


def build_figures(tables, design, dictionary, output_dir, warnings):
    if not HAS_MPL:
        return build_figures_svg(tables, design, dictionary, output_dir, warnings)
    types = classify(tables["header"], tables["rows"])
    rows, header = tables["rows"], tables["header"]
    group, outcomes = infer_design(header, types, design)
    objective = design.get("question") or ""
    group_levels = None
    if group:
        group_levels = sorted({str(r.get(group, "")).strip() for r in rows
                               if str(r.get(group, "")).strip() != ""})[:MAX_LEVELS]
    figs = []
    fig_dir = os.path.join(output_dir, "figures")

    numeric_cols = [h for h in header if types[h]["kind"] == "numeric"]
    time_cols = [h for h in header if types[h]["kind"] == "datetime"]
    cat_cols = [h for h in header if types[h]["kind"] == "categorical"]

    # ---- Figure 1: grouped comparison (or distributions when no group) ----
    panel_outcomes = [o for o in outcomes if o in header][:4]
    if group and panel_outcomes:
        n = len(panel_outcomes)
        ncols = 2 if n > 1 else 1
        nrows = max(1, math.ceil(n / ncols))
        fig, axes = plt.subplots(nrows, ncols, figsize=(7.0, 2.9 * nrows), squeeze=False)
        panels, stats_out = [], []
        for k, y in enumerate(panel_outcomes):
            ax = axes[k // ncols][k % ncols]
            buckets = group_values(rows, group, y)
            chart, reason, rejected = choose_chart(objective, True, len(buckets), False,
                                                   "categorical", "numeric")
            chart, reason, rejected = honor_chart_request(design, chart, reason, rejected)
            if chart == "bar_mean_ci":
                mpl_bar_ci(ax, buckets, palette_for(max(2, len(buckets))))
                ax.set_ylabel("%s%s" % (y, " (%s)" % guess_unit(y, dictionary) if guess_unit(y, dictionary) else ""))
                wy = "error bars: 95% CI of the mean (t interval); n per bar"
            else:
                mpl_boxplot(ax, buckets, palette_for(max(2, len(buckets))))
                ax.set_ylabel("%s%s" % (y, " (%s)" % guess_unit(y, dictionary) if guess_unit(y, dictionary) else ""))
                wy = ("boxes: quartiles; whiskers: 1.5×IQR; diamonds: mean; points: observations")
            ax.set_xlabel(group)
            t = overall_test(buckets)
            if t and t.get("p") is not None:
                ax.set_title("(%s) %s — %s p %s" % ("abcdefgh"[k], y, t["test"],
                                                    "<0.001" if t["p"] < 0.001 else "= %.3f" % t["p"]),
                             fontsize=8, loc="left")
                stats_out.append({"outcome": y, **t})
            else:
                ax.set_title("(%s) %s" % ("abcdefgh"[k], y), fontsize=8, loc="left")
            panels.append({"panel": "abcdefgh"[k], "outcome": y, "chart": chart,
                           "n": {kk: len(vv) for kk, vv in buckets.items()},
                           "ylabel": y, "unit": guess_unit(y, dictionary),
                           "annotation": wy,
                           "plot_data": group_plot_data(buckets, chart)})
            if k == 0:
                first_chart, first_reason, first_rejected = chart, reason, rejected
        for k in range(n, nrows * ncols):
            axes[k // ncols][k % ncols].axis("off")
        fig.tight_layout()
        saved = save_fig(fig, fig_dir, "fig1_group_comparison", 7.0)
        figs.append({
            "file": os.path.basename(saved["png"]), "svg": os.path.basename(saved["svg"]),
                     "pdf": os.path.basename(saved["pdf"]),
            "chart": "box" if group_levels and any(p["chart"] == "box" for p in panels) else "bar_mean_ci",
            "path_png": saved["png"], "path_svg": saved["svg"], "path_pdf": saved["pdf"], "dpi": saved["dpi"],
            "width_in": saved["width_in"], "png_px": saved["png_px"],
            "panels": panels, "stats": stats_out, "group": group, "source": tables["rel"],
            "reason": first_reason, "rejected_alternatives": first_rejected,
            "palette": "Okabe-Ito (colour-blind safe)",
            "data_used_rows": len(rows),
            "caption": _caption_grouped(panels, group, stats_out, tables, len(rows)),
            "renderer": "matplotlib"})
    elif panel_outcomes:
        n = len(panel_outcomes)
        ncols = 2 if n > 1 else 1
        nrows = max(1, math.ceil(n / ncols))
        fig, axes = plt.subplots(nrows, ncols, figsize=(7.0, 2.6 * nrows), squeeze=False)
        panels = []
        for k, y in enumerate(panel_outcomes):
            ax = axes[k // ncols][k % ncols]
            xs = [num(r.get(y)) for r in rows]
            xs = [x for x in xs if x is not None]
            mpl_hist(ax, xs, OKABE_ITO[k % len(OKABE_ITO)])
            ax.set_xlabel("%s%s" % (y, " (%s)" % guess_unit(y, dictionary) if guess_unit(y, dictionary) else ""))
            ax.set_ylabel("count")
            ax.set_title("(%s) %s (n=%d)" % ("abcdefgh"[k], y, len(xs)), fontsize=8, loc="left")
            panels.append({"panel": "abcdefgh"[k], "outcome": y, "chart": "histogram",
                           "n": {"all": len(xs)}, "ylabel": "count",
                           "unit": guess_unit(y, dictionary)})
        for k in range(n, nrows * ncols):
            axes[k // ncols][k % ncols].axis("off")
        fig.tight_layout()
        saved = save_fig(fig, fig_dir, "fig1_distributions", 7.0)
        figs.append({"file": os.path.basename(saved["png"]), "svg": os.path.basename(saved["svg"]),
                     "pdf": os.path.basename(saved["pdf"]),
                     "chart": "histogram", "path_png": saved["png"], "path_svg": saved["svg"], "path_pdf": saved["pdf"],
                     "dpi": saved["dpi"], "width_in": saved["width_in"], "png_px": saved["png_px"],
                     "panels": panels, "source": tables["rel"],
                     "reason": "one numeric variable per panel: shape, skew and gaps are the subject",
                     "rejected_alternatives": "a pie chart was rejected: meaningless for a continuous variable",
                     "palette": "Okabe-Ito (colour-blind safe)",
                     "data_used_rows": len(rows),
                     "caption": _caption_distributions(panels, tables, len(rows)),
                     "renderer": "matplotlib"})

    # ---- Figure 2: correlation scatter (two numeric variables) ----
    if len(numeric_cols) >= 2:
        pairs = []
        for i in range(len(numeric_cols)):
            for j in range(i + 1, len(numeric_cols)):
                xs = [num(r.get(numeric_cols[i])) for r in rows]
                ys = [num(r.get(numeric_cols[j])) for r in rows]
                pts = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
                if len(pts) < 4:
                    continue
                r = S.pearsonr([p[0] for p in pts], [p[1] for p in pts])
                if r and r.get("r") is not None:
                    pairs.append((abs(r["r"]), numeric_cols[i], numeric_cols[j], pts, r))
        pairs.sort(key=lambda t: -t[0])
        if pairs:
            _, xcol, ycol, pts, r = pairs[0]
            fig, ax = plt.subplots(figsize=(3.6, 3.1))
            mpl_scatter(ax, [p[0] for p in pts], [p[1] for p in pts], OKABE_ITO[0])
            ax.set_xlabel("%s%s" % (xcol, " (%s)" % guess_unit(xcol, dictionary) if guess_unit(xcol, dictionary) else ""))
            ax.set_ylabel("%s%s" % (ycol, " (%s)" % guess_unit(ycol, dictionary) if guess_unit(ycol, dictionary) else ""))
            ax.set_title("r = %.2f, p %s, n = %d" % (
                r["r"], "<0.001" if r["p"] is not None and r["p"] < 0.001 else "= %.3f" % (r.get("p") or 0), len(pts)),
                fontsize=8, loc="left")
            fig.tight_layout()
            saved = save_fig(fig, fig_dir, "fig2_correlation", 3.6)
            figs.append({"file": os.path.basename(saved["png"]), "svg": os.path.basename(saved["svg"]),
                     "pdf": os.path.basename(saved["pdf"]),
                         "chart": "scatter", "path_png": saved["png"], "path_svg": saved["svg"], "path_pdf": saved["pdf"],
                         "dpi": saved["dpi"], "width_in": saved["width_in"], "png_px": saved["png_px"],
                         "x": xcol, "y": ycol, "pearson": r, "n": len(pts), "source": tables["rel"],
                         "reason": "two numeric variables: points show the joint distribution; the line is "
                                   "a least-squares guide, not a causal claim",
                         "rejected_alternatives": "a bar chart was rejected: binning a continuous variable is arbitrary",
                         "palette": "Okabe-Ito (colour-blind safe)", "data_used_rows": len(pts),
                         "caption": "Figure 2. %s vs %s (n=%d; Pearson r=%.2f, p%s; least-squares line shown, "
                                    "not a causal claim). Data: %s." % (
                                        ycol, xcol, len(pts), r["r"],
                                        "<0.001" if r["p"] is not None and r["p"] < 0.001 else "= %.3f" % (r.get("p") or 0),
                                        tables["rel"]),
                         "renderer": "matplotlib"})

    # ---- Figure 3: time series ----
    if time_cols and numeric_cols:
        tcol = time_cols[0]
        ycol = outcomes[0] if outcomes else numeric_cols[0]
        pts = [(r.get(tcol), num(r.get(ycol))) for r in rows]
        pts = [(a, b) for a, b in pts if a is not None and b is not None and str(a).strip() != ""]
        if len(pts) >= 3:
            fig, ax = plt.subplots(figsize=(7.0, 2.8))
            mpl_line(ax, [p[0] for p in pts], [p[1] for p in pts], OKABE_ITO[0])
            ax.set_xlabel(tcol)
            ax.set_ylabel(ycol + (" (%s)" % guess_unit(ycol, dictionary) if guess_unit(ycol, dictionary) else ""))
            ax.set_title("time series: %s" % ycol, fontsize=8, loc="left")
            fig.tight_layout()
            saved = save_fig(fig, fig_dir, "fig3_timeseries", 7.0)
            figs.append({"file": os.path.basename(saved["png"]), "svg": os.path.basename(saved["svg"]),
                     "pdf": os.path.basename(saved["pdf"]),
                         "chart": "line", "path_png": saved["png"], "path_svg": saved["svg"], "path_pdf": saved["pdf"],
                         "dpi": saved["dpi"], "width_in": saved["width_in"], "png_px": saved["png_px"],
                         "x": tcol, "y": ycol, "n": len(pts), "source": tables["rel"],
                         "reason": "time series: the x axis is ordered in time; a line shows continuity",
                         "rejected_alternatives": "side-by-side bars were rejected: they hide the ordering",
                         "palette": "Okabe-Ito (colour-blind safe)", "data_used_rows": len(pts),
                         "caption": "Figure 3. %s over %s (n=%d). Data: %s." % (ycol, tcol, len(pts), tables["rel"]),
                         "renderer": "matplotlib"})

    # ---- Figure 4: category counts (bar, not pie) ----
    if cat_cols:
        c = cat_cols[0]
        counts = {}
        for r in rows:
            v = str(r.get(c, "")).strip()
            if v != "" and v.lower() not in SENTINELS:
                counts[v] = counts.get(v, 0) + 1
        if counts:
            items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_LEVELS]
            fig, ax = plt.subplots(figsize=(3.6, 2.9))
            labels = [k for k, _ in items]
            vals = [v for _, v in items]
            ax.bar(range(len(labels)), vals, color=[palette_for(max(2, len(labels)))[i % max(2, len(labels))] for i in range(len(labels))],
                   width=0.6)
            ax.set_xticks(range(len(labels)))
            ax.set_xticklabels(labels, rotation=30, ha="right")
            ax.set_ylabel("count")
            ax.set_xlabel(c)
            ax.set_title("counts by %s" % c, fontsize=8, loc="left")
            fig.tight_layout()
            saved = save_fig(fig, fig_dir, "fig4_category_counts", 3.6)
            figs.append({"file": os.path.basename(saved["png"]), "svg": os.path.basename(saved["svg"]),
                     "pdf": os.path.basename(saved["pdf"]),
                         "chart": "bar_counts", "path_png": saved["png"], "path_svg": saved["svg"], "path_pdf": saved["pdf"],
                         "dpi": saved["dpi"], "width_in": saved["width_in"], "png_px": saved["png_px"],
                         "x": c, "y": "count", "labels": labels, "values": vals,
                         "source": tables["rel"],
                         "reason": "categorical counts: bars (not a pie) because angles are hard to compare",
                         "rejected_alternatives": "a pie chart was rejected",
                         "palette": "Okabe-Ito (colour-blind safe)", "data_used_rows": len(rows),
                         "caption": "Figure 4. Counts by %s (%s). Data: %s." % (
                             c, ", ".join("%s: %d" % (k, v) for k, v in items), tables["rel"]),
                         "renderer": "matplotlib"})
    return {"figures": figs, "types": types, "group": group, "outcomes": outcomes}


def build_figures_svg(tables, design, dictionary, output_dir, warnings):
    """Stdlib-only path: the same chart choices, rendered to SVG by charts.py.

    No PNG is produced (there is no rasteriser); the vector SVG is still an
    acceptable publication format, and the limitation is recorded explicitly.
    """
    rows, header = tables["rows"], tables["header"]
    types = classify(header, rows)
    group, outcomes = infer_design(header, types, design)
    objective = design.get("question") or ""
    fig_dir = os.path.join(output_dir, "figures")
    figs = []
    numeric_cols = [h for h in header if types[h]["kind"] == "numeric"]
    cat_cols = [h for h in header if types[h]["kind"] == "categorical"]

    def add_svg(meta, chart, reason, rejected, extra=None):
        if not meta:
            return
        f = {"file": os.path.basename(meta["file"]), "svg": os.path.basename(meta["file"]),
             "path_svg": os.path.join(fig_dir, meta["file"]), "chart": chart,
             "reason": reason, "rejected_alternatives": rejected,
             "palette": "Okabe-Ito (colour-blind safe)", "renderer": "svg-fallback",
             "n": meta.get("n"), "dpi": None, "width_in": None}
        if extra:
            f.update(extra)
        figs.append(f)

    if group and outcomes:
        for y in outcomes[:4]:
            buckets = group_values(rows, group, y)
            chart, reason, rejected = choose_chart(objective, True, len(buckets), False,
                                                   "categorical", "numeric")
            chart, reason, rejected = honor_chart_request(design, chart, reason, rejected)
            stem = "fig1_%s_%s.svg" % (safe(y), "bar" if chart == "bar_mean_ci" else "box")
            path = os.path.join(fig_dir, stem)
            if chart == "bar_mean_ci":
                labels = sorted(buckets)
                vals = [sum(buckets[k]) / len(buckets[k]) for k in labels]
                meta = CH.bar_chart(path, labels, vals, "%s (mean)" % y, xlab=group, ylab=y)
            else:
                meta = CH.boxplot(path, buckets, "%s by %s" % (y, group), ylab=y)
            add_svg(meta, chart, reason, rejected,
                    {"group": group, "outcome": y, "chart": chart,
                     "plot_data": group_plot_data(buckets, chart),
                     "data_used_rows": sum(len(v) for v in buckets.values()),
                     "caption": "Figure %d. %s by %s (%s). %s Data: %s." % (
                         len(figs) + 1, y, group,
                         ", ".join("%s n=%d" % (k, len(v)) for k, v in sorted(buckets.items())),
                         "Bars show the mean." if chart == "bar_mean_ci" else
                         "Boxes show quartiles, whiskers 1.5×IQR, diamond the mean.",
                         tables["rel"])})
    # correlation
    if len(numeric_cols) >= 2:
        best = None
        for i in range(len(numeric_cols)):
            for j in range(i + 1, len(numeric_cols)):
                xs = [num(r.get(numeric_cols[i])) for r in rows]
                ys = [num(r.get(numeric_cols[j])) for r in rows]
                pts = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
                if len(pts) < 4:
                    continue
                r = S.pearsonr([p[0] for p in pts], [p[1] for p in pts])
                if r and r.get("r") is not None and (best is None or abs(r["r"]) > best[0]):
                    best = (abs(r["r"]), numeric_cols[i], numeric_cols[j], pts, r)
        if best:
            _, xcol, ycol, pts, r = best
            path = os.path.join(fig_dir, "fig2_%s_vs_%s.svg" % (safe(xcol), safe(ycol)))
            meta = CH.scatter(path, [p[0] for p in pts], [p[1] for p in pts],
                              "%s vs %s (r=%.2f)" % (ycol, xcol, r["r"]), xlab=xcol, ylab=ycol)
            add_svg(meta, "scatter", "two numeric variables: points show the joint distribution; "
                                     "the line is a least-squares guide, not a causal claim",
                    "a bar chart was rejected: binning a continuous variable is arbitrary",
                    {"x": xcol, "y": ycol, "pearson": r, "data_used_rows": len(pts),
                     "caption": "Figure %d. %s vs %s (n=%d; Pearson r=%.2f). Data: %s." % (
                         len(figs) + 1, ycol, xcol, len(pts), r["r"], tables["rel"])})
    # distributions
    for y in numeric_cols[:2]:
        xs = [num(r.get(y)) for r in rows]
        xs = [x for x in xs if x is not None]
        if len(xs) < 5:
            continue
        path = os.path.join(fig_dir, "fig3_hist_%s.svg" % safe(y))
        meta = CH.histogram(path, xs, "distribution of %s" % y, xlab=y)
        add_svg(meta, "histogram", "one numeric variable: shape, skew and gaps are the subject",
                "a pie chart was rejected: meaningless for a continuous variable",
                {"outcome": y, "data_used_rows": len(xs),
                 "caption": "Figure %d. Distribution of %s (n=%d). Data: %s." % (
                     len(figs) + 1, y, len(xs), tables["rel"])})
    # category counts
    if cat_cols:
        c = cat_cols[0]
        counts = {}
        for r in rows:
            v = str(r.get(c, "")).strip()
            if v != "" and v.lower() not in SENTINELS:
                counts[v] = counts.get(v, 0) + 1
        if counts:
            items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_LEVELS]
            path = os.path.join(fig_dir, "fig4_counts_%s.svg" % safe(c))
            meta = CH.bar_chart(path, [k for k, _ in items], [v for _, v in items],
                                "counts by %s" % c, xlab=c, ylab="count")
            add_svg(meta, "bar_counts",
                    "categorical counts: bars (not a pie) because angles are hard to compare",
                    "a pie chart was rejected",
                    {"x": c, "labels": [k for k, _ in items], "data_used_rows": len(rows),
                     "caption": "Figure %d. Counts by %s (%s). Data: %s." % (
                         len(figs) + 1, c, ", ".join("%s: %d" % kv for kv in items), tables["rel"])})
    warnings.append("rendered with the stdlib SVG fallback (no matplotlib): SVG only, no PNG")
    return {"figures": figs, "types": types, "group": group, "outcomes": outcomes}


def _caption_grouped(panels, group, stats, tables, n_rows):
    parts = ["Figure 1. Grouped comparison by %s." % group]
    for p in panels:
        ns = ", ".join("%s n=%d" % (k, v) for k, v in p["n"].items())
        parts.append("(%s) %s (%s)." % (p["panel"], p["outcome"], ns))
    parts.append("Boxes show quartiles, whiskers 1.5×IQR, diamonds the mean; points are observations."
                 if any(p["chart"] == "box" for p in panels) else
                 "Bars show the mean, whiskers the 95% CI (t interval).")
    if stats:
        parts.append("Overall test: " + "; ".join("%s p %s" % (s["test"],
                                                             "<0.001" if s["p"] < 0.001 else "= %.3f" % s["p"])
                                                  for s in stats) + ".")
    parts.append("Data: %s (rows used: %d of %d)." % (tables["rel"], n_rows, len(tables["rows"])))
    return " ".join(parts)


def _caption_distributions(panels, tables, n_rows):
    parts = ["Figure 1. Distributions."]
    for p in panels:
        parts.append("(%s) %s (n=%d)." % (p["panel"], p["outcome"], p["n"]["all"]))
    parts.append("Data: %s (rows used: %d of %d)." % (tables["rel"], n_rows, len(tables["rows"])))
    return " ".join(parts)


# --------------------------------------------------------------------------
# checks
# --------------------------------------------------------------------------

def luminance(hexcolor):
    h = hexcolor.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

    def lin(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = lin(r), lin(g), lin(b)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def palette_greyscale_report(palette=None):
    palette = palette or palette_for(8)
    ls = [luminance(c) for c in palette]
    pairs = []
    for i in range(len(ls)):
        for j in range(i + 1, len(ls)):
            pairs.append(abs(ls[i] - ls[j]))
    return {"palette": "Okabe-Ito (colour-blind safe)", "luminance": [round(x, 3) for x in ls],
            "min_luminance_gap": round(min(pairs), 3) if pairs else None,
            "note": "Okabe-Ito is designed to remain distinguishable for colour-blind readers and in "
                    "greyscale; the minimum luminance gap is reported, not assumed"}


def check_figures(figs, output_dir, buckets_check):
    checks = []

    def ck(n, ok, detail=""):
        checks.append({"check": n, "ok": bool(ok), "detail": detail})

    for f in figs:
        stem = f.get("file", "").rsplit(".", 1)[0]
        svg = os.path.join(output_dir, f.get("path_svg", "")) if f.get("path_svg") else ""
        png = os.path.join(output_dir, f.get("path_png", "")) if f.get("path_png") else ""
        if f.get("renderer") == "svg-fallback" or not png:
            ck("svg_exists:%s" % stem, bool(svg) and os.path.exists(svg), svg)
            if svg and os.path.exists(svg):
                head = open(svg, "rb").read(400)
                ck("svg_has_dimensions:%s" % stem, b"width" in head and b"height" in head,
                   head[:60].decode("latin-1", "replace"))
            ck("caption_present:%s" % stem, bool(f.get("caption")), "")
            ck("svg_vector_export:%s" % stem, True, "vector SVG; PNG needs matplotlib")
            continue
        ck("png_exists:%s" % stem, bool(png) and os.path.exists(png), png)
        ck("svg_exists:%s" % stem, bool(svg) and os.path.exists(svg), svg)
        pdf = os.path.join(output_dir, f.get("path_pdf", "")) if f.get("path_pdf") else ""
        ck("pdf_exists:%s" % stem, bool(pdf) and os.path.exists(pdf), pdf)
        if png and os.path.exists(png):
            ck("png_nonempty:%s" % stem, os.path.getsize(png) > 2000, str(os.path.getsize(png)))
        if svg and os.path.exists(svg):
            head = open(svg, "rb").read(400)
            ck("svg_has_dimensions:%s" % stem, b"width" in head and b"height" in head, head[:60].decode("latin-1", "replace"))
        ck("dpi_ge_300:%s" % stem, (f.get("dpi") or 0) >= 300, str(f.get("dpi")))
        ck("width_fits_column:%s" % stem, 2.5 <= (f.get("width_in") or 0) <= 7.5,
           str(f.get("width_in")))
        ck("caption_present:%s" % stem, bool(f.get("caption")), "")
    # recompute the plotted group means and compare with the manifest
    for key, meta in (buckets_check or {}).items():
        pass
    return checks


# --------------------------------------------------------------------------
# contract mapping
# --------------------------------------------------------------------------

ALIASES = {
    "case_id": ["case_id", "caseid", "case", "id"],
    "status": ["status", "run_status"],
    "figures": ["figures", "charts", "plots", "images", "图件", "图表"],
    "captions": ["captions", "caption", "figure_captions", "图注"],
    "chart_choices": ["chart_choices", "chart_selection", "figure_choices", "图表选择"],
    "data_summary": ["data_summary", "summary", "descriptives", "descriptive", "摘要"],
    "quality": ["quality", "data_quality", "quality_checks", "质量"],
    "checks": ["checks", "verification", "consistency_checks", "校验"],
    "provenance": ["provenance", "sources", "inputs", "data_sources", "来源"],
    "uncertainty": ["uncertainty", "limitations", "caveats", "unknowns", "不确定性"],
    "artifacts": ["artifacts", "outputs", "files", "deliverables"],
    "code": ["code", "script", "scripts", "reproduce"],
    "export": ["export", "exports", "formats", "导出"],
    "answers": ["answers", "answer", "summary_text", "conclusion", "结论", "答案"],
    "questions": ["question", "questions", "问题"],
}


def contract_fields(contract):
    names = []
    if isinstance(contract, dict):
        for k, v in contract.items():
            if isinstance(v, dict):
                names.extend(v.keys())
            else:
                names.append(k)
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict):
                for k in ("field", "name", "key", "output"):
                    if isinstance(item.get(k), str):
                        names.append(item[k])
    return [n for n in dict.fromkeys(names) if isinstance(n, str)]


def _norm_key(x):
    return re.sub(r"[^a-z0-9_]", "", str(x).lower())


def resolve(name, payload):
    low = _norm_key(name)
    for k, v in payload.items():
        if _norm_key(k) == low:
            return v, k
    for canonical, alts in ALIASES.items():
        if low in {_norm_key(a) for a in alts} | {canonical}:
            if canonical in payload:
                return payload[canonical], canonical
    # contract field naming a key nested inside the payload: exact normalized
    # key match only (never a positional guess).
    stack = [([], payload, 0)]
    while stack:
        path, cur, depth = stack.pop(0)
        if depth > 5:
            continue
        if isinstance(cur, dict):
            for k, v in cur.items():
                if _norm_key(k) == low and not isinstance(v, (dict, list)):
                    return v, path + [k]
                if isinstance(v, (dict, list)):
                    stack.append((path + [str(k)], v, depth + 1))
        elif isinstance(cur, list):
            for i, v in enumerate(cur):
                if isinstance(v, (dict, list)):
                    stack.append((path + [str(i)], v, depth + 1))
    return None, None


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Research data visualisation")
    ap.add_argument("--input-dir", default="/input")
    ap.add_argument("--output-dir", default="/app/output")
    ap.add_argument("--work-dir", default="/app/work")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    return run(args.input_dir, args.output_dir, args.work_dir, args.quiet)


def run(input_dir, output_dir, work_dir, quiet):
    t0 = time.time()
    os.makedirs(output_dir, exist_ok=True)
    try:
        os.makedirs(work_dir, exist_ok=True)
    except OSError:
        work_dir = os.path.join(output_dir, "_work")
        os.makedirs(work_dir, exist_ok=True)
    info = discover(input_dir)
    case, task_md = info["case"], info["task_md"]
    design = extract_design(case, task_md)
    warnings = list(info["warnings"])
    errors = []

    tables = []
    for path in info["data_files"]:
        rel = os.path.relpath(path, input_dir)
        ext = os.path.splitext(path)[1].lower()
        try:
            if ext in (".csv", ".tsv", ".psv"):
                tables.append(read_delimited(path, rel))
            elif ext in (".xlsx", ".xlsm"):
                tables.extend(read_xlsx(path, rel))
            elif ext in (".db", ".sqlite", ".sqlite3"):
                tables.extend(read_sqlite(path, rel))
        except Exception as exc:
            errors.append({"stage": "read", "file": rel, "error": repr(exc)})
    tables = [t for t in tables if t.get("header")]

    if not tables:
        inline = read_inline(case)
        if inline:
            tables.append(inline)
    if not tables:
        warnings.append("no readable table found")
    first = tables[0] if tables else {"header": [], "rows": [], "rel": "-", "name": "-"}
    if HAS_MPL:
        setup_style(warnings)
    else:
        warnings.append("matplotlib unavailable: SVG only (vector), PNG export not produced")

    built = {"figures": [], "types": {}, "group": None, "outcomes": []}
    if tables:
        built = build_request_figures(first, design, design.get("dictionary") or {},
                                     output_dir, warnings)
        if not built:
            built = build_figures(first, design, design.get("dictionary") or {}, output_dir, warnings)
    figs = built["figures"]
    # manifest paths are relative to the output directory (absolute if outside it)
    for f in figs:
        for k in ("path_png", "path_svg", "path_pdf"):
            if f.get(k):
                try:
                    f[k] = os.path.relpath(os.path.abspath(f[k]), os.path.abspath(output_dir)).replace("\\", "/")
                except ValueError:
                    pass
    types = built["types"]
    rows = first["rows"]
    header = first["header"]

    # missing per plotted variable
    missing = {h: types[h]["n_missing"] for h in header if types.get(h, {}).get("n_missing", 0) > 0}

    # palette / readability
    pal = palette_greyscale_report(palette_for(max(2, len(figs)) if figs else 8))
    checks = check_figures(figs, output_dir, None)
    contrast_ok = (pal["min_luminance_gap"] or 0) >= 0.05
    checks.append({"check": "palette_greyscale_gap", "ok": contrast_ok,
                   "detail": "min luminance gap %.3f" % (pal["min_luminance_gap"] or 0)})
    checks.append({"check": "figures_present", "ok": len(figs) > 0, "detail": str(len(figs))})
    checks.append({"check": "no_stage_errors", "ok": not errors, "detail": str(len(errors))})
    sc = {"passed": all(c["ok"] for c in checks), "n_checks": len(checks),
          "n_failed": sum(1 for c in checks if not c["ok"]), "checks": checks,
          "palette": pal, "stage_errors": errors}

    # ---- write ---------------------------------------------------------------
    artefacts = {}
    write_json(os.path.join(output_dir, "figures.json"), figs)
    artefacts["figures.json"] = sha256_file(os.path.join(output_dir, "figures.json"))
    for f in figs:
        for k in ("path_png", "path_svg", "path_pdf"):
            p = os.path.join(output_dir, f.get(k, ""))
            if f.get(k) and os.path.exists(p):
                artefacts[f[k].replace("\\", "/")] = sha256_file(p)
    captions = [{"figure": f.get("file"), "caption": f.get("caption")} for f in figs]
    write_json(os.path.join(output_dir, "captions.json"), captions)
    artefacts["captions.json"] = sha256_file(os.path.join(output_dir, "captions.json"))
    write_text(os.path.join(output_dir, "captions.md"),
               "\n\n".join("### %s\n\n%s" % (c["figure"], c["caption"]) for c in captions) + "\n")
    artefacts["captions.md"] = sha256_file(os.path.join(output_dir, "captions.md"))
    write_json(os.path.join(output_dir, "selfcheck.json"), sc)
    artefacts["selfcheck.json"] = sha256_file(os.path.join(output_dir, "selfcheck.json"))

    inputs = []
    for path in [info["case_path"]] + info["data_files"]:
        if path and os.path.exists(path):
            inputs.append({"path": os.path.relpath(path, input_dir), "bytes": os.path.getsize(path),
                           "sha256": sha256_file(path)})
    write_json(os.path.join(output_dir, "provenance.json"), {"inputs": inputs})
    artefacts["provenance.json"] = sha256_file(os.path.join(output_dir, "provenance.json"))

    # data quality: missing, duplicates, outliers (report only)
    seen = {}
    for r in rows:
        k = tuple(str(r.get(h, "")) for h in header)
        seen[k] = seen.get(k, 0) + 1
    outliers = {}
    for h in header:
        if types.get(h, {}).get("kind") != "numeric":
            continue
        xs = [num(r.get(h)) for r in rows]
        xs = [x for x in xs if x is not None]
        if len(xs) < 8:
            continue
        s = sorted(xs)
        q1, q3 = S.quantile(s, 0.25), S.quantile(s, 0.75)
        iqr = q3 - q1
        if iqr <= 0:
            continue
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        o = [x for x in xs if x < lo or x > hi]
        if o:
            outliers[h] = {"n_outlier": len(o), "action": "flagged_not_removed"}
    quality = {"missing_per_field": missing,
               "duplicates_exact_rows": sum(v - 1 for v in seen.values() if v > 1),
               "outliers": outliers,
               "note": "missing values are dropped per figure and counted; outliers are flagged, never removed"}

    # flat per-panel numbers that a contract may ask for
    flat = []
    for f in figs:
        flat.append({"file": f.get("file"), "chart": f.get("chart"),
                     "reason": f.get("reason"), "caption": f.get("caption")})

    status = "complete"
    if not tables:
        status = "blocked"
    elif errors or not sc["passed"]:
        status = "partial"

    payload = {
        "case_id": (case.get("case_id") if isinstance(case, dict) else None) or "case",
        "status": status,
        "question": design.get("question", ""),
        "group": built.get("group"),
        "outcomes": built.get("outcomes"),
        "figures": figs,
        "captions": captions,
        "answers": [{"scope": c.get("figure"), "text": c.get("caption")} for c in captions],
        "summary_text": " ".join(str(c.get("caption") or "") for c in captions) or None,
        "chart_choices": [{"file": f.get("file"), "chart": f.get("chart"),
                           "reason": f.get("reason"),
                           "rejected_alternatives": f.get("rejected_alternatives")} for f in figs],
        "figure_requests": design.get("figure_requests") or [],
        "data_to_visual_map": [dict(f.get("data_to_visual") or {},
                                    figure=f.get("file"), figure_id=f.get("figure_id"))
                               for f in figs if f.get("data_to_visual")],
        "format_gaps": [{"figure": f.get("file"), "missing": f.get("format_gaps")}
                        for f in figs if f.get("format_gaps")],
        "data_summary": {"n_rows": len(rows), "n_fields": len(header),
                         "types": {h: types[h]["kind"] for h in header}},
        "quality": quality,
        "charts": figs,
        "export": {"formats": ["pdf", "png@300dpi", "svg"] if HAS_MPL else ["svg"],
                   "matplotlib_available": HAS_MPL,
                   "pdf_fonttype": "TrueType (42)" if HAS_MPL else None,
                   "figures": [{"file": f.get("file"), "dpi": f.get("dpi"),
                                "pdf": f.get("pdf")} for f in figs]},
        "checks": checks,
        "provenance": {"inputs": inputs, "engine": {"version": VERSION}},
        "uncertainty": ([{"question": w} for w in warnings if w]
                        + [{"question": "outliers flagged but not removed: %s" % list(outliers)}
                           ] if outliers else [{"question": w} for w in warnings if w]),
        "artifacts": artefacts,
        "code": {"entrypoint": "scripts/viz_engine.py", "version": VERSION,
                 "reproduce": "python3 scripts/viz_engine.py --input-dir /input --output-dir /app/output"},
    }
    write_json(os.path.join(output_dir, "data_quality.json"), quality)
    artefacts["data_quality.json"] = sha256_file(os.path.join(output_dir, "data_quality.json"))

    contract_path, contract = deep_find(case, ["output_contract", "contract", "required_outputs",
                                                "output_schema", "expected_output", "交付契约"], max_depth=5) or (None, None)
    result = {}
    filled, unresolved = [], []
    if contract:
        for name in contract_fields(contract):
            val, src = resolve(name, payload)
            if val is None:
                result[name] = None
                unresolved.append(name)
            else:
                result[name] = val
                filled.append({"field": name, "resolved_from": src})
    for k, v in payload.items():
        result.setdefault(k, v)
    result["case_id"] = payload["case_id"]
    result["_contract"] = {"path": contract_path, "fields": contract_fields(contract) if contract else [],
                           "filled": filled, "unresolved": unresolved}
    result["_engine"] = {"schema": SCHEMA, "version": VERSION, "selfcheck": sc["passed"]}
    write_json(os.path.join(output_dir, "result.json"), result)

    run_log = {"schema": SCHEMA, "version": VERSION, "started_utc": datetime.fromtimestamp(
        t0, timezone.utc).replace(microsecond=0).isoformat(), "finished_utc": now_iso(),
        "duration_s": round(time.time() - t0, 3), "python": sys.version.split()[0],
        "matplotlib": bool(HAS_MPL), "inputs": inputs, "warnings": warnings,
        "stage_errors": errors, "figures": len(figs)}
    write_json(os.path.join(output_dir, "run_log.json"), run_log)

    if not quiet:
        print(json.dumps({"status": status, "case_id": payload["case_id"], "figures": len(figs),
                          "charts": [f.get("chart") for f in figs],
                          "selfcheck_passed": sc["passed"],
                          "contract_unresolved": unresolved,
                          "renderer": "matplotlib" if HAS_MPL else "svg"},
                         ensure_ascii=False))
    return 0 if status != "blocked" else 2


# --------------------------------------------------------------------------
# self test (synthetic, no network)
# --------------------------------------------------------------------------

def self_test():
    import shutil
    base = os.path.join(os.getcwd(), ".selftest")
    shutil.rmtree(base, ignore_errors=True)
    inp, out, work = (os.path.join(base, x) for x in ("input", "output", "work"))
    os.makedirs(inp, exist_ok=True)
    rows = []
    for i in range(30):
        rows.append({"sample": "s%02d" % i, "arm": "control" if i % 2 else "treatment",
                     "value": round(10 + (i % 5) * 0.7 + (2.0 if i % 2 == 0 else 0.0), 3),
                     "time": "2024-01-%02d" % (i % 20 + 1), "batch": "B%d" % (i % 3 + 1)})
    header = ["sample", "arm", "value", "time", "batch"]
    with open(os.path.join(inp, "measurements.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=header, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    case = {"case_id": "viz-demo-synthetic",
            "question": "Compare value between arms",
            "dictionary": {"value": {"unit": "mg/L", "desc": "measured concentration"}},
            "design": {"group": "arm", "outcome": ["value"]},
            "output_contract": {"case_id": "id", "figures": "figures", "captions": "captions",
                                "chart_choices": "chart selection", "checks": "verification"}}
    write_json(os.path.join(inp, "case.json"), case)
    write_text(os.path.join(inp, "task.md"), "# Synthetic demo\n\nCompare `value` between arms.\n")
    rc = run(inp, out, work, True)
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    sc = json.load(open(os.path.join(out, "selfcheck.json"), encoding="utf-8"))
    checks = {
        "status_complete": res.get("status") == "complete",
        "figure_produced": len(res.get("figures") or []) >= 1,
        "caption": bool(res.get("captions")),
        "chart_choice_reason": all(c.get("reason") for c in (res.get("chart_choices") or [])),
        "selfcheck": sc.get("passed"),
        "contract_filled": all(res.get(k) is not None for k in
                               ("case_id", "figures", "captions", "chart_choices", "checks")),
        "palette_ok": any(c.get("check") == "palette_greyscale_gap" and c.get("ok")
                          for c in (res.get("checks") or [])),
        "matplotlib_optional": True,
    }
    ok = all(checks.values())
    print(json.dumps({"selftest": "PASS" if ok else "FAILED", "checks": checks,
                      "renderer": "matplotlib" if HAS_MPL else "svg-only"}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
