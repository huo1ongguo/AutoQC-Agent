import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4
import sys
from jinja2 import Environment,FileSystemLoader
from presentation import describe
from resume import Control, Suspend, Changed, exclusive, fingerprint
from engine import Agent,inventory,read,worst,safe

ROOT=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parents[1]
OUT=ROOT/"outputs"/"runs"
OUT.mkdir(parents=True,exist_ok=True)
templates=Environment(loader=FileSystemLoader(Path(__file__).parent/"templates"),autoescape=True)
lock=threading.Lock()

def datasets():
    if not (ROOT/"assets").is_dir():
        return {}
    return {p.name:sorted(x.name for x in (p/"episodes").iterdir() if x.is_dir() and not x.is_symlink())
            for p in (ROOT/"assets").iterdir() if p.is_dir() and not p.is_symlink() and (p/"episodes").is_dir()}

def locate_dataset(directory):
    """Resolve only the requested directory and its immediate sample folders."""
    folder=Path(directory).resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("请选择文件夹。")
    def samples(base):
        return sorted(p.name for p in base.iterdir() if p.is_dir() and not p.is_symlink()
                      and p.resolve().parent==base)
    def recognizable(p):
        return (p/"data_contract.json").is_file() or ((p/"video.mp4").is_file() and (p/"video_frames.csv").is_file())
    if recognizable(folder):
        if folder.parent.name.casefold()=="episodes":
            root,layout=folder.parent.parent,"episodes"
        else:
            root,layout=folder,"single"
        names=[folder.name]
    elif (folder/"episodes").is_dir() or folder.name.casefold()=="episodes":
        root=folder if (folder/"episodes").is_dir() else folder.parent
        layout="episodes"
        names=samples(safe(root,"episodes"))
        if not (root/"manifest.json").is_file():
            names=[n for n in names if recognizable(root/"episodes"/n)]
    else:
        root,layout=folder,"flat"
        names=[n for n in samples(folder) if recognizable(folder/n)]
    if not names:
        raise ValueError("未找到样本。请选择包含 episodes 的数据集、样本集合或带 data_contract.json 的样本目录。")
    return dict(root=str(root),layout=layout,names=names)

def save(path,obj):
    tmp=path.with_suffix("."+uuid4().hex+".tmp")
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    for attempt in range(8):
        try:
            os.replace(tmp,path)
            return
        except PermissionError:
            if attempt==7:
                raise
            time.sleep(.03*(attempt+1))

STAGES=("契约","帧表","ffprobe","ffmpeg","帧时间","画面质量","传感器","跨模态覆盖")
LABELS={"ffprobe":"视频探测","ffmpeg":"视频解码"}

def validate_cases(path,report,expected):
    results=[]
    controls=[]
    for s in report["results"][1:]:
        name=s["sample"]
        codes=expected[name]
        actual=sorted({x["code"] for x in s["checks"] if x["status"]!="PASS"})
        passed=set(codes)<=set(actual) if codes else not actual and s["status"]=="PASS"
        results.append(dict(case=name,expected=codes,observed=actual,passed=passed))
        if not codes:
            controls.append(dict(case=name,expected="PASS",actual=s["status"],alerts=actual))
    save(path/"validation.json",results)
    save(path/"normal_controls.json",dict(report_id=report["id"],controls=controls))

def execute(dataset,selection,job,output=OUT,source=None,control=None,resuming=False,expected=None):
    path=safe(output,job)
    if not resuming:
        path.mkdir(parents=True)
    with exclusive(path):
        if resuming:
            task=read(path/"task.json")
            if task["state"]=="done" or task["id"]!=job:
                raise ValueError("任务已完成或记录不匹配")
            dataset,selection=task["dataset"],task["selected"]
            source=read(path/"local_source.json") if (path/"local_source.json").exists() else None
        elif source:
            save(path/"local_source.json",dict(root=str(source["root"]),layout=source["layout"]))
        if not resuming and expected is not None:
            save(path/"expected.json",expected)
        return _run(path,dataset,selection,job,source,control or Control(),resuming)

