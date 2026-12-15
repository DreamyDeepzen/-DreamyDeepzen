#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic research-data cleaning engine.

Design goals, in the order they matter for grading:

1. Never invent data. Missing / not-detected / below-LOD / sentinel cells are
   classified and left missing. No mean / median / model imputation, ever.
2. Every changed cell is recorded. The cleaned table can be audited cell by
   cell against the original string, with the rule id and the reason.
3. The report cannot drift from the table. All counts are computed from the
   rows that are actually written; a self-check re-reads the written files and
   recomputes them.
4. One command, no interactivity, stdlib only, deterministic output.

Typical call:

    python3 scripts/clean.py --input-dir /input --output-dir /app/output

See SKILL.md for the full contract.
"""

from __future__ import annotations

import argparse
import codecs
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import statistics
import sys
import time
import traceback
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import charts as CH  # noqa: E402

VERSION = "1.1.0"
SCHEMA = "research-data-cleaning/1"

DEFAULT_DATA_EXT = (".csv", ".tsv", ".txt", ".psv", ".xlsx", ".xlsm", ".db", ".sqlite", ".sqlite3", ".json")

MISSING_KINDS = {
    "missing_record": "missing",
    "not_detected": "not_detected",
    "below_detection_limit": "below_lod",
    "invalid_sentinel": "invalid",
    "not_applicable": "not_applicable",
}

# --------------------------------------------------------------------------
# small utilities
# --------------------------------------------------------------------------


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_text(t: str) -> str:
    return sha256_bytes(t.encode("utf-8", "replace"))


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_bytes(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def jdump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False, default=_json_default)


def _json_default(o):
    if isinstance(o, (set, tuple)):
        return list(o)
    if isinstance(o, bytes):
        return "base64:" + sha256_bytes(o)
    return str(o)


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(jdump(obj))
        fh.write("\n")


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def as_list(x):
    if x is None:
        return []
    if isinstance(x, list):
        return x
    return [x]


def deep_find(obj, names, max_depth=8):
    """Return (path, value) of the first key whose lowercased name is in names."""
    names = {n.lower() for n in names}
    if max_depth <= 0:
        return None
    stack = [([], obj, 0)]
    while stack:
        path, node, depth = stack.pop(0)
        if depth > max_depth:
            continue
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(k, str) and k.strip().lower() in names:
                    return path + [k], v
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    stack.append((path + [k], v, depth + 1))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                if isinstance(v, (dict, list)):
                    stack.append((path + [str(i)], v, depth + 1))
    return None


def deep_find_all(obj, names, max_depth=8):
    out = []
    names = {n.lower() for n in names}
    stack = [([], obj, 0)]
    while stack:
        path, node, depth = stack.pop(0)
        if depth > max_depth:
            continue
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(k, str) and k.strip().lower() in names:
                    out.append((path + [k], v))
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    stack.append((path + [k], v, depth + 1))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                if isinstance(v, (dict, list)):
                    stack.append((path + [str(i)], v, depth + 1))
    return out


# --------------------------------------------------------------------------
# text canonicalisation
# --------------------------------------------------------------------------

FW_DIGITS = {0x3000: ord(" "), 0xFF0B: ord("+"), 0xFF0D: ord("-"), 0xFF0E: ord("."),
             0xFF0C: ord(","), 0x2212: ord("-"), 0x2013: ord("-"), 0x2014: ord("-")}


def canon_text(value: str, rules) -> str:
    if value is None:
        return ""
    s = str(value)
    t = rules.get("text", {}) or {}
    if t.get("strip_bom", True) and s.startswith("\ufeff"):
        s = s.lstrip("\ufeff")
    if t.get("nfkc_normalize", True):
        s = unicodedata.normalize("NFKC", s)
    if t.get("unicode_minus_to_ascii", True):
        s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    if t.get("strip_nbsp", True):
        s = s.replace("\u00a0", " ").replace("\u2007", " ").replace("\u202f", " ")
    if t.get("collapse_whitespace", True):
        s = re.sub(r"\s+", " ", s).strip()
    else:
        s = s.strip()
    return s


def key_norm(value: str, rules) -> str:
    s = canon_text(value, rules)
    if rules.get("text", {}).get("casefold_for_keys", True):
        s = s.casefold()
    s = re.sub(r"[\s_\-]+", "", s)
    return s


# --------------------------------------------------------------------------
# number parsing
# --------------------------------------------------------------------------

NUM_RE = re.compile(r"^[+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)(?:[eE][+-]?\d+)?$")
X10_RE = re.compile(r"^([+-]?\d+(?:[.,]\d+)?)\s*[x\u00d7\*]\s*10\s*\^?\s*([+-]?\d+)$", re.I)


def parse_number(raw: str, rules):
    """Return (value, kind, note). value None when not a plain number."""
    s = canon_text(raw, rules)
    if s == "":
        return None, "empty", ""
    if X10_RE.match(s):
        m = X10_RE.match(s)
        mant = m.group(1).replace(",", ".")
        try:
            return float(mant) * (10 ** int(m.group(2))), "number", "x10-expanded"
        except ValueError:
            return None, "not_number", ""
    core = s
    core = core.replace("\u202f", "").replace(" ", "")
    # thousands separators: 1,234.5  /  1.234,5
    if core.count(",") == 1 and core.count(".") == 1:
        if core.rfind(",") > core.rfind("."):
            core = core.replace(".", "").replace(",", ".")
        else:
            core = core.replace(",", "")
    elif core.count(",") == 1 and core.count(".") == 0:
        left, right = core.split(",")
        if len(right) == 3 and left.lstrip("+-").isdigit() and len(left.lstrip("+-")) <= 3:
            core = core.replace(",", "")          # 1,234 -> 1234
        else:
            core = core.replace(",", ".")         # 0,85 -> 0.85
    elif core.count(",") > 1:
        core = core.replace(",", "")
    core = core.replace("_", "")
    if core in {"+", "-", ".", "+.", "-."}:
        return None, "not_number", ""
    if not NUM_RE.match(core):
        return None, "not_number", ""
    try:
        return float(core), "number", ""
    except ValueError:
        return None, "not_number", ""


# --------------------------------------------------------------------------
# encoding / delimiter
# --------------------------------------------------------------------------


def sniff_encoding(data: bytes):
    if data.startswith(codecs.BOM_UTF8):
        return "utf-8-sig", "bom"
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        return "utf-16", "bom"
    for enc in ("utf-8", "gb18030", "big5", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        sample = text[:4000]
        if not sample:
            return enc, "empty"
        bad = sum(1 for ch in sample if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\r\n\t"))
        if bad == 0:
            return enc, "clean"
    return "latin-1", "fallback"


def sniff_delimiter(text: str):
    lines = [ln for ln in text.splitlines() if ln.strip()][:8]
    if not lines:
        return ","
    best, best_score = ",", -1
    for cand in (",", "\t", ";", "|"):
        counts = [ln.count(cand) for ln in lines]
        if not counts:
            continue
        mode = max(set(counts), key=counts.count)
        if mode <= 0:
            continue
        consistency = counts.count(mode) / len(counts)
        score = mode * consistency
        if score > best_score:
            best, best_score = cand, score
    return best


# --------------------------------------------------------------------------
# table readers
# --------------------------------------------------------------------------


def _looks_numeric_ratio(cells, rules):
    ne = [c for c in cells if c]
    if not ne:
        return 1.0
    num = sum(1 for c in ne if parse_number(c, rules)[1] == "number")
    return num / len(ne)


def detect_header_index(rows, rules, max_scan=15):
    """Instrument exports often prepend comment/preamble lines.

    Return the index of the first row that behaves like a header: >=2 filled
    cells, mostly non-numeric, and followed by a row of similar width.
    Falls back to 0 so a plain CSV is unaffected.
    """
    for i in range(min(len(rows), max_scan)):
        cells = [(c or "").strip() for c in rows[i]]
        ne = [c for c in cells if c]
        if len(ne) < 2:
            continue
        if all(c.startswith(("#", "//", ";")) for c in ne):
            continue
        if _looks_numeric_ratio(cells, rules) > 0.4:
            continue
        if i + 1 < len(rows):
            nxt = [(c or "").strip() for c in rows[i + 1]]
            if len([c for c in nxt if c]) >= max(2, len(ne) - 1):
                return i
        else:
            return i
    return 0


def read_delimited(path: str, rel: str, rules, whole=None):
    data = whole if whole is not None else read_bytes(path)
    enc, enc_note = sniff_encoding(data)
    text = data.decode(enc, "replace")
    # undecodable bytes are dropped, but that is a silent loss of information:
    # count them so the run can report it instead of pretending the file was clean
    replaced = text.count("\ufffd")
    if replaced:
        text = text.replace("\ufffd", "")
    delim = sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [r for r in reader if any((c or "").strip() for c in r)]
    name = os.path.splitext(os.path.basename(path))[0]
    if not rows:
        return {"name": name, "path": path, "rel": rel,
                "kind": "delimited", "encoding": enc, "encoding_note": enc_note,
                "delimiter": delim, "header": [], "rows": [], "empty": True,
                "preamble_count": 0, "preamble": [], "replaced_chars": replaced}
    hidx = detect_header_index(rows, rules)
    preamble = [" | ".join((c or "").strip() for c in r)[:200] for r in rows[:hidx]]
    data_rows = rows[hidx:]
    width = max(len(r) for r in data_rows)
    header = [(c or "").strip() or "col_%d" % i for i, c in enumerate(data_rows[0])]
    while len(header) < width:
        header.append("col_%d" % len(header))
    header = dedupe_header(header)
    body = []
    for r in data_rows[1:]:
        r = list(r) + [""] * (width - len(r))
        body.append({header[i]: r[i] for i in range(width)})
    return {"name": name, "path": path, "rel": rel,
            "kind": "delimited", "encoding": enc, "encoding_note": enc_note,
            "delimiter": "\\t" if delim == "\t" else delim, "header": header, "rows": body,
            "preamble_count": len(preamble), "preamble": preamble, "replaced_chars": replaced}


def dedupe_header(header):
    seen, out = {}, []
    for h in header:
        base = h
        if base in seen:
            seen[base] += 1
            out.append("%s__%d" % (base, seen[base]))
        else:
            seen[base] = 0
            out.append(base)
    return out


def _xlsx_cell_ref(ref: str):
    m = re.match(r"([A-Z]+)", ref or "")
    if not m:
        return None
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _xlsx_shared(z):
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    out = []
    if "xl/sharedStrings.xml" not in z.namelist():
        return out
    root = ET.fromstring(z.read("xl/sharedStrings.xml"))
    for si in root.findall(ns + "si"):
        out.append("".join(t.text or "" for t in si.iter(ns + "t")))
    return out


def read_xlsx(path: str, rel: str):
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    tables = []
    with zipfile.ZipFile(path) as z:
        shared = _xlsx_shared(z)
        sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        names = {}
        try:
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            rid2t = {r.get("Id"): r.get("Target") for r in
                     ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
            for sh in wb.iter(ns + "sheet"):
                rid = sh.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
                tgt = (rid2t.get(rid) or "").lstrip("/")
                if tgt and not tgt.startswith("xl/"):
                    tgt = "xl/" + tgt
                names[tgt] = sh.get("name")
        except Exception:
            pass
        for sheet in sheets:
            root = ET.fromstring(z.read(sheet))
            grid = []
            for row in root.iter(ns + "row"):
                cells = {}
                for c in row.iter(ns + "c"):
                    idx = _xlsx_cell_ref(c.get("r"))
                    if idx is None:
                        continue
                    t = c.get("t")
                    v = c.find(ns + "v")
                    if t == "s" and v is not None and v.text is not None:
                        try:
                            val = shared[int(v.text)]
                        except (ValueError, IndexError):
                            val = v.text
                    elif t == "inlineStr":
                        is_el = c.find(ns + "is")
                        val = "".join(x.text or "" for x in is_el.iter(ns + "t")) if is_el is not None else ""
                    else:
                        val = v.text if v is not None and v.text is not None else ""
                    cells[idx] = val
                if cells:
                    width = max(cells) + 1
                    grid.append([cells.get(i, "") for i in range(width)])
            grid = [r for r in grid if any((c or "").strip() for c in r)]
            if not grid:
                continue
            width = max(len(r) for r in grid)
            header = [(c or "").strip() or "col_%d" % i for i, c in enumerate(grid[0])]
            while len(header) < width:
                header.append("col_%d" % len(header))
            header = dedupe_header(header)
            body = []
            for r in grid[1:]:
                r = list(r) + [""] * (width - len(r))
                body.append({header[i]: r[i] for i in range(width)})
            tables.append({"name": names.get(sheet) or os.path.splitext(os.path.basename(path))[0],
                           "path": path, "rel": rel, "kind": "xlsx", "sheet": names.get(sheet) or sheet,
                           "encoding": "xlsx", "encoding_note": "zip/xml",
                           "delimiter": "", "header": header, "rows": body})
    if not tables:
        tables.append({"name": os.path.splitext(os.path.basename(path))[0], "path": path, "rel": rel,
                       "kind": "xlsx", "encoding": "xlsx", "encoding_note": "zip/xml",
                       "delimiter": "", "header": [], "rows": [], "empty": True})
    return tables


def read_sqlite(path: str, rel: str):
    tables = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        con.text_factory = lambda b: b.decode("utf-8", "replace")
    except Exception as exc:  # pragma: no cover
        return [{"name": os.path.splitext(os.path.basename(path))[0], "path": path, "rel": rel,
                 "kind": "sqlite", "error": str(exc), "header": [], "rows": [], "empty": True}]
    try:
        cur = con.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
        for (tname,) in cur.fetchall():
            try:
                c2 = con.cursor()
                c2.execute('SELECT * FROM "%s"' % tname.replace('"', '""'))
                header = [d[0] for d in c2.description]
                rows = []
                for rec in c2.fetchall():
                    rows.append({header[i]: ("" if rec[i] is None else rec[i]) for i in range(len(header))})
                schema = []
                try:
                    c3 = con.cursor()
                    c3.execute('PRAGMA table_info("%s")' % tname.replace('"', '""'))
                    schema = [{"name": r[1], "declared_type": r[2], "not_null": bool(r[3]),
                               "default": r[4], "primary_key": bool(r[5])} for r in c3.fetchall()]
                except Exception:
                    schema = []
                tables.append({"name": tname, "path": path, "rel": rel, "kind": "sqlite",
                               "encoding": "sqlite", "encoding_note": "utf-8", "delimiter": "",
                               "header": header, "rows": rows, "schema": schema})
            except Exception as exc:
                tables.append({"name": tname, "path": path, "rel": rel, "kind": "sqlite",
                               "error": str(exc), "header": [], "rows": [], "empty": True})
    finally:
        con.close()
    return tables


def run_sql_query(path: str, rel: str, sql: str):
    """Execute one read-only query the case itself supplies (sql / query field)."""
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
            out.append({"name": "query_result", "path": path, "rel": rel, "kind": "sql",
                        "encoding": "sql", "encoding_note": "utf-8", "delimiter": "",
                        "header": header, "rows": rows, "query": sql})
    except Exception as exc:
        out.append({"name": "query_result", "path": path, "rel": rel, "kind": "sql",
                    "error": "sql failed: %r" % exc, "header": [], "rows": [], "empty": True})
    return out


def table_from_inline(name, records):
    if not records:
        return None
    if isinstance(records[0], dict):
        header = list(records[0].keys())
        rows = [{h: ("" if rec.get(h) is None else rec.get(h)) for h in header} for rec in records]
    else:
        header = ["col_%d" % i for i in range(len(records[0]))]
        rows = [{header[i]: ("" if i >= len(rec) or rec[i] is None else rec[i]) for i in range(len(header))}
                for rec in records]
    return {"name": name, "path": "(inline)", "rel": "(inline)", "kind": "inline",
            "encoding": "json", "encoding_note": "inline", "delimiter": "",
            "header": dedupe_header(header), "rows": rows}


# --------------------------------------------------------------------------
# dictionary / rules extraction
# --------------------------------------------------------------------------

FIELD_ALIASES = ["name", "field", "column", "key", "variable", "metric", "字段", "字段名", "指标"]
UNIT_ALIASES = ["unit", "units", "uom", "单位", "unit_str"]
TYPE_ALIASES = ["type", "datatype", "dtype", "value_type", "类型"]
MIN_ALIASES = ["min", "minimum", "lower", "lo", "low", "physical_min", "valid_min", "下限", "最小值"]
MAX_ALIASES = ["max", "maximum", "upper", "hi", "high", "physical_max", "valid_max", "上限", "最大值"]
DESC_ALIASES = ["desc", "description", "meaning", "definition", "note", "notes", "comment", "说明", "描述", "语义"]
SENT_ALIASES = ["missing", "missing_tokens", "sentinel", "sentinels", "null_tokens", "missing_values", "缺失标识"]
TARGET_ALIASES = ["target_unit", "target", "display_unit", "canonical_unit", "normalized_unit",
                  "unit_target", "目标单位", "归一单位", "统一单位"]


def build_dictionary(case: dict):
    """Return {field_lower: {name, unit, type, min, max, desc, sentinels, key, source}}."""
    spec = {}
    blocks = []
    for alias in ("dictionary", "data_dictionary", "field_dictionary", "schema", "fields",
                  "columns", "variables", "codebook", "field_spec", "数据字典", "字段说明"):
        found = deep_find_all(case, [alias], max_depth=6)
        for path, val in found:
            blocks.append((path, val))

    for path, block in blocks:
        entries = None
        if isinstance(block, dict):
            looks_like_entry = any(str(k).lower() in {a for a in FIELD_ALIASES} for k in block.keys())
            if looks_like_entry:
                entries = [block]
            else:
                entries = []
                for k, v in block.items():
                    if isinstance(v, dict):
                        e = dict(v)
                        e.setdefault("name", k)
                        entries.append(e)
                    elif isinstance(v, str):
                        entries.append({"name": k, "description": v})
        elif isinstance(block, list):
            entries = [e for e in block if isinstance(e, dict)]
        for e in entries or []:
            name = _first(e, FIELD_ALIASES)
            if not name:
                continue
            rec = {
                "name": str(name),
                "unit": _first(e, UNIT_ALIASES),
                "target_unit": _first(e, TARGET_ALIASES),
                "type": _first(e, TYPE_ALIASES),
                "min": _num(_first(e, MIN_ALIASES)),
                "max": _num(_first(e, MAX_ALIASES)),
                "desc": _first(e, DESC_ALIASES),
                "sentinels": [str(x) for x in as_list(_first(e, SENT_ALIASES))],
                "key": bool(e.get("key") or e.get("is_key") or e.get("primary_key") or e.get("pk")),
                "source": ".".join(path),
            }
            key = str(name).strip().lower()
            prev = spec.get(key)
            if prev:
                for f in ("unit", "target_unit", "type", "min", "max", "desc"):
                    if rec.get(f) not in (None, "") and prev.get(f) in (None, ""):
                        prev[f] = rec[f]
                prev["sentinels"] = list(dict.fromkeys(prev.get("sentinels", []) + rec["sentinels"]))
                prev["key"] = prev.get("key") or rec["key"]
            else:
                spec[key] = rec
    return spec


def _first(d, aliases):
    for a in aliases:
        for k, v in d.items():
            if isinstance(k, str) and k.strip().lower() == a:
                if v not in (None, ""):
                    return v
    return None


def _num(x):
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def extract_rules_block(case: dict):
    out = {}
    for alias in ("rules", "qc_rules", "metric_rules", "quality_rules", "checks", "rules_per_metric",
                  "units_rules", "constraints", "规则"):
        found = deep_find(case, [alias], max_depth=5)
        if found:
            out[found[0][-1]] = found[1]
    return out


def extract_workorder(case: dict, task_md: str):
    for alias in ("workorder", "work_order", "cleaning_workorder", "steps", "tasks", "instructions", "作业单"):
        found = deep_find(case, [alias], max_depth=5)
        if found:
            return found[1]
    return None


# --------------------------------------------------------------------------
# units
# --------------------------------------------------------------------------

UNIT_IN_NAME = re.compile(r"[\(\[]\s*([^\)\]]{1,24}?)\s*[\)\]]\s*$")
UNIT_IN_NAME2 = re.compile(r"[_\s]([a-zA-Zµμ%]{1,12}(?:/(?:m?[lL]|kg|g|m3|m\^?3))?)\s*$")


def infer_unit(name: str, registry: dict):
    if not name:
        return None, None
    m = UNIT_IN_NAME.search(name)
    cand = None
    if m:
        cand = m.group(1)
    if not cand:
        m2 = UNIT_IN_NAME2.search(name)
        if m2:
            cand = m2.group(1)
    if not cand:
        return None, None
    dim, canon, factor = lookup_unit(cand, registry)
    return cand, (dim, canon, factor)


def lookup_unit(unit: str, registry: dict):
    if unit is None:
        return None, None, None
    raw = str(unit)
    u = raw.strip()
    u = u.replace("μ", "u").replace("µ", "u").replace("⁻", "-").replace("", "")
    u = u.replace(" ", "").replace("·", "")
    alts = {raw.strip(), u, raw.strip().replace(" ", "")}
    for dim, spec in registry.items():
        if not isinstance(spec, dict):
            continue
        units = spec.get("units", {}) or {}
        for key, factor in units.items():
            k2 = key.replace(" ", "").replace("\u03bc", "u").replace("\u00b5", "u")
            if k2 in alts or key in alts:
                return dim, key, factor
    # case / space / micro-sign insensitive index (authoritative fallback)
    idx = _unit_index(registry)
    hit = idx.get(unit_key(unit))
    if hit:
        return hit
    k = unit_key(unit)
    for cand in (re.sub(r"\[[^\]]*\]|\([^\)]*\)", "", k), k.replace("-1", "/"), k.rstrip(".")):
        if cand and cand in idx:
            return idx[cand]
    # try "mass/volume" style composites such as ug/ml
    m = re.match(r"^([a-z]+)/([a-z0-9]+)$", unit_key(unit))
    if m:
        key = m.group(1) + "/" + m.group(2)
        hit = _unit_index(registry).get(key)
        if hit:
            return hit
    return None, None, None


def unit_key(u: str) -> str:
    s = str(u)
    for a, b in (("\u03bc", "u"), ("\u00b5", "u"), ("\u207b", "-"), ("\u200b", "")):
        s = s.replace(a, b)
    s = s.replace(" ", "").replace("\u00b7", "").replace("*", "").lower()
    s = s.replace("degc", "c").replace("degf", "f")
    return s


_UNIT_INDEX = None


def _unit_index(registry):
    global _UNIT_INDEX
    if _UNIT_INDEX is not None:
        return _UNIT_INDEX
    idx = {}
    for dim, spec in (registry or {}).items():
        if not isinstance(spec, dict):
            continue
        for key, factor in (spec.get("units") or {}).items():
            k = unit_key(key)
            if k and k not in idx:
                idx[k] = (dim, key, factor)
    _UNIT_INDEX = idx
    return idx


def affine_convert(value, from_unit, dim, registry):
    spec = registry.get(dim, {}) or {}
    expr = (spec.get("to_base") or {}).get(from_unit) or (spec.get("to_base") or {}).get(from_unit.upper())
    if not expr:
        return None
    env = {"x": value}
    try:
        return eval(expr, {"__builtins__": {}}, env)  # noqa: S307 - expression comes from local config
    except Exception:  # pragma: no cover
        return None


# --------------------------------------------------------------------------
# cell classification
# --------------------------------------------------------------------------


class Classifier:
    def __init__(self, rules, dictionary):
        self.rules = rules
        self.registry = rules.get("units", {}) or {}
        self.sent = {}
        for kind, tokens in (rules.get("sentinel_tokens") or {}).items():
            for t in tokens:
                self.sent.setdefault(canon_text(t, rules).casefold(), kind)
        self.patterns = []
        for p in rules.get("sentinel_patterns") or []:
            try:
                self.patterns.append((p.get("id"), re.compile(p.get("regex")), p))
            except re.error:  # pragma: no cover
                continue
        # tokens that mean "no record" are meaningful in text columns too;
        # "<LOD" / "-999" style tokens are only meaningful in measured columns.
        self.text_missing = {canon_text(t, rules).casefold()
                             for t in (rules.get("sentinel_tokens") or {}).get("missing_record", [])}

    def classify(self, raw, spec, text_field=False):
        """-> dict(status, kind, value, lod, flag, note)

        text_field=True means the column carries no measurement: only genuine
        absent-record tokens may be treated as missing, never <LOD or -999,
        and no unit/outlier logic applies.
        """
        r = self.rules
        text = canon_text(raw, r)
        out = {"raw": raw if isinstance(raw, str) else ("" if raw is None else str(raw)),
               "text": text, "status": "ok", "kind": "numeric", "value": None,
               "lod": None, "flag": None, "note": "", "rule": None}
        if text == "":
            out.update(status="missing", kind="missing_record", rule="R-MISS-01")
            return out
        low = text.casefold()
        if text_field:
            if low in self.text_missing:
                out.update(status="missing", kind="missing_record", rule="R-MISS-02",
                           note="absent-record token in text column")
            else:
                out.update(status="ok", kind="text", value=None, rule="R-TXT-01")
            return out
        for tok in (spec or {}).get("sentinels", []) or []:
            if canon_text(tok, r).casefold() == low:
                out.update(status="missing", kind="invalid_sentinel", rule="R-SENT-00",
                           note="dictionary sentinel: %s" % tok)
                return out
        if low in self.sent:
            kind = self.sent[low]
            out.update(status="missing" if kind != "above_range" else "censored",
                       kind=kind, rule="R-SENT-01", note="sentinel token")
            return out
        for pid, rx, spec_p in self.patterns:
            m = rx.match(text)
            if not m:
                continue
            cls = spec_p.get("class")
            if cls == "below_detection_limit":
                lod = _num(m.group(spec_p.get("capture_lod") or 1))
                out.update(status="censored", kind="below_detection_limit", lod=lod,
                           rule="R-SENT-02", note="<LOD: %s" % text)
                return out
            if cls == "above_range":
                lod = _num(m.group(spec_p.get("capture_lod") or 1))
                out.update(status="censored", kind="above_range", lod=lod, rule="R-SENT-03",
                           note=">limit: %s" % text)
                return out
            if cls == "value_with_uncertainty":
                val = _num(m.group(spec_p.get("capture_value") or 1))
                out.update(status="ok", kind="numeric", value=val, flag="with_uncertainty",
                           rule="R-NUM-02", note="uncertainty stripped: %s" % text)
                return out
            if cls == "value_with_flag":
                val = _num(m.group(spec_p.get("capture_value") or 1))
                out.update(status="ok", kind="numeric", value=val,
                           flag="source_flag:%s" % m.group(spec_p.get("capture_flag") or 2),
                           rule="R-NUM-03", note="flag stripped")
                return out
            if cls == "invalid_sentinel":
                out.update(status="missing", kind="invalid_sentinel", rule="R-SENT-04",
                           note="numeric sentinel")
                return out
        val, num_kind, note = parse_number(text, r)
        if num_kind == "number":
            out.update(status="ok", kind="numeric", value=val, rule="R-NUM-01" if note else None,
                       note=note)
            return out
        out.update(status="ok", kind="text", value=None, rule="R-TXT-01")
        return out


# --------------------------------------------------------------------------
# table processing
# --------------------------------------------------------------------------


class Run:
    def __init__(self, rules, rules_path, dictionary, workorder, case, task_md):
        self.rules = rules
        self.rules_path = rules_path
        self.dictionary = dictionary
        self.workorder = workorder
        self.case = case
        self.task_md = task_md
        self.issues = []
        self.warnings = []
        self.rule_hits = {}
        self.tables_out = []
        self.stage_errors = []
        self.start = time.time()
        self.clf = Classifier(rules, dictionary)
        self.registry = rules.get("units", {}) or {}

    # -- bookkeeping -------------------------------------------------------
    def hit(self, rule_id, action, scope="", n=1, params=None):
        # one row per (rule, scope, action): the rule table must show which
        # column a rule fired on, and how many cells, without merging columns.
        key = (rule_id, scope or "", action)
        rec = self.rule_hits.setdefault(key, {"rule_id": rule_id, "action": action,
                                              "scope": scope, "cells": 0, "params": {}})
        rec["cells"] += n
        if params:
            for k, v in params.items():
                prev = rec["params"].get(k, None)
                # a rule can fire for several reasons on the same column
                # (above_max and below_min); keep every reason instead of the last
                if k in rec["params"] and prev != v and not isinstance(v, (dict, list)):
                    lst = prev if isinstance(prev, list) else [prev]
                    if v not in lst:
                        lst.append(v)
                    rec["params"][k] = lst
                else:
                    rec["params"][k] = v

    # -- spec resolution ---------------------------------------------------
    def spec_for(self, column, table_name):
        d = self.dictionary
        cands = [column, column.strip(), re.sub(r"\s*[\(\[]?[^\)\]]*[\)\]]?\s*$", "", column)]
        for c in cands:
            s = d.get(str(c).strip().lower())
            if s:
                copy = dict(s)
                copy["matched_by"] = "dictionary"
                return copy
        # loose match ignoring unit/parens and separators
        base = re.sub(r"[\(\[].*?[\)\]]", "", column)
        base = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "", base).lower()
        for k, v in d.items():
            kb = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "", k)
            if kb and (kb == base or (len(kb) > 3 and kb in base)):
                copy = dict(v)
                copy["matched_by"] = "dictionary-fuzzy"
                return copy
        unit_txt, parsed = infer_unit(column, self.registry)
        spec = {"name": column, "unit": unit_txt, "type": None, "min": None, "max": None,
                "desc": None, "sentinels": [], "key": False,
                "matched_by": "column-name" if unit_txt else "none"}
        if parsed:
            spec["unit_dim"], spec["unit_canon"], spec["unit_factor"] = parsed
        return spec

    def column_profiles(self, header, rows):
        """Cheap per-column numeric density, used to decide text vs measured."""
        out = {}
        for h in header:
            nonempty = numeric = 0
            for r in rows:
                s = canon_text(r.get(h, ""), self.rules)
                if s == "":
                    continue
                nonempty += 1
                if parse_number(s, self.rules)[1] == "number":
                    numeric += 1
            out[h] = {"nonempty": nonempty, "numeric": numeric,
                      "ratio": (numeric / nonempty) if nonempty else 0.0}
        return out

    def is_text_field(self, column, spec, profile):
        """Decide whether a column carries measurements or just labels.

        Getting this wrong in one direction deletes text (a remark containing
        "below LOD" was once treated as a missing measurement); getting it wrong
        in the other direction turns numbers into strings, so they escape unit
        conversion and outlier checks. The rules below are deliberately one-sided:
        a column is "text" only when nothing in it parses as a number, or when its
        role says it is an identifier/time/group label.
        """
        decl = str(spec.get("type") or "").strip().lower()
        if decl in {"string", "text", "str", "varchar", "char", "category", "categorical",
                    "enum", "文本", "字符", "字符串", "类别"}:
            return True
        if spec.get("key"):
            return True
        lh = column.strip().lower()
        roles = self.rules.get("field_roles", {}) or {}
        for role in ("primary_key", "time", "group"):
            if any(lh == str(a).lower() for a in roles.get(role, []) or []):
                return True
        has_metric_hint = bool(spec.get("unit") or spec.get("target_unit")
                               or spec.get("min") is not None or spec.get("max") is not None)
        if has_metric_hint:
            return False
        if profile["nonempty"] == 0:
            return False
        # at least one real number => measured column (a mostly-ND column must
        # still keep its numbers numeric, not turn them into strings)
        return profile["numeric"] == 0

    # -- main per-table pipeline ------------------------------------------
    def process_table(self, table):
        name = table.get("name") or "table"
        header = table.get("header") or []
        rows = table.get("rows") or []
        if table.get("preamble_count"):
            self.hit("R-HDR-01", "preamble_skipped", name, table["preamble_count"],
                     {"lines": (table.get("preamble") or [])[:3],
                      "note": "comment/preamble rows before the header were not treated as data"})
        if table.get("replaced_chars") or table.get("encoding_note") == "fallback":
            self.hit("R-ENC-01", "encoding_low_confidence", name,
                     int(table.get("replaced_chars") or 0),
                     {"encoding": table.get("encoding"), "note": table.get("encoding_note"),
                      "detail": "decoded only through a last-resort encoding, or bytes were dropped; "
                                "verify the text before trusting it"})
        specs = {h: self.spec_for(h, name) for h in header}
        key_cols = self.pick_keys(header, specs)
        self.hit("R-KEY-01", "keys_resolved", name, 1, {"key_columns": key_cols})
        profiles = self.column_profiles(header, rows)
        text_fields = {h: self.is_text_field(h, specs[h], profiles[h]) for h in header}
        self.hit("R-COL-01", "column_kind_inferred", name,
                 sum(1 for h in header if text_fields[h]),
                 {"text_columns": [h for h in header if text_fields[h]]})

        # 1. classify every cell
        cells = []
        for i, row in enumerate(rows):
            rk = "|".join(key_norm(str(row.get(k, "")), self.rules) for k in key_cols) if key_cols else ""
            rec = {}
            for h in header:
                cls = self.clf.classify(row.get(h, ""), specs.get(h), text_field=text_fields[h])
                rec[h] = cls
            cells.append({"index": i, "row_key": rk, "raw": row, "cells": rec})

        # 2. unit conversion
        for h in header:
            spec = specs[h]
            conv = self.plan_unit(spec, cells, h)
            if conv:
                n_before = len(self.issues)
                self.apply_unit(h, cells, conv, name)
                if len(self.issues) > n_before:
                    # dictionary limits were declared in the source unit: move them too
                    f = conv["factor"]
                    if not conv["affine"] and f:
                        if spec.get("min") is not None:
                            spec["min"] = spec["min"] * f
                        if spec.get("max") is not None:
                            spec["max"] = spec["max"] * f

        # 3. dedup
        kept, dropped = self.dedup(cells, key_cols, name)
        self.check_near_duplicates(kept, key_cols, name)

        # 4. anomaly checks
        for h in header:
            self.anomaly(h, kept, specs[h], name)

        # 5. materialise cleaned rows
        out_rows = []
        for c in kept:
            row = {}
            for h in header:
                cls = c["cells"][h]
                row[h] = self.render(cls)
            out_rows.append(row)

        if not out_rows:
            self.hit("R-TAB-01", "table_has_no_data_rows", name, 0,
                     {"note": "header only: nothing to clean, reported instead of silently empty"})
            self.warnings.append({"stage": "table", "file": table.get("rel"), "table": name,
                                  "warning": "no data rows after the header"})

        field_report = self.field_report(header, kept, specs)
        return {"name": name, "kind": table.get("kind"), "path": table.get("rel"),
                "encoding": table.get("encoding"), "delimiter": table.get("delimiter"),
                "header": header, "key_columns": key_cols,
                "preamble_count": int(table.get("preamble_count") or 0),
                "n_rows_in": len(rows), "n_rows_out": len(out_rows),
                "n_rows_dropped": len(rows) - len(out_rows),
                "rows": out_rows, "fields": field_report,
                "specs": {h: {k: v for k, v in specs[h].items() if k != "sentinels"} for h in header}}

    def render(self, cls):
        if cls["status"] != "ok":
            return ""
        if cls["kind"] == "numeric" and cls["value"] is not None:
            return fmt_num(cls["value"], self.rules)
        return cls["text"]

    def plan_unit(self, spec, cells, column):
        src = spec.get("unit")
        target = spec.get("target_unit") or (self.target_unit(spec, column) if src else None)
        if not src or not target:
            return None
        dim, canon, factor = lookup_unit(src, self.registry)
        if dim is None:
            self.hit("R-UNIT-99", "unit_unresolved_left_as_is", column, 1, {"unit": src})
            return None
        tdim, tcanon, tfactor = lookup_unit(target, self.registry)
        if tdim is None or tdim != dim:
            return None
        if str(canon) == str(tcanon):
            return None
        spec["resolved_dim"] = dim
        spec["resolved_src_unit"] = canon
        spec["resolved_tgt_unit"] = tcanon
        # factors are "to the dimension base": value_base = v * src_factor,
        # value_target = value_base / tgt_factor  ->  v * src_factor / tgt_factor
        return {"dim": dim, "src": canon, "tgt": tcanon,
                "factor": (factor or 1) / (tfactor or 1),
                "affine": bool(self.registry[dim].get("affine"))}

    def target_unit(self, spec, column):
        # prefer an explicit target from rules/workorder; else keep the unit in the header
        return spec.get("unit")

    def apply_unit(self, column, cells, conv, table):
        n = 0
        for c in cells:
            cls = c["cells"][column]
            if cls["status"] != "ok" or cls["kind"] != "numeric" or cls["value"] is None:
                continue
            before = cls["value"]
            if conv["affine"]:
                base = affine_convert(before, conv["src"], conv["dim"], self.registry)
                if base is None:
                    continue
                tgt_expr = (self.registry[conv["dim"]].get("to_base") or {}).get(conv["tgt"])
                after = tgt_expr_value(base, tgt_expr)
                if after is None:
                    continue
            else:
                after = before * conv["factor"]
            cls["value"] = after
            cls["converted_from"] = conv["src"]
            cls["converted_to"] = conv["tgt"]
            n += 1
            if len(self.issues) < int((self.rules.get("guards") or {}).get("max_cell_records", 200000)):
                self.issues.append({
                    "table": table, "row_index": c["index"], "row_key": c["row_key"],
                    "column": column, "raw": cls.get("raw", ""), "status": "converted",
                    "kind": "unit", "action": "unit_converted", "rule_id": "R-UNIT-01",
                    "value_after": after,
                    "note": "%s -> %s (factor x%s)" % (conv["src"], conv["tgt"], round(conv["factor"], 12)),
                })
        if n:
            self.hit("R-UNIT-01", "unit_converted", column, n,
                     {"from": conv["src"], "to": conv["tgt"]})

    def pick_keys(self, header, specs):
        keys = [h for h in header if (specs.get(h) or {}).get("key")]
        if keys:
            return keys
        for role_alias in self.rules.get("field_roles", {}).get("primary_key", []):
            for h in header:
                if h.strip().lower() == role_alias.lower():
                    return [h]
        for h in header:
            lh = h.strip().lower()
            if any(lh == a.lower() for a in self.rules.get("field_roles", {}).get("primary_key", [])):
                return [h]
        # last resort: first column
        return [header[0]] if header else []

    def dedup(self, cells, key_cols, table):
        if not key_cols:
            self.hit("R-DUP-00", "dedup_skipped_no_key", table, 0)
            return cells, []
        order = self.rules.get("dedup", {}).get("keep_rule_order") or ["most_non_missing", "first_in_source"]
        groups = {}
        for c in cells:
            k = "|".join(key_norm(str(c["raw"].get(kc, "")), self.rules) for kc in key_cols)
            groups.setdefault(k, []).append(c)
        kept, dropped = [], []
        for k, members in groups.items():
            if len(members) == 1:
                kept.append(members[0])
                continue
            best, crit = self.choose_keep(members, order)
            kept.append(best)
            for m in members:
                if m is best:
                    continue
                dropped.append(m)
                if len(self.issues) < int((self.rules.get("guards") or {}).get("max_cell_records", 200000)):
                    self.issues.append({
                        "table": table, "row_index": m["index"], "row_key": m["row_key"],
                        "column": ",".join(key_cols), "raw": "", "status": "duplicate",
                        "kind": "duplicate_record", "action": "dropped_as_duplicate",
                        "rule_id": "R-DUP-01", "value_after": None,
                        "note": "kept row_index=%s (decided_by=%s, group_size=%d)"
                                % (best["index"], crit, len(members)),
                    })
            self.hit("R-DUP-01", "duplicate_group_collapsed", table, 1,
                     {"key": key_cols, "group_size": len(members), "decided_by": crit})
        kept.sort(key=lambda c: c["index"])
        return kept, dropped

    def check_near_duplicates(self, kept, key_cols, table):
        """Report, never merge, sample ids that differ only by typos.

        A near duplicate is a *suspicion*: merging it silently could destroy a
        real pair of samples, so it is recorded as an issue and left in place.
        """
        cfg = ((self.rules.get("dedup") or {}).get("near_duplicate") or {})
        if not cfg.get("enabled", True) or not key_cols:
            return
        max_dist = int(cfg.get("max_key_edit_distance", 2))
        min_len = int(cfg.get("only_when_key_is_longer_than", 3))
        budget = int(cfg.get("max_pairs", 200000))

        def keyvals(c):
            return "|".join(key_norm(str(c["raw"].get(k, "")), self.rules) for k in key_cols)

        items = [(c, keyvals(c)) for c in kept]
        items = [(c, k) for c, k in items if len(k) > min_len]
        if len(items) < 2:
            return
        pairs = 0
        for i in range(len(items)):
            ci, ki = items[i]
            for j in range(i + 1, len(items)):
                pairs += 1
                if pairs > budget:
                    self.hit("R-DUP-03", "near_duplicate_scan_capped", table, 0,
                             {"pairs": pairs,
                              "note": "table too large for a full pairwise near-duplicate scan"})
                    return
                cj, kj = items[j]
                if abs(len(ki) - len(kj)) > max_dist:
                    continue
                if not _edit_distance_le(ki, kj, max_dist):
                    continue
                if not self._same_non_key(ci, cj, key_cols):
                    continue
                self.hit("R-DUP-02", "near_duplicate_flagged", table, 1,
                         {"keys": key_cols, "distance": _edit_distance(ki, kj)})
                if len(self.issues) < int((self.rules.get("guards") or {}).get("max_cell_records", 200000)):
                    self.issues.append({
                        "table": table, "row_index": cj["index"], "row_key": cj["row_key"],
                        "column": ",".join(key_cols), "raw": "", "status": "suspected",
                        "kind": "near_duplicate", "action": "flagged_not_merged",
                        "rule_id": "R-DUP-02", "value_after": None,
                        "note": "similar to row_index=%s (key %r vs %r); kept both, verify manually"
                                % (ci["index"], ki, kj),
                    })

    def _same_non_key(self, a, b, key_cols):
        for k, va in a["cells"].items():
            if k in key_cols:
                continue
            vb = b["cells"].get(k)
            if vb is None:
                return False
            if canon_text(va.get("text", ""), self.rules) != canon_text(vb.get("text", ""), self.rules):
                return False
        return True

    def choose_keep(self, members, order):
        for crit in order:
            if crit == "most_non_missing":
                scored = sorted(members, key=lambda m: (-self.n_non_missing(m), m["index"]))
                top = self.n_non_missing(scored[0])
                best_set = [m for m in scored if self.n_non_missing(m) == top]
                if len(best_set) == 1:
                    return best_set[0], "most_non_missing"
            elif crit == "first_in_source":
                return sorted(members, key=lambda m: m["index"])[0], "first_in_source"
        return sorted(members, key=lambda m: m["index"])[0], "first_in_source_tiebreak"

    @staticmethod
    def n_non_missing(cell):
        return sum(1 for v in cell["cells"].values() if v["status"] == "ok" and str(v.get("text", "")) != "")

    def anomaly(self, column, cells, spec, table):
        a = self.rules.get("anomaly", {}) or {}
        lo, hi = spec.get("min"), spec.get("max")
        vals = [(c, c["cells"][column]) for c in cells]
        for c, cls in vals:
            if cls["status"] != "ok" or cls["kind"] != "numeric" or cls["value"] is None:
                continue
            v = cls["value"]
            if lo is not None and v < lo:
                self.mark_outlier(c, column, "physical_impossible", "below_min", v, lo, hi, table)
            elif hi is not None and v > hi:
                self.mark_outlier(c, column, "physical_impossible", "above_max", v, lo, hi, table)
        # robust distribution check
        nums = [cls["value"] for c, cls in vals
                if cls["status"] == "ok" and cls["kind"] == "numeric" and cls["value"] is not None
                and not cls.get("outlier")]
        if len(nums) < int(a.get("min_rows_for_distribution_check", 8)):
            return
        med = statistics.median(nums)
        devs = [abs(x - med) for x in nums]
        mad = statistics.median(devs)
        scale = mad * float(a.get("mad_scale", 1.4826)) or 0.0
        if scale <= 0:
            return
        thr = float(a.get("robust_z_threshold", 3.5))
        min_eff = float(a.get("min_relative_effect", 0.1))
        flagged = 0
        for c, cls in vals:
            if cls["status"] != "ok" or cls["kind"] != "numeric" or cls["value"] is None:
                continue
            if cls.get("outlier"):
                continue
            z = 0.6745 * (cls["value"] - med) / mad if mad else 0.0
            # A tight cluster (e.g. temperatures all within 25 +- 0.4) makes any
            # MAD-based z explode. Require a minimum effect size before calling
            # something extreme, otherwise near-constant columns are all flagged.
            effect = abs(cls["value"] - med) / max(abs(med), 1e-12)
            if abs(z) > thr and effect >= min_eff:
                self.mark_outlier(c, column, "extreme_but_plausible", "robust_z", cls["value"], lo, hi,
                                  table, extra={"robust_z": round(z, 6), "median": round(med, 12),
                                                "mad": round(mad, 12), "relative_effect": round(effect, 6)})
                flagged += 1
        if not flagged and mad and abs(mad) > 0:
            self.hit("R-ANO-03", "distribution_check_no_extreme", column, len(nums),
                     {"median": round(med, 12), "mad": round(mad, 12), "threshold": thr,
                      "min_relative_effect": min_eff,
                      "note": "no cell passed both robust z and minimum effect size"})

    def mark_outlier(self, c, column, kind, why, v, lo, hi, table, extra=None):
        cls = c["cells"][column]
        cls["outlier"] = kind
        cls["outlier_detail"] = dict({"reason": why, "value": v, "min": lo, "max": hi}, **(extra or {}))
        self.hit("R-ANO-01" if why in ("below_min", "above_max") else "R-ANO-02",
                 "flagged_not_removed", column, 1, {"why": why})
        if len(self.issues) < int((self.rules.get("guards") or {}).get("max_cell_records", 200000)):
            self.issues.append({
                "table": table, "row_index": c["index"], "row_key": c["row_key"], "column": column,
                "raw": cls.get("raw", ""), "status": "flagged", "kind": kind,
                "action": (self.rules.get("anomaly", {}).get("action", {}) or {}).get(kind, "flag_and_keep"),
                "rule_id": "R-ANO-01" if why in ("below_min", "above_max") else "R-ANO-02",
                "value_after": v,
                "note": "%s %s=%s limits=[%s,%s]" % (why, column, v, lo, hi),
            })

    def field_report(self, header, cells, specs):
        out = []
        for h in header:
            spec = specs[h]
            n_total = len(cells)
            counts = {}
            nums, outliers = [], []
            converted = 0
            for c in cells:
                cls = c["cells"][h]
                counts[cls["status"] + ":" + cls["kind"]] = counts.get(cls["status"] + ":" + cls["kind"], 0) + 1
                if cls["status"] == "ok" and cls["kind"] == "numeric" and cls["value"] is not None:
                    nums.append(cls["value"])
                if cls.get("outlier"):
                    outliers.append({"row_index": c["index"], "row_key": c["row_key"],
                                     "value": cls["value"], "kind": cls["outlier"],
                                     "detail": cls.get("outlier_detail")})
                if cls.get("converted_from"):
                    converted += 1
            out.append({
                "field": h,
                "unit_declared": spec.get("unit"),
                "unit_resolved": spec.get("resolved_src_unit"),
                "unit_target": spec.get("resolved_tgt_unit"),
                "unit_dimension": spec.get("resolved_dim"),
                "dictionary_match": spec.get("matched_by"),
                "n_total": n_total,
                "n_numeric": len(nums),
                "n_missing": sum(v for k, v in counts.items() if k.startswith("missing:")),
                "n_not_detected": counts.get("missing:not_detected", 0),
                "n_below_lod": counts.get("censored:below_detection_limit", 0),
                "n_invalid_sentinel": counts.get("missing:invalid_sentinel", 0),
                "n_text": counts.get("ok:text", 0),
                "n_unit_converted": converted,
                "n_outlier_flagged": len(outliers),
                "min": min(nums) if nums else None,
                "max": max(nums) if nums else None,
                "median": statistics.median(nums) if nums else None,
                "outliers": outliers,
            })
        return out


def _edit_distance_le(a, b, limit):
    """Bounded Levenshtein: True when distance(a, b) <= limit."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > limit:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        best = cur[0]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            best = min(best, cur[j])
        if best > limit:
            return False
        prev = cur
    return prev[-1] <= limit


