"""Deterministic synthetic pressure test; run from either v0.1.1 or candidate repo.
The expected order depends on the task: relevance vs independent-route support.
No personal data, network or GPU. Not a general semantic retrieval benchmark.
Usage: python path/to/provenance_benchmark.py --output output.json
"""
import argparse,json,random,statistics,sys,time
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from nemotroniks_memory.association import Assoc
from nemotroniks_memory.graph import WaveGraph
R=random.Random(88421)
def run_graph():
    g=WaveGraph(":memory:")
    revision2="rank_by" in __import__("inspect").signature(g.spread).parameters
    cases=[]
    start=time.perf_counter()
    for mode in ("same_source","disjoint_two_hop","shared_hub","strong_shortcut"):
        for i in range(100):
            tag=f"{mode}-{i:03}"
            ns=lambda x:tag+"-"+x
            def node(x,kind="cue",source=None):
                g.node(ns(x),ns(x),kind,source or ns(x),"review")
            def edge(a,b,w):
                g.edge(ns(a),ns(b),"related",w,ns(a+b),"review")
            src=ns("original")
            node("a",source=src);node("b",source=src if mode=="same_source" else ns("independent"))
            for x in ("x","y","hub"):node(x)
            for x in ("target","other"):node(x,"section")
            # Random irrelevant branches do not reach either candidate.
            for j in range(R.randrange(4,13)):
                node(f"distractor{j}");edge("a",f"distractor{j}",R.uniform(.3,.95))
            weak=[R.uniform(.65,.9) for _ in range(4)]
            if mode=="same_source":
                edge("a","target",weak[0]);edge("b","target",weak[1])
            elif mode=="disjoint_two_hop":
                for (a,b),w in zip([("a","x"),("b","y"),("x","target"),("y","target")],weak):edge(a,b,w)
                edge("a","other",R.uniform(.9,1))
            elif mode=="shared_hub":
                edge("a","hub",R.uniform(.85,1));edge("b","hub",R.uniform(.85,1));edge("hub","other",R.uniform(.85,1))
                edge("a","target",R.uniform(.4,.65));edge("b","target",R.uniform(.4,.65))
            else:
                edge("a","target",R.uniform(.9,1))
                for (a,b),w in zip([("a","x"),("b","y"),("x","other"),("y","other")],[R.uniform(.15,.3) for _ in range(4)]):edge(a,b,w)
            cases.append((mode,ns("a"),ns("b"),ns("target"),ns("other")))
    build=time.perf_counter()-start
    stats={};samples={}
    for mode,a,b,target,other in cases:
        s=stats.setdefault(mode,dict(n=0,relevance_target=0,corroboration_target=0,origin_one=0,shared_bottleneck_one=0,truncated=0,ms=[]))
        for rmode in ("relevance","corroboration"):
            if rmode=="corroboration" and not revision2:continue
            r=g.spread([{"node":a},{"node":b}],max_depth=2,min_signal=.001,**({"rank_by":rmode} if revision2 else {}))
            s[rmode+"_target"]+=r["candidates"][0]["id"]==target
            samples.setdefault(mode,{})[rmode]=r["candidates"] if rmode not in samples.get(mode,{}) else samples[mode][rmode]
            if rmode=="relevance":
                s["n"]+=1;s["ms"].append(r["ms"]);s["truncated"]+=r["truncated"]
                if mode=="same_source":s["origin_one"]+=r["candidates"][0]["origins"]==1
                if mode=="shared_hub":
                    x=next(x for x in r["candidates"] if x["id"]==other)
                    s["shared_bottleneck_one"]+=x.get("disjoint_paths_lower_bound",-1)==1
    for v in stats.values():
        v["median_ms"]=statistics.median(v.pop("ms"))
        if not revision2:v["corroboration_target"]=None;v["shared_bottleneck_one"]=None
    nodes=g.db.execute("SELECT count(*) FROM graph_nodes").fetchone()[0]
    edges=g.db.execute("SELECT count(*) FROM graph_edges").fetchone()[0];g.db.close()
    return {"seed":88421,"nodes":nodes,"edges":edges,"build_sec":build,"mode_results":stats,"first_cases":samples}
def run_assoc():
    a=Assoc(":memory:")
    start=time.perf_counter()
    # 20k distractors plus distinct held-out mixed-language alias pairs. Source
    # attestations repeat deliberately; they are not additional ranking votes.
    for i in range(20000):
        a.register({"id":f"d{i:05}","canonical":f"unrelated {i:05}","aliases":[f"noise{i:05}"],"groups":{"common":["ordinary"]},"source":f"synthetic-doc-{i%401}"},"operator")
    for i in range(120):
        for side in ["left","right"]:
            row={"id":f"h{i:03}{side}","canonical":f"Device {i:03} {side}","aliases":[f"alias{i:03}",f"пара{i:03}"],"groups":{"category":["common fixture"],"location":[f"точка{i:03} {side}"]},"source":f"origin-{i}-{side}"}
            a.register(row,"operator")
            if side=="left":
                row={**row,"source":f"replication-{i}"};a.register(row,"second-reviewer")
    build=time.perf_counter()-start
    report={"entities":a.db.execute("SELECT count(*) FROM entities").fetchone()[0],"cues":a.db.execute("SELECT count(*) FROM cues").fetchone()[0],"build_sec":build,"ambiguous":0,"intersection_correct":0,"intersection_wrong":0,"two_sources_visible":0,"queries":240,"latencies":[]}
    for i in random.Random(147).sample(range(120),120):
        r=a.resolve(f"alias{i:03} пара{i:03}")
        report["ambiguous"]+=r["status"]=="ambiguous"
        report["latencies"].append(r["ms"])
        r=a.resolve(f"alias{i:03} точка{i:03} left")
        report["latencies"].append(r["ms"])
        if r["resolved"]==f"h{i:03}left":
            report["intersection_correct"]+=1
            report["two_sources_visible"]+=all(len(m.get("attestations",[]))==2 for m in r["candidates"][0]["matches"])
        elif r["resolved"] is not None:report["intersection_wrong"]+=1
    report["median_query_ms"]=statistics.median(report.pop("latencies"))
    a.db.close();return report
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--output",required=True);args=p.parse_args()
    result={"python":sys.version,"graph":run_graph(),"associations":run_assoc()}
    Path(args.output).write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf8")
    print(json.dumps({**result,"graph":{k:v for k,v in result["graph"].items() if k!="first_cases"}},indent=2,ensure_ascii=False))
