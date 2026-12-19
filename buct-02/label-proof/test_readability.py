from layout import run
from tempfile import TemporaryDirectory
from PIL import Image,ImageDraw
from pathlib import Path
import sys
with TemporaryDirectory() as tmp:
    root=Path(tmp)
    src=Image.new('RGBA',(400,100),'black')
    src.paste('white',(200,0,400,100))
    clean=src.copy()
    mask=Image.new('L',src.size)
    for pic,color in [(mask,255),(src,'red')]:
        ImageDraw.Draw(pic).line((98,0,103,99),color,width=3)
    src.save(root/'src.png');clean.save(root/'clean.png');mask.save(root/'mask.png')
    items=[dict(id=str(i),box=[200*i,0,200*i+200,100],text='10 μm',erase=[[200*i,0,200*i+200,100]],
                ink='auto',font=sys.argv[1],min_px=22,max_px=22,shift_px=50,keep_together=['10 μm']) for i in range(2)]
    j=dict(language='en',expected_language='en',targets={'0':'10 μm','1':'10 μm'},original=root/'src.png',
           edited=root/'clean.png',protect_mask=root/'mask.png',labels=items)
    report=run(j,root)
    a,b=report['labels']
    assert a['ink']=='white' and b['ink']=='black' and a['shift']!=[0,0] and b['shift']==[0,0]
    assert a['contrast_p05']==b['contrast_p05']==21
    im=Image.open(root/'corrected.png')
    assert Image.composite(im,src,mask).tobytes()==src.tobytes()
    print('PASS 22px, dark and light backgrounds, diagonal leader preserved, shift',a['shift'])
    j['reviewed_sha256']=report['sha256']
    for o in items:o['observed']='10 μm'
    assert all(t['match'] for t in run(j,root)['labels'])
    def reject(reason):
        try:run(j,root)
        except ValueError as e:assert reason in str(e)
        else:raise AssertionError(reason)
    items[1]['ink']='white';reject('contrast')
    items[1]['ink']='#123456';reject('stale review')
    items[1]['ink']='auto';items[0]['shift_px']=0;reject('protected')
    print('PASS reject white on white, obsolete review and locked collision')
