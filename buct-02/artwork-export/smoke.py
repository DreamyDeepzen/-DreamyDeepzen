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
    if True:
        (temp/'plot.py').write_text('import matplotlib.pyplot as plt\ndef make_figure():\n    f,a=plt.subplots();a.plot([1,2],[1,3]);return f\n')
        for fmt in ('pdf','eps','tiff'):
            j=dict(file_name='sample.'+fmt,format=fmt,width_mm=100,height_mm=75)
            if fmt=='tiff':j.update(dpi=300,color_mode='CMYK',compression='lzw')
            if fmt=='pdf':j.update(fonts_embedded=True)
            save('plan.json',j);call('export_artwork.py','plan.json','plot.py','out')
            a=load('out/preflight.json');assert a['all_pass'],a
        save('plan.json',{**j,'max_bytes':1});call('export_artwork.py','plan.json','plot.py','out')
        assert not load('out/preflight.json')['all_pass']
    save('case.json',{'case_id':'demo'});save('out/result.json',{'case_id':'demo','status':'partial'})
    call('verify.py','case.json','out','status')
    print('PASS',i,flush=True)

if __name__=='__main__':tests(2,Path(__file__).parent)
