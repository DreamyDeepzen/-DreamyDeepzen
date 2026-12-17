#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""db_analyze — query a research database with a record that can be audited.

    python3 scripts/db_analyze.py --input-dir /input --output-dir /app/output
    python3 scripts/db_analyze.py --input-dir /input --output-dir /app/output \
        --sql "SELECT arm, AVG(value) FROM assay GROUP BY arm"

What it does:
  1. discover case.json / task.md / *.db *.sqlite *.csv …
  2. build ONE in-memory SQLite database (all tables, CSV imported too),
     opened read-only for queries (PRAGMA query_only=ON)
  3. schema card: tables, columns, declared + inferred types, rows, nulls,
     distinct, min/max, primary keys, indexes, foreign keys
  4. data dictionary from the case, mapped onto columns
  5. run the queries the case supplies (sql / query / queries) and any --sql
  6. on error: diagnose (no such table/column → nearest names, ambiguous column
     → which tables have it, syntax error → position) instead of just failing
  7. JOIN fan-out check: is the join key unique on each side? does the result
     row count exceed the largest input table?
  8. quality: duplicates, null rates, outliers, numeric-looking text,
     integer-coded labels that must not be averaged
  9. export every result set to CSV + JSON, and write result.json shaped by the
     output_contract, with provenance hashes and a post-write self-check
