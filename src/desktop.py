"""Offline desktop client. No localhost server or network calls."""
import os
import json
import queue
import shutil
import sys
import threading
import tkinter as tk
from tkinter import filedialog,messagebox,ttk
from tkinter.scrolledtext import ScrolledText
from presentation import describe
from resume import Control,pending
from runner import locate_dataset,templates,ROOT,OUT,datasets,execute,new_id,read

from cases_ui import CaseActions

class Desktop(CaseActions):
    def __init__(self,win):
        self.win=win
        win.title("AutoQC  |  多模态数据质检")
        win.geometry("1180x760")
        win.minsize(875,610)
        win.configure(bg="#eef3f6")
        win.protocol("WM_DELETE_WINDOW",self.close)
        win.option_add("*Font",("Microsoft YaHei UI",10))
        style=ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview",rowheight=31,font=("Microsoft YaHei UI",10),borderwidth=0)
        style.configure("Treeview.Heading",font=("Microsoft YaHei UI",10,"bold"),background="#edf3f6")
        style.map("Treeview",background=[("selected","#d2ebe9")],foreground=[("selected","#12443f")])
        style.configure("TButton",padding=6)
        style.configure("Horizontal.TProgressbar",background="#098677",troughcolor="#dde8eb")
        self.active=None
        self.closing=False
        self.generating=False
        self.generation=queue.Queue()
        self.report=None
        self.path=None
        self.messages=queue.Queue()
        self.data=datasets()
        self.locations={}
        header=tk.Frame(win,bg="#132e47")
        header.pack(fill="x")
        tk.Label(header,text="AutoQC   /   多模态数据质检",font=("Microsoft YaHei UI",15,"bold"),
                 bg="#132e47",fg="white").pack(side="left",padx=22,pady=12)
        tk.Label(header,text="离线桌面版   ·   数据只读",fg="#91e5d6",bg="#132e47").pack(side="right",padx=22)
        ttk.Button(header,text="判级与重试说明",command=self.help).pack(side="right")
        panel=tk.Frame(win,bg="white",padx=15,pady=10)
        panel.pack(fill="x",padx=16,pady=(12,0))
        tk.Label(panel,text="数据集",bg="white").pack(side="left")
        self.dataset=ttk.Combobox(panel,values=list(self.data),state="readonly",width=28)
        self.dataset.pack(side="left",padx=8)
        self.dataset.bind("<<ComboboxSelected>>",self.choose)
        self.folder_button=ttk.Button(panel,text="选择文件夹…",command=self.pick_folder)
        self.folder_button.pack(side="left")
        self.generate_button=ttk.Button(panel,text="生成异常样例…",command=self.create_cases)
        self.generate_button.pack(side="left",padx=5)
        self.source_path=tk.StringVar()
        self.source_line=ttk.Entry(win,textvariable=self.source_path,state="readonly")
        self.start_button=tk.Button(panel,text="启动质检",bg="#06796f",fg="white",relief="flat",
                                    padx=22,pady=5,command=self.start)
        self.start_button.pack(side="right")
        ttk.Button(panel,text="全部选中 / 全部清空",command=self.toggle).pack(side="right",padx=12)
        nav=tk.Frame(win,bg="white",padx=15)
        nav.pack(fill="x",padx=16)
        tk.Label(nav,text="搜索样本",bg="white").pack(side="left")
        self.query=tk.StringVar()
        ttk.Entry(nav,textvariable=self.query,width=18).pack(side="left",padx=8)
        self.query.trace_add("write",lambda *_:self.page_to(0))
        self.next=ttk.Button(nav,text="下一页",command=lambda:self.page_to(self.page+1))
        self.next.pack(side="right")
        self.prev=ttk.Button(nav,text="上一页",command=lambda:self.page_to(self.page-1))
        self.prev.pack(side="right",padx=5)
        self.count=tk.Label(nav,bg="white",fg="#00685e")
        self.count.pack(side="left",padx=4)
        self.choices=tk.Frame(win,bg="white",padx=14,pady=5)
        self.choices.pack(fill="x",padx=16)
        self.source_line.pack(fill="x",padx=16,before=nav)
        self.dataset.set("qc" if "qc" in self.data else next(iter(self.data),""))
        self.choose()
        self.status=tk.StringVar(value="选择题包后，点击“启动质检”检查原件，或点击“生成异常样例…”创建并验证副本。")
        tk.Label(win,textvariable=self.status,anchor="w",bg="#eef3f6",fg="#284c61").pack(fill="x",padx=18,pady=5)
        progress=tk.Frame(win,bg="#eef3f6")
        progress.pack(fill="x",padx=16)
        self.resume_button=ttk.Button(progress,text="恢复任务",command=self.select_resume)
        self.resume_button.pack(side="right")
        self.pause_button=ttk.Button(progress,text="暂停",command=self.toggle_pause,state="disabled")
        self.pause_button.pack(side="right",padx=6)
        self.bar=ttk.Progressbar(progress,maximum=100)
        self.bar.pack(fill="x",expand=True,side="left")
        line=tk.Frame(win,bg="#eef3f6")
        line.pack(fill="x",padx=16,pady=9)
        tk.Label(line,text="历史报告",bg="#eef3f6").pack(side="left")
        self.history=ttk.Combobox(line,width=21,state="readonly")
        self.history.pack(side="left",padx=6)
        self.history.bind("<<ComboboxSelected>>",lambda e:self.load(self.paths[self.history.current()]))
        self.only=tk.BooleanVar(value=False)
        tk.Checkbutton(line,text="仅看问题",variable=self.only,bg="#eef3f6",command=self.render).pack(side="left")
        tk.Label(line,text="样本",bg="#eef3f6").pack(side="left",padx=(5,2))
        self.sample=ttk.Combobox(line,width=14,state="readonly")
        self.sample.pack(side="left")
        self.sample.set("ALL")
        self.sample.bind("<<ComboboxSelected>>",lambda e:self.render())
        self.actions=tk.Frame(line,bg="#eef3f6")
        self.actions.pack(side="right")
        ttk.Button(self.actions,text="导出报告与日志",command=self.export).pack(side="right")
        ttk.Button(self.actions,text="打开报告目录",command=self.open_dir).pack(side="right",padx=6)
        ttk.Button(self.actions,text="执行步骤",command=self.steps).pack(side="right")
        def fit_actions(event):
            required=sum(w.winfo_reqwidth()+10 for w in line.winfo_children())
            side="bottom" if event.width<required else "right"
            if self.actions.pack_info()["side"]!=side:
                self.actions.pack_forget()
                self.actions.pack(side=side,before=line.winfo_children()[0] if side=="bottom" else None)
        line.bind("<Configure>",fit_actions)
        summary_line=tk.Frame(win,bg="#eef3f6")
        summary_line.pack(fill="x",padx=16)
        self.log_button=ttk.Button(summary_line,text="展开原始日志 ▾",command=self.toggle_log,state="disabled")
        self.log_button.pack(side="right")
        self.raw=""
        self.expanded=False
        self.cases_button=ttk.Button(summary_line,text="打开样例目录",command=self.open_cases)
        self.summary=tk.StringVar()
        tk.Label(summary_line,textvariable=self.summary,bg="#eef3f6",fg="#1b4356",anchor="w").pack(fill="x",padx=18)
        grid=tk.Frame(win)
        grid.pack(fill="both",expand=True,padx=16,pady=6)
        self.tree=ttk.Treeview(grid,columns=("sample","status","category","code","time","observed","rule","action"),show="headings")
        for col,title,width in zip(self.tree["columns"],["样本","结论","检查类型","规则名称 / 代码","时间区间 / 秒","观测值","判断依据","建议动作"],[78,78,92,216,150,220,185,155]):
            self.tree.heading(col,text=title)
            self.tree.column(col,width=width,minwidth=width)
        for key,color in dict(FAIL="#ae3026",WARN="#925608",PASS="#146654",UNKNOWN="#605891").items():
            self.tree.tag_configure(key,foreground=color)
        horizontal=ttk.Scrollbar(grid,orient="horizontal",command=self.tree.xview)
        horizontal.pack(side="bottom",fill="x")
        self.tree.configure(xscrollcommand=horizontal.set)
        scroll=ttk.Scrollbar(grid,command=self.tree.yview)
        scroll.pack(side="right",fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill="both",expand=True)
        self.tree.bind("<<TreeviewSelect>>",self.detail)
        self.text=ScrolledText(win,height=5,wrap="word",padx=10,pady=9,relief="flat",fg="#19364c")
        self.text.pack(side="bottom",fill="x",padx=16,pady=(0,10),before=grid)
        self.refresh()
        self.update_pending()
        win.after(150,self.poll)

    def help(self):
        messagebox.showinfo("判级与重试说明",
            "PASS  检查通过，或契约允许可选数据缺失。\n"
            "WARN  需要复核，如疑似冻结、间隔异常、部分手指无效。\n"
            "FAIL  违反硬性规则，如必需文件缺失、黑屏、解码错误、时间倒退。\n"
            "UNKNOWN  缺乏判断证据，如工具不可用或帧数不足。\n\n"
            "汇总优先级  FAIL > UNKNOWN > WARN > PASS。\n"
            "FFmpeg / ffprobe 每次限时 45 秒，超时或系统错误等待 0.2 秒后重试一次。"
            "工具缺失、明确的媒体错误不重试。契约无效停止本段，其余段继续。\n\n"
            "进度按清单 1 步、每段 8 步、生成报告 1 步计算。跳过的步骤计入进度，追加排查和重试计入所属步骤。")

    def steps(self):
        if not self.path:
            return
        dialog=tk.Toplevel(self.win)
        dialog.title("执行步骤 · "+self.path.name)
        from tkinter.scrolledtext import ScrolledText
        view=ScrolledText(dialog,width=88,height=24,wrap="word")
        view.pack(fill="both",expand=True)
        with (self.path/"agent.jsonl").open(encoding="utf8") as f:
            for line in f:
                item=json.loads(line)
                attempt=f" · 第 {item['attempt']} 次" if "attempt" in item else ""
                view.insert("end",f"{item.get('stage','–')}   {item['seconds']}s   {item['sample']}   {item['tool']}   {item['reason']}{attempt}\n")
        view.configure(state="disabled")

    def pick_folder(self):
        directory=filedialog.askdirectory(parent=self.win,title="选择数据集、episodes 或单个样本文件夹",mustexist=True)
        if not directory:
            return
        try:
            self.register(directory)
        except (OSError,ValueError,RuntimeError) as error:
            messagebox.showwarning("无法加载该目录",str(error))

    def register(self,directory):
        from pathlib import Path
        source=locate_dataset(directory)
        selected=str(Path(directory).resolve())
        source["selected"]=selected
        label=next((k for k,v in self.locations.items() if v["selected"]==selected),None)
        if label is None:
            label=f"外部 {len(self.locations)+1} · {Path(selected).name}"
        self.locations[label]=source
        self.data[label]=source["names"]
        self.dataset["values"]=list(self.data)
        self.dataset.set(label)
        self.choose()

    def choose(self,*args):
        key=self.dataset.get()
        self.source_path.set(self.locations.get(key,{}).get("selected",str(ROOT/"assets"/key)) if key else "尚未选择数据集")
        self.names=self.data.get(self.dataset.get(),[])
        self.selected=set(self.names)
        self.query.set("")

    def page_to(self,page):
        pattern=self.query.get().strip().casefold()
        matches=[n for n in self.names if pattern in n.casefold()]
        self.pages=max(1,(len(matches)+7)//8)
        self.page=max(0,min(self.pages-1,page))
        self.prev.config(state="normal" if self.page else "disabled")
        self.next.config(state="normal" if self.page+1<self.pages else "disabled")
        for w in self.choices.winfo_children():
            w.destroy()
        self.flags={}
        for j in range(4):
            self.choices.columnconfigure(j,weight=1,uniform="samples")
        for i,name in enumerate(matches[self.page*8:self.page*8+8]):
            v=tk.BooleanVar(value=name in self.selected)
            self.flags[name]=v
            def update(key=name,var=v):
                (self.selected.add if var.get() else self.selected.discard)(key)
                self.update_count()
            check=tk.Checkbutton(self.choices,text=name if len(name)<=16 else name[:7]+"…"+name[-8:],anchor="w",variable=v,bg="white",activebackground="white",command=update)
            check.grid(row=i//4,column=i%4,sticky="ew",padx=3)
            if len(name)>16:
                check.bind("<Enter>",lambda e,n=name:self.count.config(text=n))
                check.bind("<Leave>",lambda e:self.update_count())
        self.update_count()

    def update_count(self):
        self.count.config(text=f"第 {self.page+1}/{self.pages} 页    全部已选 {len(self.selected)}/{len(self.names)} 段")

    def toggle(self):
        self.selected=set() if len(self.selected)==len(self.names) else set(self.names)
        self.page_to(self.page)

    def start(self):
        if self.active:
            return
        selection=[k for k in self.names if k in self.selected]
        if not selection:
            return messagebox.showwarning("数据选择","请至少选择一段。")
        name=self.dataset.get()
        source=self.locations.get(name)
        self.launch(new_id(),name,selection,source)

    def update_pending(self):
        count=len(pending(OUT))
        self.resume_button.config(text=f"恢复任务 ({count})",state="normal" if count else "disabled")
        if count and not self.active:
            self.status.set(f"有 {count} 个未完成任务，点击“恢复任务”选择断点。")

    def select_resume(self):
        if self.active:
            return
        jobs=pending(OUT)
        if not jobs:
            self.update_pending()
            return
        dialog=tk.Toplevel(self.win)
        dialog.title("恢复未完成任务")
        dialog.transient(self.win)
        dialog.grab_set()
        tk.Label(dialog,text="核对原始数据后继续。已完成样本保留，未完成样本从该段起点重新检查。").pack(padx=15,pady=10)
        box=tk.Listbox(dialog,width=83,height=8,exportselection=False)
        box.pack(fill="both",expand=True,padx=12)
        for task,count in jobs:
            box.insert("end",f"{task['started']}   {task['dataset']}   已完成 {max(0,count-1)}/{len(task['selected'])} 段   {task['id'][-6:]}")
        box.selection_set(0)
        def resume_job(*args):
            if not box.curselection():
                return
            task=jobs[box.curselection()[0]][0]
            dialog.destroy()
            self.launch(task["id"],task["dataset"],task["selected"],None,True)
        box.bind("<Double-Button-1>",resume_job)
        ttk.Button(dialog,text="继续所选任务",command=resume_job).pack(pady=12)

    def toggle_pause(self):
        if not self.active or self.closing:
            return
        if self.control.gate.is_set():
            self.control.pause()
            self.pause_button.config(state="disabled",text="暂停中…")
        else:
            self.control.proceed()
            self.pause_button.config(state="disabled",text="核对中…")

    def launch(self,job,name,selection,source,resuming=False,expected=None):
        self.generate_button.config(state="disabled")
        self.active=job
        self.control=Control()
        self.start_button.config(state="disabled")
        self.resume_button.config(state="disabled")
        self.pause_button.config(state="normal",text="暂停")
        self.status.set("正在核对断点与原数据…" if resuming else f"第 1/{2+8*len(selection)} 步 · 正在核对清单…")
        self.bar["value"]=0
        def worker():
            try:
                execute(name,selection,job,source=source,control=self.control,resuming=resuming,expected=expected)
                self.messages.put((job,None))
            except Exception as e:
                self.messages.put((job,str(e)))
        threading.Thread(target=worker,daemon=True).start()

    def poll(self):
        if self.generating:
            self.poll_generation()
        if self.active:
            try:
                task=read(OUT/self.active/"task.json")
                self.bar["value"]=100*task["completed"]/task["total"]
                self.status.set(f"{task['dataset']}   ·   第 {min(task['completed']+1,task['total'])}/{task['total']} 步 · 跳过 {task.get('skipped',0)}   ·   {task['elapsed']} s   ·   {task['step']}")
                if self.closing:
                    self.status.set("等待当前工具结束，保存断点后退出…")
                elif not self.control.gate.is_set():
                    if task["state"]=="paused":
                        self.pause_button.config(text="继续",state="normal")
                        self.status.set(f"已暂停 · {task['dataset']} · {task['completed']}/{task['total']} 步 · 可继续或退出后恢复")
                    else:
                        self.status.set("已请求暂停，正在等待当前工具结束…")
                elif task["state"]=="running":
                    self.pause_button.config(text="暂停",state="normal")
            except (OSError,ValueError):
                pass
            try:
                job,error=self.messages.get_nowait()
                self.active=None
                if self.closing:
                    self.win.destroy()
                    return
                self.pause_button.config(text="暂停",state="disabled")
                self.update_pending()
                self.start_button.config(state="normal")
                self.generate_button.config(state="normal")
                if error:
                    self.status.set("运行中断 · "+error)
                else:
                    self.refresh(job)
                    self.bar["value"]=100
                    self.status.set(f"质检完成 {self.report['completed']}/{self.report['total']} 步（跳过 {self.report.get('skipped',0)}）   ·   {self.report['dataset']}   ·   {self.report['elapsed']} 秒   ·   点击下方记录查看文件、依据和建议")
                if not error and self.case_summary:
                    self.status.set(self.case_summary+" · 点击“打开样例目录”查看副本，“打开报告目录”查看 validation.json。")
            except queue.Empty:
                pass
        self.win.after(180,self.poll)

    def refresh(self,job=None):
        self.paths=[]
        labels=[]
        for p in sorted(OUT.glob("*/report.json"),reverse=True):
            try:
                task=read(p.parent/"task.json")
                if task["state"]!="done":
                    continue
                labels.append(f"{task['started'].replace('T',' ')}   {task['dataset']}  ·  {len(task['selected'])} 段  {task['status']}")
                self.paths.append(p)
            except (ValueError,OSError,KeyError):
                continue
        self.history["values"]=labels
        if labels:
            idx=next((i for i,p in enumerate(self.paths) if p.parent.name==job),0)
            self.history.current(idx)
            self.load(self.paths[idx])

    def load(self,path):
        self.report=describe(read(path))
        self.sample["values"]=["ALL"]+[s["sample"] for s in self.report["results"][1:]]
        self.sample.current(0)
        self.path=path.parent
        self.case_results()
        source_file=self.path/"local_source.json"
        self.report_source=read(source_file) if source_file.is_file() else None
        self.render()

    def render(self):
        if not self.report:
            return
        self.tree.delete(*self.tree.get_children())
        self.items=[]
        self.reset_log()
        results=self.report["results"]
        self.summary.set("清单 "+results[0]["status"]+"    |    "+"    ".join(
            f"{key} {sum(r['status']==key for r in results[1:])} 段" for key in ("PASS","WARN","FAIL","UNKNOWN")))
        if self.sample.current()>0:
            result=results[self.sample.current()]
            results=[result]
            self.summary.set(f"{result['sample']}    |    {result['status']}    ·    {len(result['checks'])} 条检查记录")
        for s in results:
            for x in s["checks"]:
                if self.only.get() and x["status"]=="PASS":
                    continue
                self.items.append((s["sample"],x))
        self.items.sort(key=lambda pair:pair[1]["status"]=="PASS")
        for i,(sample,x) in enumerate(self.items):
            interval="–".join(f"{t:.5f}" for t in x["interval"]) if x["interval"] else "全文件"
            self.tree.insert("","end",iid=str(i),values=(sample,x["status"],x.get("category","执行"),x["rule_name"]+" · "+x["code"],interval," ".join(x["observed"].split()),x["rule"],x["action"]),tags=(x["status"],))
        if self.items:
            self.tree.selection_set("0")
            self.tree.see("0")
        else:
            self.show("当前筛选下无问题。")

    def show(self,content):
        self.text.config(state="normal")
        self.text.delete("1.0","end")
        self.text.insert("1.0",content)
        self.text.config(state="disabled")

    def reset_log(self):
        self.raw=""
        self.expanded=False
        self.log_button.config(text="展开原始日志 ▾",state="disabled")
        self.text.config(height=5)

    def toggle_log(self):
        if not self.raw:
            return
        self.expanded=not self.expanded
        self.log_button.config(text="收起原始日志 ▴" if self.expanded else "展开原始日志 ▾")
        self.text.config(height=9 if self.expanded and self.win.winfo_height()>710 else 5)
        self.show(self.description+("\n\n原始日志\n"+self.raw if self.expanded else ""))
        self.text.yview(f"{self.description.count(chr(10))+3}.0" if self.expanded else "1.0")

    def detail(self,*args):
        selected=self.tree.selection()
        if selected:
            sample,x=self.items[int(selected[0])]
            base="assets/"+self.report["dataset"]+"/"
            layout="episodes"
            if self.report_source:
                base=self.report_source["root"].replace(chr(92),"/")+"/"
                layout=self.report_source["layout"]
            if self.sample.current()>0 or sample!="清单":
                if layout=="episodes":
                    base+="episodes/"+sample+"/"
                elif layout=="flat":
                    base+=sample+"/"
            self.reset_log()
            self.raw=x.get("raw_log","")
            if x["code"]=="decode":
                self.raw="\n\n".join(f"{item.get('source_tool','解码诊断')}\n{item['raw_log']}" for name,item in self.items
                    if name==sample and item["code"]=="decode" and item.get("raw_log"))
            if self.raw:
                self.log_button.config(state="normal")
            self.description=(f"规则    {x['rule_name']} · {x['code']}\n位置    {base}{x['file']}\n观测    {x['observed']}\n依据    {x['rule']}\n建议    {x['action']}"+
                      ("\n逐项记录    "+str(x["hits"]) if x.get("hits") else ""))

            self.show(self.description)
            self.text.yview_moveto(0)

    def export_to(self,directory):
        dest=directory/("AutoQC-"+self.path.name)
        dest.mkdir()
        (dest/"report.html").write_text(templates.get_template("report.html").render(r=self.report),encoding="utf8")
        (dest/"report.json").write_text(json.dumps(self.report,ensure_ascii=False,indent=2),encoding="utf8")
        for name in ("agent.jsonl","task.json"):
            shutil.copy2(self.path/name,dest/name)
        for name in ("validation.json","normal_controls.json"):
            if (self.path/name).is_file():
                shutil.copy2(self.path/name,dest/name)
        return dest

    def export(self):
        if self.path:
            directory=filedialog.askdirectory(title="选择导出位置")
            if directory:
                try:
                    from pathlib import Path
                    dest=self.export_to(Path(directory))
                    messagebox.showinfo("导出完成",str(dest))
                except OSError as e:
                    messagebox.showerror("请更换导出目录",str(e))

    def open_dir(self):
        if self.path:
            os.startfile(self.path)

    def close(self):
        if self.generating:
            messagebox.showinfo("正在生成","请等待样例生成完成，再暂停验证或关闭窗口。")
            return
        if not self.active:
            self.win.destroy()
            return
        if self.closing:
            return
        if self.control.gate.is_set() and not messagebox.askyesno("保存断点","等待当前工具结束并保存断点后退出？"):
            return
        if not self.active:
            self.win.destroy()
            return
        self.closing=True
        self.pause_button.config(state="disabled")
        self.control.suspend()

def smoke(ui):
    ui.win.withdraw()
    ui.names=[f"sample_{i:04d}" for i in range(1003)]
    ui.selected=set()
    ui.page_to(0)
    ui.choices.winfo_children()[0].invoke()
    ui.page_to(125)
    ui.choices.winfo_children()[-1].invoke()
    ui.query.set("1002")
    assert ui.flags["sample_1002"].get() and len(ui.selected)==2
    ui.query.set("")
    assert ui.flags["sample_0000"].get()
    ui.choose()
    if "--source" in sys.argv:
        path=sys.argv[sys.argv.index("--source")+1]
        filedialog.askdirectory=lambda **kwargs:path
        ui.folder_button.invoke()
        assert ui.dataset.get() in ui.locations and len(ui.names)==6
    if "--generate-test" in sys.argv:
        messagebox.askokcancel=lambda *a,**k: True
        ui.generate_button.invoke()
        assert ui.generating
        def check_generated():
            if ui.generating or ui.active:
                ui.win.after(250,check_generated)
                return
            try:
                assert ui.case_summary.endswith("9/9 组"),ui.status.get()
                assert ui.report["dataset"]==ui.dataset.get()
                assert len(ui.items)>0 and len(ui.names)==9
                dest=ui.export_to(ROOT)
                assert len(read(dest/"validation.json"))==9
                assert len(read(dest/"normal_controls.json")["controls"])==3
                (ROOT/"generation-test.txt").write_text(ui.report["dataset"]+" "+ui.case_summary,encoding="utf8")
            finally:
                ui.win.destroy()
        ui.win.after(250,check_generated)
        return
    if "--restart-test" in sys.argv:
        ui.resume_button.invoke()
        dialog=next(w for w in ui.win.winfo_children() if isinstance(w,tk.Toplevel))
        next(w for w in dialog.winfo_children() if isinstance(w,ttk.Button)).invoke()
        assert ui.active
    else:
        ui.start_button.invoke()
    phase=0
    def check():
        nonlocal phase
        if "--pause-test" in sys.argv and ui.active:
            if phase==0 and ui.bar["value"]>=6:
                ui.pause_button.invoke()
                phase=1
            elif phase==1 and ui.pause_button.cget("text")=="继续":
                ui.pause_button.invoke()
                phase=2
            elif phase==2 and ui.bar["value"]>=22 and ui.pause_button.cget("text")=="暂停":
                ui.pause_button.invoke()
                phase=3
            elif phase==3 and ui.pause_button.cget("text")=="继续":
                ui.close()
                return
        if ui.active:
            ui.win.after(250,check)
            return
        try:
            assert ui.path and ui.bar["value"]==100
            assert len(ui.report["results"])==7
            assert [s["status"] for s in ui.report["results"]]==["PASS","PASS","WARN","FAIL","FAIL","FAIL","FAIL"]
            if "--restart-test" in sys.argv:
                assert ui.report.get("resumes")==1
                logs=[json.loads(line) for line in (ui.path/"agent.jsonl").read_text(encoding="utf8").splitlines()]
                assert sum(x["sample"]=="clip_01" and x["tool"]=="契约" for x in logs)==1
                assert all(any(x["tool"]==t for x in logs) for t in ("暂停","继续","恢复任务"))
            ui.only.set(True)
            ui.render()
            assert any(x["code"]=="frame_table" for _,x in ui.items)
            assert ui.report["total"]==50 and ui.report["skipped"]==2
            assert ui.tree.set("0","rule")==ui.items[0][1]["rule"]
            assert ui.tree.set("0","action")==ui.items[0][1]["action"]
            assert ui.sample.get()=="ALL"
            ui.sample.current(5)
            ui.render()
            ui.detail()
            assert ui.items and all(n=="clip_05" and x["status"]!="PASS" for n,x in ui.items)
            assert "视频解码异常" in ui.tree.set("0","code")
            assert "NAL unit" not in ui.text.get("1.0","end")
            ui.log_button.invoke()
            assert "NAL unit" in ui.text.get("1.0","end")
            ui.log_button.invoke()
            assert "NAL unit" not in ui.text.get("1.0","end")
            ui.sample.current(1)
            ui.render()
            assert not ui.items and not ui.raw
            ui.only.set(False)
            ui.render()
            assert all(n=="clip_01" for n,x in ui.items) and ui.items
            ui.steps()
            ui.export_to(ROOT)
            ui.refresh()
            (ROOT/"smoke.txt").write_text(ui.path.name+" OK",encoding="utf8")
        finally:
            ui.win.destroy()
    ui.win.after(300,check)

if __name__=="__main__":
    win=tk.Tk()
    ui=Desktop(win)
    if "--smoke" in sys.argv:
        smoke(ui)
    win.mainloop()