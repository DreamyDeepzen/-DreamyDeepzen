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
    func=runpy.run_path(str(script))['make_figure']
    fig=func()
    if isinstance(fig,tuple):fig=fig[0]
    if fig is None and len(plt.get_fignums())==1:fig=plt.gcf()
    if not isinstance(fig,mpl.figure.Figure):raise ValueError('make_figure must return a Figure or (Figure, axes)')
    fig.set_size_inches(req.get('width_mm',fig.get_figwidth()*25.4)/25.4,req.get('height_mm',fig.get_figheight()*25.4)/25.4)
    if fmt=='tif':
        # Nearest physical pixel. Small epsilon prevents binary float truncation.
        fig.set_size_inches(*[(round(v*dpi)+1e-7)/dpi for v in fig.get_size_inches()])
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
    import tempfile,subprocess,shutil,hashlib
    m['sha256']=hashlib.sha256(dest.read_bytes()).hexdigest()
    if fmt=='tif':
        with Image.open(dest) as im:
            m['transparent']='A' in im.getbands() and im.getchannel('A').getextrema()[0]<255
            rendered=im.convert('RGB')
    else:
        rendered=None
        if shutil.which('gs'):
            with tempfile.TemporaryDirectory() as td:
                preview=Path(td)/'proof.png'
                args=['gs','-dSAFER','-dBATCH','-dNOPAUSE','-dQUIET','-dFirstPage=1','-dLastPage=1','-sDEVICE=png16m','-r144']
                if fmt=='eps':args+=['-dEPSCrop']
                try:
                    subprocess.run(args+['-sOutputFile='+str(preview),'-f',str(dest.resolve())],capture_output=True,timeout=45,check=True)
                    with Image.open(preview) as im:rendered=im.convert('RGB')
                except (OSError,subprocess.SubprocessError):warnings.append('render failure')
        else:warnings.append('Ghostscript unavailable: vector rendering unverified')
    if rendered is not None:
        from PIL import ImageChops
        m['render_pixels']=list(rendered.size)
        m['render_nonuniform']=any(a!=b for a,b in rendered.getextrema())
        if not m['render_nonuniform']:warnings.append('blank or uniform artwork')
        border=ImageChops.difference(rendered,Image.new('RGB',rendered.size,rendered.getpixel((0,0)))).getbbox()
        m['non_background_bounds']=border
        if border and (0 in border[:2] or border[2]==rendered.width or border[3]==rendered.height):
            m['edge_review']='check edges against source before handoff'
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
