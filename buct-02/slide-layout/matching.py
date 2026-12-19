"""Find cited quantities without matching numeric suffixes or compound-unit prefixes."""
import re,unicodedata
def norm(x):
    return re.sub(r'\s+', ' ',unicodedata.normalize('NFC',x.replace('\u00ad',''))).strip()
def contains(text,term):
    q=norm(term)
    if not q:return False
    has_digit=any(c.isdigit() for c in q)
    left=r'(?<![\d.,+−-])(?<!\d[eE])' if q[0].isdigit() else ''
    right=r'(?!\d|[.,]\d|[eE][+−-]?\d)' if q[-1].isdigit() else ''
    if has_digit and re.search(r'[A-Za-zµμ%]$',q):
        right=r'(?![A-Za-z0-9²³⁻]|\s*(?:[/·]|[−-]\d))'
    return bool(re.search(left+re.escape(q)+right,norm(text)))
