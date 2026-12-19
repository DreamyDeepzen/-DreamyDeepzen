from pathlib import Path
from tempfile import TemporaryDirectory
from pptx import Presentation
from deck import build
from evidence import locate
from proof import contains
with TemporaryDirectory() as root:
    p=Path(root)
    paper=p/'source.txt'
    paper.write_text('15 mg\f5 mg\f5 mg/kg\f−5 mg\f5 mg · kg⁻¹',encoding='utf8')
    assert locate(paper,[dict(quote='5 mg',page=2)])['matches'][0]['pages']==[2]
    assert not contains('5e5','5') and not contains('5 mg/kg','5 mg')
    assert contains('Dose 5 mg.','5 mg')
    deck=Presentation()
    s=deck.slides.add_slide(deck.slide_layouts[1])
    s.shapes.title.text='First\nSecond'
    deck.save(p/'t.pptx')
    source=str(p/'t.pptx')
    def go(**opts):
        build(dict(source=source,**opts),p)
        return Presentation(p/'deck.pptx')
    page=dict(claim='x',sources=['page 2'],fields=[dict(slot=0,text='First')])
    result=go(pages=[dict(page,edit=1)])
    assert result.slides[0].shapes.title.text=='First'
    result=go(template_only=True,pages=[dict(page,layout=1)])
    assert len(result.slides)==1 and result.slides[0].shapes.title.text=='First'
    assert result.slides[0].slide_layout.name==s.slide_layout.name
    assert len(go(pages=[dict(page,layout=1)]).slides)==2
    try:go(template_only=True,pages=[dict(page,edit=1)])
    except ValueError:pass
    else:raise AssertionError('edit after template reset')
    print('PASS source units, exact paragraphs, template replacement vs append, original untouched')
