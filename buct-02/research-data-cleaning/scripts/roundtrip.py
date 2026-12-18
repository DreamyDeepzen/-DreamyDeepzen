from clean import Run,fmt_num,lookup_unit
from pathlib import Path
import json,math
rules=json.loads((Path(__file__).resolve().parents[1]/'config/rules.json').read_text())
r=Run(rules,'',{}, {},{},'')
for a,b,x,y in [('K','C',273.15,0),('F','C',32,0),('C','F',100,212),('F','K',-40,233.15),('kg/m3','mg/L',1,1000),('g/m³','mg/L',1,1)]:
 row={'row_key':'T','index':0,'cells':{'v':dict(value=x,kind='numeric',status='ok')}}
 for src,dst,expected in [(a,b,y),(b,a,x)]:
  plan=r.plan_unit(dict(unit=src,target_unit=dst),[row],'v')
  r.apply_unit('v',[row],plan,'test')
  assert math.isclose(row['cells']['v']['value'],expected,abs_tol=1e-10)
assert lookup_unit('ppm',r.registry)[0] is None
assert not r.pick_keys(['treatment','response'],{})
rows=[dict(index=i,raw=dict(a=a,b=b),cells={h:dict(status='ok' if v else 'missing') for h,v in zip('ab',(a,b))}) for i,(a,b) in enumerate([('','1'),('','1'),('x|y','z'),('x','y|z')])]
assert len(r.dedup(rows,['a','b'],'demo')[0])==4
for x in [1.23e-15,0,-3.14159265358979]:assert float(fmt_num(x,rules))==x
print('PASS 12 conversions, no implicit ppm, key safety, small-number round trip')
from clean import unique_csv
used=set()
files=[unique_csv(k,used) for k in ['试验','对照','Table','table_2','table','A/B','A B','a_b']]
assert len(set(n.casefold() for n in files))==8
print('PASS 8 collision-safe table names')