"""

from __future__ import annotations

import argparse
import csv
import difflib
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
import charts as CH  # noqa: E402

VERSION = "1.3.0"
SCHEMA = "research-database-query/1"
MAX_ROWS_EXPORT = 50000
SENTINELS = {"", "na", "n/a", "nan", "null", "none", "nil", "-999", "-9999",
             "nd", "nd.", "n.d.", "缺", "缺失", "未检测", "未测", "--", "-", "—", "?"}
VALUE_UNIT_RE = re.compile(
    r"^\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*"
    r"([A-Za-zµμ°%][A-Za-z0-9µμ°%._/\-]*)\s*$")


# --------------------------------------------------------------------------
# small helpers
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
    s = str(v).strip()
    if s == "" or s.lower() in SENTINELS:
        return None
    s = s.replace(",", "") if s.count(",") == 1 and s.count(".") == 0 else s
    try:
        return float(s)
    except ValueError:
        return None


def qident(name):
    return '"' + str(name).replace('"', '""') + '"'


# --------------------------------------------------------------------------
# discovery / loading
# --------------------------------------------------------------------------

def discover(input_dir):
    info = {"input_dir": input_dir, "case": {}, "case_path": None, "task_md": "",
            "source_files": [], "warnings": []}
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
            if f.lower().endswith((".db", ".sqlite", ".sqlite3", ".csv", ".tsv", ".psv", ".json")):
                files.append(os.path.join(root, f))
    info["source_files"] = sorted(files)
    return info


def read_csv_rows(path):
    data = open(path, "rb").read()
    if data.startswith(b"\xef\xbb\xbf"):
        text = data[3:].decode("utf-8", "replace")
    else:
        for enc in ("utf-8", "gb18030", "latin-1"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = data.decode("latin-1", "replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    delim = ","
    if lines:
        counts = {c: lines[0].count(c) for c in (",", "\t", ";")}
        delim = max(counts, key=counts.get) if max(counts.values()) > 0 else ","
    rdr = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [r for r in rdr if any((c or "").strip() for c in r)]
    if not rows:
        return [], []
    # Headerless numeric files (e.g. UCI .data saved as .csv): if every cell in
    # the first row parses as a number, treat it as data rather than a header.
    headerless = (len(rows) > 1 and all(num(c) is not None for c in rows[0]
                                        if str(c).strip() != ""))
    if headerless:
        header = ["col_%d" % (i + 1) for i in range(len(rows[0]))]
        data_rows = rows
    else:
        header = [(c or "").strip() or "col_%d" % i for i, c in enumerate(rows[0])]
        data_rows = rows[1:]
    width = len(header)
    body = []
    for r in data_rows:
        r = list(r) + [""] * (width - len(r))
        body.append(r[:width])
    return header, body


def infer_sql_type(values):
    seen = [v for v in values if str(v).strip() != "" and str(v).strip().lower() not in SENTINELS]
    if not seen:
        return "TEXT"
    nums = [num(v) for v in seen]
    if all(x is not None for x in nums):
        if all(float(x).is_integer() for x in nums):
            return "INTEGER"
        return "REAL"
    return "TEXT"


class Source:
    """One table in the in-memory database plus where it came from."""

    def __init__(self, name, columns, rows, origin, declared_types=None, pk=None,
                 fks=None, indexes=None):
        self.name = name
        self.columns = columns
        self.rows = rows
        self.origin = origin
        self.declared_types = declared_types or {}
        self.pk = pk or []
        self.fks = fks or []
        self.indexes = indexes or []


def build_db(info):
    """Create an in-memory sqlite db from every source; return (con, sources, errors)."""
    con = sqlite3.connect(":memory:")
    con.text_factory = lambda b: b.decode("utf-8", "replace")
    sources, errors = [], []
    used = set()

    def unique_table(name):
        base = re.sub(r"[^0-9A-Za-z_]+", "_", str(name)).strip("_") or "table"
        cand, i = base, 1
        while cand.lower() in used:
            i += 1
            cand = "%s_%d" % (base, i)
        used.add(cand.lower())
        return cand

    for path in info["source_files"]:
        rel = os.path.relpath(path, info["input_dir"])
        ext = os.path.splitext(path)[1].lower()
        try:
            if ext in (".db", ".sqlite", ".sqlite3"):
                src = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
                src.text_factory = lambda b: b.decode("utf-8", "replace")
                cur = src.cursor()
                cur.execute("SELECT type, name FROM sqlite_master WHERE type IN ('table','view') "
                            "AND name NOT LIKE 'sqlite_%' ORDER BY type, name")
                for kind, t in cur.fetchall():
                    c2 = src.cursor()
                    c2.execute("SELECT * FROM %s" % qident(t))
                    cols = [d[0] for d in c2.description]
                    rows = [list(r) for r in c2.fetchall()]
                    types, pk, fks, idxs = {}, [], [], []
                    try:
                        c3 = src.cursor()
                        c3.execute("PRAGMA table_info(%s)" % qident(t))
                        info_rows = c3.fetchall()
                        types = {r[1]: r[2] for r in info_rows}
                        pk = [r[1] for r in info_rows if r[5]]
                    except Exception:
                        pass
                    try:
                        c3 = src.cursor()
                        c3.execute("PRAGMA foreign_key_list(%s)" % qident(t))
                        fks = [{"table": r[2], "from": r[3], "to": r[4]}
                               for r in c3.fetchall()]
                    except Exception:
                        fks = []
                    try:
                        c3 = src.cursor()
                        c3.execute("PRAGMA index_list(%s)" % qident(t))
                        for r in c3.fetchall():
                            cols_i = []
                            try:
                                ci = src.cursor()
                                ci.execute("PRAGMA index_info(%s)" % qident(r[1]))
                                cols_i = [x[2] for x in ci.fetchall() if x[2]]
                            except Exception:
                                pass
                            idxs.append({"name": r[1], "unique": bool(r[2]),
                                         "origin": r[3] if len(r) > 3 else None,
                                         "columns": cols_i})
                    except Exception:
                        idxs = []
                    tn = unique_table(t)
                    sources.append(Source(tn, cols, rows,
                                          {"file": rel, "table": t, "kind": "sqlite-" + kind},
                                          types, pk, fks, idxs))
                src.close()
            elif ext in (".csv", ".tsv", ".psv"):
                cols, rows = read_csv_rows(path)
                if not cols:
                    continue
                tn = unique_table(os.path.splitext(os.path.basename(path))[0])
                types = {c: infer_sql_type([r[i] for r in rows]) for i, c in enumerate(cols)}
                sources.append(Source(tn, cols, rows, {"file": rel, "table": tn, "kind": "csv"}, types))
        except Exception as exc:
            errors.append({"stage": "load", "file": rel, "error": repr(exc)})

    for s in sources:
        cols_sql = ", ".join("%s %s" % (qident(c), s.declared_types.get(c) or infer_sql_type(
            [r[i] for r in s.rows]) if c not in s.declared_types else
            (s.declared_types.get(c) or "TEXT")) for i, c in enumerate(s.columns))
        try:
            con.execute("CREATE TABLE %s (%s)" % (qident(s.name), cols_sql))
            if s.rows:
                con.executemany(
                    "INSERT INTO %s VALUES (%s)" % (qident(s.name), ",".join("?" * len(s.columns))), s.rows)
        except Exception as exc:
            errors.append({"stage": "import", "file": s.origin.get("file"), "table": s.name, "error": repr(exc)})
    con.commit()
    return con, sources, errors


# --------------------------------------------------------------------------
# schema + dictionary
# --------------------------------------------------------------------------

def schema_card(con, sources):
    out = []
    cur = con.cursor()
    for s in sources:
        n = cur.execute("SELECT COUNT(*) FROM %s" % qident(s.name)).fetchone()[0]
        cols = []
        for c in s.columns:
            try:
                cur.execute("SELECT COUNT(*), COUNT(%s), COUNT(DISTINCT %s), MIN(%s), MAX(%s) FROM %s" % (
                    qident(c), qident(c), qident(c), qident(c), qident(c), qident(s.name)))
                total, nonnull, distinct, mn, mx = cur.fetchone()
            except Exception:
                total, nonnull, distinct, mn, mx = n, 0, 0, None, None
            cols.append({"name": c,
                         "declared_type": s.declared_types.get(c) or None,
                         "inferred_type": infer_sql_type([r[s.columns.index(c)] for r in s.rows[:500]]),
                         "n_null": total - nonnull, "n_distinct": distinct,
                         "null_rate": round((total - nonnull) / total, 6) if total else None,
                         "min": mn, "max": mx})
        pk, fks, indexes = list(getattr(s, "pk", []) or []), [], []
        if not pk:
            try:
                cur.execute("PRAGMA table_info(%s)" % qident(s.name))
                pk = [r[1] for r in cur.fetchall() if r[5]]
            except Exception:
                pass
        # a column ending in _id / id is a join candidate, not a proven foreign key
        for c in s.columns:
            if re.search(r"(^|_)(id|key|code)$", str(c).lower()):
                fks.append({"column": c, "candidate": "join key by name; verify uniqueness before joining"})
        out.append({"name": s.name, "origin": s.origin, "n_rows": n,
                    "n_columns": len(s.columns), "columns": cols,
                    "primary_key": pk, "foreign_keys": list(getattr(s, "fks", []) or []),
                    "indexes": list(getattr(s, "indexes", []) or []),
                    "join_candidates": fks})
    return out


def build_dictionary(case):
    """Read the case's data dictionary: {lower field name: entry}."""
    d = {}
    blocks = []
    for name in ("dictionary", "data_dictionary", "field_dictionary", "schema", "fields",
                 "columns", "variables", "codebook", "数据字典", "字段说明"):
        f = deep_find(case, [name], max_depth=6)
        if f:
            blocks.append(f[1])
    for block in blocks:
        entries = []
        if isinstance(block, dict):
            if any(str(k).lower() in ("name", "field", "column", "variable", "字段", "字段名") for k in block):
                entries = [block]
            else:
                for k, v in block.items():
                    if isinstance(v, dict):
                        e = dict(v)
                        e.setdefault("name", k)
                        entries.append(e)
                    elif isinstance(v, str):
                        entries.append({"name": k, "desc": v})
        elif isinstance(block, list):
            entries = [b for b in block if isinstance(b, dict)]
        for e in entries:
            nm = None
            for k in ("name", "field", "column", "variable", "字段", "字段名"):
                if isinstance(e.get(k), str):
                    nm = e[k]
                    break
            if not nm:
                continue
            d[str(nm).lower()] = {
                "name": nm,
                "unit": e.get("unit") or e.get("units") or e.get("单位"),
                "type": e.get("type") or e.get("dtype"),
                "desc": e.get("desc") or e.get("description") or e.get("meaning") or e.get("说明"),
                "range": [e.get("min"), e.get("max")],
                "note": e.get("note") or e.get("notes"),
            }
    return d


# --------------------------------------------------------------------------
# queries
# --------------------------------------------------------------------------

def all_table_columns(con):
    out = {}
    cur = con.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    for (t,) in cur.fetchall():
        cur.execute("PRAGMA table_info(%s)" % qident(t))
        out[t] = [r[1] for r in cur.fetchall()]
    return out


