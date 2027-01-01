"""Content admission + SQLite-aware cheap session fence.
Assumes SQLite writes through SQLite and a trusted filesystem/artifact owner.
A raw non-SQLite filesystem mutation mid-session is outside this guarantee.
"""
import hashlib,sqlite3,os
from pathlib import Path
class SnapshotChanged(RuntimeError):pass
def open_ro(path):
    c=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=1)
    c.execute("PRAGMA query_only=ON");c.row_factory=sqlite3.Row;return c
def _part(p,needed=True):
    try:
        st=p.stat()
    except FileNotFoundError:
        if needed:raise
        return None
    if not needed and st.st_size==0:return None
    with p.open("rb") as f:
        head=f.read(100)
        opened=os.fstat(f.fileno())
        if not os.path.samestat(st,opened):raise SnapshotChanged("file identity changed")
    return dict(size=st.st_size,mtime_ns=st.st_mtime_ns,dev=st.st_dev,ino=st.st_ino,header=hashlib.sha256(head).hexdigest())
def cheap(path):
    p=Path(path)
    return dict(db=_part(p),wal=_part(Path(str(p)+"-wal"),False))
def _content(p,part):
    if part is None:return None
    h=hashlib.sha256();n=0
    with p.open("rb") as f:
        st=os.fstat(f.fileno())
        if (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)!=(part["dev"],part["ino"],part["size"],part["mtime_ns"]):raise SnapshotChanged("file changed before hash")
        while chunk:=f.read(1024*1024):
            n+=len(chunk);h.update(chunk)
        after=os.fstat(f.fileno())
        if n!=part["size"] or (after.st_size,after.st_mtime_ns)!=(part["size"],part["mtime_ns"]):raise SnapshotChanged("file changed during hash")
    return h.hexdigest()
def fingerprint(path):
    """Exact physical content hash on admission; paths/inodes are not persisted,
    permitting copies with identical bytes but explicit format v2 rebuild.
    """
    p=Path(path);before=cheap(p)
    db=_content(p,before["db"]);wal=_content(Path(str(p)+"-wal"),before["wal"])
    if cheap(p)!=before:raise SnapshotChanged("snapshot changed during hash")
    return {"db_sha256":db,"wal_sha256":wal,"db_bytes":before["db"]["size"],"wal_bytes":before["wal"]["size"] if before["wal"] else 0}
class Watch:
    def __init__(self,path,expected=None):
        self.path=Path(path);self.monitor=None;self.reader=None
        try:
            self.monitor=open_ro(path)
            self.dv=self.monitor.execute("PRAGMA data_version").fetchone()[0]
            self.before=cheap(path)
            self.stamp=fingerprint(path)
            if expected is not None and self.stamp!=expected:raise SnapshotChanged("snapshot content changed; rebuild")
            self.check()
            self.reader=open_ro(path);self.reader.execute("BEGIN")
            self.reader.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone() # pin snapshot
            self.check()
        except BaseException:
            self.close();raise
    def check(self):
        if self.monitor is None:raise SnapshotChanged("closed snapshot")
        try:changed=cheap(self.path)!=self.before or self.monitor.execute("PRAGMA data_version").fetchone()[0]!=self.dv
        except (OSError,sqlite3.Error) as exc:raise SnapshotChanged("snapshot unavailable") from exc
        if changed:raise SnapshotChanged("SQLite snapshot changed; rebuild")
    def check_build(self):
        self.check()
        if fingerprint(self.path)!=self.stamp:raise SnapshotChanged("snapshot changed during build")
        self.check()
    def close(self):
        for a in ("reader","monitor"):
            c=getattr(self,a,None)
            if c is not None:setattr(self,a,None);c.close()
    def __enter__(self):return self
    def __exit__(self,*exc):self.close()
