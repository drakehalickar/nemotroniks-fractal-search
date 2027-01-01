"""Supplemental actual persisted counts and status checks; broad retrieval probe."""
import argparse,ctypes,json,random,sqlite3,sys,time,math
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from metrics import rss
p=argparse.ArgumentParser();p.add_argument("--repo",default=str(ROOT));p.add_argument("--db",required=True);p.add_argument("--output",required=True);p.add_argument("--broad",action="store_true");p.add_argument("--quick-check",action="store_true");a=p.parse_args()
sys.path.insert(0,str(Path(a.repo).resolve()))
from nemotroniks_memory import Toolkit,AgentBridge

db=Path(a.db).resolve();con=sqlite3.connect(db.as_uri()+"?mode=ro",uri=True);con.execute("PRAGMA query_only=1")
counts={t:con.execute("SELECT count(*) FROM "+t).fetchone()[0] for t in ("records","entities","cues","cue_attestations","posting","assoc_counts")}
counts["verified_records"]=con.execute("SELECT count(*) FROM records WHERE status='verified'").fetchone()[0]
start=time.perf_counter()
integrity=list(con.execute("PRAGMA quick_check(1)")) if a.quick_check else None
check_sec=time.perf_counter()-start
con.close()
r={"counts":counts,"quick_check":integrity,"quick_check_sec":check_sec,"strict_status":{"absent_alias_unknown":0,"unknown_ID_unknown":0,"ambiguous_alias_ambiguous":0,"two_source_visible":0,"two_source_expected":0},"broad":[]}
with Toolkit(db) as k:
    b=AgentBridge(k);n=counts["records"]
    for i in range(30):
        rr=b.call("resolve_association",{"query":f"qzxunknown{i:03}"});r["strict_status"]["absent_alias_unknown"]+=rr["status"]=="unknown" and rr.get("resolved") is None
        rr=b.call("search_memory",{"query":f"ITEM-{n+10000+i:07}","limit":1,"max_hops":0});r["strict_status"]["unknown_ID_unknown"]+=rr["status"]=="unknown" and not rr["records"]
    rng=random.Random(93381)
    for i in rng.sample(range(min(1000,counts["entities"]//2)),100):
        rr=b.call("resolve_association",{"query":f"paired{i:04} связка{i:04}"});r["strict_status"]["ambiguous_alias_ambiguous"]+=rr["status"]=="ambiguous" and rr["resolved"] is None
        for side in (0,1):
            if (i*2+side)%7==0:
                r["strict_status"]["two_source_expected"]+=1
                rr=b.call("resolve_association",{"query":f"paired{i:04} точка{i:04} {'left' if side==0 else 'right'}"})
                r["strict_status"]["two_source_visible"]+=rr["resolved"]==f"r{i*2+side:07}" and all(len(x.get("attestations",[]))==2 for x in rr["candidates"][0]["matches"])
    if a.broad:
        for q in ("component specimen","synthetic mark","component specimen"):
            start=time.perf_counter();rr=b.call("search_memory",{"query":q,"limit":4,"max_hops":0});dt=(time.perf_counter()-start)*1000
            r["broad"].append({"query":q,"latency_ms":round(dt,3),"status":rr["status"],"records":[x["id"] for x in rr["records"]],**rss()})
r["memory"]=rss();Path(a.output).write_text(json.dumps(r,indent=2,ensure_ascii=False),encoding="utf8")
print(json.dumps(r,indent=2,ensure_ascii=False))
