import sys,json,runpy,re,io
from pathlib import Path
import matplotlib as mpl
mpl.use('Agg')
import matplotlib.pyplot as plt
from PIL import Image
def export(req,script,out):
    out=Path(out);out.mkdir(exist_ok=True,parents=True)
    name=req['file_name'];assert Path(name).name==name
    dest=out/name;fmt=dest.suffix.lower()[1:].replace('tiff','tif')
    dpi=int(req.get('dpi',300))
    mpl.rcParams.update({'pdf.fonttype':42,'ps.fonttype':42})
    fig=runpy.run_path(str(script))['make_figure']()
    fig.set_size_inches(req.get('width_mm',fig.get_figwidth()*25.4)/25.4,req.get('height_mm',fig.get_figheight()*25.4)/25.4)
    fig.set_dpi(dpi);fig.canvas.draw()
    bounds=fig.get_tightbbox(fig.canvas.get_renderer())
    warnings=[]
    if bounds.x0<0 or bounds.y0<0 or bounds.x1>fig.get_figwidth() or bounds.y1>fig.get_figheight():warnings.append('content may extend beyond canvas')
    mode=req.get('color_mode','RGB').upper()
    if fmt=='tif':
        b=io.BytesIO();fig.savefig(b,format='png',dpi=dpi,transparent=mode=='RGBA');b.seek(0)
        im=Image.open(b).convert({'GRAYSCALE':'L','GRAY':'L'}.get(mode,mode))
        comp=req.get('compression','tiff_lzw').lower()
        im.save(dest,dpi=(dpi,dpi),compression={'lzw':'tiff_lzw','none':'raw','zip':'tiff_adobe_deflate'}.get(comp,comp))
    elif fmt in ('pdf','eps'):fig.savefig(dest,dpi=dpi,transparent=req.get('transparent',False))
    else:raise ValueError(fmt)
    plt.close(fig)
    m={'file_name':name,'size_bytes':dest.stat().st_size}
    if fmt=='tif':
        with Image.open(dest) as im:
            im.load();dx,dy=im.info['dpi']
            m.update(format=im.format,dpi=float(dx),dpi_y=float(dy),width_mm=im.width*25.4/dx,height_mm=im.height*25.4/dy,color_mode=im.mode,compression=im.info['compression'],pixels=list(im.size))
    elif fmt=='pdf':
        from pypdf import PdfReader
        page=PdfReader(dest).pages[0];box=page.mediabox
        fonts=page['/Resources'].get('/Font',{})
        if hasattr(fonts,'get_object'):fonts=fonts.get_object()
        embedded=[]
        for f in fonts.values():
            f=f.get_object()
            for sub in f.get('/DescendantFonts',[f]):
                desc=sub.get_object().get('/FontDescriptor')
                embedded.append(bool(desc and any(k in desc.get_object() for k in ['/FontFile','/FontFile2','/FontFile3'])))
        data=page.get_contents().get_data()
        widths=[float(x) for x in re.findall(rb'([\d.]+)\s+w\b',data) if float(x)>0]
        m.update(format='PDF',width_mm=float(box.width)*25.4/72,height_mm=float(box.height)*25.4/72,fonts_embedded=all(embedded) if embedded else None,min_linewidth_pt=min(widths,default=None))
    else:
        data=dest.read_bytes();assert data.startswith(b'%!PS-Adobe') and b'EPSF' in data[:80]
        a,b,c,d=map(float,re.search(rb'%%(?:HiRes)?BoundingBox: ([-.\d ]+)',data.replace(b'%%BoundingBox:',b'%%IntegerBox:') if b'%%HiResBoundingBox:' in data else data)[1].split())
        m.update(format='EPS',width_mm=(c-a)*25.4/72,height_mm=(d-b)*25.4/72)
    checks={}
    def norm(x):
        v=str(x).lower()
        return {'tif':'tiff','lzw':'tiff_lzw','none':'raw','gray':'l','grayscale':'l','zip':'tiff_adobe_deflate'}.get(v,v)
    for k,r in req.items():
        v=m.get(k)
        if k in ('max_bytes','max_size_bytes'):v=m['size_bytes'];ok=v<=r
        elif v is None:ok=False
        elif k in ['width_mm','height_mm']:ok=abs(v-r)<=25.4/dpi+.001 if fmt=='tif' else abs(v-r)<.01
        elif k=='dpi':ok=abs(v-r)<.01 and abs(m['dpi_y']-r)<.01
        elif k=='min_linewidth_pt':ok=v>=r
        elif k=='file_name':ok=v==r
        else:ok=norm(v)==norm(r)
        checks[k]={'required':r,'measured':v,'pass':ok}
    report=dict(checks=checks,all_pass=all(c['pass'] for c in checks.values()) and not warnings,observations=m,warnings=warnings)
    (out/'preflight.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    return report
if __name__=='__main__':export(json.loads(Path(sys.argv[1]).read_text(encoding='utf8')),sys.argv[2],sys.argv[3])
