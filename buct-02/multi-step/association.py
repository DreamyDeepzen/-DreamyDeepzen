"""Independent, complete-pair descriptive analysis of a numeric predictor and outcome."""
import csv,json,math,statistics,sys,hashlib
from pathlib import Path
from html import escape
def run(folder,xfield):
    d=Path(folder)
    src=d/'snapshot.csv'
    if hashlib.sha256(src.read_bytes()).hexdigest()!=json.loads((d/'source.json').read_text())['snapshot']:raise ValueError('modified snapshot')
    cfg=json.loads((d/'analysis.json').read_text())
    if xfield==cfg['value']:raise ValueError('same predictor and endpoint')
    def load(p):
        with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
    rows=load(src);a=load(d/'report'/'clean.csv')
    if not rows or xfield not in rows[0]:raise ValueError('unknown column')
    pairs=[];excluded=[]
    for item in a:
        n=int(item['record']);v=rows[n-1][xfield].strip()
        try:x=float(v)
        except ValueError:x=math.nan
        if v in cfg.get('predictor_missing',[]) or not math.isfinite(x):
            excluded.append(n);continue
        pairs.append((n,x,float(item['value'])))
    if len(pairs)<2:raise ValueError('need at least two complete pairs')
    _,xs,ys=zip(*pairs)
    mx,my=statistics.mean(xs),statistics.mean(ys)
    a2=math.fsum((x-mx)**2 for x in xs);b2=math.fsum((y-my)**2 for y in ys)
    ab=math.fsum((x-mx)*(y-my) for _,x,y in pairs)
    r=ab/math.sqrt(a2*b2) if a2 and b2 else None
    if r is not None and not math.isclose(r,statistics.correlation(xs,ys),abs_tol=1e-12):raise ArithmeticError('correlation mismatch')
    result=dict(predictor=xfield,outcome=cfg['value'],outcome_unit=cfg['target'],n=len(pairs),excluded_after_cleaning=excluded,
                pearson_r=r,slope=ab/a2 if a2 else None,intercept=my-ab/a2*mx if a2 else None,
                limitation='Unadjusted descriptive association only. No causal or predictive validation.')
    (d/'association.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    with (d/'pairs.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['snapshot_row','x','y']);w.writerows(pairs)
    def pos(values,val):return (val-min(values))/(max(values)-min(values)) if max(values)!=min(values) else .5
    svg=['<svg xmlns="http://www.w3.org/2000/svg" width="800" height="530" viewBox="0 0 800 530"><rect width="100%" height="100%" fill="white"/><g font-family="sans-serif" fill="#204055" font-size="13">',
         f'<text x="100" y="30">{escape(cfg["value"])} ({escape(cfg["target"])}) · n={len(pairs)}</text><text x="410" y="512" text-anchor="middle">{escape(xfield)}</text>']
    for values,isx in [(xs,True),(ys,False)]:
        for i in range(6 if min(values)!=max(values) else 1):
            v=min(values)+(max(values)-min(values))*i/5
            p=pos(values,v)
            x,y=(100+640*p,480) if isx else (55,455-400*p)
            path=f'M{x} 55v400' if isx else f'M100 {y}h640'
            svg.append(f'<path d="{path}" stroke="#d7e0ea"/><text x="{x}" y="{y}" text-anchor="middle">{v:.5g}</text>')
    svg.extend(f'<circle cx="{100+640*pos(xs,x)}" cy="{455-400*pos(ys,y)}" r="3.5" fill="#116e78" opacity=".6"><title>row {n}: {x}, {y}</title></circle>' for n,x,y in pairs)
    (d/'scatter.svg').write_text(''.join(svg)+'</g></svg>',encoding='utf8')
    return result
if __name__=='__main__':print(json.dumps(run(*sys.argv[1:]),indent=2))
