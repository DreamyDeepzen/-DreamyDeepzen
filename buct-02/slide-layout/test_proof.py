from proof import *
from tempfile import TemporaryDirectory
from deck import build
with TemporaryDirectory() as tmp:
    d=Path(tmp);p=Presentation();s=p.slides.add_slide(p.slide_layouts[1]);s.shapes.title.text='Before'
    s.placeholders[1].text='15 mg';src=d/'source.pptx';p.save(src)
    txt=d/'paper.txt';txt.write_text('Dose 15 mg\fControl',encoding='utf8')
    build(dict(source=str(src),pages=[dict(edit=1,claim='Dose',sources=['p1'],fields=[dict(slot=0,was='Before',text='Dose')])]),d)
    rule=dict(seconds=30,layout=s.slide_layout.name,required=['15 mg'],editable_ids=[s.shapes.title.shape_id],
        evidence_required=True,evidence=[dict(file=str(txt),page=1,quote='15 mg')])
    job=dict(original=str(src),template=str(src),pages={'1':rule},slide_count=1,budget_seconds=30)
    result=proof(d/'deck.pptx',job)
    assert not result['issues'],result
    rule.update(seconds=31,editable_ids=[],layout='Invalid',notes=True)
    rule['evidence'][0]['quote']='5 mg'
    bad=proof(d/'deck.pptx',job)
    assert len(bad['issues'])==5,bad
    print('PASS template lineage, exact numeric source, changed object, time budget and notes')
    assert not contains('15 mg','5 mg') and not contains('−5 mg','5 mg')
    assert contains('dose: 5 mg','5 mg')
    rule.update(targets=[dict(id=s.shapes.title.shape_id,slot=999,text='Before',box=[0,0,0,0])],forbidden=['Dose'],required=['5 mg'])
    rule['evidence'][0].update(quote='15 mg',shared_terms=['5 mg'])
    result=proof(d/'deck.pptx',job)
    assert len(result['issues'])==10,result
    print('PASS stale claims, wrong signs, shared units, geometry and placeholder drift')