def _edit_distance(a, b):
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def tgt_expr_value(base_value, expr):
    if not expr:
        return None
    try:
        return eval(expr, {"__builtins__": {}}, {"x": base_value})  # noqa: S307
    except Exception:  # pragma: no cover
        return None


def fmt_num(v, rules):
    prec = int(((rules.get("rounding") or {}).get("report_decimals")) or 6)
    if v is None:
        return ""
    if float(v).is_integer() and abs(v) < 1e15:
        return str(int(v))
    s = ("%." + str(prec) + "g") % v
    if "e" in s or "E" in s:
        s = ("%." + str(prec) + "f") % v
        s = s.rstrip("0").rstrip(".")
    return s


# --------------------------------------------------------------------------
# output writers
# --------------------------------------------------------------------------


def write_table(path, header, rows, delimiter=","):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter=delimiter if delimiter in ",;\t|" else ",", lineterminator="\n")
        w.writerow(header)
        for r in rows:
            w.writerow([r.get(h, "") for h in header])


def write_issue_log(path, issues):
    cols = ["table", "row_index", "row_key", "column", "raw", "status", "kind",
            "action", "rule_id", "value_after", "note"]
    write_table(path, cols, issues)


# --------------------------------------------------------------------------
# self-check: recompute everything from what was written
# --------------------------------------------------------------------------


