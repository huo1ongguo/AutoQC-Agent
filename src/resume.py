"""Durable sample boundaries and cooperative stops between tool calls."""
import hashlib
import json
import os
import threading
from contextlib import contextmanager
from engine import read, safe

class Control:
    def __init__(self):
        self.gate=threading.Event()
        self.gate.set()
        self.exit=threading.Event()

    def pause(self):
        self.gate.clear()

    def proceed(self):
        self.gate.set()

    def suspend(self):
        self.exit.set()
        self.gate.set()

# Tool and sample handlers catch Exception to isolate bad input. Control
# signals must reach the task owner without being turned into QC findings.
class Suspend(BaseException):
    pass

class Changed(BaseException):
    pass

@contextmanager
def exclusive(path):
    with (path/"runner.lock").open("a+b") as handle:
        try:
            if os.name=="nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as e:
            raise RuntimeError("任务已在其他窗口运行或无法锁定") from e
        yield

def fingerprint(root,layout,selection):
    """Hash inputs that can affect the selected results, including manifests."""
    root=root.resolve(strict=True)
    if layout=="episodes" and not (root/"episodes").is_dir():
        raise ValueError("无法找到原数据集的 episodes 目录")
    if layout=="episodes":
        paths=[p for p in root.iterdir() if p.is_file()]
        dirs=sorted(p.name for p in (root/"episodes").iterdir() if p.is_dir())
    else:
        paths=[]
        dirs=[]
    for name in selection:
        folder=root if layout=="single" else safe(root,("episodes/" if layout=="episodes" else "")+name)
        if not folder.is_dir():
            raise ValueError(f"找不到样本 {name}，请恢复原路径")
        paths.extend(p for p in folder.rglob("*") if p.is_file())
    digest=hashlib.sha256(json.dumps([layout,selection,dirs],ensure_ascii=False).encode())
    for p in sorted(paths):
        rel=p.relative_to(root).as_posix()
        digest.update(rel.encode()+b"\0")
        with safe(root,rel).open("rb") as f:
            digest.update(hashlib.file_digest(f,"sha256").digest())
    return digest.hexdigest()

def pending(output):
    jobs=[]
    for p in sorted(output.glob("*/checkpoint.json"),reverse=True):
        try:
            state=read(p.parent/"task.json")
            if state["state"]=="done" or p.parent.name!=state["id"]:
                continue
            with exclusive(p.parent):
                checkpoint=read(p)
                if checkpoint.get("version")==1:
                    jobs.append((state,checkpoint["count"]))
        except (OSError,ValueError,KeyError,RuntimeError):
            continue
    return jobs
