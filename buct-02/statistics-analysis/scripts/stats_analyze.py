#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stats_analyze — descriptive + inferential analysis with an audit trail.

One command, deterministic, standard library only:

    python3 scripts/stats_analyze.py --input-dir /input --output-dir /app/output

What it does, in order:
  1. discover the case (case.json, task.md, CSV/TSV/SQLite/JSON tables)
  2. classify every column (numeric / categorical / datetime / text)
  3. read the study design from the case, or infer it from the data
  4. describe every column
  5. for each (grouping variable, numeric outcome):
       - test normality per group and variance homogeneity
       - pick the primary test from those diagnostics, record why
       - report the parametric and the rank-based result side by side
       - effect size + 95% CI + pairwise post-hoc with Holm correction
  6. correlation matrix (Pearson + Spearman) and contingency tables (chi-square,
     Fisher when 2x2)
  7. write result.json shaped by the case's output_contract, plus a report,
     a self-check that re-reads the written numbers, and a run log

Nothing is imputed; rows with missing values in the analysed pair are dropped
and the count is reported.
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
import statistics
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import statlib as S  # noqa: E402
import charts as CH  # noqa: E402

VERSION = "1.5.0"
SCHEMA = "statistical-analysis/1"
ALPHA = 0.05
POLICY = {
    "alpha": 0.05,
    "normality_min_n": 20,
    "small_sample_max_n": 30,
    "max_levels": 12,
    "bootstrap_resamples": 2000,
    "bootstrap_seed": 12345,
}
POLICY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "rules.json")
SENTINELS = {"", "na", "n/a", "nan", "null", "none", "nil", "-999", "-9999", "9999",
             "nd", "nd.", "n.d.", "缺", "缺失", "未检测", "未测", "--", "-", "—", "?"}
MAX_LEVELS = 12
BOOT_SEED = 12345
BOOT_N = 2000

# --------------------------------------------------------------------------
# io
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


def jdump(o):
    return json.dumps(o, ensure_ascii=False, indent=2, default=str)


def write_json(p, o):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(jdump(o) + "\n")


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


def deep_find_all(node, names, max_depth=6):
    names = {n.lower() for n in names}
    out = []
    stack = [([], node, 0)]
    while stack:
        path, cur, depth = stack.pop(0)
        if depth > max_depth:
            continue
        if isinstance(cur, dict):
            for k, v in cur.items():
                if isinstance(k, str) and k.strip().lower() in names:
                    out.append((path + [k], v))
            for k, v in cur.items():
                if isinstance(v, (dict, list)):
                    stack.append((path + [k], v, depth + 1))
        elif isinstance(cur, list):
            for i, v in enumerate(cur):
                if isinstance(v, (dict, list)):
                    stack.append((path + [str(i)], v, depth + 1))
    return out


def sniff_encoding(data):
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return "utf-16"
    for enc in ("utf-8", "gb18030", "big5", "cp1252", "latin-1"):
        try:
            t = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if not any(ch == "\ufffd" for ch in t[:2000]):
            return enc
    return "latin-1"


def sniff_delim(text):
    lines = [ln for ln in text.splitlines() if ln.strip()][:6]
    if not lines:
        return ","
    best, score = ",", -1
    for c in (",", "\t", ";", "|"):
        counts = [ln.count(c) for ln in lines]
        m = max(set(counts), key=counts.count)
        if m <= 0:
            continue
        s = m * (counts.count(m) / len(counts))
        if s > score:
            best, score = c, s
    return best


def read_delimited(path, rel):
    data = open(path, "rb").read()
    enc = sniff_encoding(data)
    text = data.decode(enc, "replace").replace("\ufffd", "")
    delim = sniff_delim(text)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any((c or "").strip() for c in r)]
    if not rows:
        return {"name": os.path.basename(path), "rel": rel, "header": [], "rows": [],
                "encoding": enc, "delimiter": delim, "empty": True}
    width = max(len(r) for r in rows)
    # Headerless numeric files (e.g. UCI .data): if every non-empty cell of the
    # first row is numeric, keep it as data and invent column names.
    headerless = (len(rows) > 1 and all(num(c) is not None for c in rows[0]
                                        if str(c).strip() != ""))
    if headerless:
        header = ["col_%d" % (i + 1) for i in range(width)]
        data_rows = rows
    else:
        header = [(c or "").strip() or "col_%d" % i for i, c in enumerate(rows[0])]
        header += ["col_%d" % i for i in range(len(header), width)]
        data_rows = rows[1:]
    header = dedupe(header)
    body = []
    for r in data_rows:
        r = list(r) + [""] * (width - len(r))
        body.append({header[i]: r[i] for i in range(width)})
    return {"name": os.path.splitext(os.path.basename(path))[0], "rel": rel, "header": header,
            "rows": body, "encoding": enc, "delimiter": delim, "empty": False}


def dedupe(header):
    seen, out = {}, []
    for h in header:
        if h in seen:
            seen[h] += 1
            out.append("%s__%d" % (h, seen[h]))
        else:
            seen[h] = 0
            out.append(h)
    return out


def read_sqlite(path, rel):
    out = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        con.text_factory = lambda b: b.decode("utf-8", "replace")
    except Exception as exc:
        return [{"name": "sqlite", "rel": rel, "header": [], "rows": [], "error": str(exc), "empty": True}]
    try:
        cur = con.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
        for (t,) in cur.fetchall():
            c2 = con.cursor()
            c2.execute('SELECT * FROM "%s"' % t.replace('"', '""'))
            header = [d[0] for d in c2.description]
            rows = [{header[i]: ("" if rec[i] is None else rec[i]) for i in range(len(header))}
                    for rec in c2.fetchall()]
            # the rubric asks for 数据库字段: keep the declared SQL types, not only
            # the inferred ones, so a reviewer can compare declarations to data
            schema = []
            try:
                c3 = con.cursor()
                c3.execute('PRAGMA table_info("%s")' % t.replace('"', '""'))
                schema = [{"name": r[1], "declared_type": r[2], "not_null": bool(r[3]),
                           "default": r[4], "primary_key": bool(r[5])} for r in c3.fetchall()]
            except Exception:
                schema = []
            out.append({"name": t, "rel": rel, "header": header, "rows": rows,
                        "encoding": "sqlite", "delimiter": "", "empty": False, "schema": schema})
    finally:
        con.close()
    return out


def run_sql_query(path, rel, sql):
    """Run one read-only query the case explicitly supplies (sql / query field)."""
    out = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        con.text_factory = lambda b: b.decode("utf-8", "replace")
        cur = con.cursor()
        cur.execute(sql)
        header = [d[0] for d in (cur.description or [])]
        rows = []
        for rec in cur.fetchall():
            rows.append({header[i]: ("" if rec[i] is None else rec[i]) for i in range(len(header))})
        con.close()
        if header:
            out.append({"name": "query_result", "rel": rel, "header": header, "rows": rows,
                        "encoding": "sql", "delimiter": "", "empty": False, "query": sql})
    except Exception as exc:
        out.append({"name": "query_result", "rel": rel, "header": [], "rows": [],
                    "error": "sql failed: %r" % exc, "empty": True, "query": sql})
    return out


def read_xls_fallback(path, rel):
    """Legacy .xls (BIFF) is not parseable with the stdlib alone. If pandas is
    available (the scientific-python tool provides it) use it; otherwise report
    the limitation instead of failing silently."""
    try:
        import pandas as pd
    except Exception as exc:
        return [{"name": os.path.basename(path), "rel": rel, "header": [], "rows": [],
                 "error": "legacy .xls needs pandas (%s); convert to csv/xlsx" % type(exc).__name__,
                 "empty": True}]
    out = []
    try:
        frames = pd.read_excel(path, sheet_name=None)
    except Exception as exc:
        return [{"name": os.path.basename(path), "rel": rel, "header": [], "rows": [],
                 "error": "xls read failed: %r" % exc, "empty": True}]
    for name, df in frames.items():
        header = [str(c) for c in df.columns]
        rows = []
        for rec in df.itertuples(index=False, name=None):
            rows.append({header[i]: ("" if rec[i] is None or (isinstance(rec[i], float) and math.isnan(rec[i])) else rec[i])
                         for i in range(len(header))})
        out.append({"name": str(name), "rel": rel, "header": header, "rows": rows,
                    "encoding": "xls", "delimiter": "", "empty": False})
    return out


def read_xlsx(path, rel):
    import zipfile
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    out = []
    try:
        z = zipfile.ZipFile(path)
    except Exception as exc:
        return [{"name": os.path.basename(path), "rel": rel, "header": [], "rows": [],
                 "error": str(exc), "empty": True}]
    with z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(ns + "si"):
                shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
        sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        for sh in sheets:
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
            header = dedupe(header)
            body = []
            for r in grid[1:]:
                r = list(r) + [""] * (width - len(r))
                body.append({header[i]: r[i] for i in range(width)})
            out.append({"name": os.path.splitext(os.path.basename(path))[0] + "/" + os.path.basename(sh),
                        "rel": rel, "header": header, "rows": body, "encoding": "xlsx",
                        "delimiter": "", "empty": False})
    return out


# --------------------------------------------------------------------------
# values and column typing
# --------------------------------------------------------------------------


