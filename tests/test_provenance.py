"""Regression cases for Colony review; all sources and observations are synthetic."""
import json,random,sqlite3,subprocess,sys,tempfile,unittest
from pathlib import Path
from nemotroniks_memory import Toolkit,AgentBridge
from nemotroniks_memory.association import Assoc
from nemotroniks_memory.graph import WaveGraph

def node(g,id,source="doc1",group="",kind="cue"):
    g.node(id,id,kind,source,"operator",origin_group=group)
def edge(g,a,b,w=1):
    g.edge(a,b,"supports",w,"fixture","operator")
def assoc(source,aliases=None):
    return {"id":"x","canonical":"Alpharium","aliases":aliases or ["alpha"],"groups":{"color":["red"]},"source":source}
class OriginRegression(unittest.TestCase):
    def setUp(self):
        self.g=WaveGraph(":memory:");self.addCleanup(self.g.db.close)
    def seed_pair(self,group1="",group2="",source2="doc1"):
        node(self.g,"a",group=group1)
        node(self.g,"b",source2,group2)
        node(self.g,"target",kind="section")
        edge(self.g,"a","target");edge(self.g,"b","target")
    def test_same_document_defaults_to_one_origin(self):
        self.seed_pair()
        r=self.g.spread([{"node":"a","origin":"fake-a"},{"node":"b","origin":"fake-b"}])["candidates"][0]
        self.assertEqual(r["origins"],1);self.assertAlmostEqual(r["score"],.65)
        self.assertEqual(r["contributions"][0]["origin_type"],"source")
    def test_separate_documents(self):
        self.seed_pair(source2="doc2")
        self.assertEqual(self.g.search("a b")["candidates"][0]["origins"],2)
    def test_explicit_groups(self):
        self.seed_pair(group1="left",group2="right")
        self.assertEqual(self.g.search("a b")["candidates"][0]["origins"],2)
    def test_group_linked_across_sources(self):
        self.seed_pair(group1="same-original",group2="same-original",source2="doc2")
        self.assertEqual(self.g.search("a b")["candidates"][0]["origins"],1)
    def test_mixed_source_and_group_collapse(self):
        self.seed_pair(group2="doc1")
        r=self.g.search("a b")["candidates"][0]
        self.assertEqual(r["origins"],1)
        self.assertEqual(r["contributions"][0]["origin_type"],"source")
        self.assertEqual(len(r["contributions"][0]["origin_members"]),2)
    def test_namespace_collision_across_distinct_sources(self):
        self.seed_pair(group2="doc1",source2="doc2")
        self.assertEqual(self.g.search("a b")["candidates"][0]["origins"],2)
    def test_transitive_mixed_across_sources(self):
        for n,s,g in [("a","doc1",""),("b","doc1","g1"),("c","doc2","g1"),("d","doc2",""),("e","doc2","g2")]:node(self.g,n,s,g)
        node(self.g,"target",source="target",kind="section")
        for n in "abcde":edge(self.g,n,"target")
        a=self.g.spread([{"node":n} for n in "abcde"])["candidates"][0]
        b=self.g.spread([{"node":n} for n in "edcba"])["candidates"][0]
        self.assertEqual(a,b);self.assertEqual(a["origins"],1);self.assertAlmostEqual(a["score"],.65)
        self.assertEqual(len(a["contributions"][0]["origin_members"]),5)
    def test_explicit_distinct_without_blank_seed(self):
        for n,g in [("a","g1"),("b","g2")]:node(self.g,n,"doc1",g)
        node(self.g,"metadata","doc1","")
        node(self.g,"target","doc1",kind="section")
        edge(self.g,"a","target");edge(self.g,"b","target")
        self.assertEqual(self.g.search("a b")["candidates"][0]["origins"],2)
    def test_duplicate_seed_strength_is_max_not_sum(self):
        self.seed_pair(group2="explicit")
        r=self.g.spread([{"node":"a","strength":.4},{"node":"a","strength":.9},{"node":"b","strength":.5}])["candidates"][0]
        self.assertEqual(r["origins"],1);self.assertAlmostEqual(r["score"],.9*.65)
    def test_blank_group_normalized(self):
        self.seed_pair(group2="  ")
        self.assertEqual(self.g.search("a b")["candidates"][0]["origins"],1)
    def test_shared_bottleneck(self):
        for n in ["a","b","hub"]:node(self.g,n,source=n)
        for n in ["target","other"]:node(self.g,n,kind="section")
        edge(self.g,"a","hub");edge(self.g,"b","hub");edge(self.g,"hub","other")
        edge(self.g,"a","target",.55);edge(self.g,"b","target",.55)
        seeds=[{"node":"a"},{"node":"b"}]
        rel=self.g.spread(seeds);corr=self.g.spread(seeds,rank_by="corroboration")
        self.assertEqual(rel["candidates"][0]["id"],"other")
        self.assertEqual(corr["candidates"][0]["id"],"target")
        other=rel["candidates"][0]
        self.assertEqual(other["origins"],2);self.assertEqual(other["disjoint_paths_lower_bound"],1)
        self.assertAlmostEqual(other["disjoint_path_score"],.65**2)
    def test_two_longer_paths_vs_one_shorter(self):
        for n in ["a","b","x","y"]:node(self.g,n,source=n)
        for n in ["target","other"]:node(self.g,n,kind="section")
        for a,b in [("a","x"),("b","y"),("x","target"),("y","target")]:edge(self.g,a,b,.8)
        edge(self.g,"a","other")
        self.assertEqual(self.g.search("a b")["candidates"][0]["id"],"other")
        self.assertEqual(self.g.search("a b",rank_by="corroboration")["candidates"][0]["id"],"target")
    def test_origin_zero_depth(self):
        node(self.g,"a","doc1",kind="section")
        r=self.g.search("a",max_depth=0)["candidates"][0]
        self.assertEqual(r["disjoint_paths_lower_bound"],1)
    def test_incomplete_still_incomplete(self):
        self.seed_pair(source2="doc2")
        self.assertEqual(self.g.search("a b",rank_by="corroboration",max_visits=1)["status"],"budget_exhausted")
    def test_invalid_rank(self):
        with self.assertRaises(ValueError): self.g.search("a",rank_by="proof")
    def test_old_graph_migration(self):
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/"old.db"
            g=WaveGraph(db)
            node(g,"a");node(g,"b");node(g,"target",kind="section")
            edge(g,"a","target");edge(g,"b","target")
            # Reconstruct exact v0.1.1 stored representation.
            with g.db:
                g.db.execute("UPDATE graph_nodes SET origin_group=id")
                g.db.execute("DROP TABLE graph_schema")
            g.db.close()
            g=WaveGraph(db)
            self.assertEqual(g.search("a b")["candidates"][0]["origins"],1)
            node(g,"c",group="c");edge(g,"c","target");g.db.close()
            g=WaveGraph(db)
            try:self.assertEqual(g.search("a c")["candidates"][0]["origins"],1)
            finally:g.db.close()
