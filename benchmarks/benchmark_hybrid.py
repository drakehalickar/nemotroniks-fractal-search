"""Paired hybrid/flat B-tree on a frozen 1M fixture, independently labeled cases."""
import argparse,ctypes,json,math,random,sys,time
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from metrics import rss
from hybrid import Search,fingerprint
p=argparse.ArgumentParser();p.add_argument("--repo",default=str(ROOT));p.add_argument("--db",required=True);p.add_argument("--index",required=True);p.add_argument("--output",required=True);a=p.parse_args();sys.path.insert(0,str(Path(a.repo).resolve()))

def rid(i):return f"r{i:07}"
def eid(i):return f"ITEM-{i:07}"
def section(i):return f"/section/band-{i//10000:02}/s-{i//1000:04}"
def path(i):
    if i<100000:return section(i)+f"/group-{i%33:02}"
    return f"/compact/band-{i//100000:02}/block-{i//1000:04}"
def eligible(i,q):
    pp=path(i)
    if "paths" in q and not any(x=="/" or pp==x or pp.startswith(x+"/") for x in q["paths"]):return False
    return all(k not in q or i<100000 and i%mod==q[k] for k,mod in (("group",33),("mark",193)))
def expected_filter(q):
    if "group" in q:
        return [rid(i) for i in range(q["group"],100000,33) if q["group"]<33 and eligible(i,q)]
    if "mark" in q:
        return [rid(i) for i in range(q["mark"],100000,193) if q["mark"]<193 and eligible(i,q)]
    raise ValueError("use explicit filter fixture")
def make_cases():
    R=random.Random(234109);cases=[]
    def add(kind,q,status,ids=None,resolved=None,valid=None):
        cases.append({"kind":kind,"q":q,"status":status,"ids":ids,"resolved":resolved,"valid":valid})
    for i in R.sample(range(1000000),100):add("exact",{"id":eid(i)},"evidence",[rid(i)])
    for i in range(20):add("absent_id",{"id":eid(1000000+i)},"unknown",[])
    for i in R.sample(range(100000),40):add("wrong_hint_id",{"id":eid(i),"hint":"/compact"},"evidence",[rid(i)])
    for i in R.sample(range(100000,1000000),20):add("hard_wrong_scope",{"id":eid(i),"paths":["/section"]},"unknown",[])
    for i in R.sample(range(100000),50):
        q={"paths":[section(i)],"group":i%33,"mark":i%193}
        add("known_scope",q,"candidates",expected_filter(q))
    for i in R.sample(range(100000),50):
        q={"group":i%33,"mark":i%193,"hint":"/compact","max_candidates":40}
        add("wrong_hint_remainder",q,"candidates",expected_filter(q))
    for i in R.sample(range(100000),40):
        q={"group":i%33,"mark":i%193,"hint":section(i),"max_candidates":40}
        add("right_hint_remainder",q,"candidates",expected_filter(q))
    for i in R.sample(range(93631),30):
        q={"paths":[section(i),section(i+6369)],"group":i%33,"mark":i%193,"hint":section(i),"max_candidates":40}
        add("cross_branch",q,"candidates",expected_filter(q))
    for i in R.sample(range(100000),15):
        q={"paths":[section(i),section(i).rsplit("/",1)[0]],"group":i%33,"mark":i%193,"max_candidates":40}
        add("overlap_scopes",q,"candidates",expected_filter(q))
    for i in range(10):add("unknown_metadata",{"group":999+i,"mark":1,"hint":"/nonsense"},"unknown",[])
    for i in range(10):add("invalid_path",{"paths":[f"/not-real-{i}"],"group":1},"invalid_scope",[])
    for i in R.sample(range(33),15):add("broad_truncated",{"group":i,"max_candidates":8,"hint":"/compact"},"truncated",valid="filter")
    for i in range(5):add("broad_compact",{"paths":[f"/compact/band-{i+1:02}"],"max_candidates":8},"truncated",valid="filter")
    for pair in R.sample(range(1000),50):
        add("ambiguous_alias",{"alias":f"paired{pair:04} связка{pair:04}"},"ambiguous",valid=[rid(pair*2),rid(pair*2+1)])
        side=R.randrange(2);i=pair*2+side
        add("alias_wrong_hint",{"alias":f"paired{pair:04} точка{pair:04} {'left' if side==0 else 'right'}","hint":"/compact"},"resolved",resolved=rid(i),valid=[rid(pair*2),rid(pair*2+1)])
        add("alias_scope_before_ranking",{"alias":f"paired{pair:04}","paths":[path(i)],"hint":"/compact"},"resolved",resolved=rid(i),valid=[rid(i)])
    for i in range(20):add("unknown_alias",{"alias":f"qzxunknown{i:03}","hint":"/nonexistent"},"unknown",[])
    for i in range(10):add("alias_budget",{"alias":f"fixture{i:02}","max_postings":1000},"truncated")
    R.shuffle(cases);return cases

