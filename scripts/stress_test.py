"""Adversarial smoke test: the engine must degrade honestly, never crash.

Creates nasty inputs, runs the pipeline, and asserts:
  * exit code is 0 (partial) or 2 (blocked), never a traceback
  * result.json exists and is valid JSON in every scenario
  * status is one of complete/partial/blocked and is *truthful*
  * no placeholder values (nan/null/None) ever appear in a cleaned table
"""
import csv
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CLEAN = os.path.join(HERE, "clean.py")
RULES = os.path.join(ROOT, "config", "rules.json")
BASE = os.path.join(ROOT, ".stress")

GBK_TEXT = "样品编号,浓度(mg/L),备注\nA-1,1.5,正常\nA-2,未检测,未检出\nA-3,2.5,偏高\n"
GBK = "# 前面有 GB18030 中文\n" + GBK_TEXT


def build_cases():
    cases = {}

    d = os.path.join(BASE, "gb18030_mojibake")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "data.csv"), "wb").write(GBK.encode("gb18030"))
    cases["gb18030_mojibake"] = d

    d = os.path.join(BASE, "empty_file")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "empty.csv"), "wb").write(b"")
    cases["empty_file"] = d

    d = os.path.join(BASE, "header_only")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "h.csv"), "w", encoding="utf-8").write("id,x\n")
    cases["header_only"] = d

    d = os.path.join(BASE, "all_missing_column")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "m.csv"), "w", encoding="utf-8").write(
        "id,val\nA,NA\nB,\nC,ND\nD,NA\n")
    cases["all_missing_column"] = d

    d = os.path.join(BASE, "pk_conflict")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "c.csv"), "w", encoding="utf-8").write(
        "id,v\nA,1\nA,2\nA,3\nB,4\n")
    cases["pk_conflict"] = d

    d = os.path.join(BASE, "binary_garbage")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "junk.csv"), "wb").write(bytes(range(256)) * 40)
    cases["binary_garbage"] = d

    d = os.path.join(BASE, "no_input_at_all")
    os.makedirs(d, exist_ok=True)
    cases["no_input_at_all"] = d

    d = os.path.join(BASE, "unknown_unit")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "u.csv"), "w", encoding="utf-8").write(
        "id,conc,extra\nA,1.2,3\nB,1.5,4\n")
    json.dump({"case_id": "unknown-unit",
               "dictionary": [{"field": "id", "key": True},
                              {"field": "conc", "unit": "furlong/hogshead",
                               "target_unit": "mg/L"},
                              {"field": "extra", "unit": "widgets"}]},
              open(os.path.join(d, "case.json"), "w", encoding="utf-8"))
    cases["unknown_unit"] = d

    # a measured column that is mostly not-detected must stay numeric, otherwise
    # its numbers silently become strings and escape unit/outlier handling
    d = os.path.join(BASE, "mostly_nd")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "nd.csv"), "w", encoding="utf-8").write(
        "id,conc\nS1,ND\nS2,ND\nS3,0.42\nS4,ND\nS5,未检测\nS6,ND\n")
    json.dump({"case_id": "mostly-nd",
               "dictionary": [{"field": "id", "key": True},
                              {"field": "conc", "unit": "mg/L", "min": 0, "max": 100}]},
              open(os.path.join(d, "case.json"), "w", encoding="utf-8"))
    cases["mostly_nd"] = d

    # identifiers that happen to be integers must not be treated as measurements
    d = os.path.join(BASE, "numeric_key")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "k.csv"), "w", encoding="utf-8").write(
        "sample_id,val\n1001,1.1\n1002,1.2\n1003,1.15\n1004,1.18\n99999,1.13\n")
    json.dump({"case_id": "numeric-key",
               "dictionary": [{"field": "sample_id", "key": True, "type": "integer"},
                              {"field": "val", "unit": "mg/L"}]},
              open(os.path.join(d, "case.json"), "w", encoding="utf-8"))
    cases["numeric_key"] = d

    # sample ids differing by a typo must be flagged, never merged
    d = os.path.join(BASE, "near_duplicate")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "nd.csv"), "w", encoding="utf-8").write(
        "id,v,note\nSAMPLE-01,1.5,x\nSAMPLE-O1,1.5,x\nSAMPLE-02,2.5,y\n")
    json.dump({"case_id": "near-dup",
               "dictionary": [{"field": "id", "key": True},
                              {"field": "v", "unit": "mg/L"},
                              {"field": "note", "type": "string"}]},
              open(os.path.join(d, "case.json"), "w", encoding="utf-8"))
    cases["near_duplicate"] = d

    return cases


def run_one(name, d):
    out = os.path.join(BASE, "_out", name)
    shutil.rmtree(out, ignore_errors=True)
    proc = subprocess.run([sys.executable, CLEAN, "--input-dir", d, "--output-dir", out,
                           "--rules", RULES, "--quiet"],
                          capture_output=True, text=True, timeout=180)
    problems = []
    if proc.returncode not in (0, 2):
        problems.append("exit=%s stderr=%s" % (proc.returncode, proc.stderr.strip()[-400:]))
    if "Traceback" in proc.stderr:
        problems.append("traceback: " + proc.stderr.strip().splitlines()[-1])
    rp = os.path.join(out, "result.json")
    status = None
    if not os.path.exists(rp):
        problems.append("result.json missing")
    else:
        try:
            res = json.load(open(rp, encoding="utf-8"))
            status = res.get("status")
            if status not in ("complete", "partial", "blocked"):
                problems.append("bad status %r" % status)
            if "case_id" not in res:
                problems.append("case_id missing")
            sc = os.path.join(out, "selfcheck.json")
            if os.path.exists(sc) and not json.load(open(sc, encoding="utf-8"))["passed"]:
                problems.append("selfcheck failed")
            for f in res.get("cleaned_table") or []:
                p = os.path.join(out, f)
                if not os.path.exists(p):
                    problems.append("cleaned file missing: " + f)
                    continue
                body = open(p, encoding="utf-8").read().lower()
                for bad in ("nan", "null", "none"):
                    if ("," + bad + ",") in body or body.endswith("," + bad):
                        problems.append("placeholder %r in %s" % (bad, f))
        except Exception as exc:  # noqa: BLE001
            problems.append("result.json unreadable: %r" % exc)
    return status, problems


