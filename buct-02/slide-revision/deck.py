"""Run with Python and python-pptx. Shape coordinates are in inches."""
import json,sys,hashlib,shutil,subprocess
from pathlib import Path
from pptx import Presentation
from pptx.util import Inches,Pt
from PIL import Image
def inventory(p):
    return [[l.name,[[s.placeholder_format.idx,s.name,str(s.placeholder_format.type)] for s in l.placeholders]] for l in p.slide_layouts]
def build(j,out):
    out=Path(out);out.mkdir(exist_ok=True,parents=True)
    p=Presentation(j['source']) if j.get('source') else Presentation()
    if j.get('template_only'):
        if not j.get('source') or not j['pages'] or any('edit' in page for page in j['pages']):
            raise ValueError('template_only requires a source and new pages exclusively')
        # Preserve master, layouts and themes. Never modify the source on disk.
        ids=p.slides._sldIdLst
        for node in list(ids):
            p.part.drop_rel(node.rId)
            ids.remove(node)
    changes=[];evidence=[]; touched=set()
    def state(s):return [(o.shape_id,o.name,getattr(o,'text',None),*[getattr(o,x) for x in ('left','top','width','height')]) for o in s.shapes]
    before=[state(s) for s in p.slides]
    for page in j['pages']:
        if 'edit' in page:
            n=page['edit'];assert 1<=n<=len(before);s=p.slides[n-1]
        else:
            s=p.slides.add_slide(p.slide_masters[page.get('master',0)].slide_layouts[page['layout']]);n=len(p.slides)
        touched.add(n)
        evidence.append(dict(page=n,claim=page['claim'],sources=page['sources'],limits=page.get('limits',[])))
        for f in page['fields']:
            if 'table' in f:
                data=f['table']
                if not data or not data[0] or any(len(row)!=len(data[0]) for row in data):raise ValueError('ragged table')
                obj=s.shapes.add_table(len(data),len(data[0]),*[Inches(v) for v in f['box']])
                for ri,row in enumerate(data):
                    for ci,val in enumerate(row):
                        if val is None:raise ValueError('supply a source-backed display string for missing data')
                        obj.table.cell(ri,ci).text=str(val)
                changes.append([n,'editable table',obj.shape_id]);continue
            if 'image' in f:
                x,y,w,h=f['box'];im=Image.open(f['image']);ratio=min(w/im.width,h/im.height)
                a,b=im.width*ratio,im.height*ratio
                s.shapes.add_picture(f['image'],*[Inches(v) for v in (x+(w-a)/2,y+(h-b)/2,a,b)])
                changes.append([n,'picture',f['image'],hashlib.sha256(Path(f['image']).read_bytes()).hexdigest()])
                continue
            if 'id' in f:o=next(o for o in s.shapes if o.shape_id==f['id'])
            elif 'slot' in f:o=s.placeholders[f['slot']]
            else:o=s.shapes.add_textbox(*[Inches(v) for v in f['box']])
            old=o.text
            if 'was' in f and old!=f['was']:raise ValueError('stale edit')
            changes.append([n,o.shape_id,old,f['text']])
            tf=o.text_frame
            if 'id' in f and old==f['text'] and 'pt' not in f:continue
            if 'id' in f and 'pt' not in f and old and '\n' not in old+f['text'] and len(tf.paragraphs)==1:
                # Replace only a changed span within a single run. Keep superscripts and links.
                new=f['text']; left=right=0
                while left<min(len(old),len(new)) and old[left]==new[left]:left+=1
                while right<min(len(old),len(new))-left and old[-1-right]==new[-1-right]:right+=1
                end=len(old)-right
                pos=0
                for run in tf.paragraphs[0].runs:
                    if pos<=left and end<=pos+len(run.text):
                        run.text=run.text[:left-pos]+new[left:len(new)-right]+run.text[end-pos:]
                        break
                    pos+=len(run.text)
                if o.text==new:continue
                if len(tf.paragraphs[0].runs)>1 and not f.get('allow_reflow'):
                    raise ValueError('edit crosses formatting boundaries; split edit or explicitly allow_reflow')
            tf.word_wrap=True
            for i,line in enumerate(f['text'].split('\n')):
                para=tf.paragraphs[i] if i<len(tf.paragraphs) else tf.add_paragraph()
                if para.runs:
                    para.runs[0].text=line
                    for run in para.runs[1:]:run.text=''
                else:para.text=line
                if f.get('pt'):
                    for run in para.runs:run.font.size=Pt(f['pt'])
            for para in tf.paragraphs[i+1:]:
                tf._txBody.remove(para._p)
            if o.text!=f['text']:raise ValueError('text mismatch after edit')
        if 'notes' in page:s.notes_slide.notes_text_frame.text=page['notes']
    dest=out/'deck.pptx'
    if j.get('source') and Path(j['source']).resolve()==dest.resolve():raise ValueError('preserve original')
    p.save(dest);check=Presentation(dest);audit=[]
    for n,s in enumerate(check.slides,1):
        if n not in touched and state(s)!=before[n-1]:raise ValueError('unexpected change')
        issues=[];rects=[]
        for o in s.shapes:
            if o.is_placeholder and o.has_text_frame and not o.text:continue
            x,y,w,h=o.left,o.top,o.width,o.height
            if None in (x,y,w,h):continue
            if min(x,y)<0 or x+w>check.slide_width+10 or y+h>check.slide_height+10:issues.append(['outside',o.name])
            for a,b,c,d,name in rects:
                if min(x+w,c)-max(x,a)>Pt(2) and min(y+h,d)-max(y,b)>Pt(2):issues.append(['inspect overlap',name,o.name])
            rects.append((x,y,x+w,y+h,o.name))
        audit.append(dict(page=n,layout=s.slide_layout.name,objects=state(s),issues=issues))
    report=dict(evidence=evidence,changes=changes,pages=audit,rendered=False)
    def save():(out/'review.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    save()
    if j.get('render') and shutil.which('soffice'):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(['soffice','-env:UserInstallation='+Path(tmp).as_uri(),'--headless','--convert-to','pdf','--outdir',tmp,str(dest.resolve())],check=True,timeout=90)
            shutil.copyfile(Path(tmp)/'deck.pdf',out/'deck.pdf');report['rendered']=True;save()
    return report
if __name__=='__main__':
    if sys.argv[1]=='inspect':
        p=Presentation(sys.argv[2]);print([(m,inventory(master)) for m,master in enumerate(p.slide_masters)])
        for n,s in enumerate(p.slides,1):print(n,[(o.shape_id,o.name,getattr(o,'text','')) for o in s.shapes])
    else:build(json.loads(Path(sys.argv[1]).read_text(encoding='utf8')),sys.argv[2])
