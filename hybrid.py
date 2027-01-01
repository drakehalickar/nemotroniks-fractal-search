"""Hybrid subtree routing over explicit metadata, SQLite B-trees, honest streams."""
from __future__ import annotations
import argparse,collections,contextlib,json,math,re,sqlite3,sys,time
from pathlib import Path
from snapshot_stamp import Watch,SnapshotChanged,fingerprint
FORMAT="hybrid-metadata-map/v2"
def ro(path):
    c=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True);c.row_factory=sqlite3.Row;c.execute("PRAGMA query_only=1");return c
def metadata(row):
    i=int(row["id"][1:]);path=row["path"]
    if re.fullmatch(r"section/\d+",path):
        section=int(path.split("/")[1])
        m=re.search(r"\bgroup (\d+) mark (\d+)\b",row["text"])
        if not m:raise ValueError("rich fixture does not have structured metadata")
        group,mark=map(int,m.groups())
        leaf=f"/section/band-{section//10:02}/s-{section:04}/group-{group:02}"
        return (row["id"],row["entity"],leaf,group,mark)
    if path=="compact":
        leaf=f"/compact/band-{i//100000:02}/block-{i//1000:04}"
        return (row["id"],row["entity"],leaf,None,None)
    raise ValueError("unrecognized source fixture path")
def build(db,folder):
    start=time.perf_counter();folder=Path(folder)
    if folder.exists():raise FileExistsError(folder)
    folder.mkdir(parents=True);index=folder/"hybrid.sqlite3"
    with Watch(db) as watch,contextlib.closing(sqlite3.connect(index)) as dst:
        fp=watch.stamp;src=watch.reader;dst.execute("PRAGMA journal_mode=WAL");dst.execute("PRAGMA synchronous=NORMAL");dst.execute("PRAGMA cache_size=-16384")
        dst.executescript("""CREATE TABLE entries(id TEXT PRIMARY KEY,entity TEXT NOT NULL,leaf TEXT NOT NULL,grp INTEGER,mark INTEGER) WITHOUT ROWID;
        CREATE TABLE cue_idx(key TEXT,entity TEXT,bucket TEXT,label TEXT,PRIMARY KEY(key,entity,bucket)) WITHOUT ROWID;""")
        with dst:
            dst.executemany("INSERT INTO entries VALUES (?,?,?,?,?)",(metadata(r) for r in src.execute("SELECT id,entity,path,text FROM records WHERE status='verified' ORDER BY id")))
            dst.executemany("INSERT INTO cue_idx VALUES (?,?,?,?)",src.execute("SELECT normal,entity,bucket,label FROM cues"))
        dst.executescript("""CREATE INDEX idx_leaf_id ON entries(leaf,id);
        CREATE INDEX idx_group_mark_id ON entries(grp,mark,id);
        CREATE INDEX idx_mark_id ON entries(mark,id);
        CREATE INDEX idx_group_mark_leaf_id ON entries(grp,mark,leaf,id);""")
        counts=list(dst.execute("SELECT leaf,COUNT(*) FROM entries GROUP BY leaf ORDER BY leaf"))
        leaves=[x[0] for x in counts];nodes={}
        for i,(leaf,count) in enumerate(counts):
            parts=leaf.strip("/").split("/")
            paths=["/"]+["/"+"/".join(parts[:j]) for j in range(1,len(parts)+1)]
            for path in paths:
                n=nodes.setdefault(path,{"lo":i,"hi":i,"count":0,"children":[]});n["hi"]=i;n["count"]+=count
            for parent,child in zip(paths,paths[1:]):
                if child not in nodes[parent]["children"]:nodes[parent]["children"].append(child)
        counts={"records":dst.execute("SELECT COUNT(*) FROM entries").fetchone()[0],"cues":dst.execute("SELECT COUNT(*) FROM cue_idx").fetchone()[0],"entities":src.execute("SELECT COUNT(*) FROM entities").fetchone()[0]}
        max_cue=src.execute("SELECT MAX(length(normal)-length(replace(normal,' ',''))+1) FROM cues").fetchone()[0]
        dst.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        watch.check_build()
    m={"format":FORMAT,"source":fp,"nodes":nodes,"leaves":leaves,"counts":counts,"max_cue":max_cue}
    (folder/"map.json").write_text(json.dumps(m,separators=(",",":")),encoding="utf8")
    return {"build_sec":time.perf_counter()-start,"index_bytes":index.stat().st_size,"map_bytes":(folder/"map.json").stat().st_size,"nodes":len(nodes),"leaves":len(leaves),"counts":counts}

