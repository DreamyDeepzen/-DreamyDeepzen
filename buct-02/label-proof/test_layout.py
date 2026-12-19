from layout import run
from PIL import Image,ImageDraw
from tempfile import TemporaryDirectory
from pathlib import Path
import sys

def test(root,font):
    src=Image.new('RGBA',(500,160),'white')
    src.putpixel((399,45),(3,4,5,0))
    draw=ImageDraw.Draw(src)
    draw.rectangle((10,20,50,36),fill='blue')
    draw.line((205,5,205,150),fill='red',width=5)
    src.save(root/'a.png')
    clean=Image.new('RGBA',src.size,'pink')
    clean.paste('white',(10,20,51,37))
    clean.save(root/'b.png')
    t='信号强度 Signal intensity at 10 μm'
    a=dict(id='L',text=t,parts=['信号强度 ',t[5:]],font=font,index=2,box=[110,0,300,150],
           alternates=[[1,0,200,155]],min_px=17,max_px=24,keep_together=['10 μm'],erase=[[10,20,51,37]])
    j=dict(original=root/'a.png',edited=root/'b.png',language='both',expected_language='both',
           targets={'L':t},labels=[a],protected_boxes=[[200,0,210,160]])
    r=run(j,root)['labels'][0]
    assert ''.join(r['lines'])==t and any('10 μm' in p for p in r['lines'])
    assert r['box'][2]==200 and r['match'] is None
    im=Image.open(root/'corrected.png')
    assert im.crop((200,0,500,160)).tobytes()==src.crop((200,0,500,160)).tobytes()
    assert (255,192,203,255) not in dict((c,n) for n,c in im.getcolors(100000))
    print('PASS',r)
    for lang,label in [('zh','细胞核'),('en','DNA 10 μm')]:
        j.update(language=lang,expected_language=lang,targets={'L':label})
        a.update(text=label,parts=[label],keep_together=[],observed=label+'!')
        assert run(j,root)['labels'][0]['match'] is False
    for change in [dict(language='zh'),dict(targets={}),dict(targets={'L':'DNA 10 µm'}),dict(protected_boxes=[[0,0,500,160]])]:
        try:run({**j,**change},root)
        except ValueError:continue
        raise AssertionError(change)
    print('PASS zh/en, independent mismatch, version, inventory, micro sign, blocked region')
if __name__=='__main__':
    with TemporaryDirectory() as folder:test(Path(folder),sys.argv[1])
