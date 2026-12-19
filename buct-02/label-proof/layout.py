"""Compose an aligned model repair and independently typeset exact labels."""
import json,sys,unicodedata
from pathlib import Path
from functools import lru_cache
from PIL import Image,ImageFont,ImageDraw,ImageChops
from readability import place
from art import difference_bounds,digest

def breaks(s,terms):
    forbidden=set()
    for term in terms:
        if not term or term not in s:raise ValueError('absent phrase '+term)
        i=s.find(term)
        while i>=0:
            forbidden.update(range(i+1,i+len(term)))
            i=s.find(term,i+1)
    han=lambda c:'\u3400'<=c<='\u9fff'
    yield 0
    for i in range(1,len(s)):
        a,b=s[i-1:i+1]
        if i in forbidden or b.isspace() or unicodedata.category(b).startswith('M'):continue
        if a in '（([《“' or b in '）)]》”，。、；：！？.,;:':continue
        if a==' ' or han(a) or han(b):yield i
    yield len(s)

def wrap(s,terms,font,width,n):
    cuts=list(breaks(s,terms))
    @lru_cache(None)
    def solve(i,left):
        if i==len(s):return (0,())
        if not left:return None
        best=None
        for k in cuts:
            if k<=i:continue
            part=s[i:k].strip()
            if not part:continue
            a,_,b,_=font.getbbox(part)
            if b-a>width:break
            rest=solve(k,left-1)
            if rest:
                option=((width-b+a)**2+rest[0],(s[i:k],)+rest[1])
                if best is None or (len(option[1]),option[0])<(len(best[1]),best[0]):best=option
        return best
    result=solve(0,n)
    return result and result[1]

def fit(o,allowed,background):
    idx=o.get('index',0)
    s=o['text']
    parts=o.get('parts',[s])
    if not s.strip() or not all(p.strip() for p in parts) or ''.join(parts)!=s:raise ValueError('parts mismatch')
    terms=o.get('keep_together',[])
    if any(not any(t in p for p in parts) for t in terms):raise ValueError('split term')
    coverage='inspect visually'
    try:
        from fontTools.ttLib import TTFont
    except ImportError:pass
    else:
        with TTFont(o['font'],fontNumber=idx,lazy=True) as tf:
            missing={c for c in s if not c.isspace() and ord(c) not in tf.getBestCmap()}
            if missing:raise ValueError('missing glyphs '+repr(missing))
            coverage='cmap'
    for px in range(o['max_px'],o['min_px']-1,-1):
        f=ImageFont.truetype(o['font'],px,index=idx)
        for x,y,r,b in [o['box']]+o.get('alternates',[]):
            if not 0<=x<r<=allowed.width or not 0<=y<b<=allowed.height:raise ValueError('bounds')
            lines=[]
            for p in parts:
                group=wrap(p,[t for t in terms if t in p],f,r-x-4,o.get('max_lines',4)-len(lines))
                if not group:break
                lines.extend(group)
            if ''.join(lines)!=s:continue
            bounds=[f.getbbox(t.strip()) for t in lines]
            gap=max(3,round(px*.24))
            h=sum(d-v for a,v,c,d in bounds)+gap*(len(lines)-1)
            if h>b-y-4:continue
            top=(b+y-h)//2
            layer=Image.new('L',allowed.size)
            for t,(a,v,c,d) in zip(lines,bounds):
                left=x+2-a if o.get('align')=='left' else (x+r-a-c)//2
                ImageDraw.Draw(layer).text((left,top-v),t.strip(),font=f,fill=255)
                top+=d-v+gap
            match=place(layer,allowed,background,(x,y,r,b),o)
            if match:
                ink,details=match
                return ink,dict(details,lines=lines,font_px=px,coverage=coverage,box=[x,y,r,b])
    raise ValueError(str(o['id'])+' check contrast, protected zones, width and height')

def run(j,out):
    out=Path(out);out.mkdir(exist_ok=True,parents=True)
    src=Image.open(j['original']).convert('RGBA')
    clean=Image.open(j['edited']).convert('RGBA')
    if src.size!=clean.size:raise ValueError('registration')
    items=j['labels']
    ids=[i['id'] for i in items]
    if not ids or len(ids)!=len(set(ids)) or set(ids)!=set(j['targets']):raise ValueError('inventory')
    if j['language']!=j['expected_language']:raise ValueError('version')
    allowed=Image.new('L',src.size,255)
    def rect(mask,box,value):
        x,y,r,b=box
        if not (0<=x<r<=src.width and 0<=y<b<=src.height):raise ValueError('invalid region')
        mask.paste(value,(x,y,r,b))
    for box in j.get('protected_boxes',[]):rect(allowed,box,0)
    if j.get('protect_mask'):
        frozen=Image.open(j['protect_mask']).convert('L')
        if frozen.size!=src.size:raise ValueError('mask size')
        allowed.paste(0,(0,0,src.width,src.height),frozen.point(lambda p:255 if p else 0))
    mask=Image.new('L',src.size)
    for o in items:
        if o['text']!=j['targets'][o['id']]:raise ValueError('target '+o['id'])
        for box in o['erase']:rect(mask,box,255)
    mask=ImageChops.darker(mask,allowed)
    final=Image.composite(clean,src,mask)
    audit=[]
    for o in items:
        ink,info=fit(o,allowed,final)
        x,y,r,b=ink.getbbox()
        rect(allowed,[max(0,x-2),max(0,y-2),min(src.width,r+2),min(src.height,b+2)],0)
        overlay=Image.new('RGBA',(r-x,b-y),info['ink'])
        overlay.putalpha(ink.crop((x,y,r,b)))
        final.alpha_composite(overlay,(x,y))
        mask=ImageChops.lighter(mask,ink.point(lambda p:255 if p else 0))
        seen=o.get('observed')
        audit.append(dict(info,id=o['id'],target=o['text'],erase=o['erase'],observed=seen,
                          match=None if seen is None else seen==o['text']))
    path=out/'corrected.png'
    final.save(path)
    with Image.open(path) as stored:
        if stored.tobytes()!=final.tobytes():raise ValueError('PNG readback mismatch')
        if difference_bounds(src,Image.composite(src,stored,mask)):raise ValueError('outside drift')
        for i,row in enumerate(audit):
            boxes=[row['box']]+row['erase']
            crop=stored.crop(tuple(f(p) for f,p in zip([min,min,max,max],zip(*boxes))))
            crop.resize((crop.width*2,crop.height*2),Image.Resampling.NEAREST).save(out/f'read-{i}.png')
    if j.get('reviewed_sha256') and j['reviewed_sha256']!=digest(path):raise ValueError('stale review')
    result=dict(language=j['language'],labels=audit,sha256=digest(path),outside_changed_pixels=0)
    (out/'audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    return result
if __name__=='__main__':run(json.loads(Path(sys.argv[1]).read_text(encoding='utf8')),sys.argv[2])