def merge_ranges(x):
    out=[]
    for lo,hi in sorted(x):
        if out and lo<=out[-1][1]+1:out[-1]=(out[-1][0],max(hi,out[-1][1]))
        else:out.append((lo,hi))
    return out
def intersections(a,b):return merge_ranges([(max(x,u),min(y,v)) for x,y in a for u,v in b if max(x,u)<=min(y,v)])
def subtract(a,b):
    out=[]
    for lo,hi in a:
        pieces=[(lo,hi)]
        for x,y in b:
            nxt=[]
            for u,v in pieces:
                if y<u or x>v:nxt.append((u,v))
                else:
                    if u<x:nxt.append((u,x-1))
                    if y<v:nxt.append((y+1,v))
            pieces=nxt
        out+=pieces
    return out

class QueryError(Exception):pass
class StaleQuery(QueryError):pass
class Budget(Exception):pass
class Search:
    def __init__(self,db,folder,mode="hybrid"):
        self.db=Path(db);self.folder=Path(folder);self.watch=None;self.idx_watch=None;self.src=None;self.idx=None
        try:
            self.m=json.loads((self.folder/"map.json").read_text(encoding="utf8"))
            if self.m["format"]!=FORMAT:raise StaleQuery("format requires rebuild")
            self.watch=Watch(db,self.m["source"]);self.source=self.watch.stamp;self.src=self.watch.reader
            self.idx_watch=Watch(self.folder/"hybrid.sqlite3");self.idx=self.idx_watch.reader
            self.leaf_groups=[int(x.rsplit("-",1)[1]) if "/group-" in x else None for x in self.m["leaves"]]
            self.node_groups={path:frozenset(g for g in self.leaf_groups[n["lo"]:n["hi"]+1] if g is not None) for path,n in self.m["nodes"].items()}
            self.mode=mode;self.check()
        except SnapshotChanged as e:
            self.close();raise StaleQuery(str(e)) from e
        except BaseException:
            self.close();raise
    def close(self):
        if self.watch is not None:self.watch.close();self.watch=None;self.src=None
        if self.idx_watch is not None:self.idx_watch.close();self.idx_watch=None;self.idx=None
    def __enter__(self):return self
    def __exit__(self,*a):self.close()
    def check(self):
        try:self.watch.check();self.idx_watch.check()
        except SnapshotChanged as e:raise StaleQuery(str(e)) from e
    def validate(self,q):
        allowed={"id","alias","paths","hint","group","mark","max_candidates","max_postings"}
        if not isinstance(q,dict) or not set(q)<=allowed or ("id" in q and "alias" in q):raise QueryError("bad query schema")
        for key in ("id","alias","hint"):
            if key in q and (not isinstance(q[key],str) or not q[key].strip() or len(q[key])>2000):raise QueryError("bad text filter")
        paths=q.get("paths",[])
        if not isinstance(paths,list) or len(paths)>16 or any(not isinstance(x,str) or len(x)>256 for x in paths):raise QueryError("path limit")
        for key in ("group","mark"):
            if key in q and (type(q[key])!=int or not 0<=q[key]<=1000000):raise QueryError("bad metadata filter")
        for key,default,cap in (("max_candidates",20,1000),("max_postings",20000,50000)):
            x=q.get(key,default)
            if type(x)!=int or not 1<=x<=cap:raise QueryError("bad budget")
        return q
    def range_for(self,path):
        n=self.m["nodes"].get(path)
        return None if n is None else (n["lo"],n["hi"])
    def plan(self,q):
        root=(0,len(self.m["leaves"])-1)
        paths=q.get("paths",[])
        if not paths:scope=[root]
        else:
            rng=[self.range_for(p) for p in paths]
            if any(r is None for r in rng):raise QueryError("invalid hard scope; no fallback")
            scope=merge_ranges(rng)
        hint=q.get("hint")
        if self.mode=="flat" or hint is None:return scope,[],scope,{"plan":"flat indexed search" if self.mode=="flat" else "explicit scope or global","hard_paths":paths}
        h=self.range_for(hint)
        near=intersections(scope,[h]) if h is not None else []
        pruned=False
        if near and ("group" in q or "mark" in q):
            def possible(j):
                g=self.leaf_groups[j]
                return g is not None and ("group" not in q or g==q["group"])
            # A rich leaf's group is exact; compact leaves contain neither
            # group nor mark. We may skip a hint only if every leaf proves the
            # predicate impossible. Mark values themselves are not summarized.
            group_summary=self.node_groups[hint]
            possible_node=bool(group_summary) and ("group" not in q or q["group"] in group_summary)
            possible_subset=possible_node and (near==[h] or any(possible(j) for lo,hi in near for j in range(lo,hi+1)))
            if not possible_subset:near=[];pruned=True
        far=subtract(scope,near)
        info={"plan":"hint first, then complete remainder" if near else "metadata-pruned hint; global permitted scope" if pruned else "unknown/out-of-scope hint; global permitted scope","hard_paths":paths,"hint":hint}
        if pruned:info["hint_pruned_reason"]="exact leaf metadata excludes group/mark predicate"
        return scope,near,far,info
    def inside(self,leaf,ranges):
        return any(self.m["leaves"][lo]<=leaf<=self.m["leaves"][hi] for lo,hi in ranges)
    def match_meta(self,e,q,ranges):
        return self.inside(e["leaf"],ranges) and all(k not in q or e[col]==q[k] for k,col in (("group","grp"),("mark","mark")))
    def meta(self,id):
        x=self.idx.execute("SELECT * FROM entries WHERE id=?",(id,)).fetchone()
        if x is None:raise QueryError("indexed metadata missing")
        return dict(x)
    def condition(self,q,ranges):
        if not ranges:return "0",[]
        parts=[];v=[]
        if ranges!=[(0,len(self.m["leaves"])-1)]:
            where=[]
            for lo,hi in ranges:
                where.append("(leaf>=? AND leaf<=?)");v.extend([self.m["leaves"][lo],self.m["leaves"][hi]])
            parts.append("("+" OR ".join(where)+")")
        for k,col in (("group","grp"),("mark","mark")):
            if k in q:parts.append(col+"=?");v.append(q[k])
        return " AND ".join(parts) if parts else "1",v
    def search(self,q):
        route=[];leaves=set();preview=0
        def candidate(e,**extra):
            nonlocal preview
            preview+=1;leaves.add(e["leaf"])
            return {"type":"candidate","provisional":True,"id":e["id"],"path":e["leaf"],**extra}
        def finish(status,complete=True,**extra):
            self.check()
            return {"type":"final","status":status,"complete":complete,"plan":plan,"routes":route,"candidate_leaf_count":len(leaves),"preview_count":preview,"resolved":None,**extra}
        try:
            self.check();q=self.validate(q);scope,near,far,plan=self.plan(q);cap=q.get("max_candidates",20)
            if "id" in q:
                eid=q["id"]
                if not re.fullmatch(r"[A-Za-z]+-\d+",eid):
                    yield finish("unsupported",reason="exact ID required");return
                rows=[]
                # Existing source B-tree: direct exact query, no global count/section scan.
                for r in self.src.execute("SELECT * FROM records WHERE entity=? AND status='verified' ORDER BY id",(eid.upper(),)):
                    e=self.meta(r["id"])
                    if not self.match_meta(e,q,scope):continue
                    rows.append((e,dict(r)))
                if near:
                    rows.sort(key=lambda x:(not self.inside(x[0]["leaf"],near),x[0]["id"]))
                    route.append({"phase":"exact_index","hint_hit":any(self.inside(x[0]["leaf"],near) for x in rows),"fallback":not rows or any(not self.inside(x[0]["leaf"],near) for x in rows)})
                else:route.append({"phase":"exact_index","fallback":bool(q.get("hint") and self.mode=="hybrid")})
                for e,row in rows[:cap]:yield candidate(e,record=row)
                if len(rows)>cap:yield finish("truncated",False,records=[],reason="candidate limit")
                else:yield finish("evidence" if rows else "unknown",records=[x[1] for x in rows])
                return
            if "alias" in q:
                from nemotroniks_memory.association import norm,tokens,exact_phrase
                sec=norm(q["alias"]);ts=tokens(q["alias"])
                if not ts or len(ts)>24 or any(re.fullmatch(r"[a-zа-я]+-\d+",t) for t in ts):
                    yield finish("unsupported",reason="closed-vocabulary exact cue mode");return
                m=min(len(ts),self.m["max_cue"])
                phrases=sorted({" ".join(ts[i:i+j]) for i in range(len(ts)) for j in range(1,min(m,len(ts)-i)+1)},key=lambda x:(-len(x.split()),x))
                matched=collections.defaultdict(dict);excluded=set();names=set();seen=set();metas={};posting_count=0
                route.append({"phase":"global_cue_Btree","hint_prioritizes_previews":bool(near),"complete_scope_checked":False})
                for phrase in phrases:
                    # Limit fetched postings before materialization; independent from result cap.
                    budget=q.get("max_postings",20000)-posting_count
                    rows=self.idx.execute("SELECT entity,bucket,label FROM cue_idx WHERE key=? ORDER BY entity,bucket LIMIT ?",(phrase,budget+1)).fetchall()
                    if len(rows)>budget:raise Budget("posting limit")
                    posting_count+=len(rows);df=collections.defaultdict(set)
                    eligible=[]
                    for row in rows:
                        i,b,l=row;df[b].add(i)
                        e=metas.get(i)
                        if e is None:e=self.meta(i);metas[i]=e
                        if self.match_meta(e,q,scope):eligible.append((row,e))
                    if near:eligible.sort(key=lambda x:(not self.inside(x[1]["leaf"],near),x[1]["id"]))
                    for (i,b,l),e in eligible:
                        if b=="name" and exact_phrase("не "+phrase,sec):excluded.add(i);continue
                        if i in excluded:continue
                        score=12.0 if b=="name" else 1+math.log(1+(self.m["counts"]["entities"]+1)/(len(df[b])+1))
                        if b=="name":names.add(i)
                        if b not in matched[i] or matched[i][b]["score"]<score:matched[i][b]={"group":b,"cue":l,"key":phrase,"score":score}
                        if i not in seen and len(seen)<cap:
                            seen.add(i);yield candidate(e,matched_cue=phrase)
                names-=excluded;rank=[]
                for i,groups in matched.items():
                    if i in excluded:continue
                    rank.append({"id":i,"path":metas[i]["leaf"],"score":round(sum(x["score"] for x in groups.values()),4),"name_match":"exact_name" if "name" in groups else None,"independent_groups":sum(k!="name" for k in groups),"matches":list(groups.values())})
                rank.sort(key=lambda x:(-x["score"],x["id"]));status="unknown";resolved=None
                if rank:
                    top=rank[0];runner=rank[1] if len(rank)>1 else None;margin=top["score"]-(runner["score"] if runner else 0)
                    if len(names)>1 and margin<3:status="ambiguous"
                    elif top["name_match"]=="exact_name":
                        if runner and runner["name_match"]=="exact_name" and margin<3:status="ambiguous"
                        else:status="resolved";resolved=top["id"]
                    elif top["independent_groups"]>=2 and margin>=2.2:status="resolved";resolved=top["id"]
                    else:status="ambiguous" if len(rank)>1 else "unknown"
                route[-1]["complete_scope_checked"]=True
                route[-1]["fallback_outside_hint"]=bool(near and any(not self.inside(c["path"],near) for c in rank)) or bool(q.get("hint") and not near and self.mode=="hybrid")
                # Attach only the selected candidate provenance.
                selected=rank[:cap]
                for c in selected:
                    for m in c["matches"]:
                        row=self.src.execute("SELECT id,source,verifier FROM cues WHERE entity=? AND bucket=? AND normal=?",(c["id"],m["group"],m["key"])).fetchone()
                        if row is None:raise QueryError("source cue missing")
                        m["source"]=row["source"];m["verifier"]=row["verifier"];m["attestations"]=[dict(x) for x in self.src.execute("SELECT source,verifier FROM cue_attestations WHERE cue=? ORDER BY source,verifier",(row["id"],))]
                final=finish(status,candidates=selected,postings=posting_count,matched_count=len(rank),scope="exact_cues_only")
                final["resolved"]=resolved;yield final;return
            # Metadata filter. Prefer explicit hint branch, but never finish a
            # complete answer until all eligible branches have been checked.
            result=[];phases=[("hint",near),("remainder",far)] if near else [("indexed_scope",scope)]
            for phase,ranges in phases:
                if not ranges:continue
                where,prm=self.condition(q,ranges)
                rec={"phase":phase,"leaf_ranges":ranges,"eligible_leaf_count":sum(hi-lo+1 for lo,hi in ranges),"returned":0};route.append(rec)
                # LIMIT + one probe: no full count or fabricated completeness.
                cursor=self.idx.execute("SELECT * FROM entries WHERE "+where+" ORDER BY id LIMIT ?",tuple(prm)+(cap-len(result)+1,))
                for row in cursor:
                    if len(result)>=cap:
                        yield finish("truncated",False,candidates=sorted(result,key=lambda x:x["id"]),reason="candidate limit; at least one additional result");return
                    e=dict(row);result.append(e);rec["returned"]+=1;yield candidate(e,metadata={"group":e["grp"],"mark":e["mark"]})
            yield finish("candidates" if result else "unknown",candidates=sorted(result,key=lambda x:x["id"]),matched_count=len(result))
        except Budget as e:
            yield {"type":"final","status":"truncated","complete":False,"resolved":None,"reason":str(e),"routes":route,"preview_count":preview}
        except StaleQuery as e:
            yield {"type":"final","status":"stale","complete":False,"resolved":None,"reason":str(e),"routes":route}
        except QueryError as e:
            yield {"type":"final","status":"invalid_scope" if "hard scope" in str(e) else "unsupported","complete":False,"resolved":None,"reason":str(e),"routes":route}

def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",default=str(Path(__file__).resolve().parent));sp=p.add_subparsers(dest="cmd",required=True)
    a=sp.add_parser("build");a.add_argument("--db",required=True);a.add_argument("--out",required=True)
    a=sp.add_parser("search");a.add_argument("--db",required=True);a.add_argument("--index",required=True);a.add_argument("--query",required=True);a.add_argument("--mode",choices=["hybrid","flat"],default="hybrid")
    a=p.parse_args();sys.path.insert(0,str(Path(a.repo).resolve()))
    if sys.stdout.encoding!="utf-8":sys.stdout.reconfigure(encoding="utf8")
    if a.cmd=="build":print(json.dumps(build(a.db,a.out),ensure_ascii=False),flush=True)
    else:
        try:
            with Search(a.db,a.index,a.mode) as s:
                for event in s.search(json.loads(a.query)):print(json.dumps(event,ensure_ascii=False),flush=True)
        except StaleQuery as e:print(json.dumps({"type":"final","complete":False,"status":"stale","reason":str(e)},ensure_ascii=False),flush=True)
        except QueryError as e:print(json.dumps({"type":"final","complete":False,"status":"unsupported","reason":str(e)},ensure_ascii=False),flush=True)
if __name__=="__main__":main()
