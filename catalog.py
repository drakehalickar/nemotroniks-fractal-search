"""Static, read-only binary range catalog for a frozen SQLite snapshot.
Separate namespaces for exact ASCII IDs and normalized cue keys.
Leaves are compressed sorted key->posting lists; internal nodes split by key.
Not a semantic embedding index, not a replacement for SQLite, no automatic updates.
"""
from __future__ import annotations
import argparse, collections, json, math, re, sqlite3, sys, time, zlib
from contextlib import closing
from pathlib import Path

from snapshot_stamp import Watch, SnapshotChanged, fingerprint
FORMAT="binary-catalog/v2"
class Budget(Exception):pass
class Stale(Exception):pass

def source_fingerprint(db):return fingerprint(db)

def open_source(db):
    c=sqlite3.connect(Path(db).resolve().as_uri()+"?mode=ro",uri=True)
    c.execute("PRAGMA query_only=ON");c.row_factory=sqlite3.Row
    return c

def _tree(leaves):
    nodes=[]
    def visit(lo,hi):
        i=len(nodes);nodes.append(None)
        if hi-lo==1:
            nodes[i]={"leaf":lo};return i
        mid=(lo+hi)//2
        a=visit(lo,mid);b=visit(mid,hi)
        nodes[i]={"pivot":leaves[mid-1]["last"],"left":a,"right":b}
        return i
    if not leaves:return {"root":-1,"nodes":[]}
    root=visit(0,len(leaves));return {"root":root,"nodes":nodes}

def _write_tree(rows,file,page_keys):
    leaves=[];groups=[];last=None;values=[];page_postings=0;total_keys=0;total_postings=0;max_terms=0;max_leaf_raw=0
    def flush():
        nonlocal groups,max_leaf_raw,page_postings
        if not groups:return
        raw=json.dumps(groups,ensure_ascii=False,separators=(",",":")).encode()
        if len(raw)>64*2**20:raise ValueError("one page exceeded 64 MiB; split popular posting lists before use")
        data=zlib.compress(raw,4);offset=file.tell();file.write(data)
        leaves.append({"first":groups[0][0],"last":groups[-1][0],"off":offset,"length":len(data),"raw":len(raw),"keys":len(groups)})
        max_leaf_raw=max(max_leaf_raw,len(raw));groups=[];page_postings=0
    def group(k,v):
        nonlocal total_keys,total_postings,max_terms,page_postings
        if k is None:return
        # Split on posting density as well as key count. A single popular key
        # stays atomic but may exceed the soft 4096-posting goal.
        if groups and page_postings+len(v)>4096:flush()
        groups.append((k,v));page_postings+=len(v);total_keys+=1;total_postings+=len(v);max_terms=max(max_terms,len(k.split()))
        if len(groups)>=page_keys:flush()
    for key,value in rows:
        if last is not None and key<last:raise ValueError("unordered normalized source stream")
        if key!=last:
            group(last,values);last=key;values=[]
        values.append(value)
    group(last,values);flush()
    return {**_tree(leaves),"leaves":leaves,"keys":total_keys,"postings":total_postings,"max_terms":max_terms,"max_leaf_raw":max_leaf_raw}

def build(db,out,limit,page_keys=512):
    if type(limit)!=int or not 1<=limit<=1000000 or not 1<=page_keys<=4096:raise ValueError("bad limits")
    out=Path(out)
    if out.exists():raise FileExistsError(out)
    out.mkdir(parents=True);start=time.perf_counter()
    with Watch(db) as watch:
        fp=watch.stamp;c=watch.reader
        # Source fixture uses contiguous rNNNNNNN IDs and ASCII entity keys.
        # Subset is a logical prefix of the frozen 1M database, not a 100k copy.
        end=f"r{limit:07}"
        count=c.execute("SELECT COUNT(*) FROM records WHERE id<? AND status='verified'",(end,)).fetchone()[0]
        if count!=limit:raise ValueError("benchmark corpus is expected to contain limit contiguous verified IDs")
        c.create_function("catalog_fold",1,lambda x:x.casefold(),deterministic=True)
        with (out/"pages.bin").open("wb") as f:
            rows=((r["key"],[r["id"],r["entity"]]) for r in c.execute("SELECT catalog_fold(entity) key,id,entity FROM records WHERE id<? AND status='verified' ORDER BY key,id",(end,)))
            ids=_write_tree(rows,f,page_keys)
            rows=((r["normal"],[r["entity"],r["bucket"],r["label"]]) for r in c.execute("SELECT normal,entity,bucket,label FROM cues WHERE entity<? ORDER BY normal,entity,bucket",(end,)))
            aliases=_write_tree(rows,f,page_keys)
        alias_count=c.execute("SELECT COUNT(*) FROM entities WHERE id<?",(end,)).fetchone()[0]
        watch.check_build()
    manifest={"format":FORMAT,"source":fp,"limit":limit,"entity_count":alias_count,"page_keys":page_keys,"ids":ids,"aliases":aliases}
    (out/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,separators=(",",":")),encoding="utf8")
    return {"limit":limit,"entities":alias_count,"build_sec":time.perf_counter()-start,"manifest_bytes":(out/"manifest.json").stat().st_size,"pages_bytes":(out/"pages.bin").stat().st_size,"trees":{k:{x:(len(manifest[k][x]) if x in ("nodes","leaves") else manifest[k][x]) for x in ("keys","postings","nodes","leaves","max_leaf_raw")} for k in ("ids","aliases")}}

