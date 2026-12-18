"""Pixel-level checks after model editing. Coordinates are half-open pixels."""
import json,sys,hashlib
from pathlib import Path
from PIL import Image,ImageChops,ImageDraw,ImageFont,ImageColor
def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def run(j,out):
    out=Path(out);out.mkdir(exist_ok=True,parents=True)
    if 'assets' in j:
        assets={}
        for k,v in j['assets'].items():
            assets[k]={**v,'sha256':digest(v['file'])}
        reports=[]
        for item in j['figures']:
            im=Image.open(item['file']).convert('RGBA')
            if 'size' in item and list(im.size)!=item['size']:raise ValueError('canvas size changed')
            counts={};errors=[]
            for o in item['objects']:
                k=o['id'];counts[k]=counts.get(k,0)+1
                x,y,w,h=o['box']
                if not (0<=x<w<=im.width and 0<=y<h<=im.height):errors.append([k,'bbox']);continue
                patch=im.crop((x,y,w,h))
                rgb=ImageColor.getrgb(assets[k]['color'])
                pixels=patch.get_flattened_data() if hasattr(patch,'get_flattened_data') else patch.getdata()
                n=sum(c[3]>0 and max(abs(a-b) for a,b in zip(c,rgb))<=j.get('tolerance',16) for c in pixels)
                if n<assets[k].get('min_pixels',1):errors.append([k,'color',n])
            if counts!=item['expected']:errors.append(['count',counts])
            reports.append(dict(file=item['file'],sha256=digest(item['file']),counts=counts,issues=errors))
        report={**j,'assets':assets,'inspection':reports,'scope':'Manual boxes. Color and declared count only. Verify identities and arrows separately.'}
    else:
        base=Image.open(j['original']).convert('RGB')
        im=Image.open(j['edited']).convert('RGB')
        if base.size!=im.size:raise ValueError('register original and edit to identical dimensions first')
        mask=Image.new('L',im.size); d=ImageDraw.Draw(mask);labels=[];boxes=[]
        for o in j['labels']:
            x,y,w,h=o['box']
            assert 0<=x<w<=im.width and 0<=y<h<=im.height
            if any(x<c and a<w and y<e and b<h for a,b,c,e in boxes):raise ValueError('overlapping edit zones')
            boxes.append(o['box']);d.rectangle((x,y,w-1,h-1),fill=255)
            target=o['text'];observed=o.get('observed')
            if 'lines' in o:
                lines=o['lines']
                if ''.join(lines)!=target:raise ValueError('line breaks changed characters')
                text='\n'.join(lines);canvas=ImageDraw.Draw(im)
                for size in range(o['max_px'],o['min_px']-1,-1):
                    font=ImageFont.truetype(o['font'],size)
                    a,b,c,e=canvas.multiline_textbbox((0,0),text,font,align='center')
                    if c-a<=w-x-2 and e-b<=h-y-2:break
                else:raise ValueError('expand label area or reflow')
                canvas.multiline_text(((x+w-a-c)//2,(y+h-b-e)//2),text,font=font,fill=o.get('ink','black'),align='center')
            labels.append(dict(target=target,box=o['box'],observed=observed,match=None if observed is None else target==observed))
        final=Image.composite(im,base,mask)
        final.save(out/'corrected.png')
        delta=ImageChops.difference(base,Image.open(out/'corrected.png').convert('RGB'))
        delta.paste((0,0,0),(0,0,*base.size),mask)
        report=dict(language=j['language'],labels=labels,outside_difference=delta.getbbox(),
                    model_drift_bbox=ImageChops.difference(im,final).getbbox())
    (out/'audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return report
if __name__=='__main__':run(json.loads(Path(sys.argv[1]).read_text(encoding='utf8')),sys.argv[2])
