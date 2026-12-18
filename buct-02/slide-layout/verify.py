"""Check actual output references in an agent-prepared manifest, not scientific truth."""
from pathlib import Path
import sys,json,hashlib
def verify(case,out,keys):
    out=Path(out).resolve()
    result=json.loads((out/'result.json').read_text(encoding='utf8'))
    if not case.get('case_id') or result.get('case_id')!=case['case_id']:raise ValueError('case_id')
    missing=[k for k in keys if k not in result or result[k] is None]
    if missing:raise ValueError(missing)
    print('Required keys present. Check nested types and meaning against output_contract.')
    for f in out.rglob('*'):
        if f.is_file() and f.resolve().is_relative_to(out):print(f.relative_to(out),f.stat().st_size,hashlib.sha256(f.read_bytes()).hexdigest())
if __name__=='__main__':verify(json.loads(Path(sys.argv[1]).read_text(encoding='utf8')),sys.argv[2],sys.argv[3:])
