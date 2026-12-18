"""Offline final check. Python 3.10+. Never overwrites a deliverable."""
import sys,json,hashlib,zipfile,io
from pathlib import Path
def unique(pairs):
    d={}
    for k,v in pairs:
        if k in d:raise ValueError('duplicate JSON key: '+k)
        d[k]=v
    return d
def read(p):
    def invalid(x):raise ValueError('nonfinite number: '+x)
    return json.loads(p.read_text(encoding='utf-8-sig'),object_pairs_hook=unique,parse_constant=invalid)
def check(doc,schema,loc='$'):
    if not isinstance(schema,dict):return
    kind=schema.get('type')
    actual={dict:'object',list:'array',str:'string',int:'integer',float:'number',bool:'boolean',type(None):'null'}[type(doc)]
    if isinstance(kind,str) and kind in ('object','array','string','integer','number','boolean','null'):
        if kind!=actual and not (kind=='number' and actual=='integer'):raise ValueError(loc+' expected '+kind)
    if isinstance(doc,dict):
        required=schema.get('required',[])
        for k in required if isinstance(required,list) else []:
            if isinstance(k,str) and k not in doc:raise ValueError(loc+' missing '+k)
        props=schema.get('properties',{})
        if isinstance(props,dict):
            for k in doc.keys()&props.keys():check(doc[k],props[k],loc+'.'+k)
    if isinstance(doc,list):
        for i,x in enumerate(doc):check(x,schema.get('items'),loc+'['+str(i)+']')
def audit(case,root,required):
    case=read(Path(case));root=Path(root).resolve()
    result=read(root/'result.json')
    if 'case_id' in case and result.get('case_id')!=case['case_id']:raise ValueError('case_id mismatch')
    schema=case.get('output_contract',{})
    if isinstance(schema,dict):check(result,schema.get('result_schema',schema))
    for item in required:
        p=(root/item).resolve()
        if not p.is_relative_to(root) or not p.is_file():raise ValueError('missing/unsafe: '+item)
    files={}
    for p in sorted(root.rglob('*')):
        if p.is_symlink():raise ValueError('link: '+p.name)
        if not p.is_file():continue
        if not p.stat().st_size:raise ValueError('empty: '+p.name)
        if p.suffix.lower()=='.json':read(p)
        if p.suffix.lower() in ('.pptx','.docx','.xlsx'):
            with zipfile.ZipFile(p) as z:
                if z.testzip():raise ValueError('CRC: '+p.name)
                if p.suffix.lower()=='.pptx' and 'ppt/presentation.xml' not in z.namelist():raise ValueError('invalid deck')
        files[p.relative_to(root).as_posix()]={'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    return files
def test():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as t:
        base=Path(t); out=base/'out';out.mkdir()
        src=base/'case.json'
        src.write_text('{"case_id":"T","output_contract":{"required":["fig"],"properties":{"fig":{"type":"array","items":{"type":"number"}}}}}')
        f=out/'result.json';f.write_text('{"case_id":"T","fig":[0]}')
        assert audit(src,out,['result.json'])
        for bad in ['{"case_id":"T"}','{"case_id":"T","fig":[true]}','{"case_id":"X","fig":[]}','{"case_id":"T","fig":[],"fig":[]}','{"case_id":"T","fig":[NaN]}']:
            f.write_text(bad)
            try:audit(src,out,[])
            except ValueError:continue
            raise AssertionError(bad)
        print('PASS contract: valid zero, missing key, nested type, ID mismatch, duplicate key, NaN')
if __name__=='__main__':
    if sys.argv[1:]==['--test']:test()
    else:print(json.dumps(audit(sys.argv[1],sys.argv[2],sys.argv[3:]),indent=2))
