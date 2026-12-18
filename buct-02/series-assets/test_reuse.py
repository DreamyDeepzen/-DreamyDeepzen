from reuse import *
import tempfile
with tempfile.TemporaryDirectory() as d:
    d=Path(d)
    base='<svg xmlns="http://www.w3.org/2000/svg"><defs><g id="A"><rect fill="red" width="5" height="5"/></g></defs><use href="#A"/><path id="edge" d="M0 0L5 5"/></svg>'
    plan=dict(asset_ids=['A'],figures=[dict(file=f,expected={'A':1},edges=[dict(id='edge',attributes=dict(d='M0 0L5 5'))]) for f in ['a.svg','b.svg']])
    for f in plan['figures']:(d/f['file']).write_text(base)
    assert not any(f['issues'] for f in inspect(plan,d)['figures'])
    (d/'b.svg').write_text(base.replace('rect','ellipse').replace('M0 0L5 5','M5 5L0 0'))
    assert len(inspect(plan,d)['figures'][1]['issues'])==2
    (d/'b.svg').write_text(base.replace('#A','#B'))
    assert len(inspect(plan,d)['figures'][1]['issues'])==2
    print('PASS identical asset, same-color geometry change, reversed connector and dangling use')
    (d/'b.svg').write_text(base.replace('<use','<g style="opacity: 0"><use href="#A"/></g><use'))
    assert not inspect(plan,d)['figures'][1]['issues']
    (d/'b.svg').write_text(base.replace('<use','<use visibility="hidden"'))
    assert inspect(plan,d)['figures'][1]['issues'][0][0]=='count'
    print('PASS opacity and visibility exclusions')
