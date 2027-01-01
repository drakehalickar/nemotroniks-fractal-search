import json,subprocess,sys,unittest,tempfile
from pathlib import Path
from hybrid import Search,fingerprint,merge_ranges,subtract,intersections,build
REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO))
from nemotroniks_memory.records import Memory
from nemotroniks_memory.association import Assoc
IDS=[1,34,67,68,69,70,71,100,123,133,166,6469,99100,100000,200000,999999]
def rid(i):return f"r{i:07}"
def section(i):return f"/section/band-{i//10000:02}/s-{i//1000:04}"
def path(i):return section(i)+f"/group-{i%33:02}"
def expected(group,mark,paths=None):
    return [rid(i) for i in (i for i in IDS if i<100000 and i%33==group) if i%193==mark and (not paths or any(path(i).startswith(s+"/") or path(i)==s for s in paths))]
class HybridTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global DB,INDEX
        tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(tmp.cleanup)
        root=Path(tmp.name);DB=root/"fixture.sqlite3";INDEX=root/"index"
        m=Memory(DB)
        for i in IDS:
            rich=i<100000
            m.write({"id":rid(i),"entity":f"ITEM-{i:07}","path":f"section/{i//1000:04}" if rich else "compact","field":"spec","revision":1,"text":f"synthetic component specimen group {i%33:02} mark {i%193:03}" if rich else "v","source":f"doc-{i//20:07}","status":"verified","verified_by":"test","links":[]})
        m.close()
        a=Assoc(DB)
        for i in IDS:
            side="left" if i%2==0 else "right"
            row={"id":rid(i),"canonical":f"Artifact {i:07}","aliases":[f"paired{i//2:04}",f"связка{i//2:04}"],"groups":{"location":[f"точка{i//2:04} {side}"],"kind":[f"fixture{i%19:02}"]},"source":"doc"}
            a.register(row,"test")
            if i==70:a.register({**row,"source":"second"},"second-reviewer")
        a.db.close();build(DB,INDEX)
    def setUp(self):
        self.fp=fingerprint(DB);self.s=Search(DB,INDEX);self.addCleanup(self.s.close)
    def runq(self,q):return list(self.s.search(q))
    def test_tree_subtree_ranges(self):
        d=self.s.m
        self.assertEqual(d["nodes"]["/"]["count"],len(IDS))
        for k,n in d["nodes"].items():
            if not n["children"]:continue
            children=[d["nodes"][c] for c in n["children"]]
            self.assertEqual(sum(c["count"] for c in children),n["count"])
            self.assertEqual(children[0]["lo"],n["lo"]);self.assertEqual(children[-1]["hi"],n["hi"])
            self.assertTrue(all(a["hi"]+1==b["lo"] for a,b in zip(children,children[1:])))
    def test_interval_union(self):
        self.assertEqual(merge_ranges([(1,2),(2,5),(8,10)]),[(1,5),(8,10)])
        self.assertEqual(subtract([(1,10)],[(3,4),(8,8)]),[(1,2),(5,7),(9,10)])
        self.assertEqual(intersections([(1,8),(10,11)],[(3,10)]),[(3,8),(10,10)])
    def test_exact_id(self):
        a=self.runq({"id":"ITEM-0999999"})
        self.assertTrue(a[0]["provisional"]);self.assertEqual(a[-1]["records"][0]["id"],rid(999999));self.assertTrue(a[-1]["complete"])
    def test_exact_wrong_hint(self):
        a=self.runq({"id":"ITEM-0000123","hint":"/compact"})[-1]
        self.assertEqual(a["records"][0]["id"],rid(123));self.assertTrue(a["routes"][0]["fallback"])
    def test_exact_hard_scope_not_relaxed(self):
        a=self.runq({"id":"ITEM-0000123","paths":["/compact"],"hint":section(123)})[-1]
        self.assertEqual(a["status"],"unknown");self.assertEqual(a["records"],[])
    def test_wrong_metadata_hint_pruned_safely(self):
        i=100;q={"group":i%33,"mark":i%193,"hint":"/compact","max_candidates":40}
        f=self.runq(q)[-1];self.assertIn("hint_pruned_reason",f["plan"]);self.assertEqual(len(f["routes"]),1)
        self.assertEqual([x["id"] for x in f["candidates"]],expected(q["group"],q["mark"]))
    def test_wrong_valid_rich_hint_fallback(self):
        i=100;q={"group":i%33,"mark":i%193,"hint":"/section/band-09/s-0099","max_candidates":40}
        f=self.runq(q)[-1];self.assertEqual(len(f["routes"]),2)
        self.assertEqual([x["id"] for x in f["candidates"]],expected(q["group"],q["mark"]))
    def test_right_hint_not_complete_early(self):
        i=100;q={"group":i%33,"mark":i%193,"hint":section(i),"max_candidates":40}
        a=self.runq(q);self.assertTrue(a[0]["provisional"]);self.assertTrue(a[0]["path"].startswith(section(i)))
        self.assertEqual(len(a[-1]["routes"]),2);self.assertEqual([x["id"] for x in a[-1]["candidates"]],expected(q["group"],q["mark"]))
    def test_cross_branch_two_exact_results(self):
        i=100;q={"group":i%33,"mark":i%193,"paths":[section(i),section(i+6369)],"hint":section(i)}
        a=self.runq(q);self.assertEqual([x["id"] for x in a[-1]["candidates"]],[rid(i),rid(i+6369)])
        self.assertEqual(len(a[-1]["routes"]),2)
    def test_overlapping_scopes_not_duplicate(self):
        i=100;q={"group":i%33,"mark":i%193,"paths":[section(i),"/section/band-00"],"max_candidates":40}
        a=self.runq(q)[-1];self.assertEqual([x["id"] for x in a["candidates"]],expected(q["group"],q["mark"],q["paths"]))
    def test_unknown_hint_fallback(self):
        i=100;q={"group":i%33,"mark":i%193,"hint":"/missing","max_candidates":40}
        a=self.runq(q)[-1];self.assertEqual(a["status"],"candidates");self.assertEqual([x["id"] for x in a["candidates"]],expected(q["group"],q["mark"]))
    def test_unknown_hard_path_not_fallback(self):
        a=self.runq({"paths":["/missing"],"group":1})[-1];self.assertEqual(a["status"],"invalid_scope");self.assertFalse(a["complete"])
    def test_broad_stream_truncated(self):
        a=self.runq({"group":1,"max_candidates":4,"hint":"/compact"});self.assertEqual(len(a[:-1]),4)
        self.assertTrue(all(x["provisional"] for x in a[:-1]));self.assertFalse(a[-1]["complete"]);self.assertEqual(a[-1]["status"],"truncated")
    def test_alias_scope_before_rank(self):
        i=69;a=self.runq({"alias":"paired0034","paths":[path(i)],"hint":"/compact"})
        self.assertTrue(all(x["id"]==rid(i) for x in a[:-1]));self.assertEqual(a[-1]["resolved"],rid(i))
    def test_alias_no_scope_ambiguous(self):
        a=self.runq({"alias":"paired0034"})[-1];self.assertEqual(a["status"],"ambiguous");self.assertIsNone(a["resolved"])
    def test_alias_wrong_hint_full_recall(self):
        a=self.runq({"alias":"paired0034 точка0034 left","hint":"/compact"})[-1]
        self.assertEqual(a["resolved"],rid(68));self.assertTrue(a["complete"]);self.assertTrue(a["routes"][0]["complete_scope_checked"]);self.assertTrue(a["routes"][0]["fallback_outside_hint"])
    def test_alias_budget_after_preview(self):
        a=self.runq({"alias":"paired0034 точка0034 left","max_postings":1})
        self.assertEqual(a[0]["type"],"candidate");self.assertTrue(a[0]["provisional"])
        self.assertEqual(a[-1]["status"],"truncated");self.assertFalse(a[-1]["complete"]);self.assertIsNone(a[-1]["resolved"])
    def test_alias_provenance(self):
        # r0000070 = 70, duplicated attestation source in source fixture.
        a=self.runq({"alias":"paired0035 точка0035 left"})[-1]
        self.assertEqual(a["resolved"],rid(70));self.assertTrue(all(len(x["attestations"])==2 for x in a["candidates"][0]["matches"]))
    def test_injected_query_keys(self):
        a=self.runq({"id":"ITEM-0000001","sql":"DROP TABLE entries"})[-1];self.assertEqual(a["status"],"unsupported");self.assertFalse(a["complete"])
    def test_cli(self):
        req=json.dumps({"group":1,"mark":1,"hint":"/compact","max_candidates":40})
        run=subprocess.run([sys.executable,str(REPO/"hybrid.py"),"--repo",str(REPO),"search","--db",str(DB),"--index",str(INDEX),"--query",req],capture_output=True,encoding="utf8",check=True)
        a=[json.loads(x) for x in run.stdout.splitlines()];self.assertTrue(a[0]["provisional"]);self.assertTrue(a[-1]["complete"])
        self.assertEqual(self.fp,fingerprint(DB))
if __name__=="__main__":unittest.main()