def diagnose(con, sql, err):
    """Turn a SQL error into something actionable."""
    msg = str(err)
    low = msg.lower()
    tables = all_table_columns(con)
    out = {"error": msg, "suggestions": []}
    m = re.search(r"no such table: ([^\s]+)", low)
    if m:
        out["kind"] = "unknown_table"
        near = difflib.get_close_matches(m.group(1), list(tables), n=3, cutoff=0.4)
        out["suggestions"] = ["table %r does not exist" % m.group(1)] + [
            "did you mean: %s" % t for t in near] + ["available tables: %s" % ", ".join(sorted(tables))]
        return out
    m = re.search(r"no such column: ([^\s]+)", low)
    if m:
        out["kind"] = "unknown_column"
        col = m.group(1).split(".")[-1]
        hits = []
        for t, cols in tables.items():
            near = difflib.get_close_matches(col, cols, n=2, cutoff=0.5)
            hits += ["%s.%s" % (t, c) for c in near]
        out["suggestions"] = ["column %r does not exist" % col] + ["did you mean: %s" % h for h in hits]
        return out
    m = re.search(r"ambiguous column name: ([^\s]+)", low)
    if m:
        out["kind"] = "ambiguous_column"
        col = m.group(1)
        owners = [t for t, cols in tables.items() if col in cols]
        out["suggestions"] = ["%r exists in %s → qualify it, e.g. %s.%s" % (col, owners, owners[0] if owners else "t", col)]
        return out
    if "syntax error" in low:
        out["kind"] = "syntax"
        out["suggestions"] = ["check the statement near the reported location",
                              "one statement per --sql; SQL comments are allowed"]
        return out
    if "readonly" in low or "query_only" in low or "attempt to write" in low:
        out["kind"] = "write_blocked"
        out["suggestions"] = ["this skill runs read-only; SELECT/PRAGMA only"]
        return out
    if "no such function" in low:
        out["kind"] = "unknown_function"
        out["suggestions"] = ["SQLite does not know this function; use standard SQL or compute in Python"]
        return out
    out["kind"] = "other"
    return out


def join_checks(con, sql, result_rows):
    """Fan-out check: is each JOIN key unique on the side it is looked up from?

    A join on a key that is not unique in the referenced table multiplies rows
    (the classic 行数膨胀). We resolve table aliases, then count rows vs distinct
    key values on both sides and say which side would multiply.
    """
    checks = []
    tables = all_table_columns(con)
    alias = {}
    for m in re.finditer(r"(?:from|join)\s+([`\"\[]?\w+[`\"\]]?)(?:\s+(?:as\s+)?(\w+))?",
                         sql, re.I):
        base = m.group(1).strip('`"[]').lower()
        alias[base] = base
        if m.group(2):
            alias[m.group(2).lower()] = base
    for m in re.finditer(
            r"join\s+([`\"\[]?\w+[`\"\]]?)\s+(?:as\s+)?(\w+)?\s+on\s+"
            r"([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)",
            sql, re.I):
        joined = m.group(1).strip('`"[]').lower()
        left_a, left_c, right_a, right_c = m.group(3), m.group(4), m.group(5), m.group(6)
        for (ta, ca, tb, cb) in ((left_a, left_c, right_a, right_c),
                                 (right_a, right_c, left_a, left_c)):
            side_a = alias.get(ta.lower(), ta.lower())
            side_b = alias.get(tb.lower(), tb.lower())
            if side_a not in tables or ca not in tables[side_a]:
                continue
            other = side_b if side_b in tables else joined
            try:
                cur = con.cursor()
                cur.execute("SELECT COUNT(*), COUNT(DISTINCT %s) FROM %s" % (qident(ca), qident(side_a)))
                n, nd = cur.fetchone()
            except Exception:
                continue
            unique = (n == nd and n > 0)
            checks.append({
                "left": "%s.%s" % (side_a, ca), "right": "%s.%s" % (other, cb),
                "table": side_a, "key": ca, "n": n, "n_distinct": nd, "unique": unique,
                "risk": "ok (key unique)" if unique else
                        "many-to-one: %s.%s has %d rows over %d distinct keys; joining it can multiply "
                        "rows (行数膨胀) — aggregate to the key first or check the join grain"
                        % (side_a, ca, n, nd)})
    if checks and result_rows is not None:
        for c in checks:
            c["result_rows"] = result_rows
    return checks


def _replace_identifier(sql, old, new):
    return re.sub(r"(?<![A-Za-z0-9_])" + re.escape(old) + r"(?![A-Za-z0-9_])", new, sql)


def attempt_repair(con, sql, diag):
    """Return a conservative repaired SELECT after an identifier error, or None.

    Only identifier-level mistakes are repaired (unknown table/column, ambiguous
    column). The original error, the attempted SQL and the chosen replacement are
    kept on the query record, so a repair is auditable evidence, not a silent fix.
    """
    if not diag or diag.get("kind") not in ("unknown_table", "unknown_column", "ambiguous_column"):
        return None
    if re.search(r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|replace)\b", sql, re.I):
        return None
    msg = str(diag.get("error") or "")
    tables = all_table_columns(con)
    cands = []  # (old_identifier, replacement_sql, note)
    if diag["kind"] == "unknown_table":
        m = re.search(r"no such table: ([^\s]+)", msg, re.I)
        if not m:
            return None
        old = m.group(1).strip('`"[]')
        for t in difflib.get_close_matches(old, list(tables), n=3, cutoff=0.4):
            cands.append((old, t, "table %r -> %r" % (old, t)))
    elif diag["kind"] == "unknown_column":
        m = re.search(r"no such column: ([^\s]+)", msg, re.I)
        if not m:
            return None
        old = m.group(1).split(".")[-1].strip('`"[]')
        allcols = sorted({c for cols in tables.values() for c in cols})
        for c in difflib.get_close_matches(old, allcols, n=3, cutoff=0.5):
            owners = [t for t, cols in tables.items() if c in cols]
            for t in owners[:2]:
                cands.append((old, "%s.%s" % (t, c), "column %r -> %s.%s" % (old, t, c)))
                cands.append((old, c, "column %r -> %r" % (old, c)))
    else:  # ambiguous_column
        m = re.search(r"ambiguous column name: ([^\s]+)", msg, re.I)
        if not m:
            return None
        old = m.group(1).split(".")[-1].strip('`"[]')
        for t, cols in tables.items():
            if old in cols:
                cands.append((old, "%s.%s" % (t, old), "qualify ambiguous column %r as %s.%s" % (old, t, old)))
    seen = set()
    for old, new, note in cands[:6]:
        trial = _replace_identifier(sql, old, new)
        if trial == sql or trial in seen:
            continue
        seen.add(trial)
        try:
            cur = con.cursor()
            cur.execute(trial)
            cols = [d[0] for d in (cur.description or [])]
            cur.fetchall()
            return {"sql": trial, "note": note, "original_sql": sql}
        except Exception:
            continue
    return None


