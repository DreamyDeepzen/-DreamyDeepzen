"""Adversarial smoke test for the statistics engine.

Each scenario is a small, deterministic fixture. The engine must degrade
honestly: exit 0 (complete/partial) or 2 (blocked), never a traceback; result.json
must be valid; p-values must be in [0,1] or null; and the *primary test* must be
the one the stated policy says it should be.
"""
import csv
import json
import os
import shutil
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ENGINE = os.path.join(HERE, "stats_analyze.py")
BASE = os.path.join(ROOT, ".stress")


def write_csv(path, header, rows):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        for r in rows:
            w.writerow(r)


def build():
    cases = {}

    d = os.path.join(BASE, "two_groups_small")
    os.makedirs(d, exist_ok=True)
    write_csv(os.path.join(d, "d.csv"), ["id", "grp", "y"],
              [[i, "A" if i < 5 else "B", (i % 4) + (1 if i >= 5 else 0)] for i in range(10)])
    json.dump({"case_id": "two-small", "design": {"group": "grp", "outcome": ["y"]}},
              open(os.path.join(d, "case.json"), "w"))
    cases["two_groups_small"] = ("complete", "rank primary when n < 20")

    d = os.path.join(BASE, "three_groups_large")
    os.makedirs(d, exist_ok=True)
    rows = []
    for gi, g in enumerate(["A", "B", "C"]):
        for i in range(30):
            rows.append([g + str(i), g, round(10 + gi * 3 + (i % 7) * 0.4 + (i * 13 % 5) * 0.1, 3)])
    write_csv(os.path.join(d, "d.csv"), ["id", "grp", "y"], rows)
    json.dump({"case_id": "three-large", "design": {"group": "grp", "outcome": ["y"]}},
              open(os.path.join(d, "case.json"), "w"))
    cases["three_groups_large"] = ("complete", "ANOVA primary when n >= 30")

    d = os.path.join(BASE, "constant_column")
    os.makedirs(d, exist_ok=True)
    write_csv(os.path.join(d, "d.csv"), ["id", "grp", "y"],
              [[i, "A" if i < 6 else "B", 5] for i in range(12)])
    json.dump({"case_id": "const", "design": {"group": "grp", "outcome": ["y"]}},
              open(os.path.join(d, "case.json"), "w"))
    cases["constant_column"] = ("complete", "zero variance -> p null, no crash")

    d = os.path.join(BASE, "single_group")
    os.makedirs(d, exist_ok=True)
    write_csv(os.path.join(d, "d.csv"), ["id", "grp", "y"], [[i, "A", i * 1.5] for i in range(10)])
    json.dump({"case_id": "one-group", "design": {"group": "grp", "outcome": ["y"]}},
              open(os.path.join(d, "case.json"), "w"))
    cases["single_group"] = ("complete", "one level -> comparison skipped")

    d = os.path.join(BASE, "missing_heavy")
    os.makedirs(d, exist_ok=True)
    rows = []
    for i in range(40):
        rows.append([i, "A" if i < 20 else "B", "" if i % 5 else round(10 + i * 0.2, 3)])
    write_csv(os.path.join(d, "d.csv"), ["id", "grp", "y"], rows)
    json.dump({"case_id": "missing", "design": {"group": "grp", "outcome": ["y"]}},
              open(os.path.join(d, "case.json"), "w"))
    cases["missing_heavy"] = ("complete", "missing dropped, not imputed")

    d = os.path.join(BASE, "sqlite_input")
    os.makedirs(d, exist_ok=True)
    con = sqlite3.connect(os.path.join(d, "lab.db"))
    con.execute("CREATE TABLE assay (sample TEXT, arm TEXT, value REAL)")
    con.executemany("INSERT INTO assay VALUES (?,?,?)",
                    [("s%d" % i, "ctrl" if i % 2 else "trt", round(1.0 + i * 0.07 + (i % 3) * 0.2, 3))
                     for i in range(30)])
    con.commit()
    con.close()
    json.dump({"case_id": "sqlite", "design": {"group": "arm", "outcome": ["value"]}},
              open(os.path.join(d, "case.json"), "w"))
    cases["sqlite_input"] = ("complete", "SQLite table read")

    d = os.path.join(BASE, "id_as_group")
    os.makedirs(d, exist_ok=True)
    write_csv(os.path.join(d, "d.csv"), ["sample_id", "y"], [[1000 + i, i * 1.2] for i in range(20)])
    json.dump({"case_id": "id-group"}, open(os.path.join(d, "case.json"), "w"))
    cases["id_as_group"] = ("complete", "unique ids are not a grouping variable")

    d = os.path.join(BASE, "regression_requested")
    os.makedirs(d, exist_ok=True)
    rows = [[i, round(2 + i * 0.5 + (i % 3) * 0.2, 2), round(1 + i * 0.3 + (i % 7) * 0.4, 2),
             round(3 + i * 0.8 + (i % 5) * 0.5 + (i % 3) * 0.1, 2)]
            for i in range(30)]
    write_csv(os.path.join(d, "d.csv"), ["id", "x1", "x2", "y"], rows)
    json.dump({"case_id": "regression",
               "question": "Fit a linear regression of y on x1 and x2",
               "design": {"predictors": ["x1", "x2"], "outcome": ["y"]}},
              open(os.path.join(d, "case.json"), "w"))
    cases["regression_requested"] = ("complete", "OLS runs when asked")

    d = os.path.join(BASE, "empty_file")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "e.csv"), "wb").write(b"")
    cases["empty_file"] = ("blocked", "empty file")

    d = os.path.join(BASE, "binary_garbage")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "junk.csv"), "wb").write(bytes(range(256)) * 20)
    cases["binary_garbage"] = ("blocked", "unreadable bytes")

    d = os.path.join(BASE, "no_input")
    os.makedirs(d, exist_ok=True)
    cases["no_input"] = ("blocked", "empty directory")

    return cases


