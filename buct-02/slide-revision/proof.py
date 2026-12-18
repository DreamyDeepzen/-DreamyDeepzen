"""Round-trip a deck, verify true template links, changed objects and source anchors."""
import json,sys,re,hashlib,unicodedata
from pathlib import Path
from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from lxml import etree
def fingerprint(part):
    return hashlib.sha256(etree.tostring(etree.fromstring(part.blob),method='c14n')).hexdigest()
def lineage(slide):
    layout=slide.slide_layout
    master=layout.slide_master
    theme=master.part.part_related_by(RT.THEME)
    return [fingerprint(p) for p in (layout.part,master.part,theme)]
def state(o):
    return [fingerprint_xml(o._element),[(r.reltype,r.target_ref if r.is_external else hashlib.sha256(r.target_part.blob).hexdigest()) for r in o.part.rels.values() if r.rId in o._element.xpath('.//@r:embed | .//@r:link | .//@r:id')]]
def fingerprint_xml(e):return hashlib.sha256(etree.tostring(e,method='c14n')).hexdigest()
def norm(x):return re.sub(r'\s+',' ',unicodedata.normalize('NFC',x)).strip()
def contains(text,term):
    q=norm(term)
    if not q:return False
    pattern=(r'(?<![\d.,+−-])' if q[:1].isdigit() else '')+re.escape(q)+(r'(?!\d|[.,]\d)' if q[-1:].isdigit() else '')
    return bool(re.search(pattern,norm(text)))

def proof(deck,rules):
    p=Presentation(deck); issues=[]; pages=[]; secs=0
    if len(p.slides)!=rules['slide_count']:issues.append('slide_count')
    ref=Presentation(rules['original']) if rules.get('original') else None
    tpl=Presentation(rules['template']) if rules.get('template') else None
    permitted=set()
    if tpl:
        if (tpl.slide_width,tpl.slide_height)!=(p.slide_width,p.slide_height):issues.append('template dimensions')
        for m in tpl.slide_masters:
            for l in m.slide_layouts:permitted.add((fingerprint(l.part),fingerprint(m.part),fingerprint(m.part.part_related_by(RT.THEME))))
    cache={}
    def source(path):
        if path not in cache:
            if path.lower().endswith('.pdf'):
                from pypdf import PdfReader
                cache[path]=[norm(a.extract_text() or '') for a in PdfReader(path).pages]
            else:cache[path]=list(map(norm,Path(path).read_text(encoding='utf8').split('\f')))
        return cache[path]
    for i,s in enumerate(p.slides,1):
        r=rules['pages'].get(str(i))
        if r is None:issues.append([i,'no page rule']);continue
        line=lineage(s); findings=[];matches=[]
        if tpl and tuple(line) not in permitted:findings.append('layout/master/theme mismatch')
        if r.get('layout') and s.slide_layout.name!=r['layout']:findings.append('wrong layout')
        if r.get('notes') and (not s.has_notes_slide or not s.notes_slide.notes_text_frame.text.strip()):findings.append('empty notes')
        sec=r.get('seconds',0)
        if type(sec)!=int or sec<=0:findings.append('invalid duration')
        else:secs+=sec
        texts=[]
        for o in s.shapes:
            if o.has_text_frame:texts.append(o.text)
            if o.has_table:texts.extend(c.text for c in o.table.iter_cells())
        visible=norm(' '.join(texts))
        for value in r.get('required',[]):
            if not any(contains(t,value) for t in texts):findings.append(['missing text',value])
        for value in r.get('forbidden',[]):
            if any(contains(t,value) for t in texts):findings.append(['obsolete text',value])
        for obj in r.get('targets',[]):
            shape=next((o for o in s.shapes if o.shape_id==obj['id']),None)
            if shape is None:findings.append(['missing shape',obj['id']]);continue
            if 'text' in obj and getattr(shape,'text',None)!=obj['text']:findings.append(['wrong target text',obj['id']])
            if 'slot' in obj and (not shape.is_placeholder or shape.placeholder_format.idx!=obj['slot']):findings.append(['wrong placeholder',obj['id']])
            if 'box' in obj:
                actual=[shape.left,shape.top,shape.width,shape.height]
                if len(obj['box'])!=4 or any(v is None or abs(v/914400-refval)>obj.get('tolerance_inches',0.01) for v,refval in zip(actual,obj['box'])):
                    findings.append(['geometry drift',obj['id']])
        if r.get('evidence_required') and not r.get('evidence'):findings.append('no evidence')
        for e in r.get('evidence',[]):
            q=norm(e['quote']); doc=source(e['file'])
            # A quote starting with 5 cannot silently match 15, -5 or 0.5.
            pattern=(r'(?<![\d.,+−-])' if q[:1].isdigit() else '')+re.escape(q)+(r'(?!\d|[.,]\d)' if q[-1:].isdigit() else '')
            hits=[j for j,x in enumerate(doc,1) if q and re.search(pattern,x)]
            matches.append(dict(quote=q,hits=hits))
            for token in e.get('shared_terms',[]):
                if not contains(q,token) or not any(contains(t,token) for t in texts):
                    findings.append(['source/slide disagreement',token])
            if hits!=[e['page']]:findings.append(['review source',q,hits])
        if 'editable_ids' in r:
            if not ref:raise ValueError('original deck required')
            old=ref.slides[r.get('source_page',i)-1]
            a={o.shape_id:state(o) for o in old.shapes};b={o.shape_id:state(o) for o in s.shapes}
            for k in sorted(set(a)|set(b)):
                if a.get(k)!=b.get(k) and k not in r['editable_ids']:findings.append(['unexpected object change',k])
            if not r.get('allow_notes_edit'):
                notes=lambda slide:slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ''
                if notes(old)!=notes(s):findings.append('protected notes changed')
        pages.append(dict(page=i,layout=s.slide_layout.name,lineage=line,source_matches=matches,review=findings))
        issues.extend([[i,x] for x in findings])
    if secs>rules['budget_seconds']:issues.append('over time')
    return dict(pages=pages,seconds=secs,issues=issues,scope='Structural checks only. Review scientific meaning and rendered slides separately.')
if __name__=='__main__':
    result=proof(sys.argv[1],json.loads(Path(sys.argv[2]).read_text(encoding='utf8')))
    print(json.dumps(result,ensure_ascii=False,indent=2));sys.exit(bool(result['issues']))