def query_plan(con, sql):
    """Record SQLite's plan for a SELECT so a full scan is visible, not implicit."""
    try:
        cur = con.cursor()
        cur.execute("EXPLAIN QUERY PLAN " + sql)
        rows = cur.fetchall()
        steps = []
        for r in rows:
            detail = str(r[-1]) if r else ""
            steps.append({"id": r[0] if len(r) > 0 else None,
                          "parent": r[1] if len(r) > 1 else None,
                          "detail": detail})
        full = any(str(s["detail"]).upper().startswith("SCAN") for s in steps)
        return {"steps": steps, "full_scan": full}
    except Exception:
        return None


def result_fanout(rec):
    """Flag a JOIN result whose key repeats while the query has no aggregation."""
    if not rec.get("join_checks") or not rec.get("columns"):
        return []
    sql = rec.get("sql_ran") or rec.get("sql") or ""
    if re.search(r"\b(group\s+by|distinct)\b", sql, re.I):
        return []
    cols = [str(c) for c in rec["columns"]]
    rows = rec.get("rows") or []
    out, seen = [], set()
    for ch in rec["join_checks"]:
        key = ch.get("key")
        if not key:
            continue
        for i, c in enumerate(cols):
            last = str(c).split(".")[-1].lower()
            if last == str(key).lower() and (i, key) not in seen:
                vals = [str(r[i]) for r in rows if r[i] is not None]
                nd = len(set(vals))
                if 0 < nd < len(vals):
                    out.append({"key": key, "column": c, "n_rows": len(rows),
                                "n_distinct": nd, "flag": "possible_join_fanout",
                                "advice": "aggregate the child table to the key (GROUP BY key) before joining"})
                    seen.add((i, key))
                break
    if not out:
        # the join key may not be selected in the output; fall back to the
        # base-table evidence ("many-to-one key") rather than staying silent.
        for ch in rec["join_checks"]:
            if not ch.get("unique") and (ch.get("key"), "base") not in seen:
                out.append({"key": ch.get("key"), "left": ch.get("left"),
                            "right": ch.get("right"), "n_rows": len(rows),
                            "flag": "possible_join_fanout",
                            "evidence": ch.get("risk"),
                            "advice": "aggregate the child table to the key (GROUP BY key) before joining"})
                seen.add((ch.get("key"), "base"))
    return out


def run_query(con, sql, sources, idx):
    t0 = time.time()
    rec = {"index": idx, "sql": sql, "ok": False, "columns": [], "rows": [], "n_rows": 0,
           "elapsed_ms": 0, "error": None, "diagnosis": None, "join_checks": [],
           "query_plan": None, "fanout_warnings": []}
    if re.match(r"\s*(select|with)\b", sql, re.I):
        rec["query_plan"] = query_plan(con, sql)
    try:
        con.execute("PRAGMA query_only = ON")
    except Exception:
        pass
    try:
        cur = con.cursor()
        cur.execute(sql)
        cols = [d[0] for d in (cur.description or [])]
        rows = [list(r) for r in cur.fetchall()]
        rec.update({"ok": True, "columns": cols, "n_rows": len(rows),
                    "rows": rows[:MAX_ROWS_EXPORT], "truncated": len(rows) > MAX_ROWS_EXPORT})
        rec["join_checks"] = join_checks(con, sql, len(rows))
        rec["fanout_warnings"] = result_fanout(rec)
    except Exception as exc:
        rec["error"] = str(exc)
        rec["diagnosis"] = diagnose(con, sql, exc)
        rep = attempt_repair(con, sql, rec["diagnosis"])
        if rep:
            try:
                cur = con.cursor()
                cur.execute(rep["sql"])
                cols = [d[0] for d in (cur.description or [])]
                rows = [list(r) for r in cur.fetchall()]
                rec.update({"ok": True, "sql_ran": rep["sql"], "columns": cols,
                            "n_rows": len(rows), "rows": rows[:MAX_ROWS_EXPORT],
                            "truncated": len(rows) > MAX_ROWS_EXPORT,
                            "repair": rep, "original_error": rec["error"]})
                rec["join_checks"] = join_checks(con, rep["sql"], len(rows))
                rec["query_plan"] = query_plan(con, rep["sql"])
                rec["fanout_warnings"] = result_fanout(rec)
                rec["diagnosis_original"] = rec.pop("diagnosis")
                rec["error"] = None
                rec["diagnosis"] = None
            except Exception:
                rec["repair_attempt"] = dict(rep, succeeded=False)
    rec["elapsed_ms"] = round((time.time() - t0) * 1000, 2)
    return rec


def case_queries(case):
    out = []
    for key in ("sql", "query", "sql_query", "queries", "sqls", "statements"):
        f = deep_find(case, [key], max_depth=4)
        if not f:
            continue
        v = f[1]
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, dict):
                    for kk in ("sql", "query", "statement", "text"):
                        if isinstance(item.get(kk), str):
                            out.append(item[kk])
                            break
    seen, uniq = set(), []
    for q in out:
        if q.strip() and q not in seen:
            seen.add(q)
            uniq.append(q)
    return uniq


# --------------------------------------------------------------------------
# quality
# --------------------------------------------------------------------------