EXPECT = {
    # scenario: (expected status, extra assertion description)
    "gb18030_mojibake": ("complete", "chinese header decoded"),
    "empty_file": ("blocked", "no readable table"),
    "header_only": ("complete", "zero rows, nothing to clean"),
    "all_missing_column": ("complete", "4 missing, 0 imputed"),
    "pk_conflict": ("complete", "2 duplicate rows collapsed"),
    "binary_garbage": ("blocked", "unreadable file refused"),
    "no_input_at_all": ("blocked", "empty input dir"),
    "unknown_unit": ("complete", "unknown unit left as-is and reported"),
    "mostly_nd": ("complete", "mostly-ND column stays numeric"),
    "numeric_key": ("complete", "integer ids are labels, not measurements"),
    "near_duplicate": ("complete", "typo-level duplicate flagged, not merged"),
}


def extra_checks(name, out):
    """Scenario-specific truthfulness checks."""
    problems = []
    rp = os.path.join(out, "result.json")
    if not os.path.exists(rp):
        return problems
    res = json.load(open(rp, encoding="utf-8"))
    if name == "gb18030_mojibake":
        for f in res.get("cleaned_table") or []:
            head = open(os.path.join(out, f), encoding="utf-8").readline()
            if "浓度" not in head and "样品编号" not in head:
                problems.append("chinese header lost: %r" % head.strip())
    if name == "all_missing_column":
        if res["summary"]["values_imputed"] != 0:
            problems.append("imputed something")
        if not res["missing"]:
            problems.append("no missing summary")
    if name == "pk_conflict":
        if res["summary"]["duplicate_rows_dropped"] < 1:
            problems.append("duplicates not collapsed")
    if name == "unknown_unit":
        rules = json.load(open(os.path.join(out, "rules_applied.json"), encoding="utf-8"))
        if not any(r["rule_id"] == "R-UNIT-99" for r in rules):
            problems.append("unknown unit was not reported as R-UNIT-99")
        for f in res.get("cleaned_table") or []:
            body = open(os.path.join(out, f), encoding="utf-8").read()
            if "1.2" not in body:
                problems.append("value disturbed by unresolved unit")
    if name == "mostly_nd":
        rows = list(csv.DictReader(open(os.path.join(out, "field_report.csv"), encoding="utf-8")))
        conc = [r for r in rows if r["field"] == "conc"]
        if not conc:
            problems.append("conc field missing from report")
        else:
            r = conc[0]
            if int(r["n_numeric"]) != 1:
                problems.append("numeric value lost (n_numeric=%s, want 1)" % r["n_numeric"])
            if int(r["n_not_detected"]) < 3:
                problems.append("ND not counted (n_not_detected=%s)" % r["n_not_detected"])
    if name == "numeric_key":
        rows = list(csv.DictReader(open(os.path.join(out, "field_report.csv"), encoding="utf-8")))
        sid = [r for r in rows if r["field"] == "sample_id"]
        if sid and int(sid[0]["n_outlier_flagged"]) != 0:
            problems.append("integer sample ids were flagged as outliers")
    if name == "near_duplicate":
        nd = json.load(open(os.path.join(out, "near_duplicates.json"), encoding="utf-8"))
        if not nd:
            problems.append("typo-level duplicate not reported")
        if res["summary"]["duplicate_rows_dropped"] != 0:
            problems.append("near duplicate was merged, must only be flagged")
        for f in res.get("cleaned_table") or []:
            body = open(os.path.join(out, f), encoding="utf-8").read()
            if "SAMPLE-O1" not in body:
                problems.append("near-duplicate row was dropped")
    if name == "header_only":
        rules = json.load(open(os.path.join(out, "rules_applied.json"), encoding="utf-8"))
        if not any(r["rule_id"] == "R-TAB-01" for r in rules):
            problems.append("empty table not reported as R-TAB-01")
    return problems


def main():
    shutil.rmtree(BASE, ignore_errors=True)
    cases = build_cases()
    failed = 0
    print("%-22s %-10s %-8s %s" % ("scenario", "status", "expect", "problems"))
    print("-" * 84)
    for name, d in cases.items():
        status, problems = run_one(name, d)
        problems += extra_checks(name, os.path.join(BASE, "_out", name))
        want = EXPECT.get(name, (None, ""))[0]
        if want and status != want:
            problems.append("expected status %s" % want)
        if problems:
            failed += 1
        print("%-22s %-10s %-8s %s" % (name, status, want or "-",
                                       "; ".join(problems) or "ok"))
    print("-" * 84)
    print("scenarios: %d, with problems: %d" % (len(cases), failed))
    if failed:
        print("STRESS FAILED (artifacts kept in %s)" % BASE)
        return 1
    print("STRESS PASS")
    shutil.rmtree(BASE, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
