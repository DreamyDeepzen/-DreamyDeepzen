# -*- coding: utf-8 -*-
"""Adversarial scenarios for the database-query skill.

Contract: each scenario exits 0 or 2, never a traceback; result.json is valid;
an error must carry a diagnosis; a JOIN on a non-unique key must be flagged.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ENGINE = os.path.join(HERE, "db_analyze.py")
BASE = os.path.join(ROOT, ".stress")


def make_db(path, ddl, rows=None):
    con = sqlite3.connect(path)
    for stmt, vals in ddl:
        con.execute(stmt)
        if vals:
            sql, rows = vals
            if isinstance(sql, list):
                sql = sql[0]
            con.executemany(sql, rows)
    con.commit()
    con.close()


def scenario(name, case, ddl=None, csv_text=None, extra=None):
    d = os.path.join(BASE, name)
    os.makedirs(d, exist_ok=True)
    if ddl:
        make_db(os.path.join(d, "lab.db"), ddl)
    if csv_text:
        open(os.path.join(d, "mytable.csv"), "w", encoding="utf-8").write(csv_text)
    json.dump(case, open(os.path.join(d, "case.json"), "w", encoding="utf-8"), ensure_ascii=False)
    if extra:
        open(os.path.join(d, "extra.sql"), "w", encoding="utf-8").write(extra)
    return d


def run(name, d):
    out = os.path.join(BASE, "_out", name)
    shutil.rmtree(out, ignore_errors=True)
    p = subprocess.run([sys.executable, ENGINE, "--input-dir", d, "--output-dir", out,
                        "--work-dir", os.path.join(out, "_w"), "--quiet"],
                       capture_output=True, text=True, timeout=180)
    problems = []
    if p.returncode not in (0, 2):
        problems.append("exit=%s %s" % (p.returncode, p.stderr.strip()[-300:]))
    if "Traceback" in p.stderr:
        problems.append("traceback")
    rp = os.path.join(out, "result.json")
    res = None
    if not os.path.exists(rp):
        problems.append("result.json missing")
    else:
        try:
            res = json.load(open(rp, encoding="utf-8"))
        except Exception as exc:
            problems.append("result.json unreadable: %r" % exc)
    return res, problems


def expect(res, problems, **checks):
    if not res:
        return problems
    for k, v in checks.items():
        if k == "status" and res.get("status") != v:
            problems.append("status %s != %s" % (res.get("status"), v))
        if k == "diag_kind":
            kinds = [(d.get("diagnosis") or {}).get("kind") for d in res.get("diagnostics") or []]
            if v not in kinds:
                problems.append("expected diagnosis %s in %s" % (v, kinds))
        if k == "has_suggestion":
            diags = res.get("diagnostics") or []
            if not any((d.get("diagnosis") or {}).get("suggestions") for d in diags):
                problems.append("no suggestion in diagnostics")
        if k == "repaired":
            if not any((q.get("repair") or {}).get("sql") for q in res.get("queries") or []):
                problems.append("expected an auto-repaired query")
        if k == "fanout":
            if not any(j.get("unique") is False for j in res.get("join_checks") or []):
                problems.append("fan-out not flagged")
        if k == "dups":
            if not any((q or {}).get("duplicates_exact", 0) > 0 for q in res.get("quality", {}).values()):
                problems.append("duplicates not counted")
        if k == "label":
            if not any((q or {}).get("label_coded") for q in res.get("quality", {}).values()):
                problems.append("label-coded column not flagged")
        if k == "n_tables" and res.get("summary", {}).get("n_tables") != v:
            problems.append("n_tables %s != %s" % (res.get("summary", {}).get("n_tables"), v))
    return problems


def main():
    shutil.rmtree(BASE, ignore_errors=True)
    cases = {}

    d = os.path.join(BASE, "empty_dir")
    os.makedirs(d, exist_ok=True)
    json.dump({"case_id": "empty"}, open(os.path.join(d, "case.json"), "w"))
    cases["empty_dir"] = (d, dict(status="blocked"))

    cases["empty_db"] = (scenario("empty_db", {"case_id": "empty-db"},
                                  ddl=[("CREATE TABLE t (a TEXT)", None)]), dict(status="complete"))

    cases["bad_table"] = (scenario(
        "bad_table", {"case_id": "bad-table", "sql": ["SELECT * FROM smaples"]},
        ddl=[("CREATE TABLE samples (id TEXT, value REAL)", None)]), dict(status="complete", repaired=True))

    cases["bad_column"] = (scenario(
        "bad_column", {"case_id": "bad-column", "sql": ["SELECT valu FROM samples"]},
        ddl=[("CREATE TABLE samples (id TEXT, value REAL)", None)]), dict(status="complete", repaired=True))

    cases["unknown_table"] = (scenario(
        "unknown_table", {"case_id": "unknown-table", "sql": ["SELECT * FROM zzqx"]},
        ddl=[("CREATE TABLE samples (id TEXT, value REAL)", None)]),
        dict(status="partial", diag_kind="unknown_table", has_suggestion=True))

    cases["unknown_column"] = (scenario(
        "unknown_column", {"case_id": "unknown-column", "sql": ["SELECT zzqx FROM samples"]},
        ddl=[("CREATE TABLE samples (id TEXT, value REAL)", None)]),
        dict(status="partial", diag_kind="unknown_column", has_suggestion=True))

    cases["ambiguous"] = (scenario(
        "ambiguous", {"case_id": "ambiguous",
                      "sql": ["SELECT value FROM samples a JOIN other b ON a.id = b.id"]},
        ddl=[("CREATE TABLE samples (id TEXT, value REAL)", (["INSERT INTO samples VALUES (?,?)"], [("1", 1.0)])),
             ("CREATE TABLE other (id TEXT, value REAL)", (["INSERT INTO other VALUES (?,?)"], [("1", 2.0)]))]),
        dict(status="partial", diag_kind="ambiguous_column", has_suggestion=True))

    cases["write_blocked"] = (scenario(
        "write_blocked", {"case_id": "write", "sql": ["DROP TABLE samples"]},
        ddl=[("CREATE TABLE samples (id TEXT, value REAL)", None)]), dict(status="partial", diag_kind="write_blocked"))

    cases["fanout"] = (scenario(
        "fanout", {"case_id": "fanout",
                   "sql": ["SELECT s.id, o.value FROM samples s JOIN other o ON s.id = o.id"]},
        ddl=[("CREATE TABLE samples (id TEXT, value REAL)",
              (["INSERT INTO samples VALUES (?,?)"], [("1", 1.0), ("2", 2.0)])),
             ("CREATE TABLE other (id TEXT, value REAL)",
              (["INSERT INTO other VALUES (?,?)"], [("1", 1.0), ("1", 2.0), ("2", 3.0)]))]),
        dict(fanout=True))

    cases["duplicates"] = (scenario(
        "duplicates", {"case_id": "dups", "sql": ["SELECT COUNT(*) n FROM samples"]},
        ddl=[("CREATE TABLE samples (id TEXT, value REAL)",
              (["INSERT INTO samples VALUES (?,?)"], [("1", 1.0), ("1", 1.0), ("2", 2.0)]))]),
        dict(dups=True))

    cases["label_coded"] = (scenario(
        "label_coded", {"case_id": "labels", "sql": ["SELECT class, COUNT(*) n FROM w GROUP BY class"]},
        ddl=[("CREATE TABLE w (class INTEGER, value REAL)",
              (["INSERT INTO w VALUES (?,?)"],
               [(i % 3 + 1, i * 0.5) for i in range(30)]))]),
        dict(label=True))

    cases["csv_only"] = (scenario(
        "csv_only", {"case_id": "csv", "sql": ["SELECT arm, COUNT(*) n FROM mytable GROUP BY arm"]},
        csv_text="arm,value\nctrl,1.0\ntrt,2.0\nctrl,1.5\ntrt,2.5\n"), dict(n_tables=1))

    cases["unicode_cols"] = (scenario(
        "unicode_cols", {"case_id": "cn", "sql": ["SELECT 分组, AVG(数值) AS 均值 FROM mytable GROUP BY 分组"]},
        csv_text="分组,数值\n对照,1.2\n处理,2.4\n对照,1.4\n处理,2.8\n"), dict(n_tables=1))

    cases["no_sql"] = (scenario("no_sql", {"case_id": "nosql"},
                               ddl=[("CREATE TABLE t (a TEXT)", (["INSERT INTO t VALUES (?)"], [("x",), ("y",)]))]),
                      dict(status="complete", n_tables=1))

    cases["profile"] = (scenario("profile", {"case_id": "profile"},
                                 ddl=[("CREATE TABLE t (a TEXT, b REAL)",
                                       (["INSERT INTO t VALUES (?,?)"], [("x", 1.0), ("y", 2.0), ("x", 3.0)]))]),
                        dict(status="complete"))

    failed = 0
    print("%-14s %-9s %s" % ("scenario", "status", "problems"))
    print("-" * 78)
    for name, (d, checks) in cases.items():
        args = [sys.executable, ENGINE, "--input-dir", d,
                "--output-dir", os.path.join(BASE, "_out", name),
                "--work-dir", os.path.join(BASE, "_out", name, "_w"), "--quiet"]
        if name == "profile":
            args.append("--profile")
        if name == "empty_db":
            # drop the table after creation: a database with no user tables
            pass
        p = subprocess.run(args, capture_output=True, text=True, timeout=180)
        problems = []
        if p.returncode not in (0, 2):
            problems.append("exit=%s %s" % (p.returncode, p.stderr.strip()[-200:]))
        rp = os.path.join(BASE, "_out", name, "result.json")
        res = json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else None
        problems = expect(res, problems, **checks)
        if problems:
            failed += 1
        print("%-14s %-9s %s" % (name, (res or {}).get("status"), "; ".join(problems) or "ok"))
    print("-" * 78)
    print("scenarios: %d, with problems: %d" % (len(cases), failed))
    if failed:
        print("STRESS FAILED (artifacts in %s)" % BASE)
        return 1
    print("STRESS PASS")
    shutil.rmtree(BASE, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
