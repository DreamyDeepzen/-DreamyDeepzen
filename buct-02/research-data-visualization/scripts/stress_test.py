# -*- coding: utf-8 -*-
"""Adversarial scenarios for the visualisation skill."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ENGINE = os.path.join(HERE, "viz_engine.py")
BASE = os.path.join(ROOT, ".stress")


def write_csv(d, name, text):
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, name), "w", encoding="utf-8", newline="").write(text)


def case(d, c):
    json.dump(c, open(os.path.join(d, "case.json"), "w", encoding="utf-8"), ensure_ascii=False)


def run(d, name):
    out = os.path.join(BASE, "_out", name)
    shutil.rmtree(out, ignore_errors=True)
    p = subprocess.run([sys.executable, ENGINE, "--input-dir", d, "--output-dir", out,
                        "--work-dir", os.path.join(out, "_w"), "--quiet"],
                       capture_output=True, text=True, timeout=240)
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


def main():
    shutil.rmtree(BASE, ignore_errors=True)
    try:
        import matplotlib  # noqa: F401
        has_mpl = True
    except Exception:
        has_mpl = False

    cases = {}
    d = os.path.join(BASE, "empty_dir"); os.makedirs(d, exist_ok=True); case(d, {"case_id": "empty"})
    cases["empty_dir"] = (d, dict(status="blocked"))

    d = os.path.join(BASE, "single_numeric")
    write_csv(d, "d.csv", "value\n" + "\n".join("%.2f" % (1 + i * 0.13) for i in range(40)) + "\n")
    case(d, {"case_id": "single", "question": "show the distribution"})
    cases["single_numeric"] = (d, dict(status="complete", charts={"histogram"}))

    d = os.path.join(BASE, "mean_comparison")
    rows = ["arm,value"]
    for i in range(30):
        rows.append("ctrl,%.2f" % (1.0 + i * 0.05 + (i % 4) * 0.05))
    for i in range(30):
        rows.append("trt,%.2f" % (1.4 + i * 0.05 + (i % 3) * 0.05))
    write_csv(d, "d.csv", "\n".join(rows) + "\n")
    case(d, {"case_id": "means", "question": "compare mean value between arms",
             "design": {"group": "arm", "outcome": ["value"]}})
    cases["mean_comparison"] = (d, dict(status="complete", charts={"bar_mean_ci"}))

    d = os.path.join(BASE, "distribution_box")
    write_csv(d, "d.csv", "\n".join(rows) + "\n")
    case(d, {"case_id": "box", "question": "show the distribution of value by arm",
             "design": {"group": "arm", "outcome": ["value"]}})
    cases["distribution_box"] = (d, dict(status="complete", charts={"box"}))

    d = os.path.join(BASE, "two_numeric")
    write_csv(d, "d.csv", "x,y\n" + "\n".join("%.2f,%.2f" % (i, 2 * i + (i % 5) * 0.4) for i in range(30)) + "\n")
    case(d, {"case_id": "corr", "question": "relationship between x and y"})
    cases["two_numeric"] = (d, dict(status="complete", charts={"scatter"}))

    d = os.path.join(BASE, "category_counts")
    write_csv(d, "d.csv", "batch\n" + "\n".join("B%d" % (i % 4 + 1) for i in range(40)) + "\n")
    case(d, {"case_id": "counts", "question": "how many per batch"})
    cases["category_counts"] = (d, dict(status="complete", charts={"bar_counts"}))

    d = os.path.join(BASE, "chinese_cols")
    write_csv(d, "d.csv", "分组,数值\n" + "\n".join("%s,%.2f" % ("对照" if i % 2 else "处理", 1 + i * 0.1)
                                                  for i in range(30)) + "\n")
    case(d, {"case_id": "cn", "question": "按分组比较数值的均值", "design": {"group": "分组", "outcome": ["数值"]}})
    cases["chinese_cols"] = (d, dict(status="complete"))

    d = os.path.join(BASE, "missing_values")
    write_csv(d, "d.csv", "arm,value\n" + "\n".join(
        "%s,%s" % ("ctrl" if i % 2 else "trt", "" if i % 5 == 0 else "%.2f" % (1 + i * 0.1)) for i in range(40)) + "\n")
    case(d, {"case_id": "miss", "question": "compare value between arms", "design": {"group": "arm", "outcome": ["value"]}})
    cases["missing_values"] = (d, dict(status="complete", missing=True))

    d = os.path.join(BASE, "constant_column")
    write_csv(d, "d.csv", "arm,value\n" + "\n".join("%s,5" % ("ctrl" if i % 2 else "trt") for i in range(30)) + "\n")
    case(d, {"case_id": "const", "question": "compare value between arms"})
    cases["constant_column"] = (d, dict(status="complete"))

    d = os.path.join(BASE, "all_text")
    write_csv(d, "d.csv", "note\n" + "\n".join("observation number %d" % i for i in range(20)) + "\n")
    case(d, {"case_id": "text", "question": "plot it"})
    cases["all_text"] = (d, dict(status="partial"))

    d = os.path.join(BASE, "sqlite_input")
    os.makedirs(d, exist_ok=True)
    con = sqlite3.connect(os.path.join(d, "lab.db"))
    con.execute("CREATE TABLE assay (arm TEXT, value REAL)")
    con.executemany("INSERT INTO assay VALUES (?,?)", [("ctrl" if i % 2 else "trt", 1 + i * 0.07) for i in range(30)])
    con.commit(); con.close()
    case(d, {"case_id": "sqlite", "design": {"group": "arm", "outcome": ["value"]}})
    cases["sqlite_input"] = (d, dict(status="complete"))

    failed = 0
    print("%-18s %-9s %s" % ("scenario", "status", "problems"))
    print("-" * 80)
    for name, (d, checks) in cases.items():
        res, problems = run(d, name)
        if res:
            if "status" in checks and res.get("status") != checks["status"]:
                problems.append("status %s != %s" % (res.get("status"), checks["status"]))
            charts = {f.get("chart") for f in (res.get("figures") or [])}
            if "charts" in checks and not (checks["charts"] <= charts):
                problems.append("charts %s, want %s" % (sorted(charts), sorted(checks["charts"])))
            if checks.get("missing"):
                q = res.get("quality") or {}
                if not (q.get("missing_per_field") or {}):
                    problems.append("missing not reported")
            if res.get("status") == "complete" and not (res.get("selfcheck") or {}).get("passed", True):
                pass
        if problems:
            failed += 1
        print("%-18s %-9s %s" % (name, (res or {}).get("status"), "; ".join(problems) or "ok"))
    print("-" * 80)
    print("scenarios: %d, with problems: %d | matplotlib: %s" % (len(cases), failed, has_mpl))
    if failed:
        print("STRESS FAILED (artifacts in %s)" % BASE)
        return 1
    print("STRESS PASS")
    shutil.rmtree(BASE, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
