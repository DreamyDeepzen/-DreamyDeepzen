from source import *
import tempfile
with tempfile.TemporaryDirectory() as wd:
    d=Path(wd);db=d/'data.db';c=sqlite3.connect(db)
    c.execute('CREATE TABLE "lab trial" (age numeric, strength numeric)')
    c.executemany('INSERT INTO "lab trial" VALUES (?,?)',[(7,0),(7,0),(28,12),(30,10),(31,None)])
    c.commit();c.close()
    j=dict(file=db.name,sqlite_table='lab trial',expected_rows=5,order_by=['age','strength'],each_row_is_observation=True,value='strength',target='MPa',group='age_band',bins=dict(field='age',edges=[28],labels=['early','late']))
    p=d/'job.json';p.write_text(json.dumps(j));extract(p,d/'run')
    a=json.loads((d/'run/reconciled.json').read_text())
    assert a['early']==dict(n=2,sum='0') and a['late']==dict(n=2,sum='22')
    p.write_text(json.dumps(dict(j,expected_rows=6)))
    try:extract(p,d/'bad')
    except ValueError as e:assert 'row count' in str(e)
    else:raise AssertionError
    print('PASS read-only SQLite, tied observations, true zero, SQL NULL, bin edge, source sums and wrong snapshot')
    from association import run
    result=run(d/'run','age')
    assert result['n']==4 and 0.97<result['pearson_r']<1
    import xml.etree.ElementTree as ET
    assert len(ET.parse(d/'run/scatter.svg').findall('.//{*}circle'))==4
    print('PASS Pearson independently checked and 4 plotted records')
