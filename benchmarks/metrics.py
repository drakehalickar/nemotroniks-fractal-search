"""Process working-set measurements. OS file cache is not included."""
import os,sys
def rss():
    if os.name=="nt":
        import ctypes
        from ctypes import wintypes
        class C(ctypes.Structure):
            _fields_=[("cb",wintypes.DWORD),("faults",wintypes.DWORD),("peak",ctypes.c_size_t),("rss",ctypes.c_size_t)]+[(x,ctypes.c_size_t) for x in ("q1","q2","q3","q4","q5","q6")]
        c=C();c.cb=ctypes.sizeof(c);f=ctypes.windll.psapi.GetProcessMemoryInfo;f.argtypes=[wintypes.HANDLE,ctypes.POINTER(C),wintypes.DWORD];f(ctypes.windll.kernel32.GetCurrentProcess(),ctypes.byref(c),c.cb)
        return {"rss_mib":round(c.rss/2**20,3),"peak_rss_mib":round(c.peak/2**20,3)}
    import resource
    peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(2**20 if sys.platform=="darwin" else 1024)
    current=None
    try:
        with open("/proc/self/status",encoding="utf8") as f:
            current=next(float(x.split()[1])/1024 for x in f if x.startswith("VmRSS:"))
    except (OSError,StopIteration):pass
    return {"rss_mib":round(current,3) if current is not None else None,"peak_rss_mib":round(peak,3)}
