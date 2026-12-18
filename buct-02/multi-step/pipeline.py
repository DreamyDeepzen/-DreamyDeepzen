"""Audited CSV pipeline, Python 3.10+, standard library only."""
import csv, json, sys, math, statistics as st, hashlib
from collections import Counter, defaultdict
from pathlib import Path
from html import escape
from statlib import ttest_ind

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def run(plan, dest):
    p=Path(plan).resolve()
    cfg=json.loads(p.read_text(encoding="utf-8-sig"))
    src=p.parent/cfg["file"]
    d=Path(dest)
    d.mkdir(parents=True,exist_ok=False)
    def save(name,x):
        (d/name).write_text(json.dumps(x,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf8")
    def table(name,rows,fields):
        with (d/name).open("w",encoding="utf8",newline="") as f:
            w=csv.DictWriter(f,fieldnames=fields)
            w.writeheader();w.writerows(rows)
    def load(path):
        with path.open(encoding="utf-8-sig",newline="") as f:
            r=csv.DictReader(f,delimiter=cfg.get("delimiter",",") if path==src else ",")
            if not r.fieldnames or len(set(r.fieldnames))!=len(r.fieldnames):raise ValueError("ambiguous header")
            return r.fieldnames,list(r)
    hashes={"source":digest(src),"plan":digest(p),"pipeline":digest(Path(__file__)),"statistics":digest(Path(__file__).with_name("statlib.py"))}
    save("input.json",hashes)
    cols,raw=load(src)
    keys=[cfg[k] for k in ("id","group","value")]
    if len(set(keys))!=3 or not set(keys+([cfg["unit"]] if cfg.get("unit") else []))<=set(cols):raise ValueError("check field map")
    if any(None in r or None in r.values() for r in raw):raise ValueError("ragged CSV")
    counts=Counter(r[keys[0]].strip() for r in raw)
    ledger=[];missing=set(map(str,cfg.get("missing",[])))|{""}
    for i,r in enumerate(raw,1):
        k,g,v=[r[x].strip() for x in keys]
        u=r[cfg["unit"]].strip() if cfg.get("unit") else cfg["target"]
        x=None
        if not k or not g:reason="missing_key"
        elif counts[k]>1:reason="ambiguous_id"
        elif v in missing:reason="missing"
        elif u!=cfg["target"] and u not in cfg.get("factors",{}):reason="unknown_unit"
        else:
            factor=1.0 if u==cfg["target"] else float(cfg["factors"][u])
            if not math.isfinite(factor) or factor<=0:raise ValueError("invalid factor")
            try:x=float(v)*factor
            except ValueError:reason="non_numeric"
            else:
                if not math.isfinite(x):reason="non_finite";x=None
                elif not cfg.get("min",-math.inf)<=x<=cfg.get("max",math.inf):reason="outside_limits"
                else:reason="keep"
        ledger.append(dict(record=i,id=k,group=g,raw=r[keys[2]],unit=u,value=x,reason=reason))
    table("audit.csv",ledger,["record","id","group","raw","unit","value","reason"])
    kept=[{k:r[k] for k in ("record","id","group","value")} for r in ledger if r["reason"]=="keep"]
    # Independent round-trip reconciliation. A row may have exactly one terminal status.
    reread=load(d/"audit.csv")[1]
    if [int(r["record"]) for r in reread]!=list(range(1,len(raw)+1)):raise ValueError("broken lineage")
    by_group=defaultdict(Counter)
    for r in reread:by_group[r["group"]][r["reason"]]+=1
    if sum(c["keep"] for c in by_group.values())!=len(kept):raise ValueError("count mismatch")
    save("attrition.json", {g:dict(total=sum(c.values()),retained=c["keep"],excluded=sum(c.values())-c["keep"],by_reason=dict(c)) for g,c in by_group.items()})
    table("clean.csv",kept,["record","id","group","value"])
    if not kept:raise ValueError("no eligible rows; inspect audit.csv")
    groups=defaultdict(list)
    for r in load(d/"clean.csv")[1]:groups[r["group"]].append(float(r["value"]))
    stats=[dict(group=g,n=len(a),mean=st.mean(a),median=st.median(a),sd=st.stdev(a) if len(a)>1 else None,unit=cfg["target"]) for g,a in sorted(groups.items())]
    table("summary.csv",stats,list(stats[0]))
    test={"status":"descriptive only"}
    if cfg.get("independent_welch") and len(stats)==2:
        a,b=sorted(groups)
        z=ttest_ind(groups[a],groups[b])
        if z and z["p"] is not None:test=dict(method="Welch two-sided",contrast=[a,b],**z)
        else:test={"status":"insufficient observations or zero standard error"}
    save("test.json",test)
    rows=load(d/"summary.csv")[1]
    low=min(map(min,groups.values()));high=max(map(max,groups.values()))
    def axis(x):return 230+430*(x-low)/(high-low) if high>low else 445
    svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="940" height="{95+len(rows)*65}"><rect width="100%" height="100%" fill="white"/><g font-family="sans-serif" font-size="14" fill="#18394c">',f'<text x="16" y="22">Raw observations and mean ({escape(cfg["target"])})</text>']
    report=[f'# {cfg["value"]} ({cfg["target"]})',f'Included {len(kept)} of {len(raw)}. Exclusions and conversions: audit.csv. No imputation.']
    for idx,r in enumerate(rows):
        g=r["group"];a=groups[g];y=62+65*idx
        if int(r["n"])!=len(a) or not math.isclose(float(r["mean"]),math.fsum(a)/len(a),abs_tol=1e-12):raise ValueError("readback mismatch")
        label=f'{g} (n={len(a)})'
        report.append(f'{label}: mean {r["mean"]}, median {r["median"]}, sample SD {r["sd"] or "NA"}.')
        svg.append(f'<text x="16" y="{y}">{escape(label)}</text><line x1="230" x2="660" y1="{y}" y2="{y}" stroke="#bbb"/>')
        for j,v in enumerate(a):svg.append(f'<circle cx="{axis(v)}" cy="{y+((j%5)-2)*4}" r="3" fill="#147e85" opacity=".6"><title>{v}</title></circle>')
        svg.append(f'<rect x="{axis(float(r["mean"]))-2}" y="{y-16}" width="4" height="32" fill="#a5360f"/><text x="685" y="{y}">mean {float(r["mean"]):.6g}</text>')
    for t in range(5 if high>low else 1):
        v=low+(high-low)*t/4
        svg.append(f'<text x="{axis(v)}" y="{len(rows)*65+57}" text-anchor="middle">{v:.5g}</text>')
    (d/"figure.svg").write_text("".join(svg)+"</g></svg>",encoding="utf8")
    report+=["Dots are records. Vertical jitter separates observations. The vertical bar marks the mean.",json.dumps(test,ensure_ascii=False),"Associations do not establish causation. Review exclusions, independence and sampling before inference."]
    (d/"report.md").write_text("\n\n".join(report),encoding="utf8")
    if digest(src)!=hashes["source"] or digest(p)!=hashes["plan"]:raise ValueError("input changed")
    save("manifest.json",dict(inputs=hashes,counts=Counter(r["reason"] for r in ledger),files={f.name:digest(f) for f in sorted(d.iterdir())}))
if __name__=="__main__":run(*sys.argv[1:])
