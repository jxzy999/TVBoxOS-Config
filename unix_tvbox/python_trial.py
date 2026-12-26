"""Offline interface probe for the reviewed, non-video Python Spider.

Run only the fingerprinted local copy. The guest has no host network, user
directories, environment, upstream credentials or shared writable storage.
The only input is a reviewed script. Results cannot qualify a video for release.
"""

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from .sandbox import budget, reap_children

REVIEWED = "2788c0ff82f813a653f6dbc36bae73a1000a0a9779af311d0aaeda2d14fa5486"
_PY = Path("/usr/bin/python3")
_CALLS = ("entry", "init", "home", "recent", "category", "search", "detail", "resolve")
_STATUSES = {"OK", "EMPTY", "LOCAL_MENU", "ERROR", "NO_ID", "NO_EPISODE", "BLOCKED_IO", "NOT_CALLED"}

# Any request fails immediately. Even if a guest omits requests entirely,
# the OS-enforced network namespace remains empty. No simulated remote data.
_DRIVER = r"""
import contextlib,io,json,sys,types
import requests
denials = []
def refuse(*a,**kw):
    denials.append(1)
    raise requests.ConnectionError("Offline only")
requests.Session.request = refuse
# No request leaves this namespace. Skip backoff for these simulated denials.
import time
time.sleep = lambda seconds: None
base = types.ModuleType('base')
sp = types.ModuleType('base.spider')
sp.Spider = object
sys.modules.update({'base':base,'base.spider':sp})
out = {}
def call(stage, func, *args):
    before = len(denials)
    classes = []
    items = []
    try:
        obj=func(*args)
        if isinstance(obj,dict):
            classes=[v for v in obj.get('class',[]) if isinstance(v,dict) and v.get('type_id') and v.get('type_name')]
            items=[v for v in obj.get('list',[]) if isinstance(v,dict) and v.get('vod_id') and v.get('vod_name')]
        status = ("OK" if items or stage in ("entry","init") else "LOCAL_MENU" if classes else
                   "BLOCKED_IO" if len(denials)>before else "EMPTY")
    except Exception:
        obj = None
        status = "ERROR"
    out[stage]=dict(status=status,count=len(items),classes=len(classes),requests=len(denials)-before)
    return obj, classes,items
def program():
    scope={'__name__':'tvbox_spider','__file__':'/s.py'}
    exec(compile(open('/s.py','rb').read(),'/s.py','exec'),scope)
    return scope['Spider']()
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    obj,_,_=call("entry",program)
    if obj is not None:
        call("init",obj.init)
        _,classes,home=call("home",obj.homeContent,True)
        _,_,recent=call("recent",obj.homeVideoContent)
        cat=[]
        if classes:
            _,_,cat=call("category",obj.categoryContent,classes[0]["type_id"],"1",False,{})
        _,_,search=call("search",obj.searchContent,"自然",False)
        options=cat or home or recent or search
        if options:
            call("detail",obj.detailContent,[options[0]['vod_id']])
        else:
            out["detail"]=dict(status="NO_ID")
        out["resolve"]=dict(status="NO_EPISODE" if not options else "NOT_CALLED")
        obj.destroy()
print(json.dumps(out))
"""


def validate(data):
    if not isinstance(data, dict) or "entry" not in data or data.keys() - set(_CALLS):
        raise ValueError("Unexpected stage")
    for row in data.values():
        if (
            not isinstance(row, dict)
            or row.get("status") not in _STATUSES
            or row.keys() - {"status", "requests", "classes", "count"}
        ):
            raise ValueError("Unexpected result")
        if any(type(v) is not int or not 0 <= v <= 10_000 for k, v in row.items() if k != "status"):
            raise ValueError("Unexpected count")
    return data


def trial(content):
    if hashlib.sha256(content).hexdigest() != REVIEWED:
        raise ValueError("Unreviewed guest")
    if not (_PY.is_file() and shutil.which("bwrap") and shutil.which("prlimit")):
        raise RuntimeError("Need /usr/bin/python3, requests, bwrap and prlimit")
    with tempfile.TemporaryDirectory() as base:
        script = Path(base) / "spider.py"
        script.write_bytes(content)
        cmd = [
            "prlimit",
            "--as=402653184",
            f"--nproc={budget()}",
            "--nofile=64",
            "--fsize=65536",
            "--core=0",
            "--cpu=4",
            "--",
            "bwrap",
            "--unshare-all",
            "--unshare-user",
            "--disable-userns",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--cap-drop",
            "ALL",
            "--ro-bind",
            "/usr/lib",
            "/usr/lib",
            "--symlink",
            "usr/lib",
            "/lib",
            "--ro-bind",
            "/lib64",
            "/lib64",
            "--ro-bind",
            str(_PY.resolve()),
            str(_PY),
            "--ro-bind",
            str(script),
            "/s.py",
            "--ro-bind",
            "/etc/ssl/certs/ca-certificates.crt",
            "/etc/ssl/certs/ca-certificates.crt",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--size",
            "8388608",
            "--tmpfs",
            "/tmp",
            "--chdir",
            "/tmp",
            "--",
            str(_PY),
            "-I",
            "-B",
            "-X",
            "utf8",
            "-c",
            _DRIVER,
        ]
        with reap_children(), tempfile.TemporaryFile() as out:
            job = subprocess.run(
                cmd, stdout=out, stderr=subprocess.DEVNULL, timeout=12, stdin=subprocess.DEVNULL
            )
            size = out.tell()
            if job.returncode or size > 4096:
                raise RuntimeError("Isolated Python probe failed")
            out.seek(0)
            return validate(json.load(out))