def build_sql_alias(db,path,limit):
    path=Path(path)
    if path.exists():raise FileExistsError(path)
    start=time.perf_counter()
    with Watch(db) as watch,closing(sqlite3.connect(path)) as dst:
        src=watch.reader;fp=watch.stamp
        dst.execute("PRAGMA journal_mode=WAL");dst.execute("PRAGMA synchronous=NORMAL")
        dst.execute("CREATE TABLE cue_idx(key TEXT NOT NULL,entity TEXT NOT NULL,bucket TEXT NOT NULL,label TEXT NOT NULL,PRIMARY KEY(key,entity,bucket)) WITHOUT ROWID")
        dst.execute("CREATE TABLE source_meta(stamp TEXT NOT NULL)")
        with dst:
            dst.executemany("INSERT INTO cue_idx VALUES (?,?,?,?)",src.execute("SELECT normal,entity,bucket,label FROM cues WHERE entity<?",(f"r{limit:07}",)))
            dst.execute("INSERT INTO source_meta VALUES (?)",(json.dumps(fp,sort_keys=True),))
        dst.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        watch.check_build()
    return {"build_sec":time.perf_counter()-start,"file_bytes":path.stat().st_size}

class Reader:
    def __init__(self,db,folder):
        self.db=Path(db);self.folder=Path(folder);self.watch=None;self.f=None;self.c=None
        try:
            self.m=json.loads((self.folder/"manifest.json").read_text(encoding="utf8"))
            if self.m["format"]!=FORMAT:raise Stale("format requires rebuild")
            self.watch=Watch(db,self.m["source"]);self.c=self.watch.reader
            self.f=(self.folder/"pages.bin").open("rb")
            self.check()
        except SnapshotChanged as e:
            self.close();raise Stale(str(e)) from e
        except BaseException:
            self.close();raise
    def check(self):
        try:self.watch.check()
        except SnapshotChanged as e:raise Stale(str(e)) from e
    def close(self):
        if self.f is not None:self.f.close();self.f=None
        if self.watch is not None:self.watch.close();self.watch=None;self.c=None
    def __enter__(self):return self
    def __exit__(self,*exc):self.close()
    def session(self,namespace,**limits):return Session(self,namespace,**limits)

class Session:
    def __init__(self,r,namespace,max_shards=32,max_nodes=512,max_postings=20000):
        self.r=r;self.t=r.m[namespace];self.max_shards=max_shards;self.max_nodes=max_nodes;self.max_postings=max_postings
        self.cache={};self.routes=0;self.nodes=0;self.shards=0;self.postings=0
    def lookup(self,key):
        i=self.t["root"];self.routes+=1
        if i<0:return []
        while True:
            self.nodes+=1
            if self.nodes>self.max_nodes:raise Budget("node visit budget")
            n=self.t["nodes"][i]
            if "leaf" in n:break
            i=n["left"] if key<=n["pivot"] else n["right"]
        j=n["leaf"];leaf=self.t["leaves"][j]
        if key<leaf["first"] or key>leaf["last"]:return []
        if j not in self.cache:
            if self.shards>=self.max_shards:raise Budget("leaf visit budget")
            self.shards+=1;self.r.f.seek(leaf["off"]);raw=zlib.decompress(self.r.f.read(leaf["length"]))
            if len(raw)!=leaf["raw"]:raise ValueError("page size mismatch")
            self.cache[j]=dict(json.loads(raw))
        values=self.cache[j].get(key,[])
        if self.postings+len(values)>self.max_postings:raise Budget("posting budget")
        self.postings+=len(values);return values
    def stats(self):
        return {"routes":self.routes,"node_visits":self.nodes,"shards":self.shards,"postings":self.postings}

