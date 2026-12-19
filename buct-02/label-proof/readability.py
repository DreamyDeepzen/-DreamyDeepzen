"""Measure background beneath glyph cores. Never change a mandated color."""
from PIL import Image,ImageChops,ImageColor

def luminance(rgb):
    def lin(c):
        x=c/255
        return x/12.92 if x<=0.04045 else ((x+.055)/1.055)**2.4
    return sum(lin(c)*w for c,w in zip(rgb,(.2126,.7152,.0722)))

def pick(bg,mask,o):
    matte=Image.new('RGBA',bg.size,o.get('matte','white'))
    colors=Image.alpha_composite(matte,bg).convert('RGB')
    core=mask.point(lambda p:255 if p>=160 else 0)
    if not core.getbbox():return None
    # Collect exact counts under opaque strokes, ignoring antialiased fringe.
    patch=colors.convert('RGBA')
    patch.putalpha(core)
    hist=patch.getcolors(patch.width*patch.height)
    levels=[(luminance(rgb),n) for n,rgb in hist if rgb[3]]
    choices=['black','white'] if o.get('ink')=='auto' else [o.get('ink','black')]
    def measure(color):
        rgb=ImageColor.getcolor(color,'RGBA')
        if rgb[3]!=255:raise ValueError('use opaque text')
        fg=luminance(rgb)
        ratios=sorted(((max(fg,v)+.05)/(min(fg,v)+.05),n) for v,n in levels)
        skip=sum(n for _,n in ratios)*.05
        for contrast,n in ratios:
            skip-=n
            if skip<0:return contrast
    score,color=max((measure(c),c) for c in choices)
    if score<o.get('min_contrast',3):return None
    return dict(ink=color,contrast_p05=round(score,3))

def place(layer,allowed,background,box,o):
    bb=layer.getbbox()
    if not bb:return
    glyph=layer.crop(bb)
    limit=o.get('shift_px',0)
    if type(limit)!=int or not 0<=limit<=100:raise ValueError('shift_px')
    offsets={0,limit,-limit}
    for i in range(1,5):
        v=round(i*limit/5)
        offsets.update([v,-v])
    for dx,dy in sorted(((a,b) for a in offsets for b in offsets if a*a+b*b<=limit**2),
                        key=lambda p:(p[0]**2+p[1]**2,abs(p[1]),p)):
        dest=(bb[0]+dx,bb[1]+dy,bb[2]+dx,bb[3]+dy)
        x,y,r,b=box
        if dest[0]<x+1 or dest[1]<y+1 or dest[2]>=r or dest[3]>=b:continue
        if allowed.crop(dest).getextrema()[0]!=255:continue
        details=pick(background.crop(dest),glyph,o)
        if details:
            result=Image.new('L',allowed.size)
            result.paste(glyph,dest)
            return result,dict(details,shift=[dx,dy],ink_box=dest)
