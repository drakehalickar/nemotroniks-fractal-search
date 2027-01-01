import tempfile,sqlite3,contextlib,time,statistics,json,random
from pathlib import Path
import argparse,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import snapshot_stamp as ss
def legacy_metadata(path):
    p=Path(path);s=p.stat();w=Path(str(p)+"-wal")
    return {"size":s.st_size,"mtime_ns":s.st_mtime_ns,"wal":[w.stat().st_size,w.stat().st_mtime_ns] if w.exists() and w.stat().st_size else None}
p=argparse.ArgumentParser();p.add_argument("--output",required=True);a=p.parse_args()
rng=random.Random(7);out=[]
with tempfile.TemporaryDirectory() as td:
 for size in (1,64):
    p=Path(td)/f'{size}.db'
    with contextlib.closing(sqlite3.connect(p)) as c:
        c.execute('CREATE TABLE filler(b BLOB)')
        with c:c.execute('INSERT INTO filler VALUES(zeroblob(?))',(size*1024*1024,))
    old_checks=[];new_checks=[];admission=[]
    # pre-read warm cache, no claim of cold cache
    stamp=ss.fingerprint(p)
    for _ in range(5):
        t=time.perf_counter()
        with ss.Watch(p,stamp) as w:
            admission.append((time.perf_counter()-t)*1000)
            for i in range(200):
                order=['old','new'];rng.shuffle(order)
                for mode in order:
                    t=time.perf_counter()
                    if mode=='old':legacy_metadata(p)
                    else:w.check()
                    (old_checks if mode=='old' else new_checks).append((time.perf_counter()-t)*1000)
    def moments(xs):
        return {'n':len(xs),'p50_ms':statistics.median(xs),'p95_ms':sorted(xs)[int(.95*(len(xs)-1))]}
    out.append({'size_bytes':p.stat().st_size,'old_stat':moments(old_checks),'strict_admission':moments(admission),'new_session_check':moments(new_checks)})
Path(a.output).write_text(json.dumps(out,indent=2));print(json.dumps(out,indent=2))
