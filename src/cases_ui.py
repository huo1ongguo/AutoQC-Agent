"""Desktop workflow for generating derived cases from the selected dataset."""
import os
import queue
import threading
from tkinter import messagebox
from generate import generate,inputs
from runner import ROOT,new_id,read

class CaseActions:
    def open_cases(self):
        folder=ROOT/"assets"/self.report["dataset"]
        if folder.is_dir() and folder.resolve().parent==(ROOT/"assets").resolve():
            os.startfile(folder)
        else:
            messagebox.showinfo("样例目录","样例未保留在当前目录。请重新选择原始题包生成。")

    def create_cases(self):
        if self.active or self.generating:
            return
        if not self.dataset.get():
            self.pick_folder()
            if not self.dataset.get():
                return
        try:
            source=inputs(self.source_path.get())
        except (ValueError,OSError) as e:
            messagebox.showwarning("请选择原始题包",f"{e}\n\n使用“选择文件夹…”重新选择原始数据集，再点击“生成异常样例…”。")
            return
        if not messagebox.askokcancel("生成异常样例并自动验证",
                f"输入目录\n{source}\n\n使用 clip_01 的前 90 帧和 clip_04 的帧表、磁数据与契约。生成范围固定，不受样本勾选影响。\n\n"
                "6 组异常：时间异常、非法值与 CRC、降采样、载荷冻结、必需文件缺失、哈希不符。\n"
                "3 组对照：正常运动、可选模态缺失、电压固定但 IMU 变化。\n\n"
                f"输出到 {ROOT/'assets'}/verify-*，原件保持只读。点击确定后自动质检并核对预期。"):
            return
        self.generating=True
        for b in (self.generate_button,self.start_button,self.folder_button,self.resume_button):
            b.config(state="disabled")
        self.dataset.config(state="disabled")
        self.status.set("正在准备生成异常样例…")
        self.bar.config(mode="indeterminate")
        self.bar.start(20)
        def worker():
            try:
                result=generate(source,lambda msg:self.generation.put(("progress",msg)))
                self.generation.put(("done",result))
            except Exception as exc:
                self.generation.put(("error",str(exc)))
        threading.Thread(target=worker,daemon=True).start()

    def poll_generation(self):
        try:
            kind,value=self.generation.get_nowait()
        except queue.Empty:
            return
        if kind=="progress":
            self.status.set(value)
            return
        self.generating=False
        self.bar.stop()
        self.bar.config(mode="determinate",value=0)
        self.dataset.config(state="readonly")
        for b in (self.generate_button,self.start_button,self.folder_button):
            b.config(state="normal")
        if kind=="error":
            self.update_pending()
            self.status.set("样例生成失败，请检查原始题包。")
            messagebox.showerror("生成失败",value)
            return
        name,truth=value
        self.data[name]=sorted(truth)
        self.dataset["values"]=list(self.data)
        self.dataset.set(name)
        self.choose()
        self.launch(new_id(),name,sorted(truth),None,expected=truth)

    def case_results(self):
        self.case_summary=""
        self.cases_button.pack_forget()
        if (self.path/"validation.json").is_file():
            rows=read(self.path/"validation.json")
            passed=sum(x["passed"] for x in rows)
            self.case_summary=f"验证符合预期 {passed}/{len(rows)} 组"
            self.cases_button.pack(side="right",padx=4)
            self.status.set(self.case_summary+" · 质检 FAIL 表示发现异常，请以验证结果判断是否符合预期。")