class AttestationRegression(unittest.TestCase):
    def setUp(self):
        self.a=Assoc(":memory:");self.addCleanup(self.a.db.close)
    def test_second_source_is_saved_without_score_change(self):
        self.a.register(assoc("doc-a"),"verifier-a")
        first=self.a.resolve("alpha red")["candidates"][0]
        self.a.register(assoc("doc-b"),"verifier-b")
        self.a.register(assoc("doc-b"),"verifier-b")
        after=self.a.resolve("alpha red")["candidates"][0]
        self.assertEqual(first["score"],after["score"])
        self.assertEqual(first["independent_groups"],after["independent_groups"])
        for m in after["matches"]:
            self.assertEqual(m["attestations"],[{"source":"doc-a","verifier":"verifier-a"},{"source":"doc-b","verifier":"verifier-b"}])
    def test_reviewers_distinguished_without_new_cue(self):
        self.a.register(assoc("doc-a"),"reviewer1")
        self.a.register(assoc("doc-a"),"reviewer2")
        r=self.a.resolve("alpha")["candidates"][0]["matches"][0]
        self.assertEqual(len(r["attestations"]),2)
        self.assertEqual(self.a.db.execute("SELECT COUNT(*) FROM cues").fetchone()[0],3)
    def test_export_and_reimport_provenance(self):
        self.a.register(assoc("doc-a"),"reviewer1")
        self.a.register(assoc("doc-b"),"reviewer2")
        exported=self.a.export(["x"],"sender")
        self.assertEqual(len(exported["payload"]["records"]),2)
        for row in exported["payload"]["records"]:
            self.assertEqual(row["aliases"],["alpha"]);self.assertEqual(row["groups"],{"color":["red"]})
        b=Assoc(":memory:");self.addCleanup(b.db.close)
        keys=b.quarantine_pack(exported)
        self.assertEqual(b.resolve("alpha")["status"],"unknown")
        for key in keys:b.review(key,"local",True)
        r=b.resolve("alpha")["candidates"][0]["matches"][0]
        self.assertEqual({a["source"] for a in r["attestations"]},{"doc-a","doc-b"})
        self.assertTrue(all(a["verifier"]=="local" for a in r["attestations"]))
    def test_old_association_backfill(self):
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/"old.db";a=Assoc(db);a.register(assoc("doc-a"),"reviewer")
            with a.db:
                a.db.execute("DROP TABLE cue_attestations");a.db.execute("DROP TABLE association_schema")
            a.db.close();a=Assoc(db)
            try:
                self.assertEqual(a.resolve("alpha")["candidates"][0]["matches"][0]["attestations"],[{"source":"doc-a","verifier":"reviewer"}])
            finally:a.db.close()
    def test_shared_alias_stays_ambiguous(self):
        self.a.register(assoc("doc-a"),"reviewer")
        self.a.register(assoc("doc-b"),"reviewer")
        self.a.register({"id":"y","canonical":"Betarium","aliases":["alpha"],"groups":{"color":["red"]},"source":"doc-c"},"reviewer")
        self.assertEqual(self.a.resolve("alpha red")["status"],"ambiguous")
