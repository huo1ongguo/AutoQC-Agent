import unittest
import json
import shutil
import threading
import time
import tempfile
from pathlib import Path
from runner import execute,locate_dataset
from resume import Control,pending
import subprocess
from unittest.mock import patch
from app import app,ROOT,OUT,read,datasets
from engine import Agent,inventory

class Tests(unittest.TestCase):
    def setUp(self):
        self.root=ROOT/"assets"/"qc"
        self.agent=Agent(self.root,None,lambda *a,**kw:None)

    def test_generation_requires_selected_pair(self):
        from generate import inputs
        with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
            with self.assertRaisesRegex(ValueError,"clip_01"):
                inputs(tmp)
            self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_expected_rules(self):
        from runner import validate_cases
        with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
            path=Path(tmp)
            report=dict(id="unit",results=[{},dict(sample="baseline",status="PASS",checks=[]),
                dict(sample="fault",status="WARN",checks=[dict(code="rate",status="WARN")])])
            validate_cases(path,report,{"baseline":[],"fault":["rate"]})
            self.assertTrue(all(row["passed"] for row in read(path/"validation.json")))
            self.assertEqual(len(read(path/"normal_controls.json")["controls"]),1)
            validate_cases(path,report,{"baseline":[],"fault":["duplicate"]})
            self.assertFalse(read(path/"validation.json")[1]["passed"])

    def test_empty_catalog(self):
        with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
            with patch("runner.ROOT",Path(tmp)):
                self.assertEqual(datasets(),{})
                self.assertEqual(app.test_client().get("/").status_code,200)

    def test_missing_files_without_dataset(self):
        with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
            base=Path(tmp)/"sample"
            base.mkdir()
            spec=dict(video="video.mp4",video_timestamps="video_frames.csv",
                      time_unit="second",sensor_required=False,sensor="sensor/emf.jsonl")
            (base/"data_contract.json").write_text(json.dumps(spec),encoding="utf8")
            source=locate_dataset(base)
            report=execute("local",source["names"],"test",Path(tmp),source)
            self.assertEqual(report["results"][0]["status"],"UNKNOWN")
            checks=report["results"][1]["checks"]
            self.assertEqual(sum(x["code"]=="missing" for x in checks),2)
            self.assertTrue(any(x["code"]=="optional" and x["status"]=="PASS" for x in checks))

    @patch("engine.subprocess.run",side_effect=subprocess.TimeoutExpired("ffprobe",45))
    def test_timeout(self,run):
        self.agent.tool("probe","test",["ffprobe"])
        self.assertEqual(run.call_count,2)
        self.assertEqual(self.agent.items[0]["status"],"UNKNOWN")

    @patch("engine.subprocess.run",side_effect=FileNotFoundError())
    def test_missing_tool(self,run):
        self.agent.tool("probe","test",["ffprobe"])
        self.assertEqual(run.call_count,1)
        self.assertEqual(self.agent.items[0]["status"],"UNKNOWN")

    @unittest.skipUnless((ROOT/"assets/qc/episodes/clip_04").is_dir(),"需要本地授权题包")
    def test_pause_resume(self):
        with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
            output=Path(tmp)
            pause=Control()
            pause.pause()
            job="pause"
            worker=threading.Thread(target=execute,args=("qc",["clip_04"],job,output,None,pause))
            worker.start()
            try:
                for _ in range(200):
                    path=output/job/"task.json"
                    if path.exists() and read(path)["state"]=="paused":
                        break
                    time.sleep(.05)
                self.assertEqual(read(path)["state"],"paused")
                self.assertEqual(pending(output),[])
            finally:
                pause.proceed()
                worker.join(60)
            self.assertEqual(read(path)["state"],"done")
            self.assertEqual(read(path)["completed"],10)

    @unittest.skipUnless((ROOT/"assets/qc/episodes/clip_04").is_dir(),"需要本地授权题包")
    def test_restart(self):
        with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
            output=Path(tmp)
            base=output/"inputs"
            for name in ("clip_04","clip_06"):
                shutil.copytree(self.root/"episodes"/name,base/name)
            source=locate_dataset(base)
            control=Control()
            original=Agent.run
            def stop(agent):
                result=original(agent)
                control.suspend()
                return result
            with patch.object(Agent,"run",stop):
                execute("external",source["names"],"job",output,source,control)
            self.assertEqual(pending(output)[0][1],2)
            marker=base/"clip_04"/"source.json"
            before=marker.read_bytes()
            marker.write_bytes(before+b" ")
            with self.assertRaises(ValueError):
                execute("",[],"job",output,resuming=True)
            marker.write_bytes(before)
            result=execute("",[],"job",output,resuming=True)
            self.assertEqual(result["completed"],18)
            self.assertEqual([s["sample"] for s in result["results"]],["清单","clip_04","clip_06"])
            self.assertEqual(pending(output),[])
            events=[json.loads(x) for x in (output/"job"/"agent.jsonl").read_text(encoding="utf8").splitlines()]
            self.assertEqual(sum(e["tool"]=="契约" and e["sample"]=="clip_04" for e in events),1)
            with self.assertRaises(ValueError):
                execute("",[],"job",output,resuming=True)

    @unittest.skipUnless((ROOT/"assets/qc/episodes/clip_04").is_dir(),"需要本地授权题包")
    def test_originals(self):
        result=inventory(self.root,datasets()["qc"],self.agent.event)
        self.assertEqual(result["status"],"PASS")

    def test_history(self):
        client=app.test_client()
        self.assertEqual(client.get("/").status_code,200)
        job=next((j for j in client.get("/jobs").json if j["dataset"]=="qc" and len(j["selected"])==6 and j["state"]=="done"),None)
        if job is None:
            self.skipTest("需要完整的六段本地历史报告")
        with client.get("/runs/"+job["id"]+"/report.json") as response:
            results={s["sample"]:s for s in response.json["results"]}
        self.assertEqual(results["clip_01"]["status"],"PASS")
        for name,codes in {"clip_02":{"finger"},"clip_03":{"reverse","unmatched","gap"},
                           "clip_04":{"black"},"clip_05":{"decode"},"clip_06":{"frame_table","single_frame"}}.items():
            self.assertTrue(codes<={x["code"] for x in results[name]["checks"] if x["status"]!="PASS"})
        self.assertEqual(client.post("/run",json={"dataset":"qc","selection":[".."]},headers={"X-QC":"1"}).status_code,400)

if __name__=="__main__":
    unittest.main()