"""Small end-to-end smoke: temporary synthetic fixture, no external files/network."""
import json,subprocess,sys,tempfile
from pathlib import Path
from nemotroniks_memory.records import Memory
from nemotroniks_memory.association import Assoc
from catalog import build as build_catalog
from hybrid import build as build_hybrid
ROOT=Path(__file__).resolve().parent
def run(cmd):
    r=subprocess.run([sys.executable,*cmd],cwd=ROOT,capture_output=True,encoding="utf8",check=True)
    return [json.loads(x) for x in r.stdout.splitlines()]
def main():
    with tempfile.TemporaryDirectory() as d:
        path=Path(d);db=path/"fixture.sqlite3"
        m=Memory(db);a=Assoc(db)
        for i in range(128):
            id=f"r{i:07}";m.write({"id":id,"entity":f"ITEM-{i:07}","path":"section/0000","field":"spec","revision":1,"text":f"synthetic component specimen group {i%33:02} mark {i%193:03}","source":"fixture","status":"verified","verified_by":"smoke","links":[]})
            side="left" if i%2==0 else "right"
            a.register({"id":id,"canonical":f"Artifact {i:07}","aliases":[f"paired{i//2:04}"],"groups":{"location":[f"point{i//2:04} {side}"],"kind":[f"kind{i%3}"]},"source":"fixture"},"smoke")
        a.db.close();m.close()
        build_catalog(db,path/"catalog",128,page_keys=16);build_hybrid(db,path/"hybrid")
        cat=run([str(ROOT/"catalog.py"),"search","--db",str(db),"--index",str(path/"catalog"),"--kind","id","--query","ITEM-0000127"])
        assert cat[0]["provisional"] and cat[-1]["records"][0]["id"]=="r0000127"
        hy=run([str(ROOT/"hybrid.py"),"search","--db",str(db),"--index",str(path/"hybrid"),"--query",json.dumps({"group":1,"mark":1,"hint":"/incorrect"})])
        assert hy[0]["provisional"] and hy[-1]["complete"] and hy[-1]["candidates"][0]["id"]=="r0000001"
        ambiguous=run([str(ROOT/"hybrid.py"),"search","--db",str(db),"--index",str(path/"hybrid"),"--query",json.dumps({"alias":"paired0034"})])
        assert ambiguous[-1]["status"]=="ambiguous" and ambiguous[-1]["resolved"] is None
        print("PASS: 128 records, binary catalog and hybrid; exact CLI, hint fallback, ambiguous alias.")
if __name__=="__main__":main()

