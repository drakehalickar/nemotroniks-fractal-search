from __future__ import annotations
"""File-backed CPU benchmark. Run with --repo pointing to original/candidate checkout.
WAL/NORMAL: bounded checkpoint, no index bypass or silent batching. Synthetic only.
"""
import argparse,collections,ctypes,json,math,os,random,shutil,sqlite3,statistics,sys,time
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from metrics import rss
p=argparse.ArgumentParser()
p.add_argument("--repo",default=str(ROOT));p.add_argument("--db",required=True)
p.add_argument("--target",type=int,required=True);p.add_argument("--assoc-target",type=int,required=True)
p.add_argument("--output",required=True);p.add_argument("--resume",action="store_true")
p.add_argument("--max-sec",type=float,default=420);p.add_argument("--compact-after",type=int,default=100000)
p.add_argument("--min-free-gib",type=float,default=30)
p.add_argument("--max-rss-gib",type=float,default=4)
args=p.parse_args();sys.path.insert(0,str(Path(args.repo).resolve()))
from nemotroniks_memory import Toolkit,AgentBridge
from nemotroniks_memory.records import Memory
from nemotroniks_memory.association import Assoc

def file_sizes(path):
    return {s:round(Path(str(path)+suffix).stat().st_size/2**20,4) if Path(str(path)+suffix).exists() else 0 for s,suffix in [("db_mib",""),("wal_mib","-wal"),("shm_mib","-shm")]}
def cfg(db):
    mode=db.execute("PRAGMA journal_mode=WAL").fetchone()[0];db.execute("PRAGMA synchronous=NORMAL");db.execute("PRAGMA wal_autocheckpoint=1000");db.execute("PRAGMA cache_size=-16384")
    return {"journal_mode":mode,"synchronous":db.execute("PRAGMA synchronous").fetchone()[0],"wal_autocheckpoint":db.execute("PRAGMA wal_autocheckpoint").fetchone()[0],"cache_kib":-db.execute("PRAGMA cache_size").fetchone()[0]}
def rec(i):
    compact=i>=args.compact_after
    return {"id":f"r{i:07}","entity":f"ITEM-{i:07}","path":f"section/{(i//1000):04}" if not compact else "compact","field":"spec" if not compact else "v","revision":1,"text":f"synthetic component specimen group {i%33:02} mark {i%193:03}" if not compact else "v","source":f"doc-{i//20:07}","status":"verified","verified_by":"bench","links":[]}
def assoc(i):
    paired=i<2000
    side="left" if i%2==0 else "right"
    aliases=[f"paired{i//2:04}",f"связка{i//2:04}"] if paired else [f"marker{i:07}"]
    groups={"location":[f"точка{i//2:04} {side}"],"kind":[f"fixture{i%19:02}"]} if paired else {"kind":[f"fixture{i%19:02}"]}
    return {"id":f"r{i:07}","canonical":f"Artifact {i:07}","aliases":aliases,"groups":groups,"source":f"doc-{i//20:07}"}
def percentile(a,p):
    if not a:return None
    b=sorted(a);return round(b[max(0,math.ceil(p*len(b))-1)],3)
