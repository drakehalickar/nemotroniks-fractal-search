"""Isolated synthetic source-origin comparison, legacy origin definition vs patched graph."""
import json,random,statistics,time
import argparse,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
p=argparse.ArgumentParser();p.add_argument("--output",required=True);args=p.parse_args()
from nemotroniks_memory.graph import WaveGraph as New
from pathlib import Path
rng=random.Random(91)
def run(cls,meta):
 g=cls(':memory:')
 try:
    for i,(s,grp) in enumerate(meta):
        n=f'n{i}';g.node(n,n,'cue',s,'fixture',origin_group=grp)
    g.node('target','target','section','target-doc','fixture')
    for i in range(len(meta)):g.edge(f'n{i}','target','supports',1,'fixture','operator')
    seeds=[{'node':f'n{i}'} for i in range(len(meta))];rng.shuffle(seeds)
    t=time.perf_counter();r=g.spread(seeds);elapsed=(time.perf_counter()-t)*1000
    c=r['candidates'][0]
    return dict(origins=c['origins'],score=c['score'],ms=elapsed)
 finally:g.db.close()
raw=[]
for i in range(50):
 a=f'source-{i}-a';b=f'source-{i}-b';g1=f'group-{i}-a';g2=f'group-{i}-b'
 for name,meta,expected in (
   ('mixed_same',[(a,''),(a,g1)],1),
   ('transitive',[(a,''),(a,g1),(b,g1),(b,''),(b,g2)],1),
   ('explicit_distinct',[(a,g1),(a,g2)],2),
   ('namespace_distinct',[(a,''),(b,a)],2),
   ('same_explicit_group',[(a,g1),(b,g1)],1),
   ('separate_fallback',[(a,''),(b,'')],2)):
    x={"origins":len({("group",g) if g else ("source",s) for s,g in meta})};y=run(New,meta);raw.append(dict(case=name,expected=expected,before=x,after=y))
out={}
for k in sorted({x['case'] for x in raw}):
 rows=[x for x in raw if x['case']==k];out[k]=dict(total=len(rows),before_correct=sum(x['before']['origins']==x['expected'] for x in rows),after_correct=sum(x['after']['origins']==x['expected'] for x in rows))
out['after_median_ms']=statistics.median(x['after']['ms'] for x in raw)
Path(args.output).write_text(json.dumps(dict(summary=out,raw=raw),indent=2),encoding='utf-8');print(json.dumps(out,indent=2))
assert all(x['after']['origins']==x['expected'] for x in raw)
