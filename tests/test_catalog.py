import argparse,json,random,subprocess,sys,tempfile,unittest
from pathlib import Path
from catalog import *
REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO))
from nemotroniks_memory.records import Memory
from nemotroniks_memory.association import Assoc

class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)
        self.db=self.path/"source.sqlite3";m=Memory(self.db)
        for i in range(8):
            entity="ITEM-1" if i==1 or i==2 else f"ITEM-{i}"
            m.write({"id":f"r{i:07}","entity":entity,"field":f"f{i}","path":f"sec/{i}","text":"synthetic text","source":"fixture","revision":1,"status":"verified","verified_by":"test","links":[]})
        m.close();a=Assoc(self.db)
        a.register({"id":"r0000001","canonical":"Alpha","aliases":["shared","edgeword"],"groups":{"location":["red room"],"purpose":["measure"]},"source":"doc1"},"test")
        a.register({"id":"r0000001","canonical":"Alpha","aliases":["shared","edgeword"],"groups":{"location":["red room"],"purpose":["measure"]},"source":"doc2"},"test2")
        a.register({"id":"r0000002","canonical":"Beta","aliases":["shared"],"groups":{"location":["blue room","zulu"],"purpose":["read","zeta"]},"source":"doc3"},"test")
        a.db.close()
        self.folder=self.path/"index"
        self.before=source_fingerprint(self.db);build(self.db,self.folder,8,page_keys=1)
        self.assertEqual(self.before,source_fingerprint(self.db))
    def events(self,fn,q,**kw):
        with Reader(self.db,self.folder) as r:return list(fn(r,q,**kw))
    def test_collision_same_id_multiple_fields(self):
        out=self.events(exact_stream,"ITEM-1")
        self.assertEqual([r["id"] for r in out[-1]["records"]],["r0000001","r0000002"])
        self.assertTrue(all(x["provisional"] for x in out[:-1]))
        self.assertTrue(out[-1]["complete"])
    def test_case_fold_and_final(self):
        self.assertEqual(self.events(exact_stream,"item-7")[-1]["records"][0]["id"],"r0000007")
    def test_no_record(self):
        r=self.events(exact_stream,"ITEM-12");self.assertEqual(len(r),1);self.assertEqual(r[0]["status"],"unknown")
    def test_alias_ambiguity(self):
        r=self.events(cues_stream,"shared");self.assertEqual(r[-1]["status"],"ambiguous");self.assertIsNone(r[-1]["resolved"])
    def test_cross_shard_intersection(self):
        r=self.events(cues_stream,"shared red room measure")
        self.assertEqual(r[-1]["resolved"],"r0000001");self.assertGreaterEqual(r[-1]["shards"],2)
        self.assertTrue(all(len(m["attestations"])==2 for m in r[-1]["candidates"][0]["matches"]))
    def test_cue_only_intersection(self):
        r=self.events(cues_stream,"red room measure");self.assertEqual(r[-1]["resolved"],"r0000001")
    def test_unknown_closed_vocabulary(self):
        r=self.events(cues_stream,"zzzzzz");self.assertEqual(r[-1]["status"],"unknown");self.assertEqual(r[-1]["scope"],"exact_cues_only")
    def test_negation(self):
        r=self.events(cues_stream,"не Alpha");self.assertIsNone(r[-1]["resolved"])
    def test_posting_budget(self):
        r=self.events(cues_stream,"shared",max_postings=1);self.assertEqual(r[-1]["status"],"budget_exhausted");self.assertFalse(r[-1]["complete"]);self.assertIsNone(r[-1]["resolved"])
    def test_shard_budget(self):
        r=self.events(cues_stream,"shared red room",max_shards=1);self.assertEqual(r[-1]["status"],"budget_exhausted");self.assertFalse(r[-1]["complete"]);self.assertIsNone(r[-1]["resolved"])
    def test_node_budget(self):
        r=self.events(exact_stream,"ITEM-1",max_nodes=1);self.assertEqual(r[-1]["status"],"budget_exhausted")
    def test_new_record_requires_rebuild(self):
        m=Memory(self.db);m.write({"id":"r0000008","entity":"ITEM-8","field":"f8","path":"sec/8","text":"new synthetic text","source":"fixture","revision":1,"status":"verified","verified_by":"test","links":[]});m.close()
        with self.assertRaises(Stale):Reader(self.db,self.folder)
        f2=self.path/"new";build(self.db,f2,9,page_keys=1)
        with Reader(self.db,f2) as r:
            out=list(exact_stream(r,"ITEM-8"));self.assertEqual(out[-1]["records"][0]["id"],"r0000008")
    def test_preliminary_can_be_wrong(self):
        r=self.events(cues_stream,"shared zeta zulu")
        self.assertTrue(r[0]["provisional"]);self.assertEqual(r[0]["id"],"r0000001")
        self.assertEqual(r[-1]["resolved"],"r0000002")
    def test_budget_after_preliminary_does_not_confirm(self):
        r=self.events(cues_stream,"shared zeta zulu",max_postings=2)
        self.assertTrue(r[0]["provisional"]);self.assertEqual(r[-1]["status"],"budget_exhausted")
        self.assertFalse(r[-1]["complete"]);self.assertIsNone(r[-1]["resolved"])
    def test_sql_ordinary_index_same_answer(self):
        sql=self.path/"flat.sqlite3";build_sql_alias(self.db,sql,8)
        with SQLReader(self.db,sql,8) as r:a=list(cues_stream(r,"shared red room measure"))[-1]
        b=self.events(cues_stream,"shared red room measure")[-1]
        self.assertEqual(a["resolved"],b["resolved"]);self.assertEqual(a["candidates"],b["candidates"])
    def test_cli_stream(self):
        run=subprocess.run([sys.executable,str(REPO/"catalog.py"),"--repo",str(REPO),"search","--db",str(self.db),"--index",str(self.folder),"--kind","id","--query","ITEM-1"],capture_output=True,encoding="utf8",check=True)
        r=[json.loads(x) for x in run.stdout.splitlines()]
        self.assertTrue(r[0]["provisional"]);self.assertTrue(r[-1]["complete"]);self.assertEqual(r[-1]["type"],"final")
if __name__=="__main__":unittest.main()
