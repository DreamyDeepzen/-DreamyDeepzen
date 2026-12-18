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
            fig=dict(file='a.png',objects=[dict(id='A',box=[2,2,22,22])],expected={'A':1})
            j=dict(assets={'A':dict(file='a.png',color='#ff0000',min_pixels=200)},figures=[fig,{**fig,'expected':{'A':2}}])
            save('plan.json',j);call('art.py','plan.json','out')
            a,b=load('out/audit.json')['inspection'];assert not a['issues'] and b['issues']
    save('case.json',{'case_id':'demo'});save('out/result.json',{'case_id':'demo','status':'partial'})
    call('verify.py','case.json','out','status')
    print('PASS',i,flush=True)

if __name__=='__main__':tests(0,Path(__file__).parent)
