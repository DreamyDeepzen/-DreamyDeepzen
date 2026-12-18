import tempfile,json,csv,hashlib
from pathlib import Path
from pipeline import run
with tempfile.TemporaryDirectory() as tmp:
    out=Path(tmp)/"result"
    run(Path(__file__).with_name("plan.json"),out)
    m=json.loads((out/"manifest.json").read_text())
    assert m["counts"]=={"keep":4,"unknown_unit":1,"ambiguous_id":2,"missing":1}
    assert all(hashlib.sha256((out/f).read_bytes()).hexdigest()==h for f,h in m["files"].items())
    assert json.loads((out/"test.json").read_text())["diff"]==-3
    with (out/"summary.csv").open() as f:assert [float(r["mean"]) for r in csv.DictReader(f)]==[1,4]
    print("PASS 8 records, 4 retained, means 1 and 4, contrast -3, all hashes valid")
