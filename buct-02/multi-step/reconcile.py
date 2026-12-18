"""Cross-check a delivered pipeline directory independently of the generating code."""
import csv, json, statistics, hashlib, math, sys
from collections import Counter,defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET

def audit(root):
    d=Path(root)
    def rows(name):
        with (d/name).open(encoding='utf8',newline='') as f:return list(csv.DictReader(f))
    data=rows('clean.csv');summary=rows('summary.csv');ledger=rows('audit.csv')
    def require(ok,why):
        if not ok:raise ValueError(why)
    expected=[(r['record'],r['id'],r['group'],r['value']) for r in ledger if r['reason']=='keep']
    require(expected==[(r['record'],r['id'],r['group'],r['value']) for r in data],'ledger mismatch')
    require([int(r['record']) for r in ledger]==list(range(1,len(ledger)+1)),'ledger gaps')
    by=defaultdict(list)
    for r in data:by[r['group']].append(float(r['value']))
    require(len(summary)==len(by) and {r['group'] for r in summary}==set(by),'group coverage')
    text=(d/'report.md').read_text(encoding='utf8')
    for r in summary:
        x=by[r['group']];n=len(x)
        require(n==int(r['n']),'count mismatch')
        for k,v in [('mean',math.fsum(x)/n),('median',statistics.median(x)),('sd',statistics.stdev(x) if n>1 else None)]:
            require((r[k]=='' if v is None else math.isclose(float(r[k]),v,abs_tol=1e-12)),k+' mismatch')
        require(f"{r['group']} (n={n}): mean {r['mean']}, median {r['median']}, sample SD {r['sd'] or 'NA'}." in text,'report mismatch')
    dots=ET.parse(d/'figure.svg').findall('.//{*}circle')
    require(Counter(float(dot.find('{*}title').text) for dot in dots)==Counter(float(r['value']) for r in data),'chart data mismatch')
    manifest=json.loads((d/'manifest.json').read_text())
    require(manifest['counts']==dict(Counter(r['reason'] for r in ledger)),'reason count')
    for name,digest in manifest['files'].items():
        if Path(name).name!=name:raise ValueError('bad file name')
        require(hashlib.sha256((d/name).read_bytes()).hexdigest()==digest,'file changed '+name)
    return {'rows':len(ledger),'included':len(data),'groups':len(by),'plotted':len(dots)}
if __name__=='__main__':print(json.dumps(audit(sys.argv[1])))
