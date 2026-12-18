"""Locate exact quotations across pages. Never silently choose between multiple hits."""
from pathlib import Path
import json,sys,re
def clean(s):return re.sub(r'\s+','',s.replace('\u00ad',''))
def locate(source,queries):
    if source.suffix.lower()=='.pdf':
        from pypdf import PdfReader
        pages=[p.extract_text() or '' for p in PdfReader(source).pages]
    else:pages=source.read_text(encoding='utf8').split('\f')
    index=[clean(p) for p in pages]
    result=[]
    for q in queries:
        text=clean(q['quote'])
        hits=[i+1 for i,t in enumerate(index) if text and text in t]
        result.append(dict(query=q,pages=hits,unique_page=len(hits)==1,needs_review=hits!=[q.get('page')]))
    return dict(empty_pages=[i+1 for i,t in enumerate(index) if not t],matches=result)
if __name__=='__main__':
    print(json.dumps(locate(Path(sys.argv[1]),json.loads(Path(sys.argv[2]).read_text(encoding='utf8'))),ensure_ascii=False,indent=2))
