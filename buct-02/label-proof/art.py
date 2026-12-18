"""Pixel-level checks after model editing. Coordinates are half-open pixels."""
import json,sys,hashlib
from pathlib import Path
from PIL import Image,ImageChops,ImageDraw,ImageFont,ImageColor
def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def difference_bounds(a,b):
    # RGBA.getbbox may ignore changes affecting only the color channels.
    delta=ImageChops.difference(a,b)
    bands=delta.split()
    mask=bands[0]
    for band in bands[1:]:
        mask=ImageChops.lighter(mask,band)
    return mask.getbbox()

def run(j,out):
    out=Path(out);out.mkdir(exist_ok=True,parents=True)
    if 'assets' in j:
        assets={}
        for k,v in j['assets'].items():
            assets[k]={**v,'sha256':digest(v['file'])}
        reports=[]
        for item in j['figures']:
            im=Image.open(item['file']).convert('RGB')
            counts={};errors=[]
            for o in item['objects']:
                k=o['id'];counts[k]=counts.get(k,0)+1
                x,y,w,h=o['box']
                if not (0<=x<w<=im.width and 0<=y<h<=im.height):errors.append([k,'bbox']);continue
                patch=im.crop((x,y,w,h))
                rgb=ImageColor.getrgb(assets[k]['color'])
                pixels=patch.get_flattened_data() if hasattr(patch,'get_flattened_data') else patch.getdata()
                n=sum(max(abs(a-b) for a,b in zip(c,rgb))<=j.get('tolerance',16) for c in pixels)
                if n<assets[k].get('min_pixels',1):errors.append([k,'color',n])
            if counts!=item['expected']:errors.append(['count',counts])
            reports.append(dict(file=item['file'],sha256=digest(item['file']),counts=counts,issues=errors))
        report={**j,'assets':assets,'inspection':reports,'scope':'Manual boxes. Color and declared count only. Verify identities and arrows separately.'}
    else:
        source=Image.open(j['original'])
        mode='RGBA' if 'A' in source.getbands() or 'transparency' in source.info else 'RGB'
        base=source.convert(mode)
        im=Image.open(j['edited']).convert(mode)
        if base.size!=im.size:raise ValueError('register original and edit to identical dimensions first')
        mask=Image.new('L',im.size); d=ImageDraw.Draw(mask);labels=[];boxes=[]
        ids=[o['id'] for o in j['labels'] if 'id' in o]
        if len(ids)!=len(set(ids)):raise ValueError('duplicate label ID')
        if 'expected_ids' in j and (len(ids)!=len(j['labels']) or sorted(ids)!=sorted(j['expected_ids'])):
            raise ValueError('missing or unexpected label ID')
        if j.get('expected_language',j['language'])!=j['language']:raise ValueError('wrong language version')
        for o in j['labels']:
            info={'id':o.get('id')}
            x,y,w,h=o['box']
            if not (0<=x<w<=im.width and 0<=y<h<=im.height):raise ValueError('invalid label box')
            if any(x<c and a<w and y<e and b<h for a,b,c,e in boxes):raise ValueError('overlapping edit zones')
            boxes.append(o['box']);d.rectangle((x,y,w-1,h-1),fill=255)
            target=o['text'];observed=o.get('observed')
            if 'lines' in o:
                lines=o['lines']
                # Manual lines take priority. Optional candidate lines are exact partitions.
                options=[lines]+o.get('alternatives',[])
                options=[c for c in options if c and all(c) and ''.join(c)==target]
                options=[c for c in options if all(any(t in line for line in c) for t in o.get('keep_together',[]))]
                if not options:raise ValueError('no exact unbroken layout')
                def fit(c):
                    for px in range(o['max_px'],o['min_px']-1,-1):
                        f=ImageFont.truetype(o['font'],px)
                        a,b,right,bottom=ImageDraw.Draw(im).multiline_textbbox((0,0),'\n'.join(c),font=f,align='center')
                        if right-a<=w-x-2 and bottom-b<=h-y-2:return px
                    return -1
                lines=max(options,key=lambda c:(fit(c),-len(c)))
                info['selected_lines']=lines
                if not lines or not all(lines):raise ValueError('empty line')
                try:
                    from fontTools.ttLib import TTFont
                except ImportError:
                    info['glyph_coverage']='unverified'
                else:
                    with TTFont(o['font'],fontNumber=0) as t:
                        cmap=t.getBestCmap() or {}
                        absent=sorted({ch for ch in target if not ch.isspace() and ord(ch) not in cmap})
                    if absent:raise ValueError('missing glyphs '+repr(absent))
                    info['glyph_coverage']='cmap checked'
                if ''.join(lines)!=target:raise ValueError('line breaks changed characters')
                text='\n'.join(lines);canvas=ImageDraw.Draw(im)
                for size in range(o['max_px'],o['min_px']-1,-1):
                    font=ImageFont.truetype(o['font'],size)
                    a,b,c,e=canvas.multiline_textbbox((0,0),text,font,align='center')
                    if c-a<=w-x-2 and e-b<=h-y-2:break
                else:raise ValueError('expand label area or reflow')
                pos=((x+w-a-c)//2,(y+h-b-e)//2)
                glyphs=Image.new('L',im.size)
                ImageDraw.Draw(glyphs).multiline_text(pos,text,font=font,fill=255,align='center')
                if not glyphs.getbbox():raise ValueError('empty render')
                for protected in j.get('protected_boxes',[]):
                    if glyphs.crop(tuple(protected)).getbbox():raise ValueError('glyph overlaps protected structure')
                canvas.multiline_text(pos,text,font=font,fill=o.get('ink','black'),align='center')
                info.update(font_px=size,ink_box=glyphs.getbbox(),font_sha256=digest(o['font']))
            labels.append(dict(**info,target=target,box=o['box'],observed=observed,match=None if observed is None else target==observed))
        for x,y,w,h in j.get('protected_boxes',[]):
            if not (0<=x<w<=im.width and 0<=y<h<=im.height):
                raise ValueError('invalid protected box')
            d.rectangle((x,y,w-1,h-1),fill=0)
        final=Image.composite(im,base,mask)
        final.save(out/'corrected.png')
        with Image.open(out/'corrected.png') as stored:
            restored=stored.convert(mode)
        outside=difference_bounds(base,Image.composite(base,restored,mask))
        report=dict(language=j['language'],labels=labels,outside_difference=outside,
                    protected_boxes=j.get('protected_boxes',[]),mode=mode,
                    model_drift_bbox=difference_bounds(im,final))
    (out/'audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    return report
if __name__=='__main__':run(json.loads(Path(sys.argv[1]).read_text(encoding='utf8')),sys.argv[2])