def run_queries(db,n,na):
    # A fresh Toolkit reopens SQLite connections. No OS cache flush: first-pass
    # is reopened, not cold disk. Same exact test list repeated for warm pass.
    R=random.Random(15371);cases=[]
    for i in R.sample(range(n),min(100,n)):
        cases.append(("exact_id","search_memory",{"query":f"ITEM-{i:07}","limit":1,"max_hops":0},f"r{i:07}"))
    for i in range(30):
        cases.append(("unknown_id","search_memory",{"query":f"ITEM-{n+10000+i:07}","limit":1,"max_hops":0},None))
    for i in R.sample(range(min(1000,na//2)),min(100,na//2,1000)):
        cases.append(("ambiguous_alias","resolve_association",{"query":f"paired{i:04} связка{i:04}"},"ambiguous"))
        side=R.randrange(2)
        cases.append(("intersecting_cue","resolve_association",{"query":f"paired{i:04} точка{i:04} {'left' if side==0 else 'right'}"},f"r{i*2+side:07}"))
    for i in R.sample(range(2000,na),min(60,max(0,na-2000))):
        cases.append(("unique_alias","resolve_association",{"query":f"marker{i:07}"},f"r{i:07}"))
    for i in range(30):
        cases.append(("absent_alias","resolve_association",{"query":f"qzxunknown{i:03}"},None))
    R.shuffle(cases)
    reports=[]
    with Toolkit(db) as k:
        bridge=AgentBridge(k)
        for phase in ("reopened_first_pass","warm_repeat"):
            out={}
            for category,tool,query,expected in cases:
                start=time.perf_counter();r=bridge.call(tool,query);dt=(time.perf_counter()-start)*1000
                s=out.setdefault(category,{"n":0,"correct":0,"wrong":0,"refused":0,"latency_ms":[],"example_error":None,"two_sources_visible":0,"two_sources_expected":0,"expected_abstentions":0})
                s["n"]+=1;s["latency_ms"].append(dt)
                if tool=="search_memory":
                    actual=r["records"][0]["id"] if r["records"] else None
                elif category in ("ambiguous_alias","absent_alias"):actual=r["status"]
                else:actual=r.get("resolved")
                if category=="absent_alias":expected="unknown"
                if actual==expected:
                    s["correct"]+=1
                    if category in ("unknown_id","absent_alias","ambiguous_alias"):s["expected_abstentions"]+=1
                elif actual is None or actual in ("unknown","ambiguous"):s["refused"]+=1
                else:s["wrong"]+=1
                if actual!=expected and not s["example_error"]:s["example_error"]={"query":query,"expected":expected,"actual":actual,"status":r.get("status")}
                if tool=="resolve_association" and category=="intersecting_cue" and int(expected[1:])%7==0:
                    s["two_sources_expected"]+=1
                    s["two_sources_visible"]+=expected==actual and all(len(m.get("attestations",[]))==2 for m in r["candidates"][0]["matches"])
            for s in out.values():
                a=s.pop("latency_ms");s["p50_ms"]=percentile(a,.5);s["p95_ms"]=percentile(a,.95);s["max_ms"]=round(max(a),3)
            reports.append({"phase":phase,"categories":out,"memory":rss()})
    return reports
path=Path(args.db)
if path.exists() and not args.resume: raise RuntimeError("output DB exists; explicit resume required")
path.parent.mkdir(parents=True,exist_ok=True)
if not (0<=args.assoc_target<=args.target<=1000000):raise ValueError("record limit")
m=Memory(path);cfg_m=cfg(m.db);a=Assoc(path);cfg_a=cfg(a.db)
n=m.db.execute("SELECT COUNT(*) FROM records").fetchone()[0];na=a.db.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
start_n=n;start_na=na;start=time.perf_counter();peak_file=file_sizes(path);progress=[];stop=None
stop_reason=None
try:
    while n<args.target:
        m.write(rec(n));n+=1
        while na<min(n,args.assoc_target):
            row=assoc(na);a.register(row,"bench")
            if na%7==0:
                row={**row,"source":f"independent-{na:07}"};a.register(row,"second-reviewer")
            na+=1
        if n%1000==0 or n==args.target:
            sizes=file_sizes(path);peak_file={k:max(v,sizes[k]) for k,v in peak_file.items()}
            mem=rss();elapsed=time.perf_counter()-start
            sample={"n":n,"assoc_n":na,"sec":round(elapsed,3),**sizes,**mem}
            progress.append(sample)
            if n%5000==0 or n==args.target:print(json.dumps(sample),flush=True)
            if elapsed>args.max_sec:stop_reason="build time budget";break
            if mem["peak_rss_mib"]>args.max_rss_gib*1024:stop_reason="working set budget";break
            if shutil.disk_usage(path.parent).free<args.min_free_gib*2**30:stop_reason="free disk reserve";break
finally:
    build_sec=time.perf_counter()-start
    before_checkpoint=file_sizes(path)
    # Ensure all rows durable to regular DB file and no lingering WAL.
    a.db.close()
    checkpoint=list(m.db.execute("PRAGMA wal_checkpoint(TRUNCATE)"))[0]
    m.close()
    after_checkpoint=file_sizes(path)
report={"record_count":n,"association_entities":na,"start_record_count":start_n,"start_association_entities":start_na,"target":args.target,"assoc_target":args.assoc_target,"compact_after":args.compact_after,"complete":n==args.target and na==args.assoc_target,"stop_reason":stop_reason,"build_sec":build_sec,"record_only_new_after":args.compact_after,"config":cfg_m,"assoc_config":cfg_a,"peak_sampled_sizes":peak_file,"before_checkpoint":before_checkpoint,"after_checkpoint":after_checkpoint,"checkpoint":list(checkpoint),"progress":progress,"process_memory":rss(),"python":sys.version}
# Save progress even before query phase.
Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
print("BUILD COMPLETE",json.dumps({"records":n,"associations":na,"build_sec":build_sec,**after_checkpoint}),flush=True)
# Refuse dangerous queries if the build hit memory reserve. Query set is bounded.
if n>=1000 and na>=2000 and stop_reason not in ("working set budget","free disk reserve"):
    report["queries"]=run_queries(path,n,na)
report["after_queries"]=file_sizes(path);report["process_memory"]=rss()
Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
print("REPORT",json.dumps({k:v for k,v in report.items() if k not in ("progress","queries")},ensure_ascii=False),flush=True)
