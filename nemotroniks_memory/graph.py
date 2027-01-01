"""Bounded spreading activation; associations are hypotheses, not verified factual answers."""
from __future__ import annotations
import collections,heapq,math,re,sqlite3,time
from .association import norm,tokens,exact_phrase,require_str
KINDS={"cue","section","entity","fact","procedure","pattern"}
EDGE_KINDS={"related","contains","indicates","linked","supports","alias","depends_on"}
class WaveGraph:
    def __init__(self,path):
        self.db=sqlite3.connect(path);self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS graph_nodes(id TEXT PRIMARY KEY,label TEXT NOT NULL,kind TEXT NOT NULL,origin_group TEXT NOT NULL,source TEXT NOT NULL,verifier TEXT NOT NULL,ref TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS graph_cues(node TEXT NOT NULL REFERENCES graph_nodes(id),phrase TEXT NOT NULL,PRIMARY KEY(node,phrase));
        CREATE TABLE IF NOT EXISTS graph_terms(token TEXT NOT NULL,node TEXT NOT NULL,phrase TEXT NOT NULL,PRIMARY KEY(token,node,phrase));
        CREATE TABLE IF NOT EXISTS graph_edges(a TEXT NOT NULL REFERENCES graph_nodes(id),b TEXT NOT NULL REFERENCES graph_nodes(id),kind TEXT NOT NULL,weight REAL NOT NULL,status TEXT NOT NULL CHECK(status IN ('verified','pending','revoked')),source TEXT NOT NULL,verifier TEXT NOT NULL,PRIMARY KEY(a,b,kind));
        CREATE INDEX IF NOT EXISTS graph_from ON graph_edges(a,status);
        CREATE TABLE IF NOT EXISTS graph_schema(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        """)
        # v0.1.1 stored the node ID for unspecified origin_group. An explicitly
        # chosen group equal to the ID cannot be distinguished in such a DB.
        # Migrate conservatively once: those rows fall back to source.
        with self.db:
            if not self.db.execute("SELECT 1 FROM graph_schema WHERE key='origin-v2'").fetchone():
                self.db.execute("UPDATE graph_nodes SET origin_group='' WHERE origin_group=id")
                self.db.execute("INSERT INTO graph_schema VALUES ('origin-v2','1')")
    @staticmethod
    def _origin(row):
        group=row["origin_group"].strip()
        return ("group",group) if group else ("source",row["source"].strip())
    @staticmethod
    def _seed_origins(rows):
        """Conservative connected components of *participating evidence seeds*.
        Equal explicit groups link across sources. Equal source links when
        either seed has no explicit group. Distinct explicit groups alone
        remain separate; a missing-group seed can conservatively bridge them.
        Merely having the same string in different namespaces is not a link.
        Non-seed target metadata is not a vote or an independence witness.
        """
        ids=sorted(rows);parent={n:n for n in ids}
        def find(n):
            while parent[n]!=n:
                parent[n]=parent[parent[n]];n=parent[n]
            return n
        def union(a,b):
            a,b=find(a),find(b)
            if a!=b:parent[max(a,b)]=min(a,b)
        for i,a in enumerate(ids):
            x=rows[a];sx=x["source"].strip();gx=x["origin_group"].strip()
            for b in ids[i+1:]:
                y=rows[b];sy=y["source"].strip();gy=y["origin_group"].strip()
                if (gx and gx==gy) or (sx==sy and (not gx or not gy)):
                    union(a,b)
        comps=collections.defaultdict(list)
        for n in ids:comps[find(n)].append(n)
        mapping={};members={}
        for nodes in comps.values():
            raw=[WaveGraph._origin(rows[n]) for n in nodes]
            # Prefer a source representative if this component contains fallback.
            rep=min(raw,key=lambda k:(k[0]!="source",k[1]))
            members[rep]=[{"node":n,"source":rows[n]["source"].strip(),"declared_group":rows[n]["origin_group"].strip()} for n in nodes]
            for n in nodes:mapping[n]=rep
        return mapping,members
    def node(self,id,label,kind,source,verifier,aliases=(),origin_group="",ref=""):
        for x in [id,label,source,verifier]:require_str(x,300)
        if kind not in KINDS or not isinstance(aliases,(list,tuple)) or len(aliases)>32:raise ValueError("bad node")
        if not isinstance(origin_group,str) or len(origin_group)>100 or not isinstance(ref,str) or len(ref)>300:raise ValueError("bad node metadata")
        with self.db:
            self.db.execute("INSERT INTO graph_nodes VALUES (?,?,?,?,?,?,?)",(id,label,kind,origin_group.strip(),source,verifier,ref))
            for alias in set([label,*aliases]):
                require_str(alias);phrase=norm(alias)
                self.db.execute("INSERT OR IGNORE INTO graph_cues VALUES (?,?)",(id,phrase))
                self.db.executemany("INSERT OR IGNORE INTO graph_terms VALUES (?,?,?)",[(t,id,phrase) for t in set(tokens(alias))])
    def edge(self,a,b,kind,weight,source,verifier="",status="verified"):
        if kind not in EDGE_KINDS or a==b or type(weight) not in (int,float) or not math.isfinite(weight) or not 0<weight<=1:raise ValueError("invalid edge")
        require_str(source,300)
        if status=="verified":require_str(verifier,300)
        with self.db:self.db.execute("INSERT INTO graph_edges VALUES (?,?,?,?,?,?,?)",(a,b,kind,float(weight),status,source,verifier))
    def revoke_edge(self,a,b,kind):
        with self.db:self.db.execute("UPDATE graph_edges SET status='revoked' WHERE a=? AND b=? AND kind=?",(a,b,kind))
    def seed_query(self,q,max_seeds=12):
        if not isinstance(q,str) or not q.strip() or len(q)>2000:raise ValueError("invalid query")
        ts=set(tokens(q))
        if not ts:return []
        marks=",".join("?"*len(ts));seq=norm(q);hit={}
        for r in self.db.execute(f"SELECT DISTINCT n.*,t.phrase FROM graph_terms t JOIN graph_nodes n ON n.id=t.node WHERE t.token IN ({marks})",tuple(sorted(ts))):
            if exact_phrase(r["phrase"],seq) and not exact_phrase("не "+r["phrase"],seq):
                # A repeated alias of one conceptual group counts only once at a node.
                kind,origin=self._origin(r)
                hit[r["id"]]={"node":r["id"],"origin":origin,"origin_type":kind,"strength":1.0}
        if len(hit)>max_seeds:raise ValueError("too many query seeds; split request")
        return list(sorted(hit.values(),key=lambda s:s["node"]))
    def spread(self,seeds,*,decay=.65,max_depth=4,max_visits=500,target_kind="section",min_signal=.05,top_k=5,rank_by="relevance"):
        start=time.perf_counter()
        if target_kind not in KINDS or type(max_depth) is not int or not 0<=max_depth<=8 or type(max_visits) is not int or not 1<=max_visits<=5000 or type(top_k) is not int or not 1<=top_k<=20 or not isinstance(decay,(float,int)) or not 0<decay<1 or not isinstance(min_signal,(float,int)) or not 0<min_signal<=1:raise ValueError("invalid graph limits")
        if not isinstance(seeds,list) or len(seeds)>16:raise ValueError("seed limit")
        if rank_by not in ("relevance","corroboration"):raise ValueError("invalid ranking mode")
        # One maximum path contribution per origin/node, NOT a sum over cyclic paths.
        best={};paths={};states={};queue=[];seed_rows={};validated=[]
        for seed in seeds:
            node=seed.get("node");strength=seed.get("strength",1.0)
            if not isinstance(node,str) or type(strength) not in (int,float) or not math.isfinite(strength) or not 0<strength<=1:raise ValueError("bad seed")
            row=self.db.execute("SELECT origin_group,source FROM graph_nodes WHERE id=?",(node,)).fetchone()
            if not row:raise ValueError("unknown seed")
            seed_rows[node]=row;validated.append((node,strength))
        mapping,origin_members=self._seed_origins(seed_rows)
        for node,strength in validated:
            origin=mapping[node] # caller cannot invent duplicate independent origins
            key=(origin,node)
            if strength>best.get(key,0):
                best[key]=strength;paths[key]=[];states[(origin,node,0)]=strength;heapq.heappush(queue,(-strength,0,origin,node,node,[]))
        visits=0;edge_scan=0;max_edges=max_visits*32;truncated=False
        while queue and visits<max_visits and not truncated:
            neg,depth,origin,node,root,path=heapq.heappop(queue);score=-neg
            if score<states.get((origin,node,depth),0):continue
            visits+=1
            if depth>=max_depth:continue
            # Paths are bounded and each transition's weight <=1, decay<1.
            for edge in self.db.execute("SELECT * FROM graph_edges WHERE a=? AND status='verified' ORDER BY weight DESC,b,kind",(node,)):
                edge_scan+=1
                if edge_scan>max_edges:truncated=True;break
                dst=edge["b"];value=score*float(edge["weight"])*decay
                if dst==root or any(e["to"]==dst for e in path):continue
                if value<min_signal or value<=states.get((origin,dst,depth+1),0):continue
                states[(origin,dst,depth+1)]=value
                e={"from":node,"to":dst,"kind":edge["kind"],"weight":edge["weight"],"source":edge["source"],"verifier":edge["verifier"]}
                if value>best.get((origin,dst),0):best[(origin,dst)]=value;paths[(origin,dst)]=path+[e]
                heapq.heappush(queue,(-value,depth+1,origin,dst,root,path+[e]))
        by=collections.defaultdict(list)
        for (origin,node),score in best.items():
            path=paths[(origin,node)]
            by[node].append({"origin":origin[1],"origin_type":origin[0],"root":path[0]["from"] if path else node,"activation":score,"path":path,"origin_members":origin_members[origin]})
        result=[]
        for node,contrib in by.items():
            row=self.db.execute("SELECT * FROM graph_nodes WHERE id=?",(node,)).fetchone()
            if row["kind"]==target_kind:
                # Conservative count among the strongest retained paths: shared
                # intermediate nodes (including a seed) imply a common bottleneck.
                # Greedy, deterministic lower bound; not exact disjoint-path search.
                used=set(); counted=[]
                for c in sorted(contrib,key=lambda x:(-x["activation"],x["origin_type"],x["origin"])):
                    internal={e["from"] for e in c["path"]} | {c["root"]}
                    internal.discard(node)
                    if not internal & used:
                        used.update(internal);counted.append(c)
                        c["counted_for_corroboration"]=True
                    else:c["counted_for_corroboration"]=False
                result.append({"id":node,"label":row["label"],"ref":row["ref"],"source":row["source"],"score":sum(x["activation"] for x in contrib),"origins":len(contrib),"disjoint_paths_lower_bound":len(counted),"disjoint_path_score":sum(c["activation"] for c in counted),"contributions":sorted(contrib,key=lambda x:(x["origin_type"],x["origin"]))})
        if rank_by=="corroboration":
            result.sort(key=lambda x:(-x["disjoint_paths_lower_bound"],-x["disjoint_path_score"],-x["score"],x["id"]))
        else:
            result.sort(key=lambda x:(-x["score"],-x["origins"],x["id"]))
        truncated=truncated or bool(queue)
        # Never label a partial search as certain. Rank results only.
        return {"rank_by":rank_by,"status":"budget_exhausted" if truncated else "candidates" if result else "unknown","candidates":result[:top_k],"visits":visits,"edges_scanned":min(edge_scan,max_edges),"seeds":len(seed_rows),"truncated":truncated,"ms":(time.perf_counter()-start)*1000}
    def search(self,q,**kwargs):return self.spread(self.seed_query(q),**kwargs)