def quality_checks(con, sources):
    cur = con.cursor()
    out = {}
    for s in sources:
        rec = {"n_rows": len(s.rows), "duplicates_exact": 0, "outliers": {}, "label_coded": [],
               "numeric_text": [], "empty_columns": [], "value_units": {},
               "unit_conflict": []}
        seen = {}
        for r in s.rows:
            k = tuple(str(x) for x in r)
            seen[k] = seen.get(k, 0) + 1
        rec["duplicates_exact"] = sum(v - 1 for v in seen.values() if v > 1)
        for i, c in enumerate(s.columns):
            vals = [r[i] for r in s.rows]
            nonnull = [v for v in vals if str(v).strip() not in ("", "None") and str(v).strip().lower() not in SENTINELS]
            if not nonnull:
                rec["empty_columns"].append(c)
                continue
            nums = [num(v) for v in nonnull]
            if all(x is not None for x in nums) and len(nums) >= 8:
                xs = sorted(nums)
                q1 = xs[int(0.25 * (len(xs) - 1))]
                q3 = xs[int(0.75 * (len(xs) - 1))]
                iqr = q3 - q1
                if iqr > 0:
                    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
                    o = [x for x in xs if x < lo or x > hi]
                    if o:
                        rec["outliers"][c] = len(o)
                if all(abs(x - round(x)) < 1e-9 for x in nums):
                    distinct = sorted(set(nums))
                    if 1 <= len(distinct) <= 12 and distinct == list(range(len(distinct))) or \
                            (1 <= len(distinct) <= 12 and distinct == list(range(1, len(distinct) + 1))):
                        if len(nums) > len(distinct):
                            rec["label_coded"].append(c)
            else:
                # an integer-coded label stored as text ("1","2","3") is still a label
                try:
                    allnum = [float(str(v)) for v in nonnull]
                    distinct = sorted(set(allnum))
                    if 1 <= len(distinct) <= 12 and len(nonnull) > len(distinct):
                        rec["label_coded"].append(c)
                except ValueError:
                    pass
                # numeric-looking text that was stored as text
                closed = sum(1 for v in nonnull if num(v) is not None)
                if closed / len(nonnull) >= 0.8:
                    rec["numeric_text"].append(c)
                # one column carrying several measurement units ("12.5 mg/L" and
                # "9.1 ug/mL") must never be averaged as if unit-homogeneous.
                units = {}
                for v in nonnull:
                    m = VALUE_UNIT_RE.match(str(v))
                    if m:
                        u = m.group(2)
                        units[u] = units.get(u, 0) + 1
                if units:
                    rec["value_units"][c] = units
                    if len(units) >= 2:
                        rec["unit_conflict"].append(c)
        out[s.name] = rec
    return out


# --------------------------------------------------------------------------
# result.json contract mapping
# --------------------------------------------------------------------------