class SQLReader:
    """Control: existing source B-tree exact IDs + ordinary SQL B-tree for aliases."""
    def __init__(self,db,alias_file,limit):
        self.db=Path(db);self.watch=None;self.alias_watch=None;self.c=None;self.a=None
        try:
            self.alias_watch=Watch(alias_file);self.a=self.alias_watch.reader
            stamp=json.loads(self.a.execute("SELECT stamp FROM source_meta").fetchone()[0])
            self.watch=Watch(db,stamp);self.c=self.watch.reader
            self.m={"limit":limit,"entity_count":self.c.execute("SELECT COUNT(*) FROM entities WHERE id<?",(f"r{limit:07}",)).fetchone()[0],"aliases":{"max_terms":self.c.execute("SELECT MAX(length(normal)-length(replace(normal,' ',''))+1) FROM cues WHERE entity<?",(f"r{limit:07}",)).fetchone()[0] or 1}}
            self.check()
        except SnapshotChanged as e:
            self.close();raise Stale(str(e)) from e
        except BaseException:
            self.close();raise
    def check(self):
        try:self.watch.check();self.alias_watch.check()
        except SnapshotChanged as e:raise Stale(str(e)) from e
    def close(self):
        if self.watch is not None:self.watch.close();self.watch=None;self.c=None
        if self.alias_watch is not None:self.alias_watch.close();self.alias_watch=None;self.a=None
    def __enter__(self):return self
    def __exit__(self,*a):self.close()
    def session(self,namespace,**limits):return SQLSession(self,namespace,**limits)

class SQLSession:
    def __init__(self,r,namespace,max_shards=32,max_nodes=512,max_postings=20000):
        self.r=r;self.namespace=namespace;self.max_nodes=max_nodes;self.max_postings=max_postings;self.routes=0;self.postings=0
    def lookup(self,key):
        self.routes+=1
        if self.routes>self.max_nodes:raise Budget("lookup budget")
        if self.namespace=="ids":
            # The frozen benchmark entity IDs use uppercase ASCII. Existing
            # UNIQUE(entity,field,revision) makes this an indexed exact lookup.
            values=[list(x) for x in self.r.c.execute("SELECT id,entity FROM records WHERE entity=? AND id<? AND status='verified' ORDER BY id",(key.upper(),f"r{self.r.m['limit']:07}"))]
        else:values=[list(x) for x in self.r.a.execute("SELECT entity,bucket,label FROM cue_idx WHERE key=? ORDER BY entity,bucket",(key,))]
        if self.postings+len(values)>self.max_postings:raise Budget("posting budget")
        self.postings+=len(values);return values
    def stats(self):return {"sql_lookups":self.routes,"postings":self.postings}

def _finish(r,s,status,**fields):
    r.check()
    return {"type":"final","status":status,"complete":True,**s.stats(),**fields}

def exact_stream(r,q,**limits):
    s=r.session("ids",**limits)
    try:
        r.check()
        if not re.fullmatch(r"[A-Za-z]+-\d+",q):
            yield _finish(r,s,"unsupported",records=[],reason="one exact ASCII ID required");return
        values=s.lookup(q.casefold());rows=[]
        for id,entity in values:
            yield {"type":"candidate","provisional":True,"id":id,"entity":entity}
            row=r.c.execute("SELECT * FROM records WHERE id=? AND status='verified'",(id,)).fetchone()
            if row is None:raise Stale("indexed record no longer verified")
            rows.append(dict(row))
        yield _finish(r,s,"evidence" if rows else "unknown",records=rows,scope="exact_id")
    except Budget as e:yield {"type":"final","status":"budget_exhausted","complete":False,"records":[],"reason":str(e),**s.stats()}
    except Stale as e:yield {"type":"final","status":"stale","complete":False,"records":[],"reason":str(e),**s.stats()}