def pct(x,p):return round(sorted(x)[math.ceil(p*len(x))-1],4) if x else None
def evaluate(s,cases):
    out=[]
    for phase in ("reopened_first_pass","warm_repeat"):
        agg={}
        for case in cases:
            t=time.perf_counter();pre=[];first=None;final=None
            for e in s.search(case["q"]):
                if e["type"]=="candidate":
                    if first is None:first=(time.perf_counter()-t)*1000
                    pre.append(e)
                else:final=e
            full=(time.perf_counter()-t)*1000
            if not final:raise RuntimeError("missing final")
            exp=case["status"];valid=True;actual_ids=[]
            for e in pre:
                i=int(e["id"][1:])
                valid &= bool(e.get("provisional") and eligible(i,case["q"]) and e["path"]==path(i))
            if isinstance(case["valid"],list):valid &= all(e["id"] in case["valid"] for e in pre)
            if exp=="truncated":valid &= len(pre)<=case["q"].get("max_candidates",20) and final.get("resolved") is None
            if case["ids"] is not None and exp not in ("invalid_scope","unknown"):
                actual_ids=[x["id"] for x in final.get("records",final.get("candidates",[]))]
                valid &= sorted(actual_ids)==sorted(case["ids"])
            if exp in ("unknown","invalid_scope","ambiguous"):valid &= final.get("resolved") is None
            if exp=="unknown":valid &= not pre
            if exp=="resolved":valid &= final.get("resolved")==case["resolved"]
            complete_should=exp not in ("truncated","invalid_scope")
            correct=valid and final["status"]==exp and final.get("complete")==complete_should
            g=agg.setdefault(case["kind"],{"n":0,"correct":0,"wrong":0,"incomplete_expected":0,"preview_rows":0,"valid_preview_rows":0,"expected_targets":0,"retrieved_targets":0,"first_contains_target":0,"route_steps":[],"eligible_leaf_counts":[],"first_ms":[],"full_ms":[]})
            g["n"]+=1;g["correct"]+=correct;g["wrong"]+=not correct;g["incomplete_expected"]+=correct and not complete_should
            g["preview_rows"]+=len(pre);g["valid_preview_rows"]+=len(pre) if valid else 0
            expected=case["ids"] if case["ids"] is not None else ([case["resolved"]] if case["resolved"] else [])
            if expected and complete_should:
                g["expected_targets"]+=len(expected)
                got=actual_ids if case["ids"] is not None else [final.get("resolved")]
                g["retrieved_targets"]+=len(set(expected)&set(got))
                g["first_contains_target"]+=bool(pre and pre[0]["id"] in expected)
            steps=final.get("routes",[]);g["route_steps"].append(len(steps));g["eligible_leaf_counts"].append(sum(x.get("eligible_leaf_count",0) for x in steps))
            if first is not None:g["first_ms"].append(first)
            g["full_ms"].append(full)
            if not correct:g.setdefault("error",{"case":case,"final":final,"preview":pre})
        for g in agg.values():
            for key in ("first_ms","full_ms"):
                v=g.pop(key);g[key.replace("_ms","_p50_ms")]=pct(v,.5);g[key.replace("_ms","_p95_ms")]=pct(v,.95)
            for key in ("route_steps","eligible_leaf_counts"):
                v=g.pop(key);g[key+"_max"]=max(v) if v else 0
        out.append({"phase":phase,"categories":agg,"memory":rss()})
    return out

fp=fingerprint(a.db);report={"source_before":fp,"case_seed":234109,"notes":"Flat indexed control uses exactly the same source B-tree, structured predicates, hard scopes, and cue ranking. It ignores optional routing hints. Hybrid streams hint first and checks all remaining eligible branches; eligible_leaf_counts are logical scope, not physical disk pages. First pass after reopening, OS cache not flushed."}
cases=make_cases();report["case_count"]=len(cases);report["runs"]={}
for mode in ("flat","hybrid"):
    with Search(a.db,a.index,mode) as s:report["runs"][mode]=evaluate(s,cases)
    report["memory"]=rss();report["source_after"]=fingerprint(a.db)
    Path(a.output).write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf8")
    print(json.dumps({"mode":mode,"case_count":len(cases),"warm":{k:{x:y for x,y in v.items() if x in ("n","correct","wrong","first_p50_ms","full_p50_ms","full_p95_ms","retrieved_targets","expected_targets","route_steps_max")} for k,v in report["runs"][mode][1]["categories"].items()},"source_unchanged":report["source_after"]==fp,"memory":rss()},ensure_ascii=False),flush=True)
