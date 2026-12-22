import re,threading
from flask import Flask,render_template,request,send_from_directory,abort
from runner import ROOT,OUT,save,read,datasets,execute,new_id,lock
app=Flask(__name__)

@app.get("/")
def home():
    return render_template("index.html",datasets=datasets())

@app.get("/jobs")
def jobs():
    return [read(p) for p in sorted(OUT.glob("*/task.json"),reverse=True)]

@app.post("/run")
def run():
    if request.host.split(":")[0] not in ("localhost","127.0.0.1") or request.headers.get("X-QC")!="1":
        abort(403)
    data=request.get_json()
    dataset=data.get("dataset")
    selection=data.get("selection")
    choices=datasets().get(dataset,[])
    if not selection or not isinstance(selection,list) or not all(x in choices for x in selection):
        abort(400)
    if not lock.acquire(False):
        return "已有任务运行中",409
    job=new_id()
    def worker():
        try:
            execute(dataset,list(dict.fromkeys(selection)),job)
        finally:
            lock.release()
    threading.Thread(target=worker,daemon=True).start()
    return {"id":job}

@app.get("/runs/<job>/<file>")
def download(job,file):
    if not re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{6}",job) or file not in ("report.html","report.json","agent.jsonl","task.json"):
        abort(404)
    return send_from_directory(OUT/job,file,as_attachment=file!="report.html" or "save" in request.args)

if __name__=="__main__":
    for p in OUT.glob("*/task.json"):
        state=read(p)
        if state["state"]=="running":
            save(p,dict(state,state="error",step="上次服务中断，请重新运行"))
    app.run("127.0.0.1",port=7813,threaded=True,use_reloader=False)