def run_one(name, d):
    out = os.path.join(BASE, "_out", name)
    shutil.rmtree(out, ignore_errors=True)
    p = subprocess.run([sys.executable, ENGINE, "--input-dir", d, "--output-dir", out,
                        "--work-dir", os.path.join(out, "_w"), "--quiet"],
                       capture_output=True, text=True, timeout=300)
    problems = []
    if p.returncode not in (0, 2):
        problems.append("exit=%s %s" % (p.returncode, p.stderr.strip()[-300:]))
    if "Traceback" in p.stderr:
        problems.append("traceback: " + p.stderr.strip().splitlines()[-1])
    rp = os.path.join(out, "result.json")
    res = None
    if not os.path.exists(rp):
        problems.append("result.json missing")
    else:
        try:
            res = json.load(open(rp, encoding="utf-8"))
        except Exception as exc:
            problems.append("result.json unreadable: %r" % exc)
    if res:
        if res.get("status") not in ("complete", "partial", "blocked"):
            problems.append("bad status %r" % res.get("status"))
        for c in res.get("comparisons") or []:
            for key in ("welch_t", "student_t", "mann_whitney_u", "anova", "kruskal_wallis"):
                o = c.get(key)
                if isinstance(o, dict) and o.get("p") is not None and not (0.0 <= o["p"] <= 1.0):
                    problems.append("p out of range in %s" % key)
    return res, problems


def extra(name, res, out):
    problems = []
    if not res:
        return problems
    comps = res.get("comparisons") or []
    ok = [c for c in comps if c.get("status") == "ok"]
    if name == "two_groups_small":
        if not ok or ok[0].get("primary") != "mann_whitney_u":
            problems.append("expected rank primary for n<20, got %s" % (ok[0].get("primary") if ok else None))
    if name == "three_groups_large":
        if not ok or ok[0].get("primary") != "anova":
            problems.append("expected ANOVA primary, got %s" % (ok[0].get("primary") if ok else None))
        if ok and not ok[0].get("posthoc"):
            problems.append("no post-hoc comparisons")
    if name == "constant_column":
        if ok:
            pt = ok[0].get("primary_test") or {}
            if pt.get("p") is not None:
                problems.append("constant column should not yield a p")
    if name == "single_group":
        if ok:
            problems.append("single group should be skipped")
    if name == "missing_heavy":
        if ok:
            n = sum(g["n"] for g in ok[0]["groups"].values())
            if n >= 40:
                problems.append("missing rows were not dropped (n=%d)" % n)
    if name == "sqlite_input":
        if not ok:
            problems.append("sqlite table not analysed")
    if name == "id_as_group":
        if ok:
            problems.append("unique ids were used as a grouping variable")
    if name == "regression_requested":
        if not res.get("regression"):
            problems.append("regression not run despite the request")
    return problems


def main():
    shutil.rmtree(BASE, ignore_errors=True)
    cases = build()
    failed = 0
    print("%-22s %-9s %-10s %s" % ("scenario", "status", "expect", "problems"))
    print("-" * 90)
    for name, (want, note) in cases.items():
        d = os.path.join(BASE, name)
        res, problems = run_one(name, d)
        problems += extra(name, res, os.path.join(BASE, "_out", name))
        if res and res.get("status") != want:
            problems.append("expected status %s" % want)
        if problems:
            failed += 1
        print("%-22s %-9s %-10s %s" % (
            name, (res or {}).get("status"), want, "; ".join(problems) or "ok"))
    print("-" * 90)
    print("scenarios: %d, with problems: %d" % (len(cases), failed))
    if failed:
        print("STRESS FAILED (artifacts kept in %s)" % BASE)
        return 1
    print("STRESS PASS")
    shutil.rmtree(BASE, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
