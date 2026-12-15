# -*- coding: utf-8 -*-
"""Exercise the matplotlib rendering path with a stub module.

The evaluation runtime ships scientific-python (matplotlib); this workstation
does not. This test injects a minimal fake matplotlib so that the real code in
viz_engine (the HAS_MPL branch) is executed, catching wrong API calls and
manifest fields without needing a rasteriser.

Run:  python3 tests/test_matplotlib_path.py
"""
import base64
import json
import os
import shutil
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

PNG_1x1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PzWvWQAAAABJRU5ErkJggg==")


class Patch:
    def set_facecolor(self, *a, **k):
        pass

    def set_alpha(self, *a, **k):
        pass

    def set_hatch(self, *a, **k):
        pass


class Ax:
    def __init__(self):
        self.labels = []

    def boxplot(self, data, **kw):
        return {"boxes": [Patch() for _ in data]}

    def scatter(self, *a, **k):
        pass

    def get_ylim(self):
        return (0.0, 1.0)

    def text(self, *a, **k):
        pass

    def bar(self, *a, **k):
        pass

    def set_xticks(self, *a, **k):
        pass

    def set_xticklabels(self, *a, **k):
        pass

    def set_xlabel(self, s, *a, **k):
        self.labels.append(s)

    def set_ylabel(self, s, *a, **k):
        self.labels.append(s)

    def set_title(self, *a, **k):
        pass

    def hist(self, *a, **k):
        pass

    def plot(self, *a, **k):
        pass

    def tick_params(self, *a, **k):
        pass

    def axis(self, *a, **k):
        pass


class Fig:
    def savefig(self, path, **kw):
        if str(path).lower().endswith(".png"):
            open(path, "wb").write(PNG_1x1 + b"\x00" * 3000)
        else:
            open(path, "wb").write(b'<svg xmlns="http://www.w3.org/2000/svg" width="360" height="290"></svg>\n')

    def tight_layout(self, *a, **k):
        pass


class Plt:
    rcParams = {}

    def subplots(self, nrows=1, ncols=1, figsize=None, squeeze=True):
        axes = [[Ax() for _ in range(ncols)] for _ in range(nrows)]
        if squeeze:
            flat = [a for row in axes for a in row]
            return Fig(), (flat[0] if len(flat) == 1 else flat)
        return Fig(), axes

    def close(self, *a, **k):
        pass


def install():
    mpl = types.ModuleType("matplotlib")
    mpl.use = lambda *a, **k: None
    mpl.rcParams = {}
    fm = types.ModuleType("matplotlib.font_manager")

    class Font:
        def __init__(self, name):
            self.name = name

    class FM:
        ttflist = [Font("DejaVu Sans"), Font("Noto Sans CJK SC")]

    fm.fontManager = FM()
    plt = types.ModuleType("matplotlib.pyplot")
    plt.rcParams = {}
    p = Plt()
    for name in ("rcParams", "subplots", "close"):
        setattr(plt, name, getattr(p, name))
    mpl.pyplot = plt
    mpl.font_manager = fm
    sys.modules["matplotlib"] = mpl
    sys.modules["matplotlib.pyplot"] = plt
    sys.modules["matplotlib.font_manager"] = fm


def main():
    install()
    import viz_engine as V
    assert V.HAS_MPL, "stub not picked up"
    base = os.path.join(os.getcwd(), ".mpltest")
    shutil.rmtree(base, ignore_errors=True)
    os.makedirs(base, exist_ok=True)
    try:
        inp, out, work = (os.path.join(base, x) for x in ("input", "output", "work"))
        os.makedirs(inp)
        rows = ["arm,value,batch"]
        for i in range(30):
            rows.append("%s,%.2f,B%d" % ("ctrl" if i % 2 else "trt", 1 + i * 0.1, i % 3 + 1))
        open(os.path.join(inp, "d.csv"), "w", encoding="utf-8").write("\n".join(rows) + "\n")
        json.dump({"case_id": "mpl-stub", "question": "compare mean value between arms",
                   "design": {"group": "arm", "outcome": ["value"]}},
                  open(os.path.join(inp, "case.json"), "w"))
        V.run(inp, out, work, True)
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        sc = json.load(open(os.path.join(out, "selfcheck.json"), encoding="utf-8"))
        figs = res.get("figures") or []
        problems = []
        if res.get("status") != "complete":
            problems.append("status=%s" % res.get("status"))
        if not figs:
            problems.append("no figures")
        for f in figs:
            if f.get("renderer") != "matplotlib":
                problems.append("renderer %s" % f.get("renderer"))
            if f.get("dpi") != 300:
                problems.append("dpi %s" % f.get("dpi"))
            if not f.get("path_png"):
                problems.append("no png path")
        if not sc["passed"]:
            problems.append("selfcheck: " + ", ".join(c["check"] for c in sc["checks"] if not c["ok"]))
        if res.get("export", {}).get("formats") != ["png@300dpi", "svg"]:
            problems.append("export formats %s" % res.get("export"))
        print(json.dumps({"stub_mpl_test": "PASS" if not problems else "FAILED",
                          "figures": len(figs), "charts": [f.get("chart") for f in figs],
                          "problems": problems}, ensure_ascii=False, indent=2))
        return 0 if not problems else 1
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