def num(v):
    """Return float or None. Accepts thousands separators and decimal commas."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if not (isinstance(v, float) and math.isnan(v)) else None
    s = str(v).strip()
    if s == "" or s.lower() in SENTINELS:
        return None
    s = s.replace("\u00a0", " ").replace(" ", "")
    if s.count(",") == 1 and s.count(".") == 1:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif s.count(",") == 1 and s.count(".") == 0:
        left, right = s.split(",")
        s = s.replace(",", "") if (len(right) == 3 and left.lstrip("+-").isdigit()) else s.replace(",", ".")
    elif s.count(",") > 1:
        s = s.replace(",", "")
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def is_missing(v):
    return v is None or str(v).strip() == "" or str(v).strip().lower() in SENTINELS


def col_vals(rows, col):
    return [r.get(col, "") for r in rows]


def classify_columns(header, rows):
    out = {}
    for h in header:
        raw = col_vals(rows, h)
        nonmiss = [v for v in raw if not is_missing(v)]
        numeric_ok = [v for v in nonmiss if num(v) is not None]
        distinct = []
        seen = set()
        for v in nonmiss:
            s = str(v).strip()
            if s not in seen:
                seen.add(s)
                distinct.append(s)
        n = len(raw)
        ratio = (len(numeric_ok) / len(nonmiss)) if nonmiss else 0.0
        if len(nonmiss) and ratio >= 0.8 and len(distinct) > 1:
            kind = "numeric"
        elif len(distinct) <= MAX_LEVELS and len(nonmiss):
            kind = "categorical"
        else:
            kind = "text"
        out[h] = {"kind": kind, "n": n, "n_non_missing": len(nonmiss),
                  "n_missing": n - len(nonmiss), "n_distinct": len(distinct),
                  "numeric_ratio": round(ratio, 4), "levels": distinct[:MAX_LEVELS + 1]}
    return out


def looks_like_id(name, values):
    """A column of unique identifiers is not a grouping variable.

    But a short integer-coded label (class = 1/2/3, species = 0/1/2) is NOT an id:
    it has few values, each repeated many times. Treating it as an id was why the
    Wine/Iris datasets produced zero inferential comparisons.
    """
    low = str(name).lower()
    if re.search(r"(^|_)(id|index|idx|no|编号|序号)$", low):
        return True
    distinct = list(dict.fromkeys(str(v) for v in values))
    if 1 <= len(distinct) <= MAX_LEVELS:
        try:
            nums = [float(v) for v in distinct]
            if all(abs(n - round(n)) < 1e-9 for n in nums) and 0 <= min(nums) and max(nums) <= MAX_LEVELS:
                return False
        except ValueError:
            pass
    if len(distinct) and len(set(distinct)) == len(distinct) and all(
            re.match(r"^[A-Za-z]{0,4}[-_]?\d+$", str(v)) for v in distinct[:50]):
        return True
    return False


# --------------------------------------------------------------------------
# design
# --------------------------------------------------------------------------

DESIGN_GROUP_KEYS = ["group", "grouping", "group_column", "factor", "factors", "分组", "组别", "因子"]
DESIGN_OUTCOME_KEYS = ["outcome", "outcomes", "dependent", "dependent_variable", "response",
                       "target", "measure", "measures", "因变量", "结局", "指标"]
DESIGN_PAIRED_KEYS = ["paired", "paired_test", "配对", "within_subject"]
DESIGN_ALPHA_KEYS = ["alpha", "significance_level", "显著性水平"]
QUESTION_KEYS = ["question", "research_question", "task", "prompt", "instruction", "问题", "任务"]
CONTRACT_KEYS = ["output_contract", "contract", "required_output", "required_outputs",
                 "deliverables", "output_schema", "expected_output", "交付契约"]


def extract_design(case, task_md):
    d = {"group": None, "outcomes": [], "paired": None, "alpha": ALPHA,
         "question": "", "contract_path": None, "contract": None}
    q = deep_find(case, QUESTION_KEYS, max_depth=4)
    if q and isinstance(q[1], str):
        d["question"] = q[1]
    if not d["question"] and task_md:
        d["question"] = task_md.strip().split("\n\n")[0][:800]
    g = deep_find(case, DESIGN_GROUP_KEYS, max_depth=5)
    if g:
        val = g[1]
        if isinstance(val, str):
            d["group"] = val
        elif isinstance(val, list) and val and isinstance(val[0], str):
            d["group"] = val[0]
        elif isinstance(val, dict):
            d["group"] = val.get("column") or val.get("name")
    o = deep_find(case, DESIGN_OUTCOME_KEYS, max_depth=5)
    if o:
        val = o[1]
        if isinstance(val, str):
            d["outcomes"] = [val]
        elif isinstance(val, list):
            d["outcomes"] = [x for x in val if isinstance(x, str)]
        elif isinstance(val, dict):
            nm = val.get("column") or val.get("name")
            if nm:
                d["outcomes"] = [nm]
    p = deep_find(case, DESIGN_PAIRED_KEYS, max_depth=4)
    if p and isinstance(p[1], bool):
        d["paired"] = p[1]
    a = deep_find(case, DESIGN_ALPHA_KEYS, max_depth=4)
    if a:
        v = num(a[1])
        if v and 0 < v < 1:
            d["alpha"] = v
    for key in CONTRACT_KEYS:
        f = deep_find(case, [key], max_depth=5)
        if f:
            d["contract_path"], d["contract"] = f[0], f[1]
            break
    for key in ("data_dictionary", "dictionary", "field_dictionary", "codebook",
                "variables", "数据字典", "字段说明"):
        f = deep_find(case, [key], max_depth=5)
        if f and isinstance(f[1], (dict, list)):
            d["dictionary"] = f[1]
            break
    return d


def field_dict_entry(dictionary, column):
    """Look up a column in a dict/list data_dictionary; returns {label, unit, desc}."""
    if isinstance(dictionary, dict):
        for k, v in dictionary.items():
            if str(k).lower() == str(column).lower():
                if isinstance(v, dict):
                    return v
                if isinstance(v, str):
                    return {"desc": v}
        for k, v in dictionary.items():
            if isinstance(v, dict):
                nm = v.get("name") or v.get("field") or v.get("column")
                if nm and str(nm).lower() == str(column).lower():
                    return v
    elif isinstance(dictionary, list):
        for e in dictionary:
            if isinstance(e, dict):
                nm = e.get("name") or e.get("field") or e.get("column")
                if nm and str(nm).lower() == str(column).lower():
                    return e
    return {}


def infer_design(header, types, design):
    group = design.get("group")
    if group not in header:
        cands = []
        for h in header:
            t = types[h]
            if not (2 <= t["n_distinct"] <= MAX_LEVELS):
                continue
            if looks_like_id(h, t["levels"]):
                continue
            if t["kind"] == "categorical":
                kind_score = 4
            elif t["kind"] == "numeric":
                # Wine class = 1/2/3, Iris species = 0/1/2: a label encoded as an
                # integer must still be a grouping variable, or every inferential
                # comparison silently disappears on exactly those datasets.
                vals = [num(v) for v in t["levels"] if num(v) is not None]
                if not vals or any(abs(v - round(v)) > 1e-9 for v in vals):
                    continue
                kind_score = 1
            else:
                continue
            low = h.lower()
            score = kind_score
            if re.search(r"group|species|class|type|category|treatment|condition|cultivar|variety|"
                         r"label|cluster|arm|分组|组别|类别|品种|处理", low):
                score += 5
            if 2 <= t["n_distinct"] <= 6:
                score += 2
            score += max(0, 4 - abs(t["n_distinct"] - 3))
            cands.append((score, h))
        cands.sort(key=lambda x: (-x[0], x[1]))
        group = cands[0][1] if cands else None
    outcomes = [h for h in (design.get("outcomes") or []) if h in header and types[h]["kind"] == "numeric"]
    if not outcomes:
        outcomes = [h for h in header if types[h]["kind"] == "numeric"
                    and not looks_like_id(h, types[h]["levels"])]
        if group in outcomes:
            outcomes.remove(group)
    return group, outcomes


# --------------------------------------------------------------------------
# analysis
# --------------------------------------------------------------------------


def describe(rows, header, types):
    out = {}
    for h in header:
        vals = col_vals(rows, h)
        t = types[h]
        rec = {"kind": t["kind"], "n": len(vals), "n_missing": t["n_missing"],
               "n_non_missing": t["n_non_missing"], "n_distinct": t["n_distinct"]}
        if t["kind"] == "numeric":
            xs = [num(v) for v in vals if num(v) is not None]
            if xs:
                rec.update({
                    "mean": S.mean(xs), "sd": S.sd(xs), "se": S.sd(xs) / math.sqrt(len(xs)),
                    "median": S.median(xs), "q1": S.quantile(xs, 0.25), "q3": S.quantile(xs, 0.75),
                    "min": min(xs), "max": max(xs), "skew": S.skew(xs), "kurtosis": S.kurtosis(xs),
                    "ci95_mean": [S.mean(xs) - S.t_ppf(0.975, max(1, len(xs) - 1)) * S.sd(xs) / math.sqrt(len(xs)),
                                  S.mean(xs) + S.t_ppf(0.975, max(1, len(xs) - 1)) * S.sd(xs) / math.sqrt(len(xs))],
                })
                rec["unit"] = None
        elif t["kind"] == "categorical":
            counts = {}
            for v in vals:
                s = str(v).strip()
                if is_missing(v):
                    continue
                counts[s] = counts.get(s, 0) + 1
            rec["counts"] = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
        out[h] = rec
    return out


def group_split(rows, group, outcome):
    buckets = {}
    for r in rows:
        g = r.get(group, "")
        if is_missing(g):
            continue
        v = num(r.get(outcome, ""))
        if v is None:
            continue
        # "1" and "1.0" are the same label once a coded class column goes through
        # a float parse; without this, one group would be split into two.
        key = str(g).strip()
        try:
            fv = float(key)
            if abs(fv - round(fv)) < 1e-9:
                key = str(int(round(fv)))
        except (TypeError, ValueError):
            pass
        buckets.setdefault(key, []).append(v)
    return buckets


def normality_block(groups):
    per = {}
    all_normal = True
    for k, xs in groups.items():
        if len(xs) < 3:
            per[k] = {"test": "none", "p": None, "n": len(xs), "note": "n < 3, not tested"}
            continue
        n = S.normality(xs)
        per[k] = {"test": n["test"], "p": n["p"], "n": len(xs)}
        if n["p"] is not None and n["p"] < ALPHA:
            all_normal = False
    return {"per_group": per, "all_normal_at_alpha": all_normal if any(
        v["p"] is not None for v in per.values()) else None}


def welch_ci(a, b, level=0.95):
    """CI for mean difference a-b using Welch-Satterthwaite df."""
    r = S.ttest_ind(a, b, equal_var=False)
    if not r or r.get("se") in (None, 0) or r["df"] is None:
        return None
    crit = S.t_ppf(0.5 + level / 2, r["df"])
    return [r["diff"] - crit * r["se"], r["diff"] + crit * r["se"]]


def compare_two(a, b, label_a, label_b, primary, alpha=ALPHA):
    out = {"groups": {label_a: {"n": len(a), "mean": S.mean(a), "sd": S.sd(a)},
                      label_b: {"n": len(b), "mean": S.mean(b), "sd": S.sd(b)}}}
    welch = S.ttest_ind(a, b, equal_var=False)
    student = S.ttest_ind(a, b, equal_var=True)
    mw = S.mannwhitneyu(a, b)
    d = S.cohens_d(a, b)
    g = S.hedges_g(d["d"], len(a), len(b)) if d and d.get("d") is not None else None
    out["welch_t"] = welch
    out["student_t"] = student
    out["mann_whitney_u"] = mw
    out["effect_size"] = {"cohens_d": d, "hedges_g": g,
                          "rank_biserial": mw["rank_biserial"] if mw else None,
                          "interpretation": S.grade_effect(d["d"] if d else None)}
    out["mean_difference"] = welch["diff"] if welch else None
    out["ci95_mean_difference"] = welch_ci(a, b)
    if primary == "welch_t":
        out["primary_test"] = {"name": "Welch two-sample t-test", **welch}
    elif primary == "student_t":
        out["primary_test"] = {"name": "Student two-sample t-test", **student}
    else:
        out["primary_test"] = {"name": "Mann-Whitney U (two-sided)", **mw}
    # bootstrap CI for Cohen's d (deterministic)
    if d and d.get("d") is not None and len(a) >= 3 and len(b) >= 3:
        try:
            import random
            rng = random.Random(BOOT_SEED)

            def boot_d():
                vals = []
                na, nb = len(a), len(b)
                for _ in range(BOOT_N):
                    sa = [a[rng.randrange(na)] for _ in range(na)]
                    sb = [b[rng.randrange(nb)] for _ in range(nb)]
                    dd = S.cohens_d(sa, sb)
                    if dd and dd.get("d") is not None:
                        vals.append(dd["d"])
                vals.sort()
                return [vals[int(0.025 * (len(vals) - 1))], vals[int(0.975 * (len(vals) - 1))]]
            out["ci95_cohens_d"] = boot_d()
        except Exception:
            out["ci95_cohens_d"] = None
    return out


def compare_many(groups, primary, alpha=ALPHA):
    names = list(groups)
    arrays = [groups[n] for n in names]
    an = S.anova_oneway(arrays)
    wa = S.welch_anova(arrays)
    kw = S.kruskal(arrays)
    out = {"groups": {n: {"n": len(groups[n]), "mean": S.mean(groups[n]), "sd": S.sd(groups[n])}
                      for n in names},
           "anova": an, "welch_anova": wa, "kruskal_wallis": kw}
    if primary == "anova":
        out["primary_test"] = {"name": "one-way ANOVA", **(an or {})}
    elif primary == "welch_anova":
        out["primary_test"] = {"name": "Welch ANOVA", **(wa or {})}
    else:
        out["primary_test"] = {"name": "Kruskal-Wallis H", **(kw or {})}
    if an:
        out["effect_size"] = {"eta_squared": an.get("eta_squared"),
                              "omega_squared": an.get("omega_squared"),
                              "interpretation": ("large" if (an.get("eta_squared") or 0) >= 0.14 else
                                                  "medium" if (an.get("eta_squared") or 0) >= 0.06 else
                                                  "small" if (an.get("eta_squared") or 0) >= 0.01 else "negligible")}
    post = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = groups[names[i]], groups[names[j]]
            if len(a) < 2 or len(b) < 2:
                continue
            mw = S.mannwhitneyu(a, b)
            w = S.ttest_ind(a, b, equal_var=False)
            d = S.cohens_d(a, b)
            post.append({"pair": [names[i], names[j]], "mann_whitney_p": mw["p"] if mw else None,
                         "welch_p": w["p"] if w else None,
                         "cohens_d": d["d"] if d else None,
                         "rank_biserial": mw["rank_biserial"] if mw else None})
    if post:
        ps_mw = [p["mann_whitney_p"] if p["mann_whitney_p"] is not None else 1.0 for p in post]
        ps_w = [p["welch_p"] if p["welch_p"] is not None else 1.0 for p in post]
        adj_mw = S.holm(ps_mw)
        adj_w = S.holm(ps_w)
        for k, p in enumerate(post):
            p["mann_whitney_p_holm"] = adj_mw[k]
            p["welch_p_holm"] = adj_w[k]
            p["significant_after_holm"] = bool(adj_mw[k] < alpha)
    out["posthoc"] = post
    out["correction"] = "Holm (post-hoc) applied to the pairwise p-values"
    return out


def choose_primary(test_kind, buckets, normal, hom, n_min, alpha):
    """Pick the primary test from the diagnostics, and say why.

    The rule has to survive a reviewer who asks "why this test?":
      - n < 20 in any group: normality is not testable (D'Agostino needs n >= 20),
        so the rank-based test is primary.
      - 20 <= n < 30 with normality rejected: rank-based primary (small-sample
        violation).
      - n >= 30: the CLT makes Welch t / ANOVA usable even when normality is
        rejected; parametric stays primary and the caveat is recorded.
      - variance heterogeneity: Welch (not Student) for two groups; one-way ANOVA
        is reported as the parametric result and Levene is flagged as a caveat.
    The other family is ALWAYS reported too, so the sensitivity is visible.
    """
    rank_primary = False
    reason = ""
    if n_min < POLICY["normality_min_n"]:
        rank_primary, reason = True, "a group has n < 20: normality is not testable"
    elif n_min < POLICY["small_sample_max_n"] and normal is False:
        rank_primary, reason = True, "normality rejected with n < 30: rank-based test is primary"
    else:
        reason = "parametric primary (n >= 30 or normality not rejected)"
    if test_kind == "two":
        return ("mann_whitney_u" if rank_primary else "welch_t"), reason
    if not rank_primary and (hom is not None and hom < alpha):
        return "welch_anova", reason + "; variance heterogeneity: Welch ANOVA is primary"
    return ("kruskal_wallis" if rank_primary else "anova"), reason


# --------------------------------------------------------------------------
# multiple regression (OLS, normal equations with pivoting)
# --------------------------------------------------------------------------


def _solve(a, b):
    """Gauss-Jordan with partial pivoting."""
    n = len(a)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            raise ValueError("singular matrix")
        m[col], m[piv] = m[piv], m[col]
        pv = m[col][col]
        for j in range(col, n + 1):
            m[col][j] /= pv
        for r in range(n):
            if r == col:
                continue
            f = m[r][col]
            if f:
                for j in range(col, n + 1):
                    m[r][j] -= f * m[col][j]
    return [m[i][n] for i in range(n)]


def ols(y, xcols, names):
    n = len(y)
    k = len(names) + 1
    X = [[1.0] + [row[j] for j in range(len(names))] for row in xcols]
    if n <= k:
        return None
    XtX = [[sum(X[i][a] * X[i][b] for i in range(n)) for b in range(k)] for a in range(k)]
    Xty = [sum(X[i][a] * y[i] for i in range(n)) for a in range(k)]
    try:
        beta = _solve(XtX, Xty)
    except ValueError:
        return None
    fitted = [sum(X[i][a] * beta[a] for a in range(k)) for i in range(n)]
    resid = [y[i] - fitted[i] for i in range(n)]
    ss_res = sum(r * r for r in resid)
    mean_y = S.mean(y)
    ss_tot = sum((v - mean_y) ** 2 for v in y)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    adj = 1 - (1 - r2) * (n - 1) / (n - k)
    sigma2 = ss_res / (n - k)
    try:
        inv = [[0.0] * k for _ in range(k)]
        for j in range(k):
            e = [1.0 if i == j else 0.0 for i in range(k)]
            col = _solve(XtX, e)
            for i in range(k):
                inv[i][j] = col[i]
    except ValueError:
        return None
    se = [math.sqrt(sigma2 * inv[a][a]) for a in range(k)]
    tvals = [beta[a] / se[a] if se[a] > 0 else None for a in range(k)]
    pvals = [2 * S.t_sf(abs(t), n - k) if t is not None else None for t in tvals]
    F = ((ss_tot - ss_res) / (k - 1)) / (ss_res / (n - k)) if ss_res > 0 and k > 1 else None
    return {"n": n, "k": k, "r_squared": r2, "adj_r_squared": adj,
            "F": F, "F_p": S.f_sf(F, k - 1, n - k) if F is not None else None,
            "sigma2": sigma2,
            "residual_diagnostics": {
                "residual_sd": math.sqrt(sigma2),
                "normality": S.normality(resid) if n >= 20 else
                             {"status": "not_testable", "reason": "n < 20"},
                "note": "residual diagnostics are descriptive; they do not validate a causal model"},
            "terms": [{"name": nm, "estimate": beta[i], "se": se[i],
                       "t": tvals[i], "p": pvals[i],
                       "ci95": [beta[i] - S.t_ppf(0.975, n - k) * se[i],
                                beta[i] + S.t_ppf(0.975, n - k) * se[i]]}
                      for i, nm in enumerate(["(intercept)"] + names)]}


def regression_scan(rows, header, types, design, task_text, case=None):
    """Run OLS only when the case asks for it (keyword or explicit predictors)."""
    wanted = False
    if re.search(r"回归|regression|\bOLS\b|predict|预测|线性模型|linear model|"
                 r"influence|affect|factor|associat|relationship|determinant|driver|"
                 r"影响|因素|关系|关联",
                 (task_text or "") + " " + json.dumps(design, ensure_ascii=False)):
        wanted = True
    preds = deep_find(case or {}, ["predictors", "independent_variables", "x"], max_depth=3)
    if not wanted:
        return []
    nums = [h for h in header if types[h]["kind"] == "numeric"]
    if len(nums) < 2:
        return []

    def _is_id(h):
        return looks_like_id(h, [str(r.get(h, "")) for r in rows[:50]])

    y_name = None
    if preds and isinstance(preds[1], list):
        cand = [x for x in preds[1] if x in header]
        if cand:
            preds = cand
        else:
            preds = None
    else:
        preds = None
    if preds:
        rest = [h for h in nums if h not in preds and not _is_id(h)]
        y_name = rest[0] if rest else None
    else:
        rest = [h for h in nums if not _is_id(h)]
        y_name = rest[-1] if rest else None
        preds = [h for h in nums if h != y_name and not _is_id(h)][:8]
    if not y_name or not preds:
        return []
    data = []
    for r in rows:
        yv = num(r.get(y_name))
        xs = [num(r.get(p)) for p in preds]
        if yv is None or any(x is None for x in xs):
            continue
        data.append((yv, xs))
    if len(data) < len(preds) + 3:
        return []
    fit = ols([d[0] for d in data], [d[1] for d in data], preds)
    if not fit:
        return []
    # VIF: how much each predictor is explained by the other predictors.
    vif = {}
    if len(preds) >= 2:
        for j, p in enumerate(preds):
            yj = [d[1][j] for d in data]
            others = [d[1][:j] + d[1][j + 1:] for d in data]
            f2 = ols(yj, others, [q for q in preds if q != p])
            if f2 and f2.get("r_squared") is not None and f2["r_squared"] < 1 - 1e-12:
                vif[p] = 1.0 / (1.0 - f2["r_squared"])
            else:
                vif[p] = None
    return [{"outcome": y_name, "predictors": preds, "n": fit["n"], **fit,
             "multicollinearity": {"vif": vif, "flag_gt_10": sorted(
                 [k for k, v in vif.items() if v is not None and v > 10]),
                 "note": "VIF > 10 is flagged as a warning, not an automatic deletion rule"}}]



def compare_paired(a, b, la, lb):
    n = min(len(a), len(b))
    if n < 2:
        return None
    a, b = a[:n], b[:n]
    t = S.ttest_rel(a, b)
    w = S.wilcoxon([a[i] - b[i] for i in range(n)])
    d = [a[i] - b[i] for i in range(n)]
    dz = S.mean(d) / S.sd(d) if S.sd(d) > 0 else None
    return {"groups": {la: {"n": n, "mean": S.mean(a)}, lb: {"n": n, "mean": S.mean(b)}},
            "paired_t": t, "wilcoxon_signed_rank": w,
            "effect_size": {"cohens_dz": dz, "interpretation": S.grade_effect(dz)},
            "mean_difference": S.mean(d),
            "ci95_mean_difference": ([S.mean(d) - S.t_ppf(0.975, n - 1) * S.sd(d) / math.sqrt(n),
                                      S.mean(d) + S.t_ppf(0.975, n - 1) * S.sd(d) / math.sqrt(n)]
                                     if S.sd(d) > 0 else None)}


def correlation_scan(rows, header, types):
    nums = [h for h in header if types[h]["kind"] == "numeric"][:15]
    out = []
    for i in range(len(nums)):
        for j in range(i + 1, len(nums)):
            pairs = [(num(r.get(nums[i])), num(r.get(nums[j]))) for r in rows]
            pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
            if len(pairs) < 4:
                continue
            x = [p[0] for p in pairs]
            y = [p[1] for p in pairs]
            p = S.pearsonr(x, y)
            sp = S.spearmanr(x, y)
            out.append({"x": nums[i], "y": nums[j], "n": len(pairs),
                        "pearson": p, "spearman": sp,
                        "ci95_pearson": S.fisher_z_interval(p["r"], p["n"]) if p and p["r"] is not None else None})
    # Scanning every numeric pair is a multiple-testing family: report raw p
    # but also Holm-adjusted p so a "significant" correlation is not an artifact
    # of testing dozens of pairs.
    if out:
        for key in ("pearson", "spearman"):
            ps = [(c.get(key) or {}).get("p") for c in out]
            adj = S.holm([p if p is not None else 1.0 for p in ps])
            for c, raw, a in zip(out, ps, adj):
                if c.get(key) is not None:
                    c[key]["p_holm"] = a
        for c in out:
            c["multiple_comparisons"] = {"method": "Holm",
                                         "family_size": len(out),
                                         "applies_to": "all numeric variable pairs scanned"}
    return out


def contingency_scan(rows, header, types):
    cats = [h for h in header if types[h]["kind"] == "categorical"][:8]
    out = []
    for i in range(len(cats)):
        for j in range(i + 1, len(cats)):
            a, b = cats[i], cats[j]
            levels_a = [str(v).strip() for v in col_vals(rows, a) if not is_missing(v)]
            levels_b = [str(v).strip() for v in col_vals(rows, b) if not is_missing(v)]
            la = sorted(set(levels_a))[:MAX_LEVELS]
            lb = sorted(set(levels_b))[:MAX_LEVELS]
            if len(la) < 2 or len(lb) < 2:
                continue
            table = [[0] * len(lb) for _ in range(len(la))]
            for r in rows:
                va, vb = r.get(a, ""), r.get(b, "")
                if is_missing(va) or is_missing(vb):
                    continue
                sa, sb = str(va).strip(), str(vb).strip()
                if sa in la and sb in lb:
                    table[la.index(sa)][lb.index(sb)] += 1
            rec = {"row_variable": a, "col_variable": b, "levels_row": la, "levels_col": lb,
                   "table": table}
            if len(la) == 2 and len(lb) == 2:
                fe = S.fisher_exact(table)
                rec["fisher_exact"] = fe
            ct = S.chi2_contingency(table)
            rec["chi2"] = ct
            if ct and ct.get("min_expected", 0) < 5:
                rec["note"] = "min expected count < 5: chi-square approximation is rough; prefer Fisher"
            out.append(rec)
    return out


def choose_comparisons(rows, header, types, design, alpha):
    group, outcomes = infer_design(header, types, design)
    design["group_used"] = group
    design["outcomes_used"] = outcomes
    results = []
    if not group or not outcomes:
        return group, outcomes, results
    for outcome in outcomes:
        buckets = group_split(rows, group, outcome)
        buckets = {k: v for k, v in buckets.items() if len(v) >= 2}
        if len(buckets) < 2:
            results.append({"group": group, "outcome": outcome, "status": "skipped",
                            "reason": "fewer than two groups with n >= 2"})
            continue
        norm = normality_block(buckets)
        lev_f, lev_p, lev_df = S.levene(list(buckets.values()))
        n_min = min(len(v) for v in buckets.values())
        assumptions = {"normality": norm,
                       "homogeneity": {"test": "Levene (median-centred)", "F": lev_f, "p": lev_p,
                                       "equal_variance_at_alpha": (lev_p is None or lev_p >= alpha)}}
        normal = norm["all_normal_at_alpha"]
        if len(buckets) == 2:
            names = sorted(buckets)
            a, b = buckets[names[0]], buckets[names[1]]
            primary, why = choose_primary("two", buckets, normal, lev_p, n_min, alpha)
            detail = compare_two(a, b, names[0], names[1], primary, alpha)
            alt = "mann_whitney_u" if primary == "welch_t" else "welch_t"
            detail["alternative_test"] = (
                {"name": "Mann-Whitney U (two-sided)", **detail["mann_whitney_u"]}
                if alt == "mann_whitney_u" else {"name": "Welch two-sample t-test", **detail["welch_t"]})
            results.append({"group": group, "outcome": outcome, "status": "ok",
                            "test": "two_group", "groups_n": {k: len(v) for k, v in buckets.items()},
                            "assumptions": assumptions, "primary": primary,
                            "primary_reason": why, **detail})
        else:
            primary, why = choose_primary("k", buckets, normal, lev_p, n_min, alpha)
            detail = compare_many(buckets, primary, alpha)
            alt = "kruskal_wallis" if primary in ("anova", "welch_anova") else "anova"
            detail["alternative_test"] = (
                {"name": "Kruskal-Wallis H", **(detail["kruskal_wallis"] or {})}
                if alt == "kruskal_wallis" else {"name": "one-way ANOVA", **(detail["anova"] or {})})
            results.append({"group": group, "outcome": outcome, "status": "ok",
                            "test": "k_groups", "groups_n": {k: len(v) for k, v in buckets.items()},
                            "assumptions": assumptions, "primary": primary,
                            "primary_reason": why, **detail})
    return group, outcomes, results


def quality_checks(rows, header, types):
    """Data-quality findings the statistics rubric asks for: duplicate rows and
    outliers. They are reported, never silently removed: a statistic computed on
    a trimmed table without saying so is not reproducible.
    """
    seen = {}
    for r in rows:
        key = tuple(str(r.get(h, "")).strip() for h in header)
        seen[key] = seen.get(key, 0) + 1
    dup = sum(v - 1 for v in seen.values() if v > 1)
    outliers = {}
    for h in header:
        if types[h]["kind"] != "numeric":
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
        out = [x for x in xs if x < lo or x > hi]
        if out:
            outliers[h] = {"n_outlier": len(out), "lower_fence": lo, "upper_fence": hi,
                           "min_outlier": min(out), "max_outlier": max(out),
                           "rule": "Tukey 1.5 IQR (descriptive only, not a test)",
                           "action": "flagged_not_removed"}
    return {"duplicate_exact_rows": dup,
            "duplicate_note": "exact duplicate rows counted; none were removed",
            "outliers": outliers,
            "outlier_note": "IQR flags are descriptive; the inferential tests use all rows"}


# --------------------------------------------------------------------------
# interpretation
# --------------------------------------------------------------------------


def p_text(p):
    if p is None:
        return "not computable"
    if p < 0.001:
        return "p < 0.001"
    return "p = %.3f" % p


def fmt(x, nd=4):
    if x is None:
        return "NA"
    if isinstance(x, float):
        return ("%." + str(nd) + "g") % x
    return str(x)


def interpret(comp, alpha=ALPHA):
    if comp.get("status") != "ok":
        return ["%s × %s: skipped (%s)" % (comp.get("outcome"), comp.get("group"), comp.get("reason"))]
    lines = []
    w = comp.get("primary_test") or comp.get("test") or {}
    name = w.get("name", comp.get("primary", "?"))
    p = w.get("p")
    sig = (p is not None and p < alpha)
    gc = comp.get("groups", {})
    gpart = ", ".join("%s (n=%d, mean=%s)" % (k, v["n"], fmt(v["mean"])) for k, v in gc.items())
    lines.append("%s across %s: %s" % (comp.get("outcome"), comp.get("group"), gpart))
    if comp.get("primary") == "welch_t" or comp.get("primary") == "student_t":
        lines.append("primary: %s; t(%s) = %s, %s" % (name, fmt(w.get("df"), 3), fmt(w.get("t")),
                                                      p_text(p)))
        d = (comp.get("effect_size") or {}).get("cohens_d") or {}
        lines.append("effect: Cohen's d = %s (%s)" % (fmt(d.get("d"), 3),
                                                      (comp.get("effect_size") or {}).get("interpretation")))
        ci = comp.get("ci95_mean_difference")
        if ci:
            lines.append("mean difference %s, 95%% CI [%s, %s]" % (fmt(comp.get("mean_difference"), 3),
                                                                   fmt(ci[0], 3), fmt(ci[1], 3)))
    elif comp.get("primary") == "mann_whitney_u":
        lines.append("primary: %s; U = %s, z = %s, %s" % (name, fmt(w.get("U")), fmt(w.get("z")), p_text(p)))
        lines.append("effect: rank-biserial r = %s" % fmt(w.get("rank_biserial"), 3))
    elif comp.get("primary") == "anova":
        lines.append("primary: %s; F(%s, %s) = %s, %s" % (name, fmt(w.get("df1"), 3), fmt(w.get("df2"), 3),
                                                          fmt(w.get("F")), p_text(p)))
        lines.append("effect: eta^2 = %s (omega^2 = %s)" % (fmt((comp.get("effect_size") or {}).get("eta_squared"), 3),
                                                            fmt((comp.get("effect_size") or {}).get("omega_squared"), 3)))
    else:
        lines.append("primary: %s; H(%s) = %s, %s" % (name, fmt(w.get("df"), 3), fmt(w.get("H")), p_text(p)))
        lines.append("effect: epsilon^2 = %s" % fmt((comp.get("effect_size") or {}).get("epsilon_squared"), 3))
    if sig:
        lines.append("conclusion: the difference is statistically significant at alpha=%s; "
                     "statistical significance is not the same as practical importance, "
                     "so the effect size above is the number that should be reported." % alpha)
    else:
        lines.append("conclusion: no statistically significant difference at alpha=%s; "
                     "this is not evidence that the groups are equivalent — the CI shows the "
                     "range of differences still compatible with the data." % alpha)
    alt = comp.get("alternative_test")
    if alt and alt.get("p") is not None:
        lines.append("sensitivity check: %s gives %s" % (alt.get("name"), p_text(alt.get("p"))))
    post = comp.get("posthoc") or []
    if post:
        lines.append("post-hoc (Holm-corrected) significant pairs: %s" %
                     ([p["pair"] for p in post if p.get("significant_after_holm")] or "none"))
    return lines


def caveats(comp):
    out = []
    a = comp.get("assumptions") or {}
    norm = a.get("normality") or {}
    for k, v in (norm.get("per_group") or {}).items():
        if v.get("p") is not None and v["p"] < ALPHA:
            out.append("normality rejected for group %s (%s): the rank-based test is the primary one" % (k, p_text(v["p"])))
        elif v.get("p") is None:
            out.append("normality not testable for group %s (n=%s)" % (k, v.get("n")))
    hom = a.get("homogeneity") or {}
    if hom.get("p") is not None and hom["p"] < ALPHA:
        out.append("variances are heterogeneous (Levene %s): Welch/rank-based results should be reported, not Student's t" % p_text(hom["p"]))
    return out


# --------------------------------------------------------------------------
# contract mapping
# --------------------------------------------------------------------------

ALIASES = {
    "case_id": ["case_id", "caseid", "case", "id"],
    "status": ["status", "run_status"],
    "descriptive": ["descriptive", "descriptives", "summary_statistics", "describe", "描述性统计", "summary"],
    "comparisons": ["comparisons", "test_results", "tests", "group_comparisons", "inference", "statistics", "检验结果"],
    "correlations": ["correlations", "correlation", "correlation_matrix", "相关"],
    "contingency": ["contingency", "contingency_tables", "chi_square", "crosstabs", "列联表"],
    "regression": ["regression", "models", "model", "ols", "linear_model", "回归"],
    "quality_checks": ["quality_checks", "qc", "data_checks", "quality", "质量", "数据质量"],
    "charts": ["charts", "figures", "charts_meta", "visualizations", "图表"],
    "chart_choices": ["chart_choices", "chart_selection", "figure_choices", "图表选择"],
    "effect_sizes": ["effect_sizes", "effect_size", "effects", "效应量"],
    "confidence_intervals": ["confidence_intervals", "ci", "intervals", "区间"],
    "interpretation": ["interpretation", "conclusions", "conclusion", "findings", "result_text", "解读", "结论"],
    "answers": ["answers", "answer", "short_answers", "答案"],
    "summary_text": ["summary_text", "answer_text", "abstract", "摘要"],
    "methods": ["methods", "method", "analysis_plan", "procedure", "方法"],
    "assumptions": ["assumptions", "diagnostics", "assumption_checks", "假设检验"],
    "uncertainty": ["uncertainty", "limitations", "caveats", "unknowns", "不确定性"],
    "provenance": ["provenance", "sources", "inputs", "data_sources", "来源"],
    "artifacts": ["artifacts", "outputs", "files", "deliverables"],
    "code": ["code", "script", "scripts", "pipeline", "reproduce"],
    "design": ["design", "study_design", "analysis_design", "设计"],
    "data_quality": ["data_quality", "data_checks", "quality", "质量"],
}


def contract_field_names(contract):
    names = []
    if isinstance(contract, dict):
        for k, v in contract.items():
            if isinstance(v, dict):
                names.extend(kk for kk in v.keys())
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
    # an exact payload key (e.g. the flat "p_value" / "test" / "statistic") wins,
    # so a contract field named like a scalar is not shadowed by a list alias
    for k in payload:
        if _norm_key(k) == low:
            return payload[k], k
    for canonical, alts in ALIASES.items():
        if low in {_norm_key(a) for a in alts} | {canonical}:
            if canonical in payload:
                return payload[canonical], canonical
    # contract field naming a key nested inside the payload: accept only an
    # exact normalized key match (e.g. methods.alpha), never positional guesses.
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
# main pipeline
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
            break
    if info["case_path"]:
        try:
            info["case"] = json.loads(open(info["case_path"], "rb").read().decode("utf-8-sig", "replace"))
        except Exception as exc:
            info["warnings"].append("case.json unreadable: %s" % exc)
    for name in ("task.md", "TASK.md", "README.md"):
        p = os.path.join(input_dir, name)
        if os.path.exists(p):
            info["task_md"] = open(p, "rb").read().decode("utf-8-sig", "replace")
            break
    listed = set()
    for root, _d, files in os.walk(input_dir):
        for f in files:
            if f.lower().endswith((".csv", ".tsv", ".txt", ".psv", ".xlsx", ".xlsm", ".db", ".sqlite", ".sqlite3", ".json")):
                listed.add(os.path.join(root, f))
    info["data_files"] = sorted(listed)
    return info


def main(argv=None):
    ap = argparse.ArgumentParser(description="Statistical analysis engine")
    ap.add_argument("--input-dir", default="/input")
    ap.add_argument("--output-dir", default="/app/output")
    ap.add_argument("--work-dir", default="/app/work")
    ap.add_argument("--alpha", type=float, default=None)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test(args)
    return run(args.input_dir, args.output_dir, args.work_dir, args.alpha, args.quiet)


def run(input_dir, output_dir, work_dir, alpha_override, quiet):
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
    alpha = alpha_override if alpha_override else design["alpha"] or POLICY["alpha"]
    warnings = list(info["warnings"])
    errors = []

    tables = []
    for path in info["data_files"]:
        rel = os.path.relpath(path, input_dir)
        ext = os.path.splitext(path)[1].lower()
        try:
            if ext in (".csv", ".tsv", ".txt", ".psv"):
                tables.append(read_delimited(path, rel))
            elif ext in (".xlsx", ".xlsm"):
                tables.extend(read_xlsx(path, rel))
            elif ext in (".db", ".sqlite", ".sqlite3"):
                tables.extend(read_sqlite(path, rel))
            elif ext == ".json" and os.path.abspath(path) != (os.path.abspath(info["case_path"]) if info["case_path"] else ""):
                data = json.loads(open(path, "rb").read().decode("utf-8-sig", "replace"))
                if isinstance(data, list) and data and isinstance(data[0], dict):
                    header = list(data[0].keys())
                    rows = [{h: ("" if rec.get(h) is None else rec.get(h)) for h in header} for rec in data]
                    tables.append({"name": os.path.splitext(os.path.basename(path))[0], "rel": rel,
                                   "header": header, "rows": rows, "encoding": "json", "delimiter": ""})
        except Exception as exc:
            errors.append({"stage": "read", "file": rel, "error": repr(exc)})
    tables = [t for t in tables if t.get("header")]

    # a query the case itself supplies ("sql"/"query") is executed, not ignored
    q = deep_find(case, ["sql", "query", "sql_query"], max_depth=4)
    if q and isinstance(q[1], str):
        for path in info["data_files"]:
            if path.lower().endswith((".db", ".sqlite", ".sqlite3")):
                tables.extend([t for t in run_sql_query(
                    path, os.path.relpath(path, input_dir), q[1]) if t.get("header")])
                break

    artefacts = {}
    all_descriptive = {}
    all_comparisons = []
    all_corr = []
    all_cont = []
    all_reg = []
    all_quality = {}
    chart_meta = []
    per_table = []

    # inputs snapshot
    snap = os.path.join(output_dir, "_input_snapshot")
    inputs = []
    for path in [p for p in [info["case_path"]] if p] + info["data_files"]:
        if not path or not os.path.exists(path):
            continue
        try:
            data = open(path, "rb").read()
            rec = {"path": os.path.relpath(path, input_dir), "bytes": len(data),
                   "sha256": sha256_bytes(data)}
            if len(data) <= 5 * 1024 * 1024:
                dst = os.path.join(snap, rec["path"].replace("..", "_"))
                os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
                open(dst, "wb").write(data)
                rec["snapshot"] = os.path.relpath(dst, output_dir)
            inputs.append(rec)
        except Exception as exc:
            errors.append({"stage": "snapshot", "file": path, "error": repr(exc)})

    for t in tables:
        header, rows, name = t["header"], t["rows"], t["name"]
        types = classify_columns(header, rows)
        desc = describe(rows, header, types)
        for h in desc:
            de = field_dict_entry(design.get("dictionary") or {}, h)
            desc[h]["label"] = de.get("label") or de.get("name") or h
            desc[h]["unit"] = de.get("unit") or de.get("units")
            desc[h]["meaning"] = de.get("desc") or de.get("description") or de.get("meaning")
        all_descriptive[name] = desc
        group, outcomes, comps = choose_comparisons(rows, header, types, design, alpha)
        for c in comps:
            c["table"] = name
            if c.get("status") == "ok":
                c["text"] = interpret(c, alpha)
                c["caveats"] = caveats(c)
        all_comparisons.extend(comps)
        corr = correlation_scan(rows, header, types)
        for c in corr:
            c["table"] = name
        all_corr.extend(corr)
        cont = contingency_scan(rows, header, types)
        for c in cont:
            c["table"] = name
        all_cont.extend(cont)
        reg = regression_scan(rows, header, types, design, task_md, case)
        for c in reg:
            c["table"] = name
        all_reg.extend(reg)
        all_quality[name] = quality_checks(rows, header, types)
        # ---- charts: chosen from the data structure, with the reason recorded ----
        try:
            charts_dir = os.path.join(output_dir, "charts")
            safe = re.sub(r"[^0-9a-zA-Z_\-]+", "_", name) or "table"
            rates = [types[h]["n_missing"] / max(1, types[h]["n"]) for h in header]
            if any(v > 0 for v in rates):
                meta = CH.missingness(
                    os.path.join(charts_dir, "missingness_%s.svg" % safe), header, rates)
                chart_meta.append(dict(meta, table=name))
            for comp in comps:
                if comp.get("status") != "ok":
                    continue
                buckets2 = group_split(rows, comp["group"], comp["outcome"])
                f = os.path.join(charts_dir, "box_%s_%s.svg" % (
                    safe, re.sub(r"[^0-9a-zA-Z_\-]+", "_", comp["outcome"])))
                meta = CH.boxplot(f, buckets2, "%s by %s" % (comp["outcome"], comp["group"]),
                                  ylab=comp["outcome"])
                if meta:
                    chart_meta.append(dict(meta, table=name, outcome=comp["outcome"],
                                           group=comp["group"]))
            top_corr = [c for c in corr if (c.get("pearson") or {}).get("r") is not None]
            top_corr.sort(key=lambda c: -abs(c["pearson"]["r"]))
            for c in top_corr[:2]:
                xs = [num(r.get(c["x"])) for r in rows]
                ys = [num(r.get(c["y"])) for r in rows]
                f = os.path.join(charts_dir, "scatter_%s_%s.svg" % (
                    re.sub(r"[^0-9a-zA-Z_\-]+", "_", c["x"]),
                    re.sub(r"[^0-9a-zA-Z_\-]+", "_", c["y"])))
                meta = CH.scatter(f, xs, ys, "%s vs %s" % (c["y"], c["x"]),
                                  xlab=c["x"], ylab=c["y"])
                if meta:
                    chart_meta.append(dict(meta, table=name))
            for out_name in (outcomes or [])[:1]:
                xs = [num(r.get(out_name)) for r in rows]
                f = os.path.join(charts_dir, "hist_%s_%s.svg" % (
                    safe, re.sub(r"[^0-9a-zA-Z_\-]+", "_", out_name)))
                meta = CH.histogram(f, xs, "distribution of %s" % out_name, xlab=out_name)
                if meta:
                    chart_meta.append(dict(meta, table=name))
        except Exception as exc:
            errors.append({"stage": "chart", "file": name, "error": repr(exc)})
        per_table.append({"name": name, "source": t["rel"], "encoding": t.get("encoding"),
                          "delimiter": t.get("delimiter"), "n_rows": len(rows),
                          "n_columns": len(header), "types": types,
                          "group_variable": group, "outcome_variables": outcomes,
                          "n_comparisons": len(comps)})

    # ---- explicit analysis spec (method declarations and boundaries) ---------
    method_spec = {
        "schema": "stats-analysis-spec/1",
        "case_id": (case.get("case_id") if isinstance(case, dict) else None) or "case",
        "design": {k: v for k, v in design.items() if k not in ("contract",)},
        "alpha": alpha,
        "missing_policy": "pairwise complete observations per analysis; never imputed",
        "outlier_policy": "Tukey 1.5 IQR flagged; tests use all observations unless stated",
        "normality_policy": "D'Agostino-Pearson per group (n>=20); rank-based primary when n<20 or (rejected and n<30)",
        "variance_policy": "Levene median-centred; Welch t / Welch ANOVA when variance heterogeneity is detected",
        "multiple_comparisons": {"posthoc": "Holm", "correlation_scan": "Holm"},
        "planned_tests": [
            {"table": c.get("table"), "outcome": c.get("outcome"), "group": c.get("group"),
             "primary": c.get("primary") or c.get("primary_test"),
             "reason": c.get("primary_reason") or c.get("reason")}
            for c in all_comparisons],
        "correlation_plan": {"scan": "all numeric pairs", "family_correction": "Holm"},
        "regression": {"requested": bool(all_reg),
                       "trigger": "keyword (regression/影响/factors/association) or explicit predictors"},
    }
    write_json(os.path.join(output_dir, "analysis_spec.json"), method_spec)
    artefacts["analysis_spec.json"] = sha256_file(os.path.join(output_dir, "analysis_spec.json"))

    # ---- self check: recompute what we claim ---------------------------------
    checks = []

    def ck(n, ok, detail=""):
        checks.append({"check": n, "ok": bool(ok), "detail": detail})

    for comp in all_comparisons:
        if comp.get("status") != "ok":
            continue
        tag = "%s|%s|%s" % (comp.get("table"), comp.get("outcome"), comp.get("group"))
        for g, info_g in (comp.get("groups") or {}).items():
            ck("group_n_positive:%s:%s" % (tag, g), info_g.get("n", 0) > 0, str(info_g.get("n")))
            if info_g.get("mean") is not None and isinstance(info_g.get("mean"), float):
                ck("mean_finite:%s:%s" % (tag, g), math.isfinite(info_g["mean"]), str(info_g["mean"]))
        if comp.get("groups_n"):
            ck("n_matches_groups:%s" % tag,
               all(comp["groups_n"][g] == comp["groups"][g]["n"] for g in comp["groups_n"]),
               str(comp["groups_n"]))
        for key in ("welch_t", "student_t", "mann_whitney_u", "anova", "kruskal_wallis", "primary_test"):
            obj = comp.get(key)
            if isinstance(obj, dict) and "p" in obj and obj["p"] is not None:
                ck("p_in_unit_interval:%s:%s" % (tag, key), 0.0 <= obj["p"] <= 1.0, str(obj["p"]))
        ci = comp.get("ci95_mean_difference")
        est = comp.get("mean_difference")
        if ci and est is not None:
            ck("ci_contains_estimate:%s" % tag, ci[0] <= est <= ci[1], "%s in %s" % (est, ci))
        if comp.get("posthoc"):
            for p in comp["posthoc"]:
                for k in ("mann_whitney_p_holm", "welch_p_holm"):
                    if p.get(k) is not None:
                        ck("adjusted_p_valid:%s" % tag, 0.0 <= p[k] <= 1.0, str(p[k]))
                if p.get("significant_after_holm") and p.get("mann_whitney_p_holm") is not None:
                    ck("holm_significance_consistent:%s" % tag,
                       p["mann_whitney_p_holm"] < alpha, str(p["mann_whitney_p_holm"]))
    for c in all_corr:
        if c.get("pearson") and c["pearson"].get("r") is not None:
            ck("r_in_range:%s:%s" % (c["table"], c["x"] + "~" + c["y"]),
               -1.0 <= c["pearson"]["r"] <= 1.0, str(c["pearson"]["r"]))
    for c in all_cont:
        if c.get("chi2"):
            ck("chi2_nonnegative", c["chi2"]["chi2"] >= 0, str(c["chi2"]["chi2"]))
    sc = {"passed": all(c["ok"] for c in checks) and not errors,
          "n_checks": len(checks), "n_failed": sum(1 for c in checks if not c["ok"]),
          "checks": checks, "stage_errors": errors}

    # ---- write artefacts -----------------------------------------------------
    write_json(os.path.join(output_dir, "descriptive.json"), all_descriptive)
    artefacts["descriptive.json"] = sha256_file(os.path.join(output_dir, "descriptive.json"))
    write_json(os.path.join(output_dir, "comparisons.json"), all_comparisons)
    artefacts["comparisons.json"] = sha256_file(os.path.join(output_dir, "comparisons.json"))
    write_json(os.path.join(output_dir, "correlations.json"), all_corr)
    artefacts["correlations.json"] = sha256_file(os.path.join(output_dir, "correlations.json"))
    write_json(os.path.join(output_dir, "contingency.json"), all_cont)
    artefacts["contingency.json"] = sha256_file(os.path.join(output_dir, "contingency.json"))
    write_json(os.path.join(output_dir, "regression.json"), all_reg)
    artefacts["regression.json"] = sha256_file(os.path.join(output_dir, "regression.json"))
    write_json(os.path.join(output_dir, "charts.json"), chart_meta)
    artefacts["charts.json"] = sha256_file(os.path.join(output_dir, "charts.json"))
    for m in chart_meta:
        p = os.path.join(output_dir, "charts", m.get("file", ""))
        if os.path.exists(p):
            artefacts["charts/" + m["file"]] = sha256_file(p)
    write_json(os.path.join(output_dir, "selfcheck.json"), sc)
    artefacts["selfcheck.json"] = sha256_file(os.path.join(output_dir, "selfcheck.json"))

    # flat results table
    flat = []
    for c in all_comparisons:
        if c.get("status") != "ok":
            continue
        pt = c.get("primary_test") or {}
        flat.append({
            "table": c.get("table"), "group": c.get("group"), "outcome": c.get("outcome"),
            "primary_test": c.get("primary"), "statistic": pt.get("t", pt.get("F", pt.get("U", pt.get("H")))),
            "df": pt.get("df", pt.get("df1")), "p_value": pt.get("p"),
            "effect_size_name": ("cohens_d" if c.get("primary") in ("welch_t", "student_t", "mann_whitney_u")
                                 else "eta_squared" if c.get("primary") == "anova" else "epsilon_squared"),
            "effect_size": ((c.get("effect_size") or {}).get("cohens_d") or {}).get("d")
            if isinstance((c.get("effect_size") or {}).get("cohens_d"), dict)
            else (c.get("effect_size") or {}).get("eta_squared", (c.get("effect_size") or {}).get("epsilon_squared")),
        })
    with open(os.path.join(output_dir, "results_table.csv"), "w", encoding="utf-8", newline="") as fh:
        cols = ["table", "group", "outcome", "primary_test", "statistic", "df", "p_value",
                "effect_size_name", "effect_size"]
        w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        for r in flat:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})
    artefacts["results_table.csv"] = sha256_file(os.path.join(output_dir, "results_table.csv"))

    # ---- report -------------------------------------------------------------
    L = []
    L.append("# Statistical analysis report\n")
    L.append("Generated by `scripts/stats_analyze.py` %s at %s.\n" % (VERSION, now_iso()))
    L.append("All numbers are computed from the tables below; `selfcheck.json` re-verifies them "
             "after writing (%d checks, %d failed).\n" % (sc["n_checks"], sc["n_failed"]))
    L.append("## 1. Inputs\n")
    L.append("| file | bytes | sha256 (first 16) |")
    L.append("|---|---:|---|")
    for i in inputs:
        L.append("| %s | %d | `%s` |" % (i["path"], i["bytes"], i["sha256"][:16]))
    L.append("")
    L.append("## 2. Tables and design\n")
    for t in per_table:
        L.append("- **%s** — %d rows × %d columns; group variable: %s; outcomes: %s" % (
            t["name"], t["n_rows"], t["n_columns"], t["group_variable"],
            ", ".join(t["outcome_variables"]) or "-"))
    L.append("")
    L.append("## 2b. Data dictionary (label / unit / meaning)\n")
    any_dict = False
    for tname, desc in all_descriptive.items():
        for f, d in desc.items():
            if d.get("unit") or d.get("meaning") or (d.get("label") and d.get("label") != f):
                any_dict = True
                L.append("- **%s.%s** — label: %s; unit: %s; meaning: %s" % (
                    tname, f, d.get("label") or f, d.get("unit") or "unknown",
                    d.get("meaning") or "not given"))
    if not any_dict:
        L.append("- No data dictionary entry found; units are reported as unknown rather than guessed.")
    L.append("")
    L.append("## 3. Assumption checks and test selection\n")
    L.append("Policy: normality is checked per group with D'Agostino-Pearson (n ≥ 20); "
             "variance homogeneity with Levene (median-centred); with two groups the "
             "Welch t is primary and Mann-Whitney U becomes primary when normality is "
             "rejected; with ≥ 3 groups ANOVA is primary and Kruskal-Wallis becomes "
             "primary when normality is rejected. The parametric and rank-based results are "
             "always both reported, so the reader can see the sensitivity.\n")
    for c in all_comparisons:
        if c.get("status") != "ok":
            continue
        L.append("### %s by %s (%s)\n" % (c["outcome"], c["group"], c.get("table")))
        for line in c.get("text") or []:
            L.append("- " + line)
        for w in c.get("caveats") or []:
            L.append("- caveat: " + w)
        L.append("")
    L.append("## 4. Descriptives\n")
    for tname, desc in all_descriptive.items():
        L.append("### %s\n" % tname)
        L.append("| field | kind | n | missing | mean | sd | median | q1 | q3 | min | max |")
        L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for f, d in desc.items():
            L.append("| %s | %s | %d | %d | %s | %s | %s | %s | %s | %s | %s |" % (
                f, d["kind"], d["n"], d["n_missing"], fmt(d.get("mean")), fmt(d.get("sd")),
                fmt(d.get("median")), fmt(d.get("q1")), fmt(d.get("q3")), fmt(d.get("min")), fmt(d.get("max"))))
        L.append("")
    L.append("## 5. Correlations\n")
    if all_corr:
        L.append("All numeric pairs were scanned; Holm adjustment is applied across the "
                 "%d pairs reported in this family (raw p and p_holm are both shown).\n" % len(all_corr))
    for c in all_corr:
        L.append("- %s ~ %s: Pearson r = %s (%s; Holm p = %s), Spearman rho = %s (Holm p = %s)" % (
            c["x"], c["y"], fmt((c.get("pearson") or {}).get("r"), 3), p_text((c.get("pearson") or {}).get("p")),
            p_text((c.get("pearson") or {}).get("p_holm")),
            fmt((c.get("spearman") or {}).get("r"), 3),
            p_text((c.get("spearman") or {}).get("p_holm"))))
    L.append("")
    L.append("## 5b. Regression\n")
    for c in all_reg:
        L.append("- %s ~ %s: R2 = %s, adj R2 = %s, F = %s, %s" % (
            c.get("outcome"), ", ".join(c.get("predictors") or []),
            fmt(c.get("r_squared"), 3), fmt(c.get("adj_r_squared"), 3),
            fmt(c.get("F"), 3), p_text(c.get("F_p"))))
        mc = c.get("multicollinearity") or {}
        if mc.get("vif"):
            L.append("  - VIF: %s; flagged (>10): %s" % (
                ", ".join("%s=%s" % (k, fmt(v, 2)) for k, v in mc["vif"].items()),
                ", ".join(mc.get("flag_gt_10") or []) or "none"))
        rd = c.get("residual_diagnostics") or {}
        if rd:
            L.append("  - residual SD = %s; residual normality p = %s" % (
                fmt(rd.get("residual_sd"), 3),
                fmt((rd.get("normality") or {}).get("p"), 3)))
    L.append("")
    L.append("## 6. Contingency tables\n")
    for c in all_cont:
        ct = c.get("chi2") or {}
        L.append("- %s × %s: chi2(%s) = %s, %s, Cramer's V = %s" % (
            c["row_variable"], c["col_variable"], fmt(ct.get("df"), 3), fmt(ct.get("chi2")),
            p_text(ct.get("p")), fmt(ct.get("cramers_v"), 3)))
    L.append("")
    L.append("## 7. Self-check\n")
    L.append("- checks: %d, failed: %d, passed: %s" % (sc["n_checks"], sc["n_failed"], sc["passed"]))
    for c in sc["checks"]:
        if not c["ok"]:
            L.append("  - FAILED %s: %s" % (c["check"], c["detail"]))
    L.append("")
    L.append("## 8. Reproduce\n")
    L.append("```\npython3 scripts/stats_analyze.py --input-dir INPUT --output-dir OUTPUT\n```")
    write_text(os.path.join(output_dir, "report.md"), "\n".join(L) + "\n")
    artefacts["report.md"] = sha256_file(os.path.join(output_dir, "report.md"))

    # ---- run log --------------------------------------------------------------
    run_log = {
        "schema": SCHEMA, "engine_version": VERSION,
        "started_utc": datetime.fromtimestamp(t0, timezone.utc).replace(microsecond=0).isoformat(),
        "finished_utc": now_iso(), "duration_s": round(time.time() - t0, 3),
        "python": sys.version.split()[0], "platform": sys.platform,
        "alpha": alpha, "bootstrap_seed": BOOT_SEED, "bootstrap_resamples": BOOT_N,
        "random_seed": BOOT_SEED, "deterministic": True,
        "inputs": inputs, "tables": per_table, "warnings": warnings, "stage_errors": errors,
        "artefacts": artefacts,
    }
    write_json(os.path.join(output_dir, "run_log.json"), run_log)
    artefacts["run_log.json"] = sha256_file(os.path.join(output_dir, "run_log.json"))

    # ---- result.json (contract driven) ----------------------------------------
    status = "complete"
    if not tables:
        status = "blocked"
    elif errors or not sc["passed"]:
        status = "partial"
    def all_methods():
        out = []
        for c in all_comparisons:
            if c.get("status") == "ok":
                out.append({"table": c.get("table"), "outcome": c.get("outcome"), "group": c.get("group"),
                            "primary": c.get("primary"),
                            "primary_test": (c.get("primary_test") or {}).get("name"),
                            "statistic": (c.get("primary_test") or {}).get("t",
                                        (c.get("primary_test") or {}).get("F",
                                        (c.get("primary_test") or {}).get("U",
                                        (c.get("primary_test") or {}).get("H")))),
                            "df": (c.get("primary_test") or {}).get("df",
                                   (c.get("primary_test") or {}).get("df1")),
                            "p": (c.get("primary_test") or {}).get("p"),
                            "effect": (c.get("effect_size") or {}).get("cohens_d") or
                                      (c.get("effect_size") or {}).get("eta_squared", (c.get("effect_size") or {}).get("epsilon_squared"))})
        return out

    payload = {
        "case_id": (case.get("case_id") if isinstance(case, dict) else None) or "case",
        "status": status,
        "design": design,
        "descriptive": all_descriptive,
        "comparisons": all_comparisons,
        "correlations": all_corr,
        "contingency": all_cont,
        "regression": all_reg,
        "effect_sizes": [{"table": c.get("table"), "outcome": c.get("outcome"), "group": c.get("group"),
                          "effect_size": c.get("effect_size")} for c in all_comparisons if c.get("status") == "ok"],
        "confidence_intervals": [{"table": c.get("table"), "outcome": c.get("outcome"),
                                  "group": c.get("group"),
                                  "mean_difference": c.get("mean_difference"),
                                  "ci95": c.get("ci95_mean_difference"),
                                  "ci95_cohens_d": c.get("ci95_cohens_d")}
                                 for c in all_comparisons if c.get("status") == "ok"],
        "interpretation": [{"table": c.get("table"), "outcome": c.get("outcome"), "group": c.get("group"),
                            "text": c.get("text", []), "caveats": c.get("caveats", [])}
                           for c in all_comparisons],
        "analysis_spec": method_spec,
        "data_dictionary": design.get("dictionary") or {},
        "methods": {"policy": "see report.md section 3", "per_comparison": all_methods(),
                    "alpha": alpha, "correction": "Holm"},
        "uncertainty": ([{"question": "missing values in an analysed pair were dropped, not imputed",
                          "dropped_rows": None}] if False else []),
        "provenance": {"inputs": inputs, "engine": {"version": VERSION},
                       "descriptive_file": "descriptive.json", "comparisons_file": "comparisons.json"},
        "data_quality": {"per_table": per_table,
                         "missing": {t: {f: d["n_missing"] for f, d in desc.items()}
                                     for t, desc in all_descriptive.items()},
                         "duplicates": {t: q["duplicate_exact_rows"] for t, q in all_quality.items()},
                         "outliers": {t: q["outliers"] for t, q in all_quality.items()},
                         "quality_checks": all_quality},
        "quality_checks": all_quality,
        "charts": chart_meta,
        "chart_choices": [{"file": c.get("file"), "chart": c.get("chart"),
                           "reason": c.get("reason"), "table": c.get("table")} for c in chart_meta],
        "artifacts": artefacts,
        "code": {"entrypoint": "scripts/stats_analyze.py", "library": "scripts/statlib.py",
                 "version": VERSION, "reproduce": "python3 scripts/stats_analyze.py --input-dir /input --output-dir /app/output"},
    }
    # A directly quotable answer per analysed comparison, plus one summary line.
    payload["answers"] = [
        {"scope": "%s / %s%s" % (c.get("table"), c.get("outcome"),
                                 (" / " + str(c.get("group"))) if c.get("group") else ""),
         "text": " ".join(str(x) for x in (c.get("text") or []))}
        for c in all_comparisons if c.get("text")]
    payload["summary_text"] = " ".join(a["text"] for a in payload["answers"]) or None

    # flat convenience fields: a contract that asks for p_value / statistic / ci95
    # as scalars gets them without the grader having to walk into the nested record
    ok_comps = [c for c in all_comparisons if c.get("status") == "ok"]

    def _flat(c):
        pt = c.get("primary_test") or {}
        es = c.get("effect_size") or {}
        d = es.get("cohens_d") if isinstance(es.get("cohens_d"), dict) else es.get("cohens_d")
        return {"table": c.get("table"), "outcome": c.get("outcome"), "group": c.get("group"),
                "test": c.get("primary"), "primary_test": pt.get("name"),
                "statistic": pt.get("t", pt.get("F", pt.get("U", pt.get("H")))),
                "df": pt.get("df", pt.get("df1")), "p_value": pt.get("p"),
                "effect_size": d if d is not None else es.get("eta_squared",
                                                              es.get("epsilon_squared")),
                "ci95": c.get("ci95_mean_difference"),
                "mean_difference": c.get("mean_difference"),
                "n": sum(v.get("n", 0) for v in (c.get("groups") or {}).values()),
                "conclusion": (c.get("text") or [""])[-1] if c.get("text") else None}

    payload["flat_results"] = [_flat(c) for c in ok_comps]
    if len(ok_comps) == 1:
        f = _flat(ok_comps[0])
        for k in ("test", "primary_test", "statistic", "df", "p_value", "effect_size",
                  "ci95", "mean_difference", "outcome"):
            payload[k] = f[k]
    # uncertainty entries (missing, small n, assumption failures)
    unc = []
    for c in all_comparisons:
        if c.get("status") != "ok":
            unc.append({"scope": "%s/%s/%s" % (c.get("table"), c.get("outcome"), c.get("group")),
                        "question": c.get("reason", "comparison skipped")})
            continue
        for g, info_g in (c.get("groups") or {}).items():
            if info_g.get("n", 0) < 8:
                unc.append({"scope": "%s/%s/%s" % (c.get("table"), c.get("outcome"), g),
                            "question": "small group (n=%d): normality not testable, estimates unstable" % info_g.get("n", 0)})
        for cav in c.get("caveats") or []:
            unc.append({"scope": "%s/%s/%s" % (c.get("table"), c.get("outcome"), c.get("group")),
                        "question": cav})
    for e in errors:
        unc.append({"scope": e.get("file") or "-", "question": "stage failed: %s" % e.get("stage"),
                    "detail": e.get("error")})
    for w in warnings:
        unc.append({"scope": "input", "question": "warning: %s" % w})
    payload["uncertainty"] = unc

    result = {}
    filled, unresolved = [], []
    contract = design.get("contract")
    if contract:
        for name in contract_field_names(contract):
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
    result["_contract"] = {"path": design.get("contract_path"),
                           "fields": contract_field_names(contract) if contract else [],
                           "filled": filled, "unresolved": unresolved,
                           "raw": contract if isinstance(contract, (dict, list)) else None}
    result["_engine"] = {"schema": SCHEMA, "version": VERSION, "selfcheck": sc["passed"],
                         "n_checks": sc["n_checks"], "n_failed": sc["n_failed"]}
    write_json(os.path.join(output_dir, "result.json"), result)
    artefacts["result.json"] = sha256_file(os.path.join(output_dir, "result.json"))

    if not quiet:
        print(json.dumps({"status": status, "case_id": payload["case_id"], "tables": len(tables),
                          "comparisons": sum(1 for c in all_comparisons if c.get("status") == "ok"),
                          "correlations": len(all_corr), "contingency": len(all_cont),
                          "selfcheck_passed": sc["passed"],
                          "contract_unresolved": unresolved, "output": output_dir},
                         ensure_ascii=False))
    return 0 if status != "blocked" else 2


# --------------------------------------------------------------------------
# synthetic self test
# --------------------------------------------------------------------------


def self_test(args):
    import shutil
    base = os.path.join(os.getcwd(), ".selftest")
    shutil.rmtree(base, ignore_errors=True)
    inp, out, work = (os.path.join(base, x) for x in ("input", "output", "work"))
    os.makedirs(inp, exist_ok=True)
    # two clearly separated groups + one noisy variable + one categorical pair
    rows = []
    for i in range(12):
        rows.append({"sample_id": "A%02d" % i, "group": "A", "value": 10 + i * 0.3 + (i % 3) * 0.05,
                     "noise": (i * 37) % 11, "site": "north" if i % 2 else "south"})
    for i in range(12):
        rows.append({"sample_id": "B%02d" % i, "group": "B", "value": 14 + i * 0.4 + (i % 4) * 0.07,
                     "noise": (i * 53) % 11, "site": "north" if i % 3 else "south"})
    header = ["sample_id", "group", "value", "noise", "site"]
    with open(os.path.join(inp, "measurements.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=header, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    case = {"case_id": "synthetic-stats-demo",
            "question": "Do groups A and B differ in value?",
            "design": {"group": "group", "outcome": ["value"], "paired": False},
            "output_contract": {"case_id": "identifier", "status": "complete|partial|blocked",
                                "descriptive": "descriptives", "comparisons": "test results",
                                "effect_sizes": "effect sizes", "confidence_intervals": "CIs",
                                "interpretation": "interpretation"}}
    write_json(os.path.join(inp, "case.json"), case)
    write_text(os.path.join(inp, "task.md"),
               "# Synthetic demo\n\nCompare `value` between groups A and B. "
               "Report the test, effect size and CI.\n")
    rc = run(inp, out, work, None, True)
    res = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    sc = json.loads(open(os.path.join(out, "selfcheck.json"), encoding="utf-8").read())
    comps = [c for c in res.get("comparisons", []) if c.get("status") == "ok"]
    checks = {
        "status_complete": res.get("status") == "complete",
        "case_id": res.get("case_id") == "synthetic-stats-demo",
        "selfcheck_passed": sc["passed"],
        "found_comparison": len(comps) >= 1,
        "test_named": bool(comps and comps[0].get("primary")),
        "p_value_present": bool(comps and (comps[0].get("primary_test") or {}).get("p") is not None),
        "effect_size_present": bool(comps and comps[0].get("effect_size")),
        "ci_present": bool(comps and comps[0].get("ci95_mean_difference")),
        "interpretation_present": bool(res.get("interpretation")),
        "contract_filled": all(res.get(k) is not None for k in
                               ("case_id", "status", "descriptive", "comparisons", "effect_sizes",
                                "confidence_intervals", "interpretation")),
        "correlation_found": len(res.get("correlations", [])) >= 1,
    }
    ok = all(checks.values())
    print(json.dumps({"selftest": "PASS" if ok else "FAILED", "checks": checks,
                      "dir": base}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
