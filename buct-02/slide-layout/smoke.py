from pathlib import Path
from PIL import Image,ImageDraw
import json,sys
from pptx import Presentation
def tests(i,root):
    import subprocess
    root=root.resolve()
    temp=Path('scratch')/str(i);temp.mkdir(exist_ok=True,parents=True)
    def save(f,j):(temp/f).write_text(json.dumps(j,ensure_ascii=False),encoding='utf8')
    def load(f):return json.loads((temp/f).read_text(encoding='utf8'))
    def call(*args):subprocess.run([sys.executable,str(root/args[0]),*args[1:]],cwd=temp,check=True)
    if True:
        p=Presentation()
        if i==4:
            for t in ['Keep','Before']:p.slides.add_slide(p.slide_layouts[0]).shapes.title.text=t
        p.save(temp/'source.pptx')
        page=dict(claim='Demo',sources=['Synthetic, p.1'],notes='Explain scope.',fields=[dict(slot=0,text='Demo')])
        if i==4:page.update(edit=2);page['fields'][0]['was']='Before'
        else:page.update(layout=1 if i==5 else 0)
        save('plan.json',dict(source='source.pptx',pages=[page]))
        call('deck.py','plan.json','out');s=Presentation(temp/'out/deck.pptx').slides
        assert s[-1].shapes.title.text=='Demo' and s[-1].notes_slide.notes_text_frame.text=='Explain scope.'
        if i==4:assert s[0].shapes.title.text=='Keep'
        else:assert s[0].slide_layout.name==p.slide_layouts[page['layout']].name
    save('case.json',{'case_id':'demo'});save('out/result.json',{'case_id':'demo','status':'partial'})
    call('verify.py','case.json','out','status')
    print('PASS',i,flush=True)

if __name__=='__main__':tests(5,Path(__file__).parent)
