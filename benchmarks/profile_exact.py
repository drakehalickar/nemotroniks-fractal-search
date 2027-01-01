"""Explain the exact-ID bottleneck on the benchmark-only database."""
import argparse,sqlite3,json,time,statistics,sys
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
p=argparse.ArgumentParser();p.add_argument("--repo",default=str(ROOT));p.add_argument("--db",required=True);p.add_argument("--output",required=True);a=p.parse_args();sys.path.insert(0,str(Path(a.repo).resolve()))
from nemotroniks_memory.records import features
db=Path(a.db).resolve();c=sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)
n=c.execute("SELECT count(*) FROM records").fetchone()[0];eid=f"item-{n//2:07}";rid=f"r{n//2:07}";q=sorted(features(eid));marks=",".join("?"*len(q))
queries={
 "global_active_count":("SELECT COUNT(*) FROM records WHERE status='verified'",()),
 "exact_entity_lookup":("SELECT r.id,r.entity FROM posting p JOIN records r ON r.id=p.id WHERE p.feature=? AND r.status='verified'",("w:"+eid,)),
 "restricted_postings":(f"SELECT p.feature,p.id,r.path,r.entity FROM posting p JOIN records r ON r.id=p.id WHERE p.feature IN ({marks}) AND r.status='verified' AND p.id IN (?)",tuple(q)+(rid,)),
 "sections_by_features":(f"SELECT path,feature FROM assoc WHERE feature IN ({marks})",tuple(q))}
ret={}
for k,(sql,prm) in queries.items():
    plan=[list(x) for x in c.execute("EXPLAIN QUERY PLAN "+sql,prm)]
    ts=[];rows=0
    for i in range(10):
        t=time.perf_counter();r=c.execute(sql,prm).fetchall();ts.append((time.perf_counter()-t)*1000);rows=len(r)
    ret[k]={"plan":plan,"median_ms":statistics.median(ts),"rows":rows}
c.close();Path(a.output).write_text(json.dumps(ret,indent=2),encoding="utf8");print(json.dumps(ret,indent=2))
