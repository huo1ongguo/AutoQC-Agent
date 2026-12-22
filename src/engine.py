"""Contract-driven checks. All timestamps in seconds."""
import csv
import json
import math
import subprocess
import sys
import time
from pathlib import Path
import numpy as np

ORDER = ["PASS","WARN","UNKNOWN","FAIL"]

def worst(items):
    return max((x["status"] for x in items), key=ORDER.index, default="UNKNOWN")

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def safe(root,name):
    path=(root/name).resolve()
    if not path.is_relative_to(root.resolve()) or path==root.resolve():
        raise ValueError("路径越界")
    return path

def number(x):
    if type(x) not in (int,float) or not math.isfinite(x):
        raise ValueError(f"缺失或非有限数值 {x}")
    return x

def runs(mask):
    edges=np.flatnonzero(np.diff(np.r_[False,mask,False]))
    return zip(edges[::2].tolist(),edges[1::2].tolist())

class Agent:
    def __init__(self, folder, spec, event):
        self.folder,self.spec,self.event=folder,spec,event
        self.items=[]
        self.spans={}
        self.file="manifest.json"
        self.required=True

    def add(self, code, status, observed, rule, action="保留数据", interval=None):
        if status=="FAIL" and not self.required:
            status="WARN"
        if code in ("integrity","manifest","missing","optional","contract","parse","frame_table","frame_count","index"):
            category="文件完整性"
        elif code in ("duplicate","reverse","gap","drift","unmatched","coverage","pts","time","rate"):
            category="时间质量" if code!="rate" or ".jsonl" not in self.file else "传感器质量"
        elif code in ("crc","value","finger","sensor","sensor_hold"):
            category="传感器质量"
        else:
            category="执行状态" if code in ("execution","tool","blocked") else "视频质量"
        self.items.append(dict(file=self.file,category=category,required=self.required,code=code,status=status,
                              interval=interval,observed=str(observed),rule=rule,action=action))

    def tool(self, name, reason, args):
        for attempt in (1,2):
            self.event(name, reason, file=self.file, attempt=attempt)
            try:
                if getattr(sys,"frozen",False):
                    args=[str(Path(sys.executable).parent/"tools"/(Path(args[0]).stem+".exe")),*args[1:]]
                p=subprocess.run(args,capture_output=True,timeout=45,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                err=p.stderr.decode("utf8","replace")
                self.event(name,"完成",returncode=p.returncode,error=err,file=self.file)
                if p.returncode or err:
                    self.add("decode","FAIL",err or f"exit={p.returncode}","媒体应无解码或容器错误","隔离文件并从源重导，核对编码支持",[0,self.duration] if self.duration else None)
                    self.items[-1]["source_tool"]=name
                return p.stdout
            except (OSError,subprocess.TimeoutExpired) as exc:
                self.event(name,str(exc),attempt=attempt,file=self.file)
                if isinstance(exc,FileNotFoundError) or attempt==2:
                    self.add("tool","UNKNOWN",exc,"工具须可运行，单次限时 45s","确认 PATH 和机器负载后重跑")
                    return None
                time.sleep(.2)

    def timeline(self,t,hz):
        if len(t)<2:
            self.add("time","UNKNOWN",len(t),"至少两个时间点","检查记录长度")
            return
        dt=np.diff(t)
        for key,mask,rule in [
            ("duplicate",dt==0,"时间戳不应重复"),
            ("reverse",dt<0,"时间戳不应倒退"),
            ("gap",(dt>3/hz)|((dt>0)&(dt<.35/hz)),f"正间隔应在标称周期 {1/hz:g}s 的 0.35–3 倍内")]:
            blocks=list(runs(mask))
            if len(blocks)>6:
                hits=[[a,b,float(t[a]),float(t[b]),float(dt[a])] for a,b in blocks]
                self.add(key,"WARN" if key=="gap" else "FAIL",
                         f"{len(blocks)} 组，首个 Δt={hits[0][-1]:.6g}s，详见 JSON hits",rule,"复查采集时钟与丢包",
                         [min(x[2] for x in hits),max(x[3] for x in hits)])
                self.items[-1]["hits"]=hits
                continue
            for a,b in blocks:
                self.add(key,"FAIL" if key!="gap" else "WARN",
                         f"样本 {a}→{b}，首个 Δt={dt[a]:.6g}s",rule,"复查采集时钟与丢包",
                         [float(min(t[a:b+1])),float(max(t[a:b+1]))])
        span=float(max(t)-min(t))
        if not span:
            return
        rate=(len(t)-1)/span
        self.spans[self.file]=[float(min(t)),float(max(t)+1/hz)]
        self.add("rate","WARN" if abs(rate/hz-1)>.1 else "PASS",f"{rate:.3f} Hz · {len(t)} 点",
                 f"{hz} Hz ±10%","核查采样配置" if abs(rate/hz-1)>.1 else "保留数据",self.spans[self.file])

    def sensor(self,s):
        import itertools
        self.event("传感器","解析载荷、有效性、采样率和时间")
        field=s["sensor_time_field"]
        offset=number(s["sensor_time_mapping"]["offset_s"])
        raw="yj_mag_hand" in s["validity"]
        self.event("磁数据 CRC 与载荷" if raw else "五指有效性",f"{field} − {offset}s",file=self.file)
        times=[]
        payload=[]
        invalid={}
        with safe(self.folder,self.file).open(encoding="utf-8-sig") as f:
            for line,text in enumerate(f,1):
                t=None
                try:
                    row=json.loads(text)
                    t=number(row[field])-offset
                    if raw:
                        mag=row["yj_mag_hand"]
                        if mag["crc32_status"]!="valid":
                            self.add("crc","FAIL",f"行 {line}: {mag['crc32_status']}","crc32_status 应为 valid","剔除损坏包",[t,t])
                        parts=[]
                        for key,shape in [("voltage_raw",(6,3,3)),("imu_mag_data_raw",(7,7))]:
                            values=np.asarray(mag[key],dtype=object)
                            if values.shape!=shape:
                                raise ValueError(f"{key} 维度 {values.shape}")
                            parts.extend(number(x) for x in values.flat)
                        value=tuple(parts)
                    else:
                        mask=row["valid_mask"]
                        if type(mask)!=int or not 0<=mask<=31:
                            raise ValueError("valid_mask 越界")
                        fingers={x["name"]:x for x in row["fingers"]}
                        parts=[]
                        for j,name in enumerate("thumb index middle ring pinky".split()):
                            finger=fingers[name]
                            if not mask&(1<<j) or finger["valid"] is not True:
                                invalid.setdefault(name,[]).append((line,t,mask,finger.get("valid")))
                                continue
                            if len(finger["m"])!=3 or len(finger["quat_xyzw"])!=4:
                                raise ValueError("坐标或四元数维度错误")
                            parts.extend(number(x) for x in finger["m"]+finger["quat_xyzw"])
                        value=tuple(parts) if len(parts)==35 else None
                    times.append(t)
                    payload.append(value)
                except (ValueError,TypeError,KeyError,IndexError) as exc:
                    self.add("value","FAIL",f"行 {line} · {exc}","JSONL 必需字段完整、数值有限、维度正确","回查原始记录",[t,t] if t is not None else None)
        for name,bad in invalid.items():
            self.add("finger","WARN",f"{name} 无效 {len(bad)} 条，首处 mask={bad[0][2]} valid={bad[0][3]}，行号 {[x[0] for x in bad]}",
                     "掩码对应位与 fingers.valid 必须同时为真；区间为首末命中","屏蔽对应手指，保留其他通道",[bad[0][1],bad[-1][1]])
            self.items[-1]["hits"]=bad
        if not times:
            raise ValueError("无有效传感器记录")
        self.add("sensor","PASS",f"解析 {len(times)} 条 · "+("原始磁数据，姿态可选" if raw else "五指姿态"),"有可用传感器记录")
        t=np.array(times)
        self.timeline(t,120)
        start=0
        for value,group in itertools.groupby(payload):
            end=start+sum(1 for _ in group)
            if value and end-start>=50 and t[end-1]-t[start]>=.8 and np.all((np.diff(t[start:end])>0)&(np.diff(t[start:end])<.03)):
                self.add("sensor_hold","WARN",f"{len(value)} 维完全重复 {end-start} 条，时钟仍推进",
                         "全载荷逐值相同 ≥0.8s 且 ≥50 条，连续正间隔 <30ms","对照运动和设备计数器，排除静止",[float(t[start]),float(t[end-1])])
            start=end
        if len(self.clock):
            self.event("跨模态覆盖","逐帧查找最近传感器时间")
            delta=np.min(np.abs(self.clock[:,None]-t[None,:]),axis=1)
            limit=number(s.get("recommended_max_match_delta_s",.05))
            self.file+=" + "+s["video_timestamps"]
            for a,b in runs(delta>limit):
                self.add("unmatched","WARN",f"帧 {a}–{b-1}，最大最近邻差 {max(delta[a:b]):.4f}s",
                         f"最近传感器时间差 ≤{limit}s","标记无匹配帧，避免跨缺口插值",[float(self.clock[a]),float(self.clock[b-1])])
            self.add("coverage","PASS" if max(delta)<=limit else "WARN",
                     f"{sum(delta<=limit)}/{len(delta)} 帧匹配，传感器 [{min(t):.5f},{max(t):.5f}]s",
                     f"按契约映射至帧表，最近邻 ≤{limit}s","核查缺口" if max(delta)>limit else "保留数据",
                     [float(min(self.clock)),float(max(self.clock))])

    def video(self,s):
        hz=s["hz"]
        probe=["ffprobe","-v","error","-protocol_whitelist","file","-select_streams","v:0","-of","json"]
        def inspect(name,reason,fields):
            return self.tool(name,reason,probe+["-show_entries",fields,str(self.folder/self.file)])
        raw=inspect("ffprobe","读取视频流时长与帧数","stream=duration,nb_frames")
        streams=json.loads(raw or b"{}").get("streams",[])
        meta=streams[0] if streams else {}
        duration=meta.get("duration")
        suspect=duration in (None,"N/A") or not self.duration or abs(float(duration)-self.duration)>max(.1,2/hz)
        if suspect and raw is not None and self.duration:
            self.add("duration","WARN",f"{duration}s",f"期望 {self.duration}s，容差 max(0.1s,2帧)","核对实际帧时间与截断")
            packets=inspect("包时间追查","时长异常，核查压缩包数量与末尾 PTS","packet=pts_time")
            if packets:
                stamps=[float(p["pts_time"]) for p in json.loads(packets).get("packets",[]) if "pts_time" in p]
                self.event("包时间追查","可用时间戳统计",file=self.file,count=len(stamps),last=max(stamps,default=None))
        reason="时长异常或不可读，追加严格解码" if suspect else "逐帧检查亮度与重复"
        cmd=["ffmpeg","-v","error","-xerror","-protocol_whitelist","file","-i",str(self.folder/self.file),
             "-map","0:v:0","-vf","scale=96:54,setpts=N/(30*TB)","-fps_mode","passthrough","-pix_fmt","gray","-f","rawvideo","pipe:1"]
        pixels=self.tool("ffmpeg",reason,cmd)
        if pixels is None:
            return
        if not pixels:
            self.add("pixel_checks","UNKNOWN","无像素","黑屏和冻结需要有效帧","恢复视频后重测")
            self.add("decode","FAIL","0 帧","至少解码一帧","重取可解码原件")
            return
        frames=np.frombuffer(pixels,np.uint8).reshape(-1,54,96)
        count=len(frames)
        if len(self.clock) and count!=len(self.clock):
            self.add("frame_table","FAIL",f"实际 {count} 帧 / {self.spec['video_timestamps']} {len(self.clock)} 行","帧表与解码数量一致","检查封装和截断",[0,self.duration])
            if count==1 and self.duration>=1:
                self.add("single_frame","WARN","仅一帧，无法比较帧差","多秒时间表仅一帧，疑似冻结或截断","回查采集源，不能确认冻结",[0,self.duration])
        if meta.get("nb_frames") not in (None,"N/A",str(count)):
            self.add("frame_count","FAIL",f"解码 {count} / 声明 {meta['nb_frames']}","帧数应一致","检查损坏位置")
            suspect=True
        pts=inspect("帧时间","异常追查，逐帧核对 PTS" if suspect else "读取真实帧时间",
                    "frame=best_effort_timestamp_time")
        records=json.loads(pts or b"{}").get("frames",[])
        offset=s.get("offset",0)
        t=np.array([float(x.get("best_effort_timestamp_time","nan")) for x in records])+offset
        exact=len(t)==count and np.isfinite(t).all()
        if exact:
            self.timeline(t,hz)
            if len(t)==len(self.clock):
                shift=np.abs(t-self.clock)
                for a,b in runs(shift>.05):
                    self.add("drift","WARN",f"帧 {a}–{b-1}，最大偏差 {max(shift[a:b]):.4f}s","PTS 与帧表偏差 ≤50ms","检查时间基准",[float(t[a]),float(t[b-1])])
        else:
            self.add("pts","UNKNOWN",f"时间记录 {len(t)} / 解码 {count}","帧时间须完整","核查时间基准，以下按标称帧率估算")
            t=np.arange(count)/hz+offset
        self.event("画面质量","检查黑屏和连续重复帧")
        dark=(frames<=16).mean(axis=(1,2))
        diff=np.abs(np.diff(frames.astype(np.int16),axis=0)).mean(axis=(1,2))
        for a,b in runs(dark>=.98):
            if b-a>=2 and t[b-1]-t[a]+1/hz>=.5:
                self.add("black","FAIL",f"帧 {a}–{b-1}，暗像素最少 {dark[a:b].min():.1%}",
                         "灰度 ≤16 占比 ≥98% 持续 ≥0.5s","检查遮挡、曝光与信号",[float(t[a]),float(t[b-1]+1/hz)])
        for a,b in runs((diff<=.15)&(dark[:-1]<.98)&(dark[1:]<.98)):
            if b-a>=3 and t[b]-t[a]>=1:
                self.add("repeat","WARN",f"帧 {a}–{b}，最大平均绝对帧差 {diff[a:b].max():.3f}",
                         "非黑画面帧差 ≤0.15 持续 ≥1s","复看静态场景与采集缓存",[float(t[a]),float(t[b])])
        self.add("frames","PASS",f"{count} 帧，最小平均灰度 {frames.mean(axis=(1,2)).min():.2f}",
                 "已取得有效像素")


    def run(self):
        self.duration=0
        self.clock=np.array([])
        self.file="data_contract.json"
        self.event("契约","读取必需模态与时钟映射")
        try:
            c=read(safe(self.folder,self.file))
            self.spec=c
            if c["time_unit"]!="second" or type(c["sensor_required"])!=bool:
                raise ValueError("不支持的时间单位或必需标志")
            tools=[("video_timestamps",True),("video",True),("sensor",c["sensor_required"])]
            for key,req in tools:
                if req or c.get(key):
                    safe(self.folder,c[key])
        except Exception as e:
            self.add("contract","FAIL",e,"应提供有效契约","修复契约后重跑")
            self.add("blocked","UNKNOWN","停止本段","需要有效契约","检查输入")
            return self.finish()
        for key,req in tools:
            self.file=c.get(key) or key
            self.required=req
            if not c.get(key) or not safe(self.folder,self.file).is_file():
                self.event("文件缺失",f"{self.file} 不存在")
                self.add("missing" if req else "optional","FAIL" if req else "PASS","未发现",
                         "必需文件应存在" if req else "可选模态允许缺失","恢复文件" if req else "无需处理")
                continue
            try:
                if key=="video_timestamps":
                    self.event("帧表","读取原始行序")
                    with safe(self.folder,self.file).open(encoding="utf-8-sig",newline="") as f:
                        rows=list(csv.DictReader(f,strict=True))
                    if not rows:
                        raise ValueError("帧表为空")
                    self.clock=np.array([number(float(r["video_time_s"])) for r in rows])
                    self.duration=float(max(self.clock))+1/30
                    if any(int(r["frame_idx"])!=i for i,r in enumerate(rows)):
                        self.add("index","FAIL","帧号非连续","应从 0 顺序编号","核查帧表")
                    self.timeline(self.clock,30)
                elif key=="video":
                    self.video({"hz":30})
                else:
                    self.sensor(c)
            except (ValueError,KeyError,TypeError,csv.Error) as e:
                self.add("parse","FAIL",repr(e),"文件须符合契约","核对格式与字段")
            except Exception as e:
                self.add("execution","UNKNOWN",repr(e),"检查应完整执行","复查工具与输入")
        return self.finish()

    def finish(self):
        return dict(sample=self.folder.name,status=worst(self.items),checks=self.items)


def inventory(root,selected,event):
    import hashlib
    agent=Agent(root,{},event)
    event("清单","检查目录、字节数与两份 SHA-256 声明")
    expected={}
    sums={}
    for file in ("manifest.json","files_manifest.json","checksums.sha256"):
        agent.file=file
        try:
            path=safe(root,file)
            if file=="manifest.json":
                m=read(path)
                dirs=sorted("episodes/"+p.name for p in (root/"episodes").iterdir() if p.is_dir())
                if sorted(m["episodes"])!=dirs or len(dirs)!=m["episode_count"]:
                    raise ValueError(f"{m['episodes']} / 实际 {dirs}")
            elif file=="files_manifest.json":
                entries=read(path)["files"]
                expected={x["path"]:(x["size"],x["sha256"]) for x in entries}
                if len(expected)!=len(entries):
                    raise ValueError("重复路径")
            else:
                lines=path.read_text(encoding="utf-8-sig").splitlines()
                sums={name:h for h,name in (x.split(None,1) for x in lines)}
                if len(sums)!=len(lines):
                    raise ValueError("重复校验项")
        except Exception as e:
            agent.add("manifest","FAIL",repr(e),"清单可解析且目录相符","重新获取清单")
    actual={p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}-{"files_manifest.json","checksums.sha256"}
    checked=0
    for name in sorted(actual|set(expected)|set(sums)):
        if name.startswith("episodes/") and name.split("/")[1] not in selected:
            continue
        agent.file=name
        try:
            path=safe(root,name)
            if name not in actual or name not in expected or name not in sums:
                raise ValueError(f"实际存在={name in actual}, 文件清单={name in expected}, 校验表={name in sums}")
            with path.open("rb") as f:
                digest=hashlib.file_digest(f,"sha256").hexdigest()
            if expected[name]!=(path.stat().st_size,digest) or digest!=sums[name]:
                raise ValueError(f"实测 {path.stat().st_size} B / {digest}，声明 {expected[name]} / {sums[name]}")
            if name.endswith(".json"):
                read(path)
            checked+=1
        except Exception as e:
            agent.add("integrity","FAIL",repr(e),"文件应可读且与两份清单一致","重新获取文件并核验来源")
    if not agent.items:
        agent.file="files_manifest.json + checksums.sha256"
        agent.add("integrity","PASS",f"{checked} 个文件一致","清单、大小、SHA-256 与目录相符")
    return dict(sample="清单",status=worst(agent.items),checks=agent.items)