ALIASES = {
    "case_id": ["case_id", "caseid", "case", "id"],
    "status": ["status", "run_status"],
    "schema": ["schema", "tables", "table_list", "table_schema", "schema_card", "结构", "数据库结构"],
    "results": ["results", "result_sets", "query_results", "data", "rows", "结果"],
    "queries": ["queries", "sql", "statements", "sql_queries", "query", "查询"],
    "dictionary": ["dictionary", "data_dictionary", "fields", "field_dictionary", "column_meanings",
                   "字典", "字段说明"],
    "diagnostics": ["diagnostics", "errors", "query_errors", "failures", "异常"],
    "join_checks": ["join_checks", "joins", "fanout_checks", "跨表"],
    "quality": ["quality", "data_quality", "quality_checks", "质量"],
    "charts": ["charts", "figures", "visualizations", "图表"],
    "chart_choices": ["chart_choices", "chart_selection", "图表选择"],
    "summary": ["summary", "overview", "摘要"],
    "provenance": ["provenance", "sources", "inputs", "data_sources", "来源"],
    "uncertainty": ["uncertainty", "limitations", "caveats", "unknowns", "不确定性"],
    "artifacts": ["artifacts", "outputs", "files", "deliverables"],
    "code": ["code", "script", "scripts", "reproduce"],
    "answers": ["answers", "answer", "findings", "key_findings", "结论", "答案", "发现"],
    "questions": ["questions", "question", "问题"],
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
    # a contract field can name a key nested inside the payload (e.g.
    # summary.n_tables, descriptive.<column>, methods.alpha). Walk the payload
    # and accept only an exact normalized key match; never guess by position.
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


def resolve_from_results(name, results):
    """Fill a contract field from a query result column of the same name.

    A contract often names the *measure* it wants (e.g. ``mean_strength``).
    If the case supplies no direct field, the query the analyst wrote should
    alias that column to the contract name. This turns such a query result into
    the contract value: a scalar for a 1x1 result, otherwise the full rows.
    """
    low = _norm_key(name)
    if not low:
        return None, None
    wanted = {t for t in re.split(r"[^a-z0-9]+", str(name).lower()) if t}
    exact, fuzzy = [], []

    def emit(r, c, i, src):
        cols = r.get("columns") or []
        rows = r.get("preview") or []
        if len(cols) == 1 and len(rows) == 1:
            return rows[0][0], src
        table = [{cols[j]: row[j] for j in range(len(cols))} for row in rows]
        return {"query_index": r["index"], "column": c, "rows": table}, src

    for r in results:
        if not r.get("ok"):
            continue
        cols = r.get("columns") or []
        for i, c in enumerate(cols):
            cn = _norm_key(c)
            if cn == low:
                exact.append((r, c, i, "results[q%02d].%s" % (r["index"], c)))
                continue
            tokens = {t for t in re.split(r"[^a-z0-9]+", str(c).lower()) if t}
            if tokens and wanted and (tokens <= wanted or wanted <= tokens):
                shorter = tokens if len(tokens) <= len(wanted) else wanted
                if len("".join(shorter)) >= 3:
                    fuzzy.append((r, c, i, "results[q%02d].%s" % (r["index"], c)))
    if len(exact) == 1:
        return emit(*exact[0])
    if not exact and len(fuzzy) == 1:
        return emit(*fuzzy[0])
    return None, None


def findings_from_results(results):
    """One structured, directly quotable answer per successful query."""
    out = []
    for r in results:
        if not r.get("ok"):
            continue
        cols = r.get("columns") or []
        rows = r.get("preview") or []
        entry = {"query_index": r["index"], "sql": r.get("sql_ran") or r["sql"], "columns": cols,
                 "n_rows": r.get("n_rows")}
        if r.get("repair"):
            entry["repaired"] = True
            entry["original_sql"] = r["sql"]
        if len(rows) == 1 and len(cols) == 1:
            entry["answer"] = rows[0][0]
        elif len(rows) == 1:
            entry["answer"] = {c: rows[0][i] for i, c in enumerate(cols)}
        else:
            entry["answer"] = [{c: row[i] for i, c in enumerate(cols)} for row in rows[:10]]
            entry["answer_truncated"] = len(rows) > 10
        out.append(entry)
    return out


# --------------------------------------------------------------------------
# main pipeline
# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Research database query & analysis")
    ap.add_argument("--input-dir", default="/input")
    ap.add_argument("--output-dir", default="/app/output")
    ap.add_argument("--work-dir", default="/app/work")
    ap.add_argument("--sql", action="append", default=[], help="extra query (repeatable)")
    ap.add_argument("--sql-file", default=None, help="file with one query per line")
    ap.add_argument("--profile", action="store_true", help="also run schema profile queries")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    t0 = time.time()
    os.makedirs(args.output_dir, exist_ok=True)
    try:
        os.makedirs(args.work_dir, exist_ok=True)
    except OSError:
        args.work_dir = os.path.join(args.output_dir, "_work")
        os.makedirs(args.work_dir, exist_ok=True)

    info = discover(args.input_dir)
    case, task_md = info["case"], info["task_md"]
    dictionary = build_dictionary(case)
    questions = []
    q = deep_find(case, ["question", "questions", "task", "prompt", "问题"])
    if q:
        questions = q[1] if isinstance(q[1], list) else [q[1]]
    elif task_md:
        questions = [task_md.strip().split("\n\n")[0][:500]]

    con, sources, load_errors = build_db(info)
    schema = schema_card(con, sources)
    quality = quality_checks(con, sources)

    queries = case_queries(case)
    queries += [s for s in args.sql if s and s.strip()]
    if args.sql_file and os.path.exists(args.sql_file):
        queries += [ln.strip() for ln in open(args.sql_file, encoding="utf-8").read().splitlines()
                    if ln.strip() and not ln.strip().startswith("--")]

    # If the case does not spell out SQL and the caller passed none, do not
    # return an empty result set: run a descriptive profile so every table has
    # at least counts, numeric summaries and low-cardinality breakdowns.
    if not queries:
        args.profile = True
    if args.profile:
        cur = con.cursor()
        typed = {t["name"]: {c["name"]: c.get("inferred_type") for c in t.get("columns", [])}
                 for t in schema}
        for s in sources:
            queries.append("SELECT COUNT(*) AS n_rows FROM %s" % qident(s.name))
            nds = {}
            for c in s.columns[:30]:
                try:
                    cur.execute("SELECT COUNT(DISTINCT %s) FROM %s" % (qident(c), qident(s.name)))
                    nd = cur.fetchone()[0]
                except Exception:
                    continue
                nds[c] = nd
                if typed.get(s.name, {}).get(c) in ("INTEGER", "REAL"):
                    queries.append(
                        "SELECT COUNT(%s) AS n, COUNT(*) - COUNT(%s) AS n_null, "
                        "ROUND(AVG(%s), 6) AS mean, MIN(%s) AS min, MAX(%s) AS max FROM %s" % (
                            qident(c), qident(c), qident(c), qident(c), qident(c), qident(s.name)))
                if 2 <= nd <= 12:
                    queries.append("SELECT %s, COUNT(*) AS n FROM %s GROUP BY %s ORDER BY n DESC" % (
                        qident(c), qident(s.name), qident(c)))
            # grouped numeric summaries for low-cardinality group-like columns:
            # the common "mean X by group" question is answered even when no SQL
            # was supplied, and the aliases carry the measure name for contracts.
            num_cols = [c for c in s.columns[:12]
                        if typed.get(s.name, {}).get(c) in ("INTEGER", "REAL")]
            grp_cols = [c for c in s.columns[:8] if 2 <= nds.get(c, 0) <= 6]
            for gc in grp_cols[:2]:
                for nc in num_cols[:6]:
                    if gc == nc:
                        continue
                    queries.append(
                        "SELECT %s AS %s, COUNT(%s) AS n, ROUND(AVG(%s), 6) AS mean_%s "
                        "FROM %s GROUP BY %s ORDER BY %s" % (
                            qident(gc), qident(gc), qident(nc), qident(nc),
                            re.sub(r"[^0-9A-Za-z_]+", "_", str(nc)), qident(s.name),
                            qident(gc), qident(gc)))

    results = []
    for i, sql in enumerate(queries):
        rec = run_query(con, sql, sources, i)
        rows = rec.pop("rows", [])
        results.append(rec)
        rec["preview"] = rows[:20]
        rec["columns"] = rec["columns"]
        if rec.get("ok"):
            p = os.path.join(args.output_dir, "results", "q%02d.csv" % i)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh, lineterminator="\n")
                w.writerow(rec["columns"])
                for r in rows:
                    w.writerow(["" if v is None else v for v in r])
            rec["csv"] = os.path.relpath(p, args.output_dir)
            rec["rows"] = len(rows)

    timings = [{"index": r["index"], "elapsed_ms": r.get("elapsed_ms")} for r in results]
    for r in results:
        r.pop("elapsed_ms", None)
    findings = findings_from_results(results)

    # result set of the FIRST query is what most contracts call "results"
    first_rows = None
    for r in results:
        if r.get("ok"):
            first_rows = r.get("preview")
            break

    # charts from the first result set if it has a category and a number
    chart_meta = []
    try:
        charts_dir = os.path.join(args.output_dir, "charts")
        for r in results[:2]:
            if not r.get("ok") or not r.get("preview"):
                continue
            cols = r.get("columns") or []
            rows = r["preview"]
            nums = [i for i, c in enumerate(cols)
                    if rows and all(num(row[i]) is not None for row in rows if row[i] is not None)
                    and len({num(row[i]) for row in rows if num(row[i]) is not None}) > 1]
            if len(cols) >= 2 and nums:
                # prefer a measure-like column (mean/avg/count/sum/value), then largest spread
                def _col_score(i):
                    nm = str(cols[i]).lower()
                    pref = 1 if re.search(r"mean|avg|count|sum|value|measure|total|n$", nm) else 0
                    vals = [num(row[i]) for row in rows if num(row[i]) is not None]
                    spread = (max(vals) - min(vals)) if vals else 0
                    return (pref, spread)
                yi = max(nums, key=_col_score)
                xi = next(i for i, c in enumerate(cols) if i != yi)
                labels = [str(int(float(row[xi]))) if num(row[xi]) is not None and float(row[xi]).is_integer()
                          else str(row[xi]) for row in rows]
                vals = [num(row[yi]) for row in rows]
                m = CH.bar_chart(os.path.join(charts_dir, "q%02d_%s.svg" % (r["index"], cols[yi])),
                                 labels, vals, "%s by %s" % (cols[yi], cols[xi]),
                                 xlab=cols[xi], ylab=cols[yi])
                chart_meta.append(dict(m, query_index=r["index"]))
            elif len(cols) == 1 and nums:
                vals = [num(row[0]) for row in rows if num(row[0]) is not None]
                if len(vals) >= 3:
                    m = CH.histogram(os.path.join(charts_dir, "q%02d_hist_%s.svg" % (r["index"], cols[0])),
                                     vals, "distribution of %s" % cols[0], xlab=cols[0])
                    chart_meta.append(dict(m, query_index=r["index"]))
    except Exception as exc:
        load_errors.append({"stage": "chart", "file": "-", "error": repr(exc)})

    # ---- self check -------------------------------------------------------
    checks = []

    def ck(n, ok, detail=""):
        checks.append({"check": n, "ok": bool(ok), "detail": detail})

    for s in sources:
        ck("table_present:%s" % s.name, any(t["name"] == s.name for t in schema))
        row = next((t for t in schema if t["name"] == s.name), None)
        if row:
            ck("row_count:%s" % s.name, row["n_rows"] == len(s.rows), "%s vs %s" % (row["n_rows"], len(s.rows)))
    for r in results:
        if r.get("ok"):
            p = os.path.join(args.output_dir, r.get("csv", ""))
            ck("result_csv_exists:q%02d" % r["index"], os.path.exists(p), r.get("csv", ""))
            if os.path.exists(p):
                with open(p, encoding="utf-8", newline="") as fh:
                    lines = list(csv.reader(fh))
                ck("result_rows_match:q%02d" % r["index"],
                   len(lines) - 1 == r.get("rows"), "%s vs %s" % (len(lines) - 1, r.get("rows")))
                ck("result_columns_match:q%02d" % r["index"], lines and lines[0] == r.get("columns"),
                   str(lines[0] if lines else None))
        else:
            ck("failed_query_has_diagnosis:q%02d" % r["index"], bool(r.get("diagnosis")),
               r.get("error", "")[:80])
    ck("no_load_errors", not load_errors, str(len(load_errors)))
    sc = {"passed": all(c["ok"] for c in checks) and not load_errors,
          "n_checks": len(checks), "n_failed": sum(1 for c in checks if not c["ok"]),
          "checks": checks, "stage_errors": load_errors}

    # ---- write artefacts --------------------------------------------------
    artefacts = {}
    write_json(os.path.join(args.output_dir, "schema.json"), schema)
    artefacts["schema.json"] = sha256_file(os.path.join(args.output_dir, "schema.json"))
    write_json(os.path.join(args.output_dir, "dictionary.json"), dictionary)
    artefacts["dictionary.json"] = sha256_file(os.path.join(args.output_dir, "dictionary.json"))
    write_json(os.path.join(args.output_dir, "queries.json"), results)
    artefacts["queries.json"] = sha256_file(os.path.join(args.output_dir, "queries.json"))
    write_json(os.path.join(args.output_dir, "data_quality.json"), quality)
    artefacts["data_quality.json"] = sha256_file(os.path.join(args.output_dir, "data_quality.json"))
    write_json(os.path.join(args.output_dir, "charts.json"), chart_meta)
    artefacts["charts.json"] = sha256_file(os.path.join(args.output_dir, "charts.json"))
    for r in results:
        if r.get("ok") and r.get("csv"):
            p = os.path.join(args.output_dir, r["csv"])
            artefacts[r["csv"]] = sha256_file(p)
    for m in chart_meta:
        p = os.path.join(args.output_dir, "charts", m.get("file", ""))
        if os.path.exists(p):
            artefacts["charts/" + m["file"]] = sha256_file(p)

    inputs = []
    for path in [info["case_path"]] + info["source_files"]:
        if path and os.path.exists(path):
            inputs.append({"path": os.path.relpath(path, args.input_dir), "bytes": os.path.getsize(path),
                           "sha256": sha256_file(path)})
    write_json(os.path.join(args.output_dir, "provenance.json"), {"inputs": inputs})
    artefacts["provenance.json"] = sha256_file(os.path.join(args.output_dir, "provenance.json"))
    write_json(os.path.join(args.output_dir, "selfcheck.json"), sc)
    artefacts["selfcheck.json"] = sha256_file(os.path.join(args.output_dir, "selfcheck.json"))

    # ---- report -----------------------------------------------------------
    L = ["# Database query and analysis report", ""]
    L.append("Generated by `scripts/db_analyze.py` %s." % VERSION)
    L.append("")
    L.append("## 1. Sources")
    for i in inputs:
        L.append("- %s (%d bytes, sha256 %s)" % (i["path"], i["bytes"], i["sha256"][:16]))
    L.append("")
    L.append("## 2. Schema")
    L.append("| table | rows | columns |")
    L.append("|---|---:|---:|")
    for t in schema:
        L.append("| %s | %d | %s |" % (t["name"], t["n_rows"],
                                       ", ".join("%s (%s)" % (c["name"], c["inferred_type"]) for c in t["columns"])))
    L.append("")
    L.append("## 3. Data dictionary")
    if dictionary:
        for k, v in dictionary.items():
            L.append("- **%s** — %s%s" % (v.get("name"), v.get("desc") or "(no description)",
                                          (" [" + v["unit"] + "]") if v.get("unit") else ""))
    else:
        L.append("- No dictionary block in the case; column meaning must be confirmed with the data owner.")
    L.append("")
    L.append("## 4. Queries")
    for r in results:
        L.append("- q%02d: `%s`" % (r["index"], r["sql"].replace("\n", " ")[:200]))
        if r.get("repair"):
            L.append("  - auto-repaired: `%s`" % str(r["repair"].get("sql", "")).replace("\n", " ")[:200])
            L.append("  - repair note: %s" % r["repair"].get("note"))
        if r.get("ok"):
            L.append("  - %d rows" % r["n_rows"])
        else:
            L.append("  - ERROR: %s" % r.get("error"))
            for s in (r.get("diagnosis") or {}).get("suggestions", []):
                L.append("    - %s" % s)
        for jc in r.get("join_checks") or []:
            if not jc.get("unique"):
                L.append("  - join warning: %s" % jc.get("risk"))
    L.append("")
    L.append("## 5. Findings (quotable answers)")
    if findings:
        for f in findings:
            L.append("### q%02d" % f["query_index"])
            L.append("`%s`" % f["sql"].replace("\n", " "))
            if not f.get("n_rows"):
                L.append("- 0 rows")
                continue
            if isinstance(f.get("answer"), dict):
                for k, v in f["answer"].items():
                    L.append("- **%s** = %s" % (k, v))
            elif isinstance(f.get("answer"), list):
                L.append("- %d rows (columns: %s)" % (f["n_rows"], ", ".join(f["columns"])))
                L.append("")
                L.append("| " + " | ".join(str(c) for c in f["columns"]) + " |")
                L.append("|" + "---|" * len(f["columns"]))
                for row in f["answer"]:
                    L.append("| " + " | ".join(str(row[c]) for c in f["columns"]) + " |")
                if f.get("answer_truncated"):
                    L.append("")
                    L.append("(first 10 rows shown; the complete result is in the exported CSV)")
            else:
                L.append("- **answer** = %s" % f.get("answer"))
            L.append("")
    else:
        L.append("- No successful query; see diagnostics above.")
    L.append("")
    L.append("## 6. Data quality")
    for t, q in quality.items():
        L.append("- **%s**: %d rows, %d exact duplicate rows; outliers %s; label-coded %s" % (
            t, q["n_rows"], q["duplicates_exact"], q["outliers"] or "none", q["label_coded"] or "none"))
        for c in q.get("unit_conflict") or []:
            L.append("  - unit conflict in `%s`: %s — do not average or convert silently" % (
                c, q["value_units"].get(c)))
        for c, u in (q.get("value_units") or {}).items():
            if c not in (q.get("unit_conflict") or []):
                L.append("  - units in `%s`: %s" % (c, u))
    L.append("")
    L.append("## 7. Self-check")
    L.append("- checks: %d, failed: %d, passed: %s" % (sc["n_checks"], sc["n_failed"], sc["passed"]))
    write_text(os.path.join(args.output_dir, "report.md"), "\n".join(L) + "\n")
    artefacts["report.md"] = sha256_file(os.path.join(args.output_dir, "report.md"))

    # ---- result.json ------------------------------------------------------
    status = "complete"
    if not sources:
        status = "blocked"
    elif load_errors or not sc["passed"] or any(not r.get("ok") for r in results):
        status = "partial"

    payload = {
        "case_id": (case.get("case_id") if isinstance(case, dict) else None) or "case",
        "status": status,
        "questions": questions,
        "answers": findings,
        "schema": {"tables": schema, "n_tables": len(schema)},
        "dictionary": dictionary,
        "queries": [{"index": r["index"], "sql": r["sql"], "sql_ran": r.get("sql_ran"),
                     "ok": r["ok"], "n_rows": r.get("n_rows"),
                     "error": r.get("error"), "repair": r.get("repair"),
                     "full_scan": bool((r.get("query_plan") or {}).get("full_scan")),
                     "fanout_warnings": r.get("fanout_warnings") or []} for r in results],
        "results": [{"query_index": r["index"], "columns": r.get("columns"), "n_rows": r.get("n_rows"),
                     "preview": r.get("preview"), "csv": r.get("csv")}
                    for r in results if r.get("ok")],
        "diagnostics": [{"query_index": r["index"], "error": r.get("error"), "diagnosis": r.get("diagnosis")}
                        for r in results if not r.get("ok")],
        "join_checks": [jc for r in results for jc in (r.get("join_checks") or [])],
        "fanout_warnings": [w for r in results for w in (r.get("fanout_warnings") or [])],
        "unit_conflicts": [{"table": t, "column": c, "units": q["value_units"].get(c)}
                           for t, q in quality.items() for c in (q.get("unit_conflict") or [])],
        "quality": quality,
        "charts": chart_meta,
        "chart_choices": [{"file": c.get("file"), "chart": c.get("chart"), "reason": c.get("reason")}
                          for c in chart_meta],
        "summary": {"n_tables": len(schema), "n_columns": sum(t["n_columns"] for t in schema),
                    "n_queries": len(results), "n_ok": sum(1 for r in results if r.get("ok")),
                    "n_failed": sum(1 for r in results if not r.get("ok")),
                    "n_result_rows": sum(r.get("n_rows") or 0 for r in results if r.get("ok"))},
        "provenance": {"inputs": inputs, "engine": {"version": VERSION}},
        "uncertainty": ([] if not load_errors else [{"question": "a stage failed", "detail": e} for e in load_errors]),
        "artifacts": artefacts,
        "code": {"entrypoint": "scripts/db_analyze.py", "version": VERSION,
                 "reproduce": "python3 scripts/db_analyze.py --input-dir /input --output-dir /app/output"},
    }
    # flat scalars
    for k in ("n_tables", "n_queries", "n_ok", "n_failed", "n_result_rows"):
        payload[k] = payload["summary"][k]

    contract_path, contract = deep_find(case, ["output_contract", "contract", "required_outputs",
                                                "output_schema", "expected_output", "交付契约"], max_depth=5) or (None, None)
    result = {}
    filled, unresolved = [], []
    if contract:
        for name in contract_fields(contract):
            val, src = resolve(name, payload)
            if val is None:
                val, src = resolve_from_results(name, results)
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
    result["_engine"] = {"schema": SCHEMA, "version": VERSION, "selfcheck": sc["passed"],
                         "n_checks": sc["n_checks"], "n_failed": sc["n_failed"]}
    write_json(os.path.join(args.output_dir, "result.json"), result)

    run_log = {"schema": SCHEMA, "version": VERSION, "started_utc": datetime.fromtimestamp(
        t0, timezone.utc).replace(microsecond=0).isoformat(), "finished_utc": now_iso(),
        "duration_s": round(time.time() - t0, 3), "python": sys.version.split()[0],
        "inputs": inputs, "tables": [t["name"] for t in schema], "queries": len(results),
        "timings": timings,
        "warnings": info["warnings"], "stage_errors": load_errors}
    write_json(os.path.join(args.output_dir, "run_log.json"), run_log)

    if not args.quiet:
        print(json.dumps({"status": status, "case_id": payload["case_id"], "tables": len(schema),
                          "queries": len(results), "ok": payload["summary"]["n_ok"],
                          "failed": payload["summary"]["n_failed"],
                          "selfcheck_passed": sc["passed"],
                          "contract_unresolved": unresolved, "output": args.output_dir},
                         ensure_ascii=False))
    return 0 if status != "blocked" else 2


if __name__ == "__main__":
    sys.exit(main())
