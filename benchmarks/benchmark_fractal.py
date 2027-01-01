"""Paired read-only benchmark on the real synthetic 1M SSD database."""
import argparse,ctypes,json,math,random,statistics,sys,time
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from metrics import rss
from catalog import *
p=argparse.ArgumentParser();p.add_argument("--repo",default=str(ROOT));p.add_argument("--db",required=True);p.add_argument("--out",default=".");a=p.parse_args();sys.path.insert(0,str(Path(a.repo).resolve()))
from nemotroniks_memory.records import Memory
from nemotroniks_memory.association import Assoc

def sql_exact(r,q):
    r.check()
    rows=[]
    for row in r.c.execute("SELECT * FROM records WHERE entity=? AND id<? AND status='verified' ORDER BY id",(q.upper(),f"r{r.m['limit']:07}")):
        row=dict(row);rows.append(row);yield {"type":"candidate","provisional":True,"id":row["id"]}
    r.check();yield {"type":"final","complete":True,"status":"evidence" if rows else "unknown","records":rows}
def original(r,q,kind):
    if kind=="id":
        m=Memory.__new__(Memory);m.db=r.c
        x=m.retrieve(q,k=1,max_hops=0);x["status"]="evidence" if x["records"] else "unknown"
        for row in x["records"]:yield {"type":"candidate","id":row["id"],"provisional":True}
    else:
        b=Assoc.__new__(Assoc);b.db=r.c;x=b.resolve(q)
        for row in x.get("candidates",[]):yield {"type":"candidate","id":row["id"],"provisional":True}
    yield {"type":"final","complete":True,**x}
def pct(x,p):return round(sorted(x)[math.ceil(p*len(x))-1],5) if x else None
def cases_for(n):
    R=random.Random(85316+n);cases=[]
    ids=[0,511,512,n-1]+R.sample(range(1,n-2),116)
    for i in ids:cases.append(("exact_ID","id",f"ITEM-{i:07}",f"r{i:07}"))
    for i in range(24):cases.append(("unknown_ID","id",f"ITEM-{n+3000+i:07}",None))
    for i in R.sample(range(1000),100):
        cases.append(("ambiguous_alias","alias",f"paired{i:04} связка{i:04}","ambiguous"))
        side=R.randrange(2);cases.append(("intersection","alias",f"paired{i:04} точка{i:04} {'left' if side==0 else 'right'}",f"r{i*2+side:07}"))
    for i in R.sample(range(2000,100000),60):cases.append(("unique_alias","alias",f"marker{i:07}",f"r{i:07}"))
    for i in range(30):cases.append(("absent_alias","alias",f"qzxunknown{i:03}","unknown"))
    R.shuffle(cases);return cases
def perform(r,n,method):
    out=[]
    for phase in ("first_pass_reopened","warm_repeat"):
        agg={}
        for cat,kind,q,exp in cases_for(n):
            if method=="original" and n!=1000000:continue
            if method=="original" and kind=="id" and cat=="unknown_ID" and n<1000000:continue
            if method=="catalog":fn=exact_stream if kind=="id" else cues_stream;events=fn(r,q)
            elif method=="SQL_Btree":events=sql_exact(r,q) if kind=="id" else cues_stream(r,q)
            else:events=original(r,q,kind)
            t=time.perf_counter();first=None;pre=[];final=None
            for e in events:
                if e["type"]=="candidate":
                    if first is None:first=(time.perf_counter()-t)*1000
                    pre.append(e["id"])
                else:final=e
            full=(time.perf_counter()-t)*1000
            if final is None:raise RuntimeError("no final")
            if kind=="id":act=final.get("records",[{}])[0].get("id") if final.get("records") else None
            elif cat in ("ambiguous_alias","absent_alias"):act=final["status"]
            else:act=final.get("resolved")
            ok=act==exp and final.get("complete") is True and final["status"] in ("evidence","unknown","ambiguous","resolved")
            s=agg.setdefault(cat,{"n":0,"correct":0,"wrong":0,"incomplete":0,"expected_abstention":0,"first_correct":0,"target_previewed":0,"target_preview_eligible":0,"first_count":0,"dt":[],"tt":[],"shards":[],"nodes":[]})
            s["n"]+=1;s["correct"]+=ok;s["wrong"]+=not ok;s["incomplete"]+=not final.get("complete")
            s["expected_abstention"]+=ok and exp in ("ambiguous","unknown",None)
            s["dt"].append(full)
            if first is not None:s["tt"].append(first);s["first_count"]+=1
            if exp not in ("ambiguous","unknown",None):
                s["target_preview_eligible"]+=1;s["first_correct"]+=bool(pre and pre[0]==exp);s["target_previewed"]+=exp in pre
            if "shards" in final:s["shards"].append(final["shards"]);s["nodes"].append(final["node_visits"])
            if not ok:s.setdefault("sample_error",{"q":q,"expected":exp,"actual":act,"final_status":final["status"],"complete":final["complete"]})
        for s in agg.values():
            for key,lst in [("full",s.pop("dt")),("first",s.pop("tt"))]:
                s[f"{key}_p50_ms"]=pct(lst,.5);s[f"{key}_p95_ms"]=pct(lst,.95)
            for key in ("shards","nodes"):
                l=s.pop(key);s[key+"_max"]=max(l) if l else None
        out.append({"phase":phase,"categories":agg,"memory":rss()})
    return out

root=Path(a.out);db=Path(a.db);fp=source_fingerprint(db);report={"source_fingerprint_before":fp,"builds":{},"runs":{},"notes":"Synthetic exact-ID/exact-cue tasks, same 100k alias corpus across sizes. First pass after reopening, OS cache not cleared. Original full API measured only at 1M; historical 100k results retained separately. SQL control uses existing source B-tree and same exact-cue algorithm on flat cue B-tree."}
for n in (100000,1000000):
    folder=root/f"index-{n}"
    sql=root/"flat-alias.sqlite3"
    meta=build(db,folder,n);meta["memory"]=rss();report["builds"][str(n)]=meta
    if not sql.exists():report["flat_alias_build"]={**build_sql_alias(db,sql,n),"memory":rss()}
    runs={}
    with Reader(db,folder) as r:
        runs["catalog"]=perform(r,n,"catalog")
        # Demonstrate explicit bounded broad search and cross-shard interruption.
        broad=list(cues_stream(r,"fixture01",max_postings=1000))
        partial=list(cues_stream(r,"paired0034 точка0034 left",max_shards=1))
        runs["budget_examples"]={"broad":broad[-1],"cross_shard_events":partial}
    with SQLReader(db,sql,n) as r:
        runs["SQL_Btree"]=perform(r,n,"SQL_Btree")
        if n==1000000:runs["original"]=perform(r,n,"original")
    report["runs"][str(n)]=runs
    report["memory"]=rss();report["source_fingerprint_after"]=source_fingerprint(db)
    (root/"benchmark.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf8")
    print(json.dumps({"n":n,"build":meta,"summaries":{k:{x:{v:y for v,y in z.items() if v in ("n","correct","wrong","full_p50_ms","full_p95_ms","first_p50_ms","first_p95_ms","shards_max","nodes_max")} for x,z in w[1]["categories"].items()} for k,w in runs.items() if isinstance(w,list)},"source_unchanged":report["source_fingerprint_after"]==fp},ensure_ascii=False),flush=True)