def _run(path,dataset,selection,job,source,control,resuming):
    root=Path(source["root"]) if source else safe(ROOT/"assets",dataset)
    layout=source["layout"] if source else "episodes"
    start=time.monotonic()
    state=dict(id=job,dataset=dataset,selected=selection,started=datetime.now().isoformat(timespec="seconds"),
               state="running",completed=0,total=2+len(selection)*len(STAGES),skipped=0,elapsed=0)
    checkpoint=path/"checkpoint.json"
    parts=path/"parts"
    parts.mkdir(exist_ok=True)
    results=[]
    name="整批"
    if resuming:
        cp=read(checkpoint)
        old=read(path/"task.json")
        if cp["version"]!=1 or cp["dataset"]!=dataset or cp["selected"]!=selection:
            raise ValueError("断点与任务不匹配，请新建任务")
        state.update(started=old["started"],completed=cp["completed"],skipped=cp["skipped"],
                     resumes=old.get("resumes",0)+1)
        start-=old.get("elapsed",0)
        for i in range(cp["count"]):
            part=read(parts/f"{i}.json")
            if part["sample"]!=(selection[i-1] if i else "清单"):
                raise ValueError("保存的样本顺序有误，请新建任务")
            results.append(part)

    def commit():
        save(checkpoint,dict(version=1,dataset=dataset,selected=selection,signature=signature,
                             count=len(results),completed=state["completed"],skipped=state["skipped"]))
    def log_event(tool,reason,**details):
        state.update(elapsed=round(time.monotonic()-start,2),step=f"{name} · {tool} · {reason}")
        log=dict(stage=state["completed"]+1,seconds=state["elapsed"],sample=name,tool=tool,reason=reason,**details)
        with (path/"agent.jsonl").open("a",encoding="utf8") as f:
            f.write(json.dumps(log,ensure_ascii=False)+"\n")
        save(path/"task.json",state)
    def boundary():
        nonlocal start
        if control.exit.is_set():
            raise Suspend
        if control.gate.is_set():
            return
        state["state"]="paused"
        log_event("暂停","已暂停，可继续或关闭程序后恢复")
        waiting=time.monotonic()
        control.gate.wait()
        start+=time.monotonic()-waiting
        if control.exit.is_set():
            raise Suspend
        try:
            unchanged=fingerprint(root,layout,selection)==signature
        except (OSError,ValueError):
            unchanged=False
        if not unchanged:
            raise Changed
        state["state"]="running"
        log_event("继续","已核对输入，继续当前步骤")

    def advance(target,why):
        nonlocal index
        while index<target:
            if index>=0:
                state["completed"]+=1
            index+=1
            if index<target:
                state["skipped"]+=1
                log_event(LABELS.get(STAGES[index],STAGES[index]),"跳过 · "+why,skipped=True)

    def event(tool,reason,**details):
        nonlocal why
        boundary()
        if tool=="文件缺失":
            why=reason
        if tool in STAGES:
            advance(STAGES.index(tool),why)
            why={"契约":"契约无效，无法调度","ffmpeg":"未取得可用解码帧",
                 "传感器":"缺少有效帧表或传感器时间"}.get(tool,"前置检查未完成")
        log_event(LABELS.get(tool,tool),reason,**details)

    try:
        log_event("核对输入","恢复前验证文件内容" if resuming else "记录输入文件指纹")
        signature=fingerprint(root,layout,selection)
        if resuming:
            if signature!=cp["signature"]:
                raise Changed
            log_event("恢复任务",f"已复用 {max(0,len(results)-1)} 段，未完成样本从头检查")
        else:
            commit()
        for pos,name in enumerate(["清单",*selection]):
            if pos<len(results):
                continue
            boundary()
            index=-1
            why="前置数据不可用"
            try:
                if pos==0:
                    if layout=="episodes" and (not source or any((root/f).is_file() for f in ("manifest.json","files_manifest.json","checksums.sha256"))):
                        result=inventory(root,selection,event)
                    else:
                        event("清单","未提供题包清单，继续独立检查各段")
                        result=dict(sample="清单",status="UNKNOWN",checks=[dict(code="manifest",category="文件完整性",
                            file="manifest.json",status="UNKNOWN",required=True,interval=None,
                            observed="未提供可核对的题包清单",rule="需要原始清单才能验证文件一致性",action="选择包含清单的数据集根目录")])
                else:
                    folder=root if layout=="single" else safe(root,("episodes/" if layout=="episodes" else "")+name)
                    result=Agent(folder,None,event).run()
                    for item in results[0]["checks"]:
                        if item["file"].startswith(f"episodes/{name}/"):
                            result["checks"].append(dict(item,file=item["file"].split("/",2)[2]))
                    result["status"]=worst(result["checks"])
            except Exception as exc:
                result=dict(sample=name,status="UNKNOWN",checks=[dict(code="execution",status="UNKNOWN",
                    file=name,interval=None,observed=repr(exc),rule="工具应完成",action="复查输入和运行环境")])
            save(parts/f"{pos}.json",result)
            results.append(result)
            log_event("汇总",result["status"])
            if pos==0:
                state["completed"]+=1
            else:
                advance(len(STAGES),why)
            commit()
        name="整批"
        boundary()
        log_event("生成报告","写入 JSON 和 HTML")
        state.update(status=worst(results))
        report=dict(state,state="done",step="检查完成",completed=state["total"],results=results)
        describe(report)
        if (path/"expected.json").is_file():
            validate_cases(path,report,read(path/"expected.json"))
        save(path/"report.json",report)
        (path/"report.html").write_text(templates.get_template("report.html").render(r=report),encoding="utf8")
        state.update(state="done",step="检查完成",completed=state["total"])
    except Suspend:
        state["state"]="paused"
        log_event("保存断点",f"已保存 {max(0,len(results)-1)} 段，重新打开后可恢复")
        return None
    except Changed:
        state.update(state="paused",step="输入已变化或不可读，请恢复原数据或新建任务")
        raise ValueError(state["step"]) from None
    except Exception as exc:
        state.update(state="error",step=repr(exc))
        raise
    finally:
        save(path/"task.json",state)
    return report

def new_id():
    return datetime.now().strftime("%Y%m%d-%H%M%S-")+uuid4().hex[:6]