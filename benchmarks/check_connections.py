"""Count sqlite3 connections not explicitly closed by this test process.
Python 3.12 does not warn on unclosed sqlite3 databases; this check makes the
lifecycle visible without depending on Python 3.13+ ResourceWarning support.
Subprocess connections are not instrumented.
"""
import json,sqlite3,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
real=sqlite3.connect
counts={"opened":0,"closed":0}
class Tracked(sqlite3.Connection):
    def __init__(self,*a,**k):
        super().__init__(*a,**k);self._tracked_closed=False;counts["opened"]+=1
    def close(self):
        if not self._tracked_closed:
            counts["closed"]+=1;self._tracked_closed=True
        super().close()
def connect(*a,**k):
    k.setdefault("factory",Tracked);return real(*a,**k)
sqlite3.connect=connect
suite=unittest.defaultTestLoader.discover("tests")
r=unittest.TextTestRunner(verbosity=0).run(suite)
print(json.dumps({**counts,"unclosed":counts["opened"]-counts["closed"],"tests":r.testsRun,"successful":r.wasSuccessful()}))
