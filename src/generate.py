"""Generate independent cases from the supplied dataset and evaluate them."""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from runner import ROOT,OUT,execute,new_id,save,read,datasets

def generate():
    source=ROOT/"assets"/"qc"/"episodes"
    if not (source/"clip_01/video.mp4").is_file() or not (source/"clip_04/data_contract.json").is_file():
        raise SystemExit("请先将已获授权的题包放入 assets/qc 目录。")
    root=ROOT/"assets"/("verify-"+new_id())
    base=root/"episodes"/"control"
    shutil.copytree(source/"clip_04",base)
    # Retain its 90-row table and raw sensor, restore motion from clip_01.
    (base/"video.mp4").unlink()
    subprocess.run([str(ROOT/"tools/ffmpeg.exe") if (ROOT/"tools/ffmpeg.exe").exists() else "ffmpeg","-v","error","-i",str(source/"clip_01"/"video.mp4"),
                    "-frames:v","90","-vf","scale=960:300","-c:v","libx264","-crf","18",
                    str(base/"video.mp4")],check=True,timeout=90)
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
    names=sorted(p.relative_to(root).as_posix() for p in base.parent.iterdir())
    save(root/"manifest.json",dict(episode_count=len(names),episodes=names))
    files=[dict(path=p.relative_to(root).as_posix(),size=p.stat().st_size,
                sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in sorted(root.rglob("*")) if p.is_file()]
    save(root/"files_manifest.json",dict(files=files))
    (root/"checksums.sha256").write_text("".join(x["sha256"]+"  "+x["path"]+"\n" for x in files),encoding="utf8")
    with (broken/"source.json").open("a",encoding="utf8") as f:
        f.write("\n")
    return root.name,truth

if __name__=="__main__":
    dataset,truth=generate()
    target=OUT.parent/"verification"
    report=execute(dataset,datasets()[dataset],new_id(),target)
    results=[]
    for s in report["results"][1:]:
        expected=truth[s["sample"]]
        actual=sorted({x["code"] for x in s["checks"] if x["status"]!="PASS"})
        results.append(dict(case=s["sample"],expected=expected,observed=actual,
                            passed=set(expected)<=set(actual) if expected else not actual))
    save(target/report["id"]/"validation.json",results)
    print(report["id"],dataset,results)
    if not all(x["passed"] for x in results):
        raise SystemExit(1)
