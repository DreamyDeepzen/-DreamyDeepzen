from compose import draw
import json,tempfile
from pathlib import Path
from PIL import Image,ImageDraw
with tempfile.TemporaryDirectory() as tmp:
    d=Path(tmp);out=d/'result'
    master=Image.new('RGBA',(24,14))
    ImageDraw.Draw(master).ellipse((2,2,21,11),fill='red')
    master.save(d/'icon.png')
    src=Image.new('RGBA',(120,90),'white')
    ImageDraw.Draw(src).line((65,0,65,89),fill='black')
    src.save(d/'orig.png')
    Image.new('RGBA',src.size,'yellow').save(d/'model.png')
    plan=dict(assets={'A':dict(file='icon.png')},style={'font':'Sans','color':'red'},figures=[])
    p=d/'plan.json'
    for i in range(2):
        plan['figures'].append(dict(original='orig.png',edited='model.png',output=str(i)+'.png',
           expected={'A':1},protected=[[65,0,66,90]],erase=[[0,0,70,50]],
           objects=[dict(instance='first',id='A',box=[10,10,50,50] if not i else [80,30,100,70])]))
    def run():
        p.write_text(json.dumps(plan))
        return draw(p,out)
    m=run()
    for i,box in enumerate([(10,20,50,40),(80,45,100,55)]):
        im=Image.open(out/(str(i)+'.png'))
        assert m['figures'][i]['objects'][0]['placed']==box
        assert im.getpixel(((box[0]+box[2])//2,(box[1]+box[3])//2))==(255,0,0,255)
        assert im.crop((65,0,66,90)).tobytes()==src.crop((65,0,66,90)).tobytes()
        assert im.getpixel((115,10))==src.getpixel((115,10))
    print('PASS 2 panels, transparent masters at 2 scales, outside pixels and connector')
    def reject(reason):
        try:run()
        except ValueError as e:assert reason in str(e)
        else:raise AssertionError(reason)
    f=plan['figures'][-1]
    f['expected']['A']=2;reject('count')
    f['expected']['A']=1;f['objects'][0]['box']=[50,30,80,70];reject('occluded')
    plan['assets']=m['assets']
    Image.new('RGBA',master.size,'red').save(d/'icon.png');reject('changed master')
    print('PASS reject wrong count, obstructed line and same-color swapped icon')
