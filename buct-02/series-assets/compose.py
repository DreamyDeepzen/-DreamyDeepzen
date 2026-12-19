"""Reuse canonical raster art across a series. Paths relative to the plan."""
import sys,json
from collections import Counter
from pathlib import Path
from PIL import Image, ImageChops, ImageOps
from art import digest

def draw(plan,out):
    plan=Path(plan)
    j=json.loads(plan.read_text(encoding='utf8'))
    base=plan.parent
    out=Path(out);out.mkdir(exist_ok=True,parents=True)
    catalog={};tiles={}
    for name,info in j['assets'].items():
        path=base/info['file']
        sha=digest(path)
        if sha!=info.get('sha256',sha):raise ValueError('changed master '+name)
        tile=Image.open(path).convert('RGBA')
        bounds=tile.getchannel('A').getbbox()
        if not bounds:raise ValueError('empty master')
        tiles[name]=tile.crop(bounds)
        catalog[name]=dict(info,sha256=sha,alpha_bounds=bounds)
    manifest=dict(assets=catalog,style=j['style'],figures=[],fit='crop alpha then contain centered, no rotation')
    used=set()
    for f in j['figures']:
        name=f['output']
        if name in used or Path(name).name!=name or not name.endswith('.png'):raise ValueError('output name')
        used.add(name)
        src=Image.open(base/f['original']).convert('RGBA')
        bg=Image.open(base/f['edited']).convert('RGBA')
        if src.size!=bg.size:raise ValueError('registration')
        def bounds(box):
            x,y,r,b=box
            if not (0<=x<r<=src.width and 0<=y<b<=src.height):raise ValueError('box')
            return x,y,r,b
        mask=Image.new('L',src.size)
        for rect in f['erase']:mask.paste(255,bounds(rect))
        locked=Image.new('L',src.size)
        for rect in f.get('protected',[]):locked.paste(255,bounds(rect))
        mask=ImageChops.subtract(mask,locked)
        result=Image.composite(bg,src,mask)
        if Counter(o['id'] for o in f['objects'])!=Counter(f['expected']):raise ValueError('count')
        instances=[];seen=set()
        for o in f['objects']:
            key=o['id'];uid=o['instance']
            if uid in seen:raise ValueError('duplicate instance')
            seen.add(uid)
            x,y,r,b=bounds(o['box'])
            tile=ImageOps.contain(tiles[key],(r-x,b-y),Image.Resampling.LANCZOS)
            left=(x+r-tile.width)//2;top=(y+b-tile.height)//2
            rect=(left,top,left+tile.width,top+tile.height)
            alpha=tile.getchannel('A')
            if not alpha.getbbox() or ImageChops.multiply(alpha,locked.crop(rect)).getbbox():raise ValueError('occluded or empty '+uid)
            before=result.crop(rect)
            after=Image.alpha_composite(before,tile)
            if before.tobytes()==after.tobytes():raise ValueError('invisible '+uid)
            result.paste(after,rect)
            visible=alpha.point(lambda p:255 if p else 0)
            for m in (mask,locked):m.paste(255,rect,visible)
            instances.append(dict(o,placed=rect,master_sha256=catalog[key]['sha256']))
        path=out/name
        result.save(path)
        with Image.open(path) as saved:
            if saved.tobytes()!=result.tobytes() or Image.composite(src,saved,mask).tobytes()!=src.tobytes():
                raise ValueError('saved pixels or background changed')
        manifest['figures'].append(dict(f,objects=instances,sha256=digest(path),size=src.size))
    (out/'series.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
    return manifest
if __name__=='__main__':draw(*sys.argv[1:])