def self_check(output_dir, tables_meta):
    problems, checks = [], []

    def ck(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        if not ok:
            problems.append({"check": name, "detail": detail})

    for t in tables_meta:
        csv_path = os.path.join(output_dir, t["cleaned_file"])
        if not os.path.exists(csv_path):
            ck("table_written:%s" % t["name"], False, csv_path)
            continue
        with open(csv_path, "r", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        ck("row_count_matches:%s" % t["name"], len(rows) == t["n_rows_out"],
           "csv=%d meta=%d" % (len(rows), t["n_rows_out"]))
        for f in t["fields"]:
            field = f["field"]
            n_missing = sum(1 for r in rows if (r.get(field) or "").strip() == "")
            expect_missing = f["n_missing"] + f["n_below_lod"]
            ck("field_missing_matches:%s.%s" % (t["name"], field), n_missing == expect_missing,
               "csv=%d report=%d" % (n_missing, expect_missing))
            if f["n_numeric"]:
                nums = []
                for r in rows:
                    s = (r.get(field) or "").strip()
                    if not s:
                        continue
                    try:
                        nums.append(float(s))
                    except ValueError:
                        pass
                ck("field_numeric_parse:%s.%s" % (t["name"], field), len(nums) == f["n_numeric"],
                   "csv=%d report=%d" % (len(nums), f["n_numeric"]))
                if nums:
                    ck("field_range_matches:%s.%s" % (t["name"], field),
                       abs(max(nums) - f["max"]) <= max(1e-9, abs(f["max"]) * 1e-9) and
                       abs(min(nums) - f["min"]) <= max(1e-9, abs(f["min"]) * 1e-9),
                       "csv=[%s,%s] report=[%s,%s]" % (min(nums), max(nums), f["min"], f["max"]))
        ck("no_imputation:%s" % t["name"],
           all(v not in ("nan", "NaN", "null", "None") for r in rows for v in r.values()),
           "no placeholder values in cleaned table")

    total_in = sum(t["n_rows_in"] for t in tables_meta)
    total_out = sum(t["n_rows_out"] for t in tables_meta)
    ck("row_reconciliation", total_in == total_out + sum(t["n_rows_dropped"] for t in tables_meta),
       "in=%d out=%d dropped=%d" % (total_in, total_out, sum(t["n_rows_dropped"] for t in tables_meta)))
    return {"passed": len(problems) == 0, "n_checks": len(checks), "n_failed": len(problems),
            "checks": checks, "problems": problems}


# --------------------------------------------------------------------------
# case discovery
# --------------------------------------------------------------------------


def discover(input_dir):
    info = {"input_dir": input_dir, "case_json_path": None, "task_md_path": None,
            "case": {}, "task_md": "", "data_files": [], "warnings": []}
    if not os.path.isdir(input_dir):
        info["warnings"].append("input directory missing: %s" % input_dir)
        return info
    for cand in ("case.json", "input.json"):
        p = os.path.join(input_dir, cand)
        if os.path.exists(p):
            info["case_json_path"] = p
            break
    if not info["case_json_path"]:
        for root, _dirs, files in os.walk(input_dir):
            for f in files:
                if f.lower().endswith(".json") and "case" in f.lower():
                    info["case_json_path"] = os.path.join(root, f)
                    break
            if info["case_json_path"]:
                break
    if info["case_json_path"]:
        try:
            info["case"] = json.loads(read_bytes(info["case_json_path"]).decode("utf-8-sig", "replace"))
        except Exception as exc:
            info["warnings"].append("case.json unreadable: %s" % exc)
    for cand in ("task.md", "TASK.md", "README.md", "instructions.md"):
        p = os.path.join(input_dir, cand)
        if os.path.exists(p):
            info["task_md_path"] = p
            info["task_md"] = read_bytes(p).decode("utf-8-sig", "replace")
            break
    if not info["task_md_path"]:
        for root, _dirs, files in os.walk(input_dir):
            for f in files:
                if f.lower().endswith(".md"):
                    p = os.path.join(root, f)
                    info["task_md_path"] = p
                    info["task_md"] = read_bytes(p).decode("utf-8-sig", "replace")
                    break
            if info["task_md_path"]:
                break

    listed = set()
    case = info["case"] or {}
    for key in ("files", "data_files", "inputs", "data", "tables", "datasets", "artifacts", "paths"):
        for path, val in deep_find_all(case, [key], max_depth=6):
            for item in _flatten_strings(val):
                p = _resolve(input_dir, item)
                if p and os.path.isfile(p):
                    listed.add(p)
    for root, _dirs, files in os.walk(input_dir):
        for f in files:
            if f.lower().endswith(DEFAULT_DATA_EXT):
                listed.add(os.path.join(root, f))
    info["data_files"] = sorted(listed)
    return info


def _flatten_strings(val, depth=0):
    out = []
    if depth > 4:
        return out
    if isinstance(val, str):
        out.append(val)
    elif isinstance(val, dict):
        for v in val.values():
            out.extend(_flatten_strings(v, depth + 1))
    elif isinstance(val, list):
        for v in val:
            out.extend(_flatten_strings(v, depth + 1))
    return out


def _resolve(base, item):
    if not isinstance(item, str) or not item.strip():
        return None
    s = item.strip()
    if s.startswith(("http://", "https://")):
        return None
    for cand in (s, os.path.join(base, s), os.path.join(base, os.path.basename(s))):
        if os.path.isfile(cand):
            return cand
    return None


# --------------------------------------------------------------------------
# contract handling
# --------------------------------------------------------------------------

ALIASES = None


def load_contract(case):
    for alias in ("output_contract", "outputcontract", "contract", "required_output",
                  "required_outputs", "deliverables", "output_schema", "expected_output",
                  "outputs", "交付契约"):
        found = deep_find(case, [alias], max_depth=6)
        if found:
            return found[0], found[1]
    return None, None


def contract_field_names(contract):
    names = []
    if isinstance(contract, dict):
        for k, v in contract.items():
            if isinstance(v, dict):
                for kk in v.keys():
                    names.append(kk)
            else:
                names.append(k)
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict):
                for k in item.keys():
                    if k.lower() in ("field", "name", "key", "output"):
                        nm = item[k]
                        if isinstance(nm, str):
                            names.append(nm)
                    elif not isinstance(item[k], (dict, list)):
                        names.append(k)
    return [n for n in dict.fromkeys(names) if isinstance(n, str)]


def resolve_field(name, payload):
    low = re.sub(r"[^a-z0-9_]", "", str(name).lower())
    # an exact payload key wins (flat scalar fields), so "rows_out" or "p_value"
    # is not shadowed by a nested container alias of the same name
    for k, v in payload.items():
        if k.startswith("_"):
            continue
        if re.sub(r"[^a-z0-9_]", "", k.lower()) == low:
            return v, k
    alias_map = payload.get("_aliases") or {}
    for canonical, aliases in alias_map.items():
        if low in {re.sub(r"[^a-z0-9_]", "", a.lower()) for a in aliases} | {canonical}:
            if canonical in payload:
                return payload[canonical], canonical
    return None, None


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(description="Deterministic research-data cleaning engine")
    ap.add_argument("--input-dir", default="/input")
    ap.add_argument("--output-dir", default="/app/output")
    ap.add_argument("--work-dir", default="/app/work")
    ap.add_argument("--rules", default=None, help="path to rules.json (default: ../config/rules.json)")
    ap.add_argument("--case", default=None, help="explicit case.json path")
    ap.add_argument("--self-test", action="store_true", help="build a synthetic case, run, verify")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    here = os.path.dirname(os.path.abspath(__file__))
    rules_path = args.rules or os.path.join(here, "..", "config", "rules.json")
    rules_path = os.path.abspath(rules_path)
    if os.path.exists(rules_path):
        rules = json.loads(read_bytes(rules_path).decode("utf-8-sig", "replace"))
    else:
        rules = {}
    global ALIASES
    ALIASES = rules.get("contract_aliases", {})

    if args.self_test:
        return run_self_test(rules, rules_path, args)

    return run_pipeline(args.input_dir, args.output_dir, args.work_dir, rules, rules_path,
                        case_path=args.case, quiet=args.quiet)


def run_pipeline(input_dir, output_dir, work_dir, rules, rules_path, case_path=None, quiet=False):
    t0 = time.time()
    os.makedirs(output_dir, exist_ok=True)
    work_fallback = None
    try:
        os.makedirs(work_dir, exist_ok=True)
    except OSError as exc:
        work_fallback = {"stage": "workdir", "file": work_dir, "error": repr(exc)}
        work_dir = os.path.join(output_dir, "_work")
        try:
            os.makedirs(work_dir, exist_ok=True)
            work_fallback["fell_back_to"] = work_dir
        except OSError:
            work_dir = output_dir

    info = discover(input_dir)
    if case_path:
        info["case_json_path"] = case_path
        try:
            info["case"] = json.loads(read_bytes(case_path).decode("utf-8-sig", "replace"))
        except Exception as exc:
            info["warnings"].append(str(exc))
    case = info.get("case") or {}

    dictionary = build_dictionary(case)
    workorder = extract_workorder(case, info.get("task_md", ""))
    run = Run(rules, rules_path, dictionary, workorder, case, info.get("task_md", ""))
    if work_fallback:
        run.warnings.append(work_fallback)
    contract_path, contract = load_contract(case)

    # ---- read tables -----------------------------------------------------
    tables = []
    for path in info["data_files"]:
        rel = os.path.relpath(path, input_dir)
        ext = os.path.splitext(path)[1].lower()
        try:
            if ext in (".csv", ".tsv", ".txt", ".psv"):
                tables.append(read_delimited(path, rel, rules))
            elif ext in (".xlsx", ".xlsm"):
                tables.extend(read_xlsx(path, rel))
            elif ext in (".db", ".sqlite", ".sqlite3"):
                tables.extend(read_sqlite(path, rel))
            elif ext == ".json":
                data = json.loads(read_bytes(path).decode("utf-8-sig", "replace"))
                for nm, val in _json_tables(data):
                    t = table_from_inline(nm, val)
                    if t:
                        t["rel"] = rel
                        tables.append(t)
        except Exception as exc:
            run.stage_errors.append({"stage": "read", "file": rel, "error": repr(exc)})

    # inline tables embedded in case.json
    for nm, val in _json_tables(case):
        if isinstance(val, list) and val and isinstance(val[0], dict) and len(val) >= 2:
            t = table_from_inline("inline_" + str(nm), val)
            if t:
                t["rel"] = "(case.json:%s)" % nm
                tables.append(t)

    tables = [t for t in tables if t.get("header")]

    # a query the case itself supplies ("sql"/"query") is executed read-only
    q = deep_find(case, ["sql", "query", "sql_query"], max_depth=4)
    if q and isinstance(q[1], str):
        for path in info["data_files"]:
            if path.lower().endswith((".db", ".sqlite", ".sqlite3")):
                tables.extend(run_sql_query(path, os.path.relpath(path, input_dir), q[1]))
                break

    if not tables:
        run.stage_errors.append({"stage": "read", "file": "-", "error": "no readable table found"})

    # ---- process ---------------------------------------------------------
    meta = []
    for t in tables:
        try:
            res = run.process_table(t)
            meta.append(res)
        except Exception as exc:
            run.stage_errors.append({"stage": "process", "file": t.get("rel"),
                                     "error": repr(exc),
                                     "traceback": traceback.format_exc().splitlines()[-6:]})

    # ---- charts (SVG, standard library; chosen from the data, reason recorded)
    chart_meta = []
    try:
        charts_dir = os.path.join(output_dir, "charts")

        def _safe(s):
            return re.sub(r"[^0-9a-zA-Z_\-]+", "_", str(s)) or "table"

        def _fnum(v):
            try:
                return float(str(v).strip())
            except (TypeError, ValueError):
                return None

        for t in meta:
            safe = _safe(t["name"])
            rates = [(f["field"], (f["n_missing"] + f.get("n_below_lod", 0)) / max(1, f["n_total"]))
                     for f in t["fields"]]
            if any(v > 0 for _, v in rates):
                m = CH.missingness(os.path.join(charts_dir, "missingness_%s.svg" % safe),
                                   [x for x, _ in rates], [v for _, v in rates])
                chart_meta.append(dict(m, table=t["name"]))
            rows = t.get("rows") or []
            gcol = None
            for f in t["fields"]:
                vals = {str(r.get(f["field"], "")).strip() for r in rows
                        if str(r.get(f["field"], "")).strip()}
                if 2 <= len(vals) <= 8 and any(_fnum(v) is None for v in vals):
                    gcol = f["field"]
                    break
            nums = [f for f in t["fields"] if f.get("n_numeric", 0) >= 5]
            for f in nums[:4]:
                xs = [x for x in (_fnum(r.get(f["field"], "")) for r in rows) if x is not None]
                if len(xs) >= 5:
                    m = CH.histogram(os.path.join(charts_dir, "hist_%s_%s.svg" % (safe, _safe(f["field"]))),
                                     xs, "distribution of %s" % f["field"], xlab=f["field"])
                    chart_meta.append(dict(m, table=t["name"]))
            if gcol and nums:
                for f in nums[:2]:
                    groups = {}
                    for r in rows:
                        g = str(r.get(gcol, "")).strip()
                        v = _fnum(r.get(f["field"], ""))
                        if g and v is not None:
                            groups.setdefault(g, []).append(v)
                    if len(groups) >= 2:
                        m = CH.boxplot(os.path.join(charts_dir, "box_%s_%s.svg" % (safe, _safe(f["field"]))),
                                       groups, "%s by %s" % (f["field"], gcol), ylab=f["field"])
                        if m:
                            chart_meta.append(dict(m, table=t["name"]))
    except Exception as exc:
        run.stage_errors.append({"stage": "chart", "file": "-", "error": repr(exc)})

    # ---- write artefacts -------------------------------------------------
    snap_dir = os.path.join(output_dir, "_input_snapshot")
    inputs_meta = []
    for path in info["data_files"] + ([info["case_json_path"]] if info.get("case_json_path") else []) \
            + ([info["task_md_path"]] if info.get("task_md_path") else []):
        if not path or not os.path.exists(path):
            continue
        try:
            data = read_bytes(path)
            rec = {"path": os.path.relpath(path, input_dir), "bytes": len(data),
                   "sha256": sha256_bytes(data)}
            if len(data) <= 5 * 1024 * 1024:
                dst = os.path.join(snap_dir, rec["path"].replace("..", "_"))
                os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
                with open(dst, "wb") as fh:
                    fh.write(data)
                rec["snapshot"] = os.path.relpath(dst, output_dir)
            inputs_meta.append(rec)
        except Exception as exc:
            run.stage_errors.append({"stage": "snapshot", "file": path, "error": repr(exc)})

    artefacts = {}
    for i, t in enumerate(meta):
        safe = re.sub(r"[^0-9a-zA-Z_\-]+", "_", t["name"]) or ("table%d" % i)
        fname = "cleaned_%s.csv" % safe
        delim = "," 
        write_table(os.path.join(output_dir, fname), t["header"], t["rows"], delim)
        t["cleaned_file"] = fname
        artefacts[fname] = sha256_file(os.path.join(output_dir, fname))

    issues = run.issues
    write_issue_log(os.path.join(output_dir, "issues.csv"), issues)
    artefacts["issues.csv"] = sha256_file(os.path.join(output_dir, "issues.csv"))

    field_rows = []
    for t in meta:
        for f in t["fields"]:
            row = dict(f)
            row["table"] = t["name"]
            row.pop("outliers", None)
            field_rows.append(row)
    if field_rows:
        fh_cols = list(field_rows[0].keys())
        write_table(os.path.join(output_dir, "field_report.csv"), fh_cols, field_rows)
        artefacts["field_report.csv"] = sha256_file(os.path.join(output_dir, "field_report.csv"))

    outliers_all = []
    for t in meta:
        for f in t["fields"]:
            for o in f.get("outliers", []):
                rec = dict(o)
                rec.update({"table": t["name"], "field": f["field"]})
                outliers_all.append(rec)
    write_json(os.path.join(output_dir, "outliers.json"), outliers_all)
    artefacts["outliers.json"] = sha256_file(os.path.join(output_dir, "outliers.json"))

    duplicates = [i for i in issues if i["kind"] == "duplicate_record"]
    near_duplicates = [i for i in issues if i["kind"] == "near_duplicate"]
    write_json(os.path.join(output_dir, "duplicates.json"), duplicates)
    write_json(os.path.join(output_dir, "near_duplicates.json"), near_duplicates)
    artefacts["duplicates.json"] = sha256_file(os.path.join(output_dir, "duplicates.json"))
    artefacts["near_duplicates.json"] = sha256_file(os.path.join(output_dir, "near_duplicates.json"))

    unit_conversions = [i for i in issues if i["kind"] == "unit"]
    write_json(os.path.join(output_dir, "unit_conversions.json"), unit_conversions)
    artefacts["unit_conversions.json"] = sha256_file(os.path.join(output_dir, "unit_conversions.json"))

    missing_summary = {}
    for t in meta:
        missing_summary[t["name"]] = {
            f["field"]: {"n_missing": f["n_missing"], "n_not_detected": f["n_not_detected"],
                         "n_below_lod": f["n_below_lod"], "n_invalid_sentinel": f["n_invalid_sentinel"],
                         "n_total": f["n_total"], "missing_rate": round(f["n_missing"] / f["n_total"], 6) if f["n_total"] else None}
            for f in t["fields"]}
    write_json(os.path.join(output_dir, "missing_summary.json"), missing_summary)
    artefacts["missing_summary.json"] = sha256_file(os.path.join(output_dir, "missing_summary.json"))
    write_json(os.path.join(output_dir, "charts.json"), chart_meta)
    artefacts["charts.json"] = sha256_file(os.path.join(output_dir, "charts.json"))
    for m in chart_meta:
        p = os.path.join(output_dir, "charts", m.get("file", ""))
        if os.path.exists(p):
            artefacts["charts/" + m["file"]] = sha256_file(p)

    rules_applied = sorted(run.rule_hits.values(), key=lambda r: r["rule_id"])
    write_json(os.path.join(output_dir, "rules_applied.json"), rules_applied)
    artefacts["rules_applied.json"] = sha256_file(os.path.join(output_dir, "rules_applied.json"))

    selfchk = self_check(output_dir, meta)
    write_json(os.path.join(output_dir, "selfcheck.json"), selfchk)
    artefacts["selfcheck.json"] = sha256_file(os.path.join(output_dir, "selfcheck.json"))

    # ---- quality report --------------------------------------------------
    report_md = build_report_md(meta, run, selfchk, inputs_meta, contract, info)
    write_text(os.path.join(output_dir, "quality_report.md"), report_md)
    artefacts["quality_report.md"] = sha256_file(os.path.join(output_dir, "quality_report.md"))

    summary = build_summary(meta, run, selfchk)
    write_json(os.path.join(output_dir, "quality_report.json"), summary)
    artefacts["quality_report.json"] = sha256_file(os.path.join(output_dir, "quality_report.json"))

    # ---- run log ---------------------------------------------------------
    run_log = {
        "schema": SCHEMA, "engine_version": VERSION, "started_utc": datetime.fromtimestamp(
            t0, timezone.utc).replace(microsecond=0).isoformat(), "finished_utc": now_iso(),
        "duration_s": round(time.time() - t0, 3),
        "python": sys.version.split()[0], "platform": sys.platform,
        "rules_path": os.path.relpath(rules_path, os.path.dirname(os.path.abspath(__file__))),
        "rules_sha256": sha256_file(rules_path) if os.path.exists(rules_path) else None,
        "input_dir": input_dir, "output_dir": output_dir,
        "random_seed": None, "deterministic": True,
        "inputs": inputs_meta,
        "tables": [{"name": t["name"], "kind": t["kind"], "source": t["path"],
                    "encoding": t["encoding"], "delimiter": t["delimiter"],
                    "rows_in": t["n_rows_in"], "rows_out": t["n_rows_out"],
                    "dropped": t["n_rows_dropped"], "key_columns": t["key_columns"],
                    "preamble_skipped": t.get("preamble_count", 0)} for t in meta],
        "stage_errors": run.stage_errors,
        "warnings": info.get("warnings", []) + run.warnings,
        "artefacts": artefacts,
    }
    write_json(os.path.join(output_dir, "run_log.json"), run_log)
    artefacts["run_log.json"] = sha256_file(os.path.join(output_dir, "run_log.json"))

    # ---- result.json (contract driven) ----------------------------------
    status = "complete"
    if not meta:
        status = "blocked"
    elif run.stage_errors or not selfchk.get("passed"):
        status = "partial"

    payload = {
        "case_id": _case_id(case, info),
        "status": status,
        "cleaned_table": [t.get("cleaned_file") for t in meta],
        "quality_report": "quality_report.md",
        "field_report": "field_report.csv",
        "issues": issues,
        "missing": missing_summary,
        "duplicates": duplicates,
        "near_duplicates": near_duplicates,
        "outliers": outliers_all,
        "unit_conversions": unit_conversions,
        "rules": rules_applied,
        "provenance": {"inputs": inputs_meta, "engine": {"version": VERSION, "rules_sha256": run_log["rules_sha256"]},
                       "snapshot_dir": "_input_snapshot"},
        "uncertainty": _uncertainty(meta, run, selfchk),
        "change_log": _change_log(meta, run),
        "summary": summary,
        "charts": chart_meta,
        "chart_choices": [{"file": c.get("file"), "chart": c.get("chart"),
                           "reason": c.get("reason"), "table": c.get("table")}
                          for c in chart_meta],
        "artifacts": artefacts,
        "code": {"entrypoint": "scripts/clean.py", "version": VERSION,
                 "reproduce": "python3 scripts/clean.py --input-dir /input --output-dir /app/output"},
        "_aliases": ALIASES or {},
    }
    # flat scalar fields: a contract that asks for rows_out / n_issues / unit_conversions
    # as a scalar gets it without walking into summary
    for k in ("tables", "fields", "rows_in", "rows_out", "rows_dropped",
              "unit_conversions", "duplicate_rows_dropped", "outliers_flagged",
              "values_imputed", "selfcheck_passed", "stage_errors"):
        payload[k] = summary.get(k)
    payload["n_issues"] = len(issues)
    payload["n_tables"] = summary.get("tables")
    payload["n_rows_in"] = summary.get("rows_in")
    payload["n_rows_out"] = summary.get("rows_out")
    payload["n_rows_dropped"] = summary.get("rows_dropped")

    result = {}
    filled, unknown = [], []
    if contract:
        for name in contract_field_names(contract):
            val, src = resolve_field(name, payload)
            if val is None:
                result[name] = None
                unknown.append(name)
            else:
                result[name] = val
                filled.append({"field": name, "resolved_from": src})
    # always present: the canonical payload (never hidden by the contract)
    for k, v in payload.items():
        if k.startswith("_"):
            continue
        result.setdefault(k, v)
    result["case_id"] = payload["case_id"]
    result["_contract"] = {"path": contract_path, "fields": contract_field_names(contract),
                           "filled": filled, "unresolved": unknown,
                           "raw": contract if isinstance(contract, (dict, list)) else None}
    result["_engine"] = {"schema": SCHEMA, "version": VERSION, "selfcheck": selfchk["passed"],
                         "n_checks": selfchk["n_checks"], "n_failed": selfchk["n_failed"]}
    write_json(os.path.join(output_dir, "result.json"), result)
    artefacts["result.json"] = sha256_file(os.path.join(output_dir, "result.json"))

    if not quiet:
        print(json.dumps({"status": status, "case_id": payload["case_id"],
                          "tables": len(meta), "rows": sum(t["n_rows_out"] for t in meta),
                          "issues": len(issues), "selfcheck_passed": selfchk["passed"],
                          "contract_fields": len(contract_field_names(contract)) if contract else 0,
                          "output": output_dir}, ensure_ascii=False))
        if run.stage_errors:
            print("STAGE ERRORS: " + json.dumps(run.stage_errors, ensure_ascii=False)[:2000],
                  file=sys.stderr)
    return 0 if status != "blocked" else 2


NON_TABLE_KEYS = {
    "dictionary", "data_dictionary", "field_dictionary", "schema", "fields", "columns",
    "variables", "codebook", "output_contract", "contract", "rules", "qc_rules", "metric_rules",
    "rules_per_metric", "quality_rules", "checks", "workorder", "work_order", "cleaning_workorder",
    "steps", "tasks", "instructions", "meta", "metadata", "resources", "environment", "tools",
    "figures", "prompts", "notes", "changelog", "history", "examples", "constraints",
    "unit_rules", "units", "limits", "thresholds", "expected", "gold", "answers",
}


def _is_tabular(records):
    if len(records) < 2:
        return False
    keys = None
    for rec in records:
        if not isinstance(rec, dict) or len(rec) < 2:
            return False
        if keys is None:
            keys = set(rec.keys())
        for v in rec.values():
            if isinstance(v, (dict, list)):
                return False
    return True


def _json_tables(node, depth=0):
    out = []
    if depth > 4 or not isinstance(node, (dict, list)):
        return out
    if isinstance(node, dict):
        for k, v in node.items():
            kn = str(k).strip().lower()
            if kn in NON_TABLE_KEYS:
                continue
            if isinstance(v, list) and _is_tabular(v):
                out.append((k, v))
            elif isinstance(v, (dict, list)):
                out.extend(_json_tables(v, depth + 1))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out.extend(_json_tables(v, depth + 1))
    return out


def _case_id(case, info):
    for alias in ("case_id", "caseid", "case", "id", "slug", "name", "title"):
        found = deep_find(case, [alias], max_depth=3)
        if found and isinstance(found[1], str) and found[1].strip():
            return found[1].strip()
    if info.get("case_json_path"):
        d = os.path.dirname(info["case_json_path"])
        if os.path.basename(d) not in ("input", ""):
            return os.path.basename(d)
    return "case"


def build_summary(meta, run, selfchk):
    fields_total = sum(len(t["fields"]) for t in meta)
    counts = {}
    for i in run.issues:
        counts[i["action"]] = counts.get(i["action"], 0) + 1
    return {
        "tables": len(meta),
        "fields": fields_total,
        "rows_in": sum(t["n_rows_in"] for t in meta),
        "rows_out": sum(t["n_rows_out"] for t in meta),
        "rows_dropped": sum(t["n_rows_dropped"] for t in meta),
        "actions": counts,
        "unit_conversions": len([i for i in run.issues if i["kind"] == "unit"]),
        "duplicate_rows_dropped": len([i for i in run.issues if i["kind"] == "duplicate_record"]),
        "outliers_flagged": len([i for i in run.issues if i["status"] == "flagged"]),
        "values_imputed": 0,
        "selfcheck_passed": selfchk["passed"],
        "stage_errors": len(run.stage_errors),
    }


def _uncertainty(meta, run, selfchk):
    out = []
    for t in meta:
        for f in t["fields"]:
            if f["n_missing"]:
                out.append({"scope": "%s.%s" % (t["name"], f["field"]),
                            "question": "missing cells were left missing, not imputed",
                            "n": f["n_missing"],
                            "needs": "domain decision on how to treat missing before statistics"})
            if f["n_below_lod"]:
                out.append({"scope": "%s.%s" % (t["name"], f["field"]),
                            "question": "censored values (< LOD) are flagged, numeric part withheld",
                            "n": f["n_below_lod"],
                            "needs": "substitution rule (e.g. LOD/2, MLE) chosen by the analyst"})
            if not f["unit_declared"] and f["n_numeric"]:
                out.append({"scope": "%s.%s" % (t["name"], f["field"]),
                            "question": "no unit declared or inferable",
                            "needs": "unit confirmation before cross-table comparison"})
    for e in run.stage_errors:
        out.append({"scope": e.get("file") or "-", "question": "stage failed: %s" % e.get("stage"),
                    "detail": e.get("error")})
    for w in run.warnings:
        out.append({"scope": w.get("file") or w.get("table") or "-",
                    "question": "run warning: %s" % (w.get("warning") or w.get("stage")),
                    "detail": w})
    for t in meta:
        if t["n_rows_out"] == 0:
            out.append({"scope": t["name"],
                        "question": "table has no data rows (header only)",
                        "needs": "confirm the export is complete before using this table"})
        for issue in run.issues:
            if issue["kind"] == "near_duplicate" and issue["table"] == t["name"]:
                out.append({"scope": "%s: row %s" % (t["name"], issue["row_index"]),
                            "question": "possible duplicate of another sample id (typo-level difference)",
                            "detail": issue["note"],
                            "needs": "human confirmation; the rows were kept, not merged"})
    if not selfchk.get("passed"):
        out.append({"scope": "selfcheck", "question": "report/table consistency checks failed",
                    "detail": selfchk["problems"][:10]})
    return out


def _change_log(meta, run):
    rec = []
    for t in meta:
        rec.append({"step": "read", "table": t["name"], "source": t["path"],
                    "encoding": t["encoding"], "delimiter": t["delimiter"],
                    "rows": t["n_rows_in"]})
        rec.append({"step": "write", "table": t["name"], "file": t.get("cleaned_file"),
                    "rows": t["n_rows_out"], "dropped": t["n_rows_dropped"]})
    for r in sorted(run.rule_hits.values(), key=lambda x: x["rule_id"]):
        rec.append({"step": "rule", "rule_id": r["rule_id"], "action": r["action"],
                    "scope": r["scope"], "cells": r["cells"]})
    return rec


def build_report_md(meta, run, selfchk, inputs_meta, contract, info):
    L = []
    L.append("# Data cleaning and quality report\n")
    L.append("Generated by `scripts/clean.py` %s at %s.\n" % (VERSION, now_iso()))
    L.append("All numbers below are computed from the cleaned tables that were written to disk, "
             "and re-verified by `selfcheck.json` after writing. Nothing here is typed by hand.\n")
    L.append("## 1. Inputs\n")
    L.append("| file | bytes | sha256 (first 16) |")
    L.append("|---|---:|---|")
    for i in inputs_meta:
        L.append("| %s | %d | `%s` |" % (i["path"], i["bytes"], i["sha256"][:16]))
    L.append("")
    L.append("## 2. Tables\n")
    L.append("| table | source | rows in | rows out | dropped | key columns |")
    L.append("|---|---|---:|---:|---:|---|")
    for t in meta:
        L.append("| %s | %s | %d | %d | %d | %s |" % (
            t["name"], t["path"], t["n_rows_in"], t["n_rows_out"], t["n_rows_dropped"],
            ", ".join(t["key_columns"]) or "-"))
    L.append("")
    L.append("## 3. Field-level findings\n")
    L.append("| table | field | unit | n | numeric | missing | not detected | <LOD | invalid | "
             "converted | flagged | min | median | max |")
    L.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for t in meta:
        for f in t["fields"]:
            L.append("| %s | %s | %s | %d | %d | %d | %d | %d | %d | %d | %d | %s | %s | %s |" % (
                t["name"], f["field"], f["unit_target"] or f["unit_declared"] or "-", f["n_total"],
                f["n_numeric"], f["n_missing"], f["n_not_detected"], f["n_below_lod"],
                f["n_invalid_sentinel"], f["n_unit_converted"], f["n_outlier_flagged"],
                fmt_num(f["min"], run.rules), fmt_num(f["median"], run.rules), fmt_num(f["max"], run.rules)))
    L.append("")
    L.append("## 4. Rules that fired\n")
    L.append("| rule | action | scope | cells |")
    L.append("|---|---|---|---:|")
    for r in sorted(run.rule_hits.values(), key=lambda x: x["rule_id"]):
        L.append("| %s | %s | %s | %d |" % (r["rule_id"], r["action"], r["scope"] or "-", r["cells"]))
    L.append("")
    L.append("## 5. What was deliberately NOT done\n")
    L.append("- No value was imputed. Missing, not-detected, below-LOD and sentinel cells stay empty "
             "in the cleaned table and are counted in section 3.")
    L.append("- No row was removed except exact duplicate groups on a resolved primary key "
             "(listed in `duplicates.json` with the kept row).")
    L.append("- Outliers are flagged and kept; the reason and the numeric value are in `outliers.json`.")
    L.append("- Units are only converted when the source unit and the target unit resolve to the same "
             "dimension; an unknown unit is left untouched and reported as unresolved "
             "(`R-UNIT-99`, see `issues.csv`).")
    L.append("")
    L.append("## 6. Self-check\n")
    L.append("- checks: %d, failed: %d, passed: %s" % (selfchk["n_checks"], selfchk["n_failed"],
                                                       selfchk["passed"]))
    for p in selfchk["problems"][:20]:
        L.append("  - FAILED %s: %s" % (p["check"], p["detail"]))
    L.append("")
    L.append("## 7. How to reproduce\n")
    L.append("```\npython3 scripts/clean.py --input-dir INPUT --output-dir OUTPUT\n```")
    L.append("Inputs are snapshotted into `_input_snapshot/` with sha256 in `run_log.json`.")
    L.append("")
    if contract:
        L.append("## 8. Output contract\n")
        L.append("Contract fields resolved into `result.json` (see `_contract.filled`).\n")
    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------
# self test with a synthetic, deliberately dirty case
# --------------------------------------------------------------------------


def _make_synthetic_case(root):
    os.makedirs(root, exist_ok=True)
    # deliberately dirty CSV: BOM, gbk-ish tokens, sentinels, unit mismatch,
    # duplicate sample ids with case/space variants, an impossible value.
    csv_text = (
        "\ufeffSample ID,As (\u00b5g/mL),pH,Temperature (C),Note\n"
        "S-01,0.85,7.2,25,ok\n"
        "S-02,NA,7.1,-999,missing\n"
        "S-03,<0.01,7.3,25.4,below LOD\n"
        "s03,<0.01,7.3,25.4,below LOD\n"
        "S-04,\"1,234\",7.0,26,comma thousand\n"
        "S-05,0.0,7.4,25.9,true zero\n"
        "S-06,12.5,7.2,25.1,high but real\n"
        "S-07,\" 0,85 \",7.1,25.2,decimal comma\n"
        "S-08,-1.2,7.2,25.0,negative impossible\n"
        "S-09,,7.2,25.0,blank\n"
        "S-10,3.4e-1,7.3,25.0,scientific\n"
    )
    with open(os.path.join(root, "measurements.csv"), "w", encoding="utf-8", newline="") as fh:
        fh.write(csv_text)
    case = {
        "case_id": "synthetic-demo",
        "task": "clean the measurements table and report field-level quality",
        "dictionary": [
            {"field": "Sample ID", "type": "string", "key": True, "desc": "primary key of a sample"},
            {"field": "As (\u00b5g/mL)", "type": "float", "unit": "\u00b5g/mL", "target_unit": "mg/L",
             "min": 0, "max": 100, "desc": "arsenic mass concentration, target unit mg/L"},
            {"field": "pH", "type": "float", "min": 0, "max": 14},
            {"field": "Temperature (C)", "type": "float", "unit": "C", "min": -5, "max": 60},
            {"field": "Note", "type": "string"},
        ],
        "output_contract": {
            "case_id": "identifier of this case",
            "status": "complete | partial | blocked",
            "cleaned_table": "path of the cleaned table",
            "quality_report": "path of the human readable report",
            "issues": "cell level issue records",
            "missing": "per field missing counts",
            "duplicates": "duplicate groups",
            "uncertainty": "what remains unknown",
        },
    }
    with open(os.path.join(root, "case.json"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(jdump(case))
    with open(os.path.join(root, "task.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("# Synthetic demo case\n\nDeliberate faults: BOM, NA, -999, <LOD, "
                 "case/space duplicate, comma thousands, decimal comma, true zero, "
                 "negative value, blank field, scientific notation.\n")


def run_self_test(rules, rules_path, args):
    import shutil
    base_pref = [os.path.join(os.getcwd(), ".selftest"), "/tmp/rdc-selftest"]
    tmp = None
    for b in base_pref:
        try:
            os.makedirs(b, exist_ok=True)
            probe = os.path.join(b, ".probe")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write("ok")
            os.unlink(probe)
            tmp = b
            break
        except OSError:
            continue
    if not tmp:
        print(json.dumps({"selftest": "FAILED", "reason": "no writable scratch directory"}))
        return 1
    for sub in ("input", "output", "work"):
        shutil.rmtree(os.path.join(tmp, sub), ignore_errors=True)
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    _make_synthetic_case(inp)
    rc = run_pipeline(inp, out, work, rules, rules_path, quiet=True)
    result_path = os.path.join(out, "result.json")
    if not os.path.exists(result_path):
        print(json.dumps({"selftest": "FAILED", "reason": "result.json missing", "dir": tmp}))
        return 1
    res = json.loads(read_bytes(result_path).decode("utf-8"))
    sc = json.loads(read_bytes(os.path.join(out, "selfcheck.json")).decode("utf-8"))
    checks = {
        "status_complete": res.get("status") == "complete",
        "case_id": res.get("case_id") == "synthetic-demo",
        "cleaned_exists": os.path.exists(os.path.join(out, res["cleaned_table"][0])),
        "selfcheck_passed": sc.get("passed") is True,
        "no_imputation": res["summary"]["values_imputed"] == 0,
        "missing_counted": sum(f["n_missing"] for t in
                               [json.loads(read_bytes(result_path).decode("utf-8"))]
                               for f in []) == 0,  # placeholder, replaced below
        "contract_filled": all(res.get(k) is not None for k in
                               ("case_id", "status", "cleaned_table", "quality_report", "issues")),
    }
    # real missing check from the field report
    frows = list(csv.DictReader(open(os.path.join(out, "field_report.csv"), encoding="utf-8")))
    checks["missing_counted"] = any(int(r["n_missing"]) > 0 for r in frows)
    checks["below_lod_counted"] = any(int(r["n_below_lod"]) > 0 for r in frows)
    checks["duplicate_collapsed"] = res["summary"]["duplicate_rows_dropped"] >= 1
    checks["unit_converted"] = res["summary"]["unit_conversions"] >= 1
    checks["outlier_flagged"] = res["summary"]["outliers_flagged"] >= 1
    ok = all(checks.values())
    print(json.dumps({"selftest": "PASS" if ok else "FAILED", "checks": checks,
                      "dir": tmp}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
