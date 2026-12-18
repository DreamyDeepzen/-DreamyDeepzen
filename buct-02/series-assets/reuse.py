"""Verify reusable SVG elements, declared relationships and image references."""
from pathlib import Path
from collections import Counter
from xml.etree import ElementTree as ET
import hashlib,sys,json,copy
def tag(e):return e.tag.split('}')[-1]
def href(e):return e.get('href',e.get('{http://www.w3.org/1999/xlink}href',''))
def digest(node):
    n=copy.deepcopy(node);n.tail=None
    return hashlib.sha256(ET.canonicalize(ET.tostring(n,encoding='unicode')).encode()).hexdigest()
def inspect(plan,root):
    references={};results=[]
    for item in plan['figures']:
        f=root/item['file'];data=f.read_bytes()
        if b'<!DOCTYPE' in data.upper():raise ValueError('no DTD')
        doc=ET.fromstring(data);idx={};issues=[];seen=Counter();styles={}
        if tag(doc)!='svg':raise ValueError('expected SVG')
        for el in doc.iter():
            key=el.get('id')
            if key:
                if key in idx:issues.append(['duplicate id',key])
                idx[key]=el
            ref=href(el)
            if ref and not ref.startswith(('#','data:')):issues.append(['external reference',key])
        parents={child:node for node in doc.iter() for child in node}
        def hidden(el):
            while el is not None:
                if tag(el) in ('defs','symbol','clipPath','mask','pattern','marker'):return True
                style={k:el.get(k) for k in ('display','opacity','visibility')}
                for pair in el.get('style','').split(';'):
                    if ':' in pair:
                        key,val=pair.split(':',1);style[key.strip()]=val.strip()
                if style['display']=='none' or style['visibility'] in ('hidden','collapse'):return True
                try:
                    if float((style['opacity'] or '1').rstrip('%'))==0:return True
                except ValueError:pass
                el=parents.get(el)
            return False
        for el in doc.iter():
            if tag(el)!='use' or hidden(el):continue
            ref=href(el);key=ref[1:]
            if not ref.startswith('#') or key not in idx:issues.append(['broken use',ref]);continue
            if key not in plan['asset_ids']:continue
            for attr,val in plan.get('use_style',{}).get(key,{}).items():
                if el.get(attr)!=val:issues.append(['style mismatch',key,attr])
            seen[key]+=1
            sig=digest(idx[key])
            if references.setdefault(key,sig)!=sig:issues.append(['definition changed',key])
            styles.setdefault(key,[]).append({k:el.get(k) for k in ('fill','stroke','stroke-width','transform','style','class')})
        if dict(seen)!=item['expected']:issues.append(['count',dict(seen),item['expected']])
        if 'viewBox' in item and doc.get('viewBox')!=item['viewBox']:issues.append(['viewBox'])
        for edge in item.get('edges',[]):
            el=idx.get(edge['id'])
            if el is None or hidden(el) or any(el.get(k)!=v for k,v in edge['attributes'].items()):issues.append(['connector',edge['id']])
        results.append(dict(file=item['file'],sha256=hashlib.sha256(data).hexdigest(),counts=dict(seen),styles=styles,issues=issues))
    return dict(figures=results,definitions=references,scope='XML identity and declared attributes only. Review rendered visibility, occlusion, inherited styles and connector endpoints.')
if __name__=='__main__':
    p=Path(sys.argv[1]);r=inspect(json.loads(p.read_text(encoding='utf8')),p.parent)
    print(json.dumps(r,indent=2,ensure_ascii=False));sys.exit(any(i['issues'] for i in r['figures']))
