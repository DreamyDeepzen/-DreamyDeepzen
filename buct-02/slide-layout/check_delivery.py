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
    if schema is False:raise ValueError(loc+' disallowed')
    if not isinstance(schema,dict):return
    def same(a,b):
        if isinstance(a,bool)!=isinstance(b,bool):return False
        return a==b
    if 'const' in schema and not same(doc,schema['const']):raise ValueError(loc+' const')
    if isinstance(schema.get('enum'),list) and not any(same(doc,e) for e in schema['enum']):raise ValueError(loc+' enum')
    if isinstance(doc,str):
        if not schema.get('minLength',0)<=len(doc)<=schema.get('maxLength',float('inf')):raise ValueError(loc+' length')
    if type(doc) in (int,float):
        import math
        if isinstance(doc,float) and not math.isfinite(doc):raise ValueError(loc+' overflow')
        if not schema.get('minimum',-math.inf)<=doc<=schema.get('maximum',math.inf):raise ValueError(loc+' range')
    if isinstance(doc,list):
        if not schema.get('minItems',0)<=len(doc)<=schema.get('maxItems',float('inf')):raise ValueError(loc+' items')
    kind=schema.get('type')
    actual={dict:'object',list:'array',str:'string',int:'integer',float:'number',bool:'boolean',type(None):'null'}[type(doc)]
    if isinstance(kind,list) and actual not in kind and not (actual=='integer' and 'number' in kind):raise ValueError(loc+' union type')
    if isinstance(kind,str) and kind in ('object','array','string','integer','number','boolean','null'):
        if kind!=actual and not (kind=='number' and actual=='integer'):raise ValueError(loc+' expected '+kind)
    if isinstance(doc,dict):
        required=schema.get('required',[])
        for k in required if isinstance(required,list) else []:
            if isinstance(k,str) and k not in doc:raise ValueError(loc+' missing '+k)
        props=schema.get('properties',{})
        if isinstance(props,dict):
            if schema.get('additionalProperties') is False and 'patternProperties' not in schema and doc.keys()-props.keys():raise ValueError(loc+' extra '+str(sorted(doc.keys()-props.keys())))
            for k in doc.keys()&props.keys():check(doc[k],props[k],loc+'.'+k)
    if isinstance(doc,list):
        for i,x in enumerate(doc):check(x,schema.get('items'),loc+'['+str(i)+']')
def audit(case,root,required):
    case=read(Path(case));root=Path(root).resolve()
    result=read(root/'result.json')
    if 'case_id' in case and result.get('case_id')!=case['case_id']:raise ValueError('case_id mismatch')
    schema=case.get('output_contract',{})
    if isinstance(schema,dict):check(result,schema.get('result_schema',schema))
    if isinstance(schema,dict):
        for field in ('required_fields','required_output_fields'):
            fields=schema.get(field,[])
            for key in fields if isinstance(fields,list) else []:
                if isinstance(key,str) and key not in result:raise ValueError('missing '+key)
        files=schema.get('required_files',[])
        if isinstance(files,list):required=list(required)+[f for f in files if isinstance(f,str)]
    for item in required:
        p=(root/item).resolve()
        if not p.is_relative_to(root) or not p.is_file():raise ValueError('missing/unsafe: '+item)
    files={}
    for p in sorted(root.rglob('*')):
        if p.is_symlink():raise ValueError('link: '+p.name)
        if not p.is_file():continue
        if not p.stat().st_size:raise ValueError('empty: '+p.name)
        suffix=p.suffix.lower()
        if suffix=='.json':read(p)
        if suffix in ('.png','.jpg','.jpeg','.tiff','.tif'):
            from PIL import Image
            with Image.open(p) as im:
                if im.format!=dict(png='PNG',jpg='JPEG',jpeg='JPEG',tiff='TIFF',tif='TIFF')[suffix[1:]]:raise ValueError('format mismatch '+p.name)
                im.load()
        if suffix=='.svg':
            from xml.etree import ElementTree as ET
            if ET.parse(p).getroot().tag.split('}')[-1]!='svg':raise ValueError('not SVG')
        if suffix=='.pdf':
            with p.open('rb') as stream:
                if not stream.read(5)==b'%PDF-':raise ValueError('PDF header')
                stream.seek(max(0,p.stat().st_size-1024))
                if b'%%EOF' not in stream.read():raise ValueError('PDF truncated')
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
        for value,rule in [(True,{'enum':[1]}),([],{'minItems':1}),('ok',{'type':['integer','null']}),(3,{'maximum':2}),({'extra':1},{'additionalProperties':False}),('',{'minLength':1})]:
            try:check(value,rule)
            except ValueError:continue
            raise AssertionError(value)
        print('PASS extra fields, type unions, booleans, counts, length, range')
        print('PASS contract: valid zero, missing key, nested type, ID mismatch, duplicate key, NaN')
if __name__=='__main__':
    if sys.argv[1:]==['--test']:test()
    else:print(json.dumps(audit(sys.argv[1],sys.argv[2],sys.argv[3:]),indent=2))