def cues_stream(r,q,**limits):
    # Deliberately closed vocabulary exact-cue mode; fuzzy or semantic
    # paraphrase is a separate task. Unknown means no eligible exact cue result.
    from nemotroniks_memory.association import norm,tokens,exact_phrase
    s=r.session("aliases",**limits)
    try:
        r.check();seq=norm(q);ts=tokens(q)
        if not ts or len(ts)>24 or len(seq)>2000:
            yield _finish(r,s,"unsupported",resolved=None,reason="query token limit");return
        if any(re.fullmatch(r"[a-zа-я]+-\d+",t) for t in ts):
            yield _finish(r,s,"unsupported",resolved=None,reason="numeric identifiers require exact ID mode or baseline grammar");return
        phrase_len=min(len(ts),r.m["aliases"]["max_terms"])
        phrases=sorted({" ".join(ts[i:i+j]) for i in range(len(ts)) for j in range(1,min(phrase_len,len(ts)-i)+1)},key=lambda x:(-len(x.split()),x))
        hits=collections.defaultdict(dict);excluded=set();exact_names=set();previews=set();n=r.m["entity_count"];count=0
        for phrase in phrases:
            rows=s.lookup(phrase)
            df=collections.Counter()
            bygroup=collections.defaultdict(set)
            for id,bucket,label in rows:bygroup[bucket].add(id)
            for bucket,ids in bygroup.items():df[bucket]=len(ids)
            for id,bucket,label in rows:
                if bucket=="name" and exact_phrase("не "+phrase,seq):excluded.add(id);continue
                if id in excluded:continue
                score=12.0 if bucket=="name" else 1+math.log(1+(n+1)/(df[bucket]+1))
                if bucket=="name":exact_names.add(id)
                prev=hits[id].get(bucket)
                if prev is None or score>prev["score"]:hits[id][bucket]={"group":bucket,"cue":label,"key":phrase,"score":score}
                if id not in previews and len(previews)<5:
                    previews.add(id);yield {"type":"candidate","provisional":True,"id":id,"matched_cue":phrase}
        ranking=[]
        for id,groups in hits.items():
            if id in excluded:continue
            ranking.append({"id":id,"score":round(sum(x["score"] for x in groups.values()),4),"matches":list(groups.values()),"independent_groups":sum(k!="name" for k in groups),"name_match":"exact_name" if "name" in groups else None})
        ranking.sort(key=lambda x:(-x["score"],x["id"]));exact_names-=excluded
        resolved=None;status="unknown";reason="insufficient exact cues"
        if ranking:
            top=ranking[0];runner=ranking[1] if len(ranking)>1 else None;margin=top["score"]-(runner["score"] if runner else 0)
            if len(exact_names)>1 and margin<3:status="ambiguous";reason="shared alias"
            elif top["name_match"]=="exact_name":
                if runner and runner["name_match"]=="exact_name" and margin<3:status="ambiguous";reason="overlapping exact aliases"
                else:status="resolved";resolved=top["id"];reason="exact name and cue ranking"
            elif top["independent_groups"]>=2 and margin>=2.2:status="resolved";resolved=top["id"];reason="intersection of cue features"
            else:status="ambiguous" if len(ranking)>1 else "unknown"
        # Materialize selected cue provenance only after search has completed.
        candidates=ranking[:5]
        for cand in candidates:
            e=r.c.execute("SELECT canonical,source FROM entities WHERE id=?",(cand["id"],)).fetchone()
            if e is None:raise Stale("indexed entity missing")
            cand.update(dict(e))
            for m in cand["matches"]:
                row=r.c.execute("SELECT id,source,verifier FROM cues WHERE entity=? AND bucket=? AND normal=?",(cand["id"],m["group"],m["key"])).fetchone()
                if row is None:raise Stale("indexed cue missing")
                m["source"]=row["source"];m["verifier"]=row["verifier"]
                m["attestations"]=[dict(x) for x in r.c.execute("SELECT source,verifier FROM cue_attestations WHERE cue=? ORDER BY source,verifier",(row["id"],))]
        yield _finish(r,s,status,resolved=resolved,candidates=candidates,scope="exact_cues_only",reason=reason)
    except Budget as e:yield {"type":"final","status":"budget_exhausted","complete":False,"resolved":None,"reason":str(e),**s.stats()}
    except Stale as e:yield {"type":"final","status":"stale","complete":False,"resolved":None,"reason":str(e),**s.stats()}

def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",default=str(Path(__file__).resolve().parent));sp=p.add_subparsers(dest="cmd",required=True)
    a=sp.add_parser("build");a.add_argument("--db",required=True);a.add_argument("--out",required=True);a.add_argument("--limit",type=int,required=True);a.add_argument("--page-keys",type=int,default=512)
    a=sp.add_parser("search");a.add_argument("--db",required=True);a.add_argument("--index",required=True);a.add_argument("--kind",choices=["id","alias"],required=True);a.add_argument("--query",required=True);a.add_argument("--max-shards",type=int,default=32);a.add_argument("--max-nodes",type=int,default=512);a.add_argument("--max-postings",type=int,default=20000)
    a=p.parse_args();sys.path.insert(0,str(Path(a.repo).resolve()))
    if sys.stdout.encoding!="utf-8":sys.stdout.reconfigure(encoding="utf8")
    if a.cmd=="build":print(json.dumps(build(a.db,a.out,a.limit,a.page_keys),ensure_ascii=False),flush=True)
    else:
        try:
            with Reader(a.db,a.index) as r:
                fn=exact_stream if a.kind=="id" else cues_stream
                for event in fn(r,a.query,max_shards=a.max_shards,max_nodes=a.max_nodes,max_postings=a.max_postings):print(json.dumps(event,ensure_ascii=False),flush=True)
        except Stale as e:print(json.dumps({"type":"final","status":"stale","complete":False,"reason":str(e)}),flush=True)
if __name__=="__main__":main()
