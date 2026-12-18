"""Read-only SQLite snapshot or CSV to a consistently keyed analysis input."""
import sqlite3,csv,hashlib,json,sys,math
from pathlib import Path
from collections import Counter
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def quote(x):return '"'+x.replace('"','""')+'"'
def extract(plan,stage):
    cfg=json.loads(Path(plan).read_text(encoding='utf-8-sig'))
    src=(Path(plan).resolve().parent/cfg['file']).resolve()
    before=sha(src); stage=Path(stage);stage.mkdir(parents=True,exist_ok=False)
    sql=None;table=cfg.pop('sqlite_table',None)
    if table:
        conn=sqlite3.connect(src.as_uri()+'?mode=ro',uri=True)
        try:
            conn.execute('PRAGMA query_only=ON');conn.execute('PRAGMA trusted_schema=OFF')
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():raise ValueError('unknown table')
            order=cfg.pop('order_by',[])
            header=[c[1] for c in conn.execute('PRAGMA table_info('+quote(table)+')')]
            if any(k not in header for k in order):raise ValueError('unknown order field')
            sql='SELECT * FROM '+quote(table)+(' ORDER BY '+','.join(map(quote,order)) if order else '')
            rows=list(conn.execute(sql))
        finally:conn.close()
    else:
        with src.open(encoding='utf-8-sig',newline='') as f:
            rd=csv.reader(f,delimiter=cfg.get('delimiter',','));header=next(rd);rows=list(rd)
    if len(header)!=len(set(header)) or any(len(r)!=len(header) for r in rows):raise ValueError('bad schema')
    if cfg.get('expected_rows') is not None and len(rows)!=cfg['expected_rows']:raise ValueError('snapshot row count')
    if any(isinstance(v,bytes) for r in rows for v in r):raise ValueError('map BLOB fields separately')
    if not cfg.get('id'):
        if cfg.get('each_row_is_observation') is not True:raise ValueError('explicit observation unit required')
        if '__source_row' in header:raise ValueError('reserved column')
        header=['__source_row']+header;rows=[(i,*r) for i,r in enumerate(rows,1)];cfg['id']=header[0]
    if cfg.get('bins'):
        b=cfg.pop('bins');cuts=b['edges'];labels=b['labels']
        if len(labels)!=len(cuts)+1 or sorted(set(cuts))!=cuts or any(not math.isfinite(x) for x in cuts) or len(set(labels))!=len(labels) or cfg['group'] in header:raise ValueError('invalid bins')
        from bisect import bisect_right
        ix=header.index(b['field'])
        def category(v):
            if v is None or str(v).strip() in ['']+cfg.get('missing',[]):return ''
            val=float(v)
            return labels[bisect_right(cuts,val)] if math.isfinite(val) else ''
        rows=[(*r,category(r[ix])) for r in rows];header.append(cfg['group'])
    f=stage/'snapshot.csv'
    with f.open('w',encoding='utf8',newline='') as stream:
        w=csv.writer(stream);w.writerow(header);w.writerows(rows)
    if sha(src)!=before:raise ValueError('input changed')
    (stage/'source.json').write_text(json.dumps(dict(sha256=before,plan_sha256=sha(Path(plan)),sql=sql,rows=len(rows),columns=header,snapshot=sha(f),null_counts={h:sum(r[i] is None for r in rows) for i,h in enumerate(header)}),indent=2))
    cfg.update(file=f.name,delimiter=',')
    prepared=stage/'analysis.json';prepared.write_text(json.dumps(cfg))
    from pipeline import run
    run(prepared,stage/'report')
    with (stage/'report'/'clean.csv').open(encoding='utf8',newline='') as stream:kept=list(csv.DictReader(stream))
    from decimal import Decimal
    by={}
    for item in kept:
        original=rows[int(item['record'])-1]
        group=str(original[header.index(cfg['group'])]).strip()
        unit=str(original[header.index(cfg['unit'])]).strip() if cfg.get('unit') else cfg['target']
        value=Decimal(str(original[header.index(cfg['value'])]))*Decimal(str(1 if unit==cfg['target'] else cfg['factors'][unit]))
        if group!=item['group'] or not math.isclose(float(value),float(item['value']),rel_tol=1e-12):raise ValueError('source mismatch')
        by.setdefault(group,[]).append(value)
    with (stage/'report'/'summary.csv').open(encoding='utf8',newline='') as stream:summary=list(csv.DictReader(stream))
    if len(summary)!=len(by):raise ValueError('group count')
    for row in summary:
        vals=by[row['group']]
        if len(vals)!=int(row['n']) or not math.isclose(float(sum(vals)/len(vals)),float(row['mean']),rel_tol=1e-12,abs_tol=1e-12):raise ValueError('mean mismatch')
    (stage/'reconciled.json').write_text(json.dumps({k:{'n':len(v),'sum':str(sum(v))} for k,v in by.items()}))
if __name__=='__main__':extract(*sys.argv[1:])