class BridgeRegression(unittest.TestCase):
    def test_cli_corroboration_and_connection_boundary(self):
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/"bridge.db"
            with Toolkit(db) as k:
                for n in ["a","b","x","y"]:node(k.graph,n,source=n)
                for n in ["target","other"]:node(k.graph,n,kind="section")
                for a,b in [("a","x"),("b","y"),("x","target"),("y","target")]:edge(k.graph,a,b,.8)
                edge(k.graph,"a","other")
                bridge=AgentBridge(k)
                self.assertEqual(bridge.call("graph_search",{"query":"a b","rank_by":"corroboration"})["candidates"][0]["id"],"target")
                for part in k._parts:self.assertEqual(part.db.execute("PRAGMA query_only").fetchone()[0],1)
                other=sqlite3.connect(db)
                try:
                    with other:other.execute("CREATE TABLE external_writer_test(id INTEGER)")
                    with self.assertRaises(sqlite3.OperationalError):
                        k.graph.db.execute("DELETE FROM graph_nodes")
                finally:other.close()
            req=json.dumps({"tool":"graph_search","arguments":{"query":"a b","rank_by":"corroboration"}})+"\n"
            run=subprocess.run([sys.executable,"-m","nemotroniks_memory","--db",str(db),"serve"],input=req,encoding="utf8",capture_output=True,check=True)
            r=json.loads(run.stdout);self.assertTrue(r["ok"]);self.assertEqual(r["result"]["candidates"][0]["id"],"target")
