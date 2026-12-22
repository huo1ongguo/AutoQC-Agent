"""Generate independent cases from the supplied dataset and evaluate them."""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from runner import ROOT,OUT,execute,new_id,save,read,datasets

def inputs(directory):
    """Resolve the paired samples in the selected dataset, never a fallback dataset."""
    folder=Path(directory).resolve(strict=True)
    if (folder/"episodes").is_dir():
        folder=folder/"episodes"
    elif folder.name in ("clip_01","clip_04") and (folder/"data_contract.json").is_file():
        folder=folder.parent
    needed=("clip_01/video.mp4","clip_04/video_frames.csv",
            "clip_04/data_contract.json","clip_04/sensor/emf.jsonl")
    for rel in needed:
        p=folder/rel
        if not p.is_file() or not p.resolve().is_relative_to(folder.resolve()):
            raise ValueError(f"缺少或无法安全读取 {rel}。请选择包含 clip_01 和 clip_04 的原始题包根目录或 episodes 目录。")
    return folder

def generate(dataset_root=None,progress=None):
    import tempfile
    notify=progress or (lambda msg: None)
    source=inputs(dataset_root or ROOT/"assets"/"qc")
    assets=ROOT/"assets"
    if assets.resolve().is_relative_to(source.resolve()):
        raise ValueError("输出目录位于输入样本目录内，请从其他位置运行程序。")
    assets.mkdir(exist_ok=True)
    root=assets/("verify-"+new_id())
    with tempfile.TemporaryDirectory(dir=ROOT,prefix=".autoqc-") as tmp:
        staging=Path(tmp)/root.name
        truth=_build(source,staging,notify)
        staging.rename(root)
    return root.name,truth

def _build(source,root,notify):
    notify("正在提取 clip_01 前 90 帧，构建 3 秒正常对照…")
    base=root/"episodes"/"control"
    (base/"sensor").mkdir(parents=True)
    for rel in ("data_contract.json","video_frames.csv","sensor/emf.jsonl"):
        shutil.copyfile(source/"clip_04"/rel,base/rel)
    contract=read(base/"data_contract.json")
    if (contract.get("sensor_time_field")!="delivery_time_s" or
            contract.get("sensor")!="sensor/emf.jsonl" or not contract.get("sensor_required")):
        raise ValueError("clip_04 缺少生成所需的原始磁数据契约，请选择配套题包。")
    try:
        tool=ROOT/"tools/ffmpeg.exe"
        subprocess.run([str(tool) if tool.is_file() else "ffmpeg","-nostdin","-v","error",
                        "-protocol_whitelist","file","-i",str(source/"clip_01"/"video.mp4"),
                        "-frames:v","90","-vf","scale=960:300","-c:v","libx264","-crf","18",
                        str(base/"video.mp4")],check=True,timeout=90,capture_output=True,
                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except subprocess.CalledProcessError as exc:
        raise ValueError("无法提取正常视频，请检查 clip_01 和 FFmpeg 编码支持。") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("提取视频超过 90 秒，请检查输入及磁盘访问。") from exc
    notify("正在创建 6 组异常副本和 3 组正常对照…")
    save(base/"source.json",{"video":"clip_01 first 90 frames scaled to 960x300",
                             "table_and_sensor":"clip_04","derived":True})
    truth={"control":[]}
    def case(name,*codes):
        truth[name]=list(codes)
        target=Path(shutil.copytree(base,base.parent/name))
        save(target/"source.json",dict(read(base/"source.json"),variant=name))
        return target
    def change(name,fn,*codes):
        path=case(name,*codes)/"sensor/emf.jsonl"
        rows=[json.loads(x) for x in path.read_text(encoding="utf8").splitlines()]
        if len(rows)<240 or not all("yj_mag_hand" in row and "delivery_time_s" in row for row in rows):
            raise ValueError("clip_04 至少需要 240 条含 delivery_time_s 和 yj_mag_hand 的传感器记录。")
        result=fn(rows)
        path.write_text("".join(json.dumps(x,separators=(",",":"))+"\n" for x in result),encoding="utf8")
    def clock(r):
        r[45]["delivery_time_s"]=r[44]["delivery_time_s"]
        r[75],r[76]=r[76],r[75]
        return r[:120]+r[175:]
    def values(r):
        r[25]["yj_mag_hand"]["voltage_raw"][0][0][0]=None
        r[27]["yj_mag_hand"]["imu_mag_data_raw"][0][0]="NaN"
        r[40]["yj_mag_hand"]["crc32_status"]="invalid"
        return r
    def hold(r):
        for record in r[90:240]:
            record["yj_mag_hand"]=r[90]["yj_mag_hand"]
        return r
    def still(r):
        # Preserve actual IMU variations while voltage measurements stay fixed.
        for x in r:
            x["yj_mag_hand"]["voltage_raw"]=r[0]["yj_mag_hand"]["voltage_raw"]
        return r
    change("stable_voltage",still)
    change("bad_clock",clock,"duplicate","reverse","gap","unmatched")
    change("bad_values",values,"value","crc")
    change("held_payload",hold,"sensor_hold")
    change("half_rate",lambda r:r[::2],"rate")
    (case("missing_file","missing")/"sensor/emf.jsonl").unlink()
    optional=case("optional")
    (optional/"sensor/emf.jsonl").unlink()
    save(optional/"data_contract.json",dict(read(optional/"data_contract.json"),sensor_required=False))
    broken=case("wrong_hash","integrity")
    notify("正在生成校验清单和哈希不符用例…")
    names=sorted(p.relative_to(root).as_posix() for p in base.parent.iterdir())
    save(root/"manifest.json",dict(episode_count=len(names),episodes=names))
    files=[dict(path=p.relative_to(root).as_posix(),size=p.stat().st_size,
                sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in sorted(root.rglob("*")) if p.is_file()]
    save(root/"files_manifest.json",dict(files=files))
    (root/"checksums.sha256").write_text("".join(x["sha256"]+"  "+x["path"]+"\n" for x in files),encoding="utf8")
    with (broken/"source.json").open("a",encoding="utf8") as f:
        f.write("\n")
    return truth

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description="生成并验证 6 组异常副本和 3 组正常对照")
    parser.add_argument("--source",type=Path,help="原始题包根目录或 episodes 目录")
    args=parser.parse_args()
    try:
        dataset,truth=generate(args.source,print)
    except (OSError,ValueError,KeyError,TypeError,IndexError) as error:
        raise SystemExit(f"生成失败：{error}")
    target=OUT.parent/"verification"
    report=execute(dataset,datasets()[dataset],new_id(),target,expected=truth)
    results=read(target/report["id"]/"validation.json")
    print("样本目录",ROOT/"assets"/dataset)
    print("报告目录",target/report["id"])
    if not all(x["passed"] for x in results):
        raise SystemExit("部分用例不符合预期，详见 validation.json")
    print("9 组验证通过")