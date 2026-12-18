from pathlib import Path
from PIL import Image,ImageDraw
import json,sys

def tests(i,root):
    import subprocess
    root=root.resolve()
    temp=Path('scratch')/str(i);temp.mkdir(exist_ok=True,parents=True)
    def save(f,j):(temp/f).write_text(json.dumps(j,ensure_ascii=False),encoding='utf8')
    def load(f):return json.loads((temp/f).read_text(encoding='utf8'))
    def call(*args):subprocess.run([sys.executable,str(root/args[0]),*args[1:]],cwd=temp,check=True)
    if i<2:
        im=Image.new('RGB',(100,80),'white');ImageDraw.Draw(im).rectangle((2,2,21,21),fill='red');im.save(temp/'a.png')
        if True:
            im.putpixel((90,50),(0,0,0));im.putpixel((4,4),(0,0,0));im.save(temp/'b.png')
            j=dict(original='a.png',edited='b.png',language='en',labels=[dict(text='μm',observed='um',box=[2,2,22,22])])
            save('plan.json',j);call('art.py','plan.json','out')
            a=load('out/audit.json');assert not a['labels'][0]['match'] and a['model_drift_bbox'] and not a['outside_difference']
            assert Image.open(temp/'out/corrected.png').getpixel((4,4))==(0,0,0)
    save('case.json',{'case_id':'demo'});save('out/result.json',{'case_id':'demo','status':'partial'})
    call('verify.py','case.json','out','status')
    print('PASS',i,flush=True)

if __name__=='__main__':tests(1,Path(__file__).parent)
