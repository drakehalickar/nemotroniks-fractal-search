import contextlib,json,os,sqlite3,tempfile,unittest,subprocess,sys
from pathlib import Path
from unittest import mock
import catalog,snapshot_stamp,hybrid
from nemotroniks_memory.records import Memory
from nemotroniks_memory.association import Assoc
def legacy_metadata(path):
    p=Path(path);s=p.stat();w=Path(str(p)+"-wal")
    return {"size":s.st_size,"mtime_ns":s.st_mtime_ns,"wal":[w.stat().st_size,w.stat().st_mtime_ns] if w.exists() and w.stat().st_size else None}
class SnapshotTests(unittest.TestCase):
 def setUp(self):
    t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.db=self.root/'db.sqlite3'
    m=Memory(self.db);m.write({'id':'r0000000','entity':'ITEM-0','field':'f0','path':'compact','text':'fixture','source':'fixture','revision':1,'status':'verified','verified_by':'fixture','links':[]});m.close()
    a=Assoc(self.db);a.register({'id':'r0000000','canonical':'Alpha','aliases':['alpha'],'groups':{},'source':'fixture'},'test');a.db.close()
 def change(self,value='ITEM-9',same_metadata=False):
    st=self.db.stat()
    with contextlib.closing(sqlite3.connect(self.db)) as c:
        with c:c.execute('UPDATE records SET entity=? WHERE id=?',(value,'r0000000'))
    if same_metadata:os.utime(self.db,ns=(st.st_atime_ns,st.st_mtime_ns))
 def test_identical_legacy_metadata_old_miss_new_refusal(self):
    new=self.root/'new'
    catalog.build(self.db,new,1)
    fp=legacy_metadata(self.db);self.change(same_metadata=True)
    self.assertEqual(fp,legacy_metadata(self.db))
    with self.assertRaises(catalog.Stale):catalog.Reader(self.db,new)
 def test_hybrid_equal_metadata_refusal(self):
    new=self.root/'hy';hybrid.build(self.db,new);fp=legacy_metadata(self.db);self.change(same_metadata=True)
    self.assertEqual(fp,legacy_metadata(self.db))
    with self.assertRaises(hybrid.QueryError):hybrid.Search(self.db,new)
 def test_flat_alias_source_admission(self):
    f=self.root/'flat.db';catalog.build_sql_alias(self.db,f,1);self.change(same_metadata=True)
    with self.assertRaises(catalog.Stale):catalog.SQLReader(self.db,f,1)
 def test_wal_commit_session_fenced(self):
    with contextlib.closing(sqlite3.connect(self.db)) as w:
        w.execute('PRAGMA journal_mode=WAL')
        f=self.root/'idx';catalog.build(self.db,f,1)
        with catalog.Reader(self.db,f) as rd:
            with w:w.execute("UPDATE records SET entity='ITEM-9' WHERE id='r0000000'")
            # Independent negative control: simulate stat/header metadata blind spot.
            with mock.patch('snapshot_stamp.cheap',return_value=rd.watch.before):
                with self.assertRaises(catalog.Stale):rd.check()
 def test_concurrent_open_rejects_and_closes(self):
    with contextlib.closing(sqlite3.connect(self.db)) as w:
        w.execute('PRAGMA journal_mode=WAL')
        real=snapshot_stamp.open_ro;opened=[]
        def hook(p):
            if len(opened)==1:
                with w:w.execute("UPDATE records SET entity='ITEM-9' WHERE id='r0000000'")
            c=real(p);opened.append(c);return c
        with mock.patch('snapshot_stamp.open_ro',side_effect=hook):
            with self.assertRaises(snapshot_stamp.SnapshotChanged):snapshot_stamp.Watch(self.db)
        for c in opened:
            with self.assertRaises(sqlite3.ProgrammingError):c.execute('SELECT 1')
 def test_reader_failed_pages_closes_connections(self):
    f=self.root/'idx';catalog.build(self.db,f,1);(f/'pages.bin').unlink()
    real=snapshot_stamp.open_ro;opened=[]
    def hook(p):
        c=real(p);opened.append(c);return c
    with mock.patch('snapshot_stamp.open_ro',side_effect=hook):
        with self.assertRaises(FileNotFoundError):catalog.Reader(self.db,f)
    self.assertEqual(len(opened),2)
    for c in opened:
        with self.assertRaises(sqlite3.ProgrammingError):c.execute('SELECT 1')
 def test_no_full_hash_on_lookups(self):
    f=self.root/'idx';catalog.build(self.db,f,1)
    with catalog.Reader(self.db,f) as r:
        with mock.patch('snapshot_stamp._content',side_effect=AssertionError('unexpected rehash')):
            for _ in range(20):self.assertEqual(list(catalog.exact_stream(r,'ITEM-0'))[-1]['records'][0]['id'],'r0000000')
 def test_cli_stale_then_rebuild(self):
    f=self.root/'idx';hy=self.root/'hy';catalog.build(self.db,f,1);hybrid.build(self.db,hy)
    self.change(same_metadata=True)
    root=Path(__file__).resolve().parents[1]
    cmd=[sys.executable,str(root/'catalog.py'),'search','--db',str(self.db),'--index',str(f),'--kind','id','--query','ITEM-9']
    r=json.loads(subprocess.check_output(cmd).splitlines()[-1]);self.assertEqual(r['status'],'stale');self.assertFalse(r['complete'])
    cmd2=[sys.executable,str(root/'hybrid.py'),'search','--db',str(self.db),'--index',str(hy),'--query',json.dumps({'id':'ITEM-9'})]
    r=json.loads(subprocess.check_output(cmd2).splitlines()[-1]);self.assertEqual(r['status'],'stale');self.assertFalse(r['complete'])
    new=self.root/'rebuilt';catalog.build(self.db,new,1);cmd[cmd.index(str(f))]=str(new)
    r=json.loads(subprocess.check_output(cmd).splitlines()[-1]);self.assertTrue(r['complete']);self.assertEqual(r['records'][0]['entity'],'ITEM-9')
 def test_build_detects_concurrent_transaction(self):
    with contextlib.closing(sqlite3.connect(self.db)) as w:
        w.execute('PRAGMA journal_mode=WAL')
        with snapshot_stamp.Watch(self.db) as watch:
            with w:w.execute("UPDATE records SET entity='ITEM-9' WHERE id='r0000000'")
            with self.assertRaises(snapshot_stamp.SnapshotChanged):watch.check_build()
if __name__=='__main__':unittest.main()